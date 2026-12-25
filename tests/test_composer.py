import struct
import unittest

from kn_songboek.formats import composer


def tcmp(stream_by_slot, name=b"MY RHYTHM", beats_per_bar=4):
    """A composer payload: style 1 named, its 20 places pointing at variations 0..19; event streams per place."""
    head = bytearray(composer.VARS + composer.N_VARS * composer.VAR_SIZE)
    head[:4] = b"TCMP"
    for k in range(3):
        r = composer.STYLES + k * composer.STYLE_SIZE
        head[r:r + 16] = (name if k == 0 else b"clear").ljust(16, b"\0")
        head[r + 0x50:r + 0x64] = bytes(range(k * 20, k * 20 + 20))
    body = bytearray()
    for v in range(composer.N_VARS):
        rec = composer.VARS + v * composer.VAR_SIZE
        head[rec + 0x11] = beats_per_bar - 1
        head[rec + 0x21:rec + 0x25] = bytes([110, 0, 0, 38])               # part 0: drum kit
        head[rec + 0x39:rec + 0x3D] = bytes([100, 33, 0, 32])              # part 1: finger bass
        ev = stream_by_slot.get(v, b"\xf4\xf5")
        struct.pack_into(">I", head, rec + 0x14, len(head) + len(body))
        body += bytes([v, 0]) + struct.pack(">H", len(ev)) + ev
    return bytes(head + body)


# one bar of four beats: kick on 1, a bass C of two beats, hi-hat key 18 on beat 2, sustain and bend
MAIN = (b"\xf4\x00\x90\x24\x64\x08\x00\x00" + b"\x91\x24\x50\x00\x02\x10"
        + b"\xf4\x00\x90\x12\x50\x08\x00\x00" + b"\x30\xb1\x40\x7f" + b"\xe1\x00\x48" + b"\xf4\xf4\xf5")


class ComposerTests(unittest.TestCase):
    def test_first_beat_mark_is_beat_zero(self):
        p = composer.read_styles(tcmp({0: MAIN}))[0].patterns[0]
        self.assertEqual((p.slot, p.beats, p.beats_per_bar, p.complete), (0, 4, 4, True))
        self.assertEqual(list(composer.iter_notes(p)),
                         [(0, 0, 0x24, 0x64, 8), (0, 1, 0x24, 0x50, 192), (96, 0, 0x12, 0x50, 8)])
        self.assertIn((96 + 0x30, 0xB1, b"\x40\x7f"), p.events)
        self.assertEqual((p.parts[1].program, p.parts[1].msb), (33, 32))

    def test_empty_places_and_styles_are_left_out(self):
        styles = composer.read_styles(tcmp({0: MAIN, 12: MAIN}))
        self.assertEqual([p.slot for p in styles[0].patterns], [0, composer.INTRO_1])
        self.assertEqual([s.patterns for s in styles[1:]], [[], []])
        self.assertIsNone(composer.find_style(styles, 4))

    def test_unknown_event_stops_reading(self):
        p = composer.read_styles(tcmp({0: b"\xf4\x00\x90\x24\x64\x08\x00\x00\xf9\xf5"}))[0].patterns[0]
        self.assertFalse(p.complete)
