"""What differs between two versions of a song (core/compare.py) and how the library shows it."""
import os
import struct
import tempfile
import unittest

from kn_songboek.core import CardSession, compare
from kn_songboek.core.library import Library
from kn_songboek.formats import container, songdata
from kn_songboek.storage import DirectoryStorage
from kn_songboek.storage.memory import MemoryStorage

MEM = 0x750


def memory(name=b"Wals", tempo=120, r1=21, transpose=64, unknown=0, rhythm=0x5A) -> bytes:
    """One panel memory as tag/length blocks: name, rhythm + tempo, RIGHT 1, keys, a block we cannot name."""
    b42 = bytearray(14)
    b42[0:3] = rhythm.to_bytes(3, "little")
    b42[3] = 2                                          # fingered
    struct.pack_into("<H", b42, 8, tempo)
    part = bytearray(0x48)
    part[0], part[2], part[3] = r1, 32, 100             # program, bank MSB 32 (GM), volume
    keys = bytes([0, 54, transpose, 0, 0])
    out = (bytes([0x40, 16]) + name.ljust(16, b"\0") + bytes([0x42, len(b42)]) + bytes(b42)
           + bytes([0x10, len(part)]) + bytes(part) + bytes([0x44, len(keys)]) + keys
           + bytes([0x99, 2, unknown, 0]) + b"\xff")
    return out.ljust(MEM, b"\0")


def pmt(first: bytes, rest: bytes = None) -> bytes:
    rest = rest if rest is not None else memory()
    banks = b"".join(b"BANK".ljust(16, b"\0") + (first if b == 0 else rest) + rest * 7 for b in range(3))
    payload = b"JK \0".ljust(0x10, b"\0") + banks
    assert len(payload) == 0xAFC0
    return container.build_kd(payload)


def lsw(mem: bytes) -> bytes:
    p1 = (b"ZZ\0\0JK \0".ljust(songdata.LSW_MEMORY, b"\0") + mem).ljust(2064, b"\0")[:2064]
    return container.build_kd2(p1, bytes(6144))


def reader(files):
    return (lambda ext: files.get(ext)), list(files)


def diff(a, b) -> compare.Comparison:
    return compare.compare(*reader(a), *reader(b))


class CompareTests(unittest.TestCase):
    def test_start_panel_tempo_and_transpose(self):
        c = diff({"LSW": lsw(memory(tempo=190))}, {"LSW": lsw(memory(tempo=195, transpose=60))})
        found = {(d.place, d.group, d.key): (d.a, d.b) for d in c.diffs}
        self.assertEqual(found[(compare.START, "song", "tempo")], (190, 195))
        self.assertEqual(found[(compare.START, "keys", "transpose")], (64, 60))
        self.assertEqual(c.topics(), ["tempo", "transpose"])
        self.assertFalse(c.other_song)

    def test_unknown_block_is_counted_never_hidden(self):
        c = diff({"LSW": lsw(memory(unknown=1))}, {"LSW": lsw(memory(unknown=2))})
        self.assertEqual(c.topics(), ["unknown"])
        self.assertEqual(c.unknown, 1)
        self.assertFalse(c.diffs[0].sure)

    def test_bytes_outside_the_panel_memory(self):
        a, b = lsw(memory()), container.build_kd2(container.parse(lsw(memory()), "LSW").parts[0], b"\1" * 6144)
        self.assertEqual(diff({"LSW": a}, {"LSW": b}).unknown, 1)

    def test_one_button_and_another_song(self):
        c = diff({"PMT": pmt(memory(r1=21))}, {"PMT": pmt(memory(r1=17))})
        self.assertEqual([(d.place, d.group, d.key, d.a, d.b) for d in c.diffs],
                         [("A:1", "R1", "sound", "21/0/32", "17/0/32")])
        self.assertEqual(c.topics(), ["sound"])
        self.assertFalse(c.other_song)
        other = diff({"PMT": pmt(memory(), memory(b"Wals"))}, {"PMT": pmt(memory(b"Polka"), memory(b"Polka"))})
        self.assertTrue(other.other_song)
        self.assertIn("name", other.topics())

    def test_a_file_only_one_has(self):
        c = diff({"LSW": lsw(memory()), "HMP": b"x"}, {"LSW": lsw(memory())})
        self.assertEqual([(d.place, d.key, d.a, d.b) for d in c.diffs], [("HMP", "present", True, False)])
        self.assertEqual(c.topics(), ["file"])

    def test_identical(self):
        self.assertEqual(diff({"LSW": lsw(memory())}, {"LSW": lsw(memory())}).diffs, [])


def sqt_file(tempo=120):
    r = bytearray(0x8E0)
    r[0:7] = b"ZZZZ\x01\x01\x0d"
    for t in range(16):
        struct.pack_into("<BH", r, 0xD0 + 3 * t, 0, 0xFFFF)
    r[0x100:0x110] = b"_" * 16
    pm = bytes([0x42, 14]) + bytes([0x5A, 0, 0, 0x10, 0, 0, 0, 0, tempo, 0, 0, 0, 0, 0]) + b"\xff\xff"
    r[0x140:0x140 + len(pm)] = pm
    return container.build_kd2(bytes(r), b"")


class LibraryVersionTests(unittest.TestCase):
    """Two cards with "WALS": the start tempo differs (190 / 195), button A1 has another sound."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = os.path.join(self.tmp.name, "Bibliotheek")
        for card, tempo, r1 in (("Kaart 01", 190, 21), ("Kaart 02", 195, 17)):
            s = CardSession.create(DirectoryStorage(os.path.join(self.root, card)))
            src = MemoryStorage({"x.SQT": sqt_file(), "x.LSW": lsw(memory(tempo=tempo)),
                                 "x.PMT": pmt(memory(tempo=tempo, r1=r1))})
            s.import_song(src, {"SQT": "x.SQT", "LSW": "x.LSW", "PMT": "x.PMT"}, "WALS", 1)
            s.save()

    def tearDown(self):
        self.tmp.cleanup()

    def test_library_says_what_differs(self):
        lib = Library.open(self.root)
        lib.fill_details()
        a, b = lib.songs
        self.assertEqual(lib.versions(a), [b])
        self.assertEqual((a.tempo, b.tempo), (190, 195))          # the start tempo, not the SQT's 120
        self.assertEqual(a.differs, ["tempo", "sound"])
        self.assertFalse(a.other_song)
        lib.close()

    def test_presenter_label_tooltip_and_panel(self):
        from kn_songboek.gui.presenter import MainPresenter
        from test_presenter import FakeView
        p = MainPresenter(FakeView())
        self.assertTrue(p.open_library(self.root))
        while p.fill_library_details(batch=1):
            pass
        rows = p.view.library[2]
        self.assertEqual([r.name for r in rows], ["WALS  ·  verschilt in: tempo, klank"] * 2)
        self.assertIn("Kaart 02  01/01: tempo, klank", rows[0].where)
        info = p.library_song_info(rows[0].index)
        v = info["versions"][0]
        self.assertEqual(v["where"], "Kaart 02  01/01")
        self.assertFalse(v["other_song"])
        groups = dict(v["groups"])
        self.assertEqual(groups["Als je de song kiest"], [("Tempo", "190", "195", True)])
        self.assertEqual(groups["Bank A, knop 1"],
                         [("Tempo", "190", "195", True), ("Rechterhand 1: Klank", "Accordion",
                                                          "Percussive Organ", True)])
        p.library.close()


if __name__ == "__main__":
    unittest.main()
