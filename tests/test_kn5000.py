"""KN5000 songs, made up here in the layout of formats/kn5000.py."""
import os
import struct
import tempfile
import unittest

from kn_songboek.core import CardSession, floppy, repair, verify
from kn_songboek.core.library import Library
from kn_songboek.formats import container, kn5000, songdata, sqt
from kn_songboek.formats.rhythm import decode
from kn_songboek.gui.presenter import MainPresenter
from kn_songboek.storage import DirectoryStorage

from test_presenter import FakeView
from test_sqt import cell

RHYTHM = bytes([0x81, 0, 0, 0, 0, 0, 0, 0, 93, 0])             # own variation 1, tempo 93


def panel(name, rhythm=RHYTHM):
    out = b"\x78\x12" + name.ljust(16).encode() + b"\0\0"
    for tag, sound, volume in ((0x10, 0x138, 100), (0x11, 0x80, 90), (0x12, 0x1C, 0xE4)):
        out += bytes([tag, 24]) + struct.pack("<HBB", sound, 0, volume) + bytes(20)
    return (out + bytes([0x48, 10]) + rhythm + b"\xff\xff").ljust(kn5000.PMT_MEMORY, b"\0")


def make_pmt():
    head = b"HK \0".ljust(16, b"\0") + b"Winter".ljust(160)
    builtin = bytes([0x28, 2, 0, 0, 0, 0, 0, 0, 120, 0])
    return head + panel("Sneeuw 1") + panel("Sneeuw 2", builtin) + panel("") * 78


def make_cmp():
    d = bytearray(b"H\0K\0".ljust(kn5000.CMP_CELLS + 256, b"\0"))
    for v in range(30):
        o = 0x60 + 0x60 * v
        d[o + 0x0C] = 9 if v == 1 else 7
        d[o + 0x40:o + 0x50] = {0: b"Intro", 1: b"Sneeuwwals"}.get(v, b"     Clear").ljust(16)
    return bytes(d)


def make_tm():
    names = ["Klank %d" % n for n in range(1, 41)] + ["Trommels"]
    return b"KN5000 SOUND RAM" + b"".join(n.encode().ljust(0x1D6, b"\0") for n in names).ljust(kn5000.TM_SIZE - 16, b"\0")


NOTES = (b"\xb4\x00\x1a\x04\x03\x7f" + b"\x90\x10\x3c\x64\x30\x00" + b"\x81" + b"\x90\x00\x40\x64\x00\x01" + b"\x82")
CHORDS = (b"\x80\x00\x5a\x00\x85\x00" + b"".join(bytes([0x90, 0, k, 80, 0, 1]) for k in (48, 52, 55)) + b"\x81\x81\x82")


def make_sqt(tracks=(NOTES, None, None, CHORDS)):
    r = bytearray(b"ZZZZ\x01\x01\x08".ljust(0x800, b"\0"))
    cells, n = b"", 0
    for t in range(16):
        ev = tracks[t] if t < len(tracks) else None
        n += ev is not None
        struct.pack_into("<BH", r, 0xD0 + 3 * t, 0, n if ev else 0xFFFF)
        cells += cell(0, 0xFFFF, ev) if ev else b""
    r[0x100:0x110] = b"Sneeuw".ljust(16)
    p = panel("Sneeuw")[0x14:]
    r[kn5000.SQT_PANEL:kn5000.SQT_PANEL + 200] = p[:200]
    empty = b"ZZZZ\x00\x01\x08".ljust(0x800, b"\0")
    return bytes(r) + empty * 9 + cells


def make_diskette(path):
    os.makedirs(path)
    for ext, data in (("PMT", make_pmt()), ("CMP", make_cmp()), ("TM", make_tm()), ("SQT", make_sqt()),
                      ("LSW", (b"ZZ\0\0HK".ljust(0x22, b"\0") + b"Sneeuw".ljust(16)).ljust(3648, b"\0"))):
        with open(os.path.join(path, "01SNEEUW." + ext), "wb") as fh:
            fh.write(data)


class FormatTests(unittest.TestCase):
    def test_files_are_recognised_and_a_short_one_is_not_accepted(self):
        for ext, data in (("PMT", make_pmt()), ("CMP", make_cmp()), ("TM", make_tm()), ("SQT", make_sqt())):
            got = container.parse(data, ext)
            self.assertEqual((got.kind, b"".join(got.parts)), ("KN5000", data))
            with self.assertRaises(ValueError):
                container.parse(data[:200], ext)

    def test_panel_memories(self):
        self.assertEqual(len(make_pmt()), kn5000.PMT_SIZE)
        banks = songdata.read_pmt(make_pmt())
        self.assertEqual((len(banks), banks[0].name, banks[9].label), (10, "Winter", "10"))
        a, b = banks[0].memories[:2]
        self.assertEqual((a.name, a.tempo, b.tempo), ("Sneeuw 1", 93, 120))
        self.assertEqual([(s.part, s.program | s.lsb << 8, s.volume) for s in a.sounds],
                         [("R1", 0x138, 100), ("R2", 0x80, 90), ("L", 0x1C, 100)])
        self.assertEqual(songdata.sound_kind(a.sounds[0]), "")                  # never a wrong General MIDI name
        own, builtin = decode(a.rhythm, make_cmp()), decode(b.rhythm, make_cmp())
        self.assertEqual((own.label, own.meter), ("Sneeuwwals", "3/4"))
        self.assertEqual((builtin.label, builtin.meter), ("KN5000 rhythm 552", None))
        self.assertEqual(songdata.pmt_set_titles(make_pmt()), [])

    def test_rhythms_and_sounds(self):
        self.assertEqual([(s.number, s.name) for s in songdata.read_cmp(make_cmp())], [(1, "Intro"), (2, "Sneeuwwals")])
        tm = songdata.read_tm(make_tm())
        self.assertEqual((tm.model, len(tm.sounds), tm.sounds[39], tm.drum_kit), ("KN5000", 40, "Klank 40", "Trommels"))

    def test_recording(self):
        song, = sqt.read_songs(*container.parse(make_sqt(), "SQT").parts)
        self.assertEqual((song.name, song.model, song.tempo, song.panel_tempo, song.notes, song.beats),
                         ("Sneeuw", "KN5000", 90, 93, 5, 2))
        self.assertTrue(all(t.complete for t in song.tracks))
        self.assertEqual(list(sqt.iter_events(song.track_data[1])),
                         [(16, 0x90, b"\x3c\x64\x30\x00"), (96, 0x90, b"\x40\x64\x00\x01")])

    def test_a_broken_track_is_not_called_complete(self):
        for bad in (b"\x90\x10\x3c\x82", b"\x40\x82", b"\x81" * 251):
            song, = sqt.read_songs(*container.parse(make_sqt((bad,)), "SQT").parts)
            self.assertFalse(song.tracks[0].complete, bad[:4])


class AppTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.disk, self.lib = os.path.join(self.tmp.name, "disk"), os.path.join(self.tmp.name, "lib")
        make_diskette(self.disk)
        self.check = verify.CopyCheck()
        self.folder = floppy.archive_floppy(self.disk, os.path.join(self.lib, "Diskettes"), "Winter", check=self.check)

    def tearDown(self):
        self.tmp.cleanup()

    def test_keeping_a_diskette_gives_a_note_and_no_error(self):
        self.assertEqual((self.check.not_unpacked, len(self.check.kn5000), self.check.ok), ([], 5, True))
        view = FakeView()
        text = MainPresenter(view, backup_dir=self.tmp.name).check_text(self.check)
        self.assertIn("KN5000", text)
        self.assertIn("niet zeker", text)
        self.assertEqual(MainPresenter(view, backup_dir=self.tmp.name).check_text(verify.CopyCheck()).count("KN5000"), 0)

    def test_library_and_info(self):
        lib = Library.open(self.lib)
        song = lib.details(lib.songs[0])
        self.assertEqual((song.damaged, song.recorded, song.tempo, song.meter, song.titles), ([], True, 90, "3/4", []))
        p = MainPresenter(FakeView(), backup_dir=self.tmp.name)
        p.session = CardSession.open(DirectoryStorage(self.folder))
        rows = dict(p.song_info((1, 1))[1])
        self.assertIn("niet zeker of een KN7000", rows["Gemaakt op"])
        self.assertEqual(p.song_facts((1, 1))["model"], "KN5000")
        d = p.song_panel((1, 1))
        self.assertEqual(d["errors"], [])
        first, second = d["banks"][0]["memories"][:2]
        self.assertEqual([k for _, _, k, _ in first["sounds"]], ["KN5000-klank nr 312", "eigen klank 1", "KN5000-klank nr 28"])
        self.assertEqual((first["rhythm"], second["rhythm"]), ("Sneeuwwals", "KN5000-ritme nr 552"))

    def test_asked_before_it_goes_on_a_card(self):
        view = FakeView()
        p = MainPresenter(view, backup_dir=self.tmp.name)
        p.library = Library.open(self.lib)
        p.session = CardSession.create(DirectoryStorage(os.path.join(self.tmp.name, "card")))
        asked = []
        for answer in (False, True):
            view.confirm = lambda text, answer=answer: asked.append(text) or answer
            self.assertEqual(p.import_from_library([0], 1), int(answer))
        self.assertIn("niet zeker of een KN7000", asked[0])

    def test_only_the_recording_can_be_played(self):
        s = CardSession.open(DirectoryStorage(self.folder))
        got = s.listening(1, 1)
        self.assertEqual((len(got.tunes), got.banks), (1, []))
        self.assertFalse(any(v.sure for v in got.first.voices))                 # shown in orange
        self.assertIn("KN5000", MainPresenter(FakeView(), backup_dir=self.tmp.name).tune_warning(got.first))

    def test_repair_finds_the_name(self):
        files = {"LSW": "DISKETTE/01SNEEUW.LSW"}
        self.assertEqual(repair._kn6000_name(DirectoryStorage(self.folder), files), "Sneeuw")


if __name__ == "__main__":
    unittest.main()
