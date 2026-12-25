import importlib.util
import os
import tempfile
import unittest
from array import array

from helpers import gui_test
from kn_songboek.core import CardSession, KN7Error, playback, synth
from kn_songboek.formats import composer, container, rhythm, sqt
from kn_songboek.gui.presenter import MainPresenter
from kn_songboek.storage.memory import MemoryStorage

from test_composer import MAIN, tcmp
from test_presenter import FakeView
from test_sqt import cell, record

RIGHT = b"\x00\xb0\x10\x07\x64" + b"\x00\x90\x48\x50\x30\x00" + b"\x81" * 8 + b"\x82"
# rhythm starts; C major on beat 0, A minor on beat 4; rhythm stops on beat 8
CHORDS = (b"\x00\xf1\x06\x00\x40\x00\x02" + b"\x00\x85" + b"\x00\x90\x30\x50\x00\x02\x01\x90\x34\x50\x00\x02\x02\x90\x37\x50\x00\x02"
          + b"\x81" * 4 + b"\x00\x90\x2d\x50\x00\x02\x00\x90\x30\x50\x00\x02\x00\x90\x34\x50\x00\x02"
          + b"\x81" * 4 + b"\x00\x86\x82")
OWN = rhythm.decode(0x100000)            # the first composer memory
BUILT_IN = rhythm.decode(0x260)

have_sound = unittest.skipUnless(synth.available(), "tinysoundfont not installed")


def song(tracks):
    firsts, cells = {}, b""
    for k, (t, ev) in enumerate(sorted(tracks.items()), 1):
        firsts[t] = k
        cells += cell(0, 0xFFFF, ev)
    return sqt.read_songs(record(name=b"OPNAME", tracks=firsts), cells)[0]


def notes(tune, voice):
    return [(e[0], e[4]) for e in tune.events if e[2] == "on" and e[3] == voice]


class ChordTests(unittest.TestCase):
    def test_find_chord(self):
        for keys, want in (((48, 52, 55), (0, "")), ((45, 48, 52), (9, "m")), ((43, 47, 50, 53), (7, "7")),
                           ((40, 43, 48), (0, "")), ((50, 53, 57, 60), (2, "m7")), ((48, 53, 55), (0, "sus4"))):
            self.assertEqual(playback.find_chord(keys), want)

    def test_played_together_is_one_chord(self):
        got = playback.played_chords([(94, 48), (95, 52), (98, 55), (300, 60), (384, 48), (384, 52), (384, 55)])
        self.assertEqual(got, [(96, (0, ""))])            # one key is no chord; the same chord again is no change
        self.assertEqual(playback.played_chords([(0, 50)], one_finger=True), [(0, (2, ""))])

    def test_notes_follow_the_chord(self):
        self.assertEqual([playback.to_chord(k, (9, "m")) for k in (60, 64, 67)], [57, 60, 64])
        self.assertEqual([playback.to_chord(k, (0, "7")) for k in (64, 71)], [64, 70])
        self.assertEqual(playback.to_chord(64, (0, "maj7")), 64)


class RecordingTests(unittest.TestCase):
    def test_instrument_per_track_and_tempo(self):
        t1 = b"\x00\x80\x78\x00" + b"\x00\xc0\x19\x00\x20" + b"\x81" + b"\x05\x90\x3c\x64\x0a\x01" + b"\x81\x00\x80\x3c\x00\x81\x82"
        t10 = b"\x00\xc0\x00\x00\x78" + b"\x00\x90\x32\x64\x10\x00\x82"
        t = playback.recording_tune(song({0: t1, 9: t10}))
        self.assertEqual([(v.sound, v.drums, v.sure, v.notes) for v in t.voices],
                         [("Steel Guitar", False, True, 1), ("", True, False, 1)])
        self.assertEqual((notes(t, 0), notes(t, 1)), ([(101, 60)], [(0, 36)]))        # key 50 = the bass drum
        self.assertIn((96 + 5 + 96 + 10, 4, "off", 0, 60, 0), t.events)
        self.assertEqual((t.tempo, t.missing_rhythm, t.length), (120, "", 3 * 96))
        self.assertEqual((t.seconds(192), t.seconds(288)), (1.0, 2.0))                # 120, then 60 from beat 2

    def test_own_rhythm_follows_the_recorded_chords(self):
        t = playback.recording_tune(song({0: RIGHT, 4: CHORDS}), OWN, composer.read_styles(tcmp({0: MAIN})))
        self.assertEqual((t.rhythm, t.missing_rhythm), ("MY RHYTHM", ""))
        self.assertEqual([v.part for v in t.voices], ["R1", "style1", "style2"])      # the chord keys are not heard
        self.assertEqual(notes(t, 1), [(0, 36), (96, 42), (384, 36), (480, 42)])      # two bars, then it stops
        self.assertEqual(notes(t, 2), [(0, 36), (384, 33)])                           # bass C, then A
        self.assertFalse(any(v.sure for v in t.voices[1:]))

    def test_built_in_rhythm_is_reported_and_chords_are_heard(self):
        t = playback.recording_tune(song({0: RIGHT, 4: CHORDS}), BUILT_IN, composer.read_styles(tcmp({0: MAIN})))
        self.assertEqual((t.rhythm, t.missing_rhythm), ("", "16 Beat Rock"))
        self.assertEqual([(v.part, v.chords, v.notes) for v in t.voices], [("R1", False, 1), ("5", True, 6)])

    def test_rhythm_waits_for_a_chord(self):
        late = b"\x00\x85" + b"\x81" * 4 + b"\x00\x90\x30\x50\x00\x02\x00\x90\x34\x50\x00\x02\x00\x90\x37\x50\x00\x02" + b"\x81" * 4 + b"\x82"
        t = playback.recording_tune(song({4: late}), OWN, composer.read_styles(tcmp({0: MAIN})))
        self.assertEqual(notes(t, 0)[0], (0, 36))                                     # drums at once
        self.assertEqual(notes(t, 1), [(384, 36)])                                    # bass from the chord on


class RhythmTests(unittest.TestCase):
    def test_pieces_one_after_another(self):
        style = composer.read_styles(tcmp({0: MAIN, 3: MAIN, 12: MAIN, 14: MAIN, 13: MAIN}))[0]
        t = playback.rhythm_tune(style, 90)
        self.assertEqual((t.name, t.tempo, t.length), ("MY RHYTHM", 90, 4 * 384))     # intro, 1, 2, ending
        self.assertEqual(notes(t, 1), [(n * 384, 36) for n in range(4)])
        self.assertTrue(all(0 <= e[0] <= t.length for e in t.events))


def card():
    """Song 1: a recording; its buttons cannot be read, so its rhythm is shown. Song 2: settings only."""
    st = MemoryStorage()
    s = CardSession.create(st)
    p1 = record(name=b"OPNAME", tracks={0: 1, 4: 2})
    sq = container.build_kd2(p1, cell(0, 0xFFFF, RIGHT) + cell(0, 0xFFFF, CHORDS))
    src = MemoryStorage({"a.SQT": sq, "a.CMP": container.build_kd(tcmp({0: MAIN})),
                         "b.SQT": container.build_kd2(record(), b""), "c.SQT": b"stuk"})
    s.import_song(src, {"SQT": "a.SQT", "CMP": "a.CMP"}, "MET OPNAME", 1)
    s.import_song(src, {"SQT": "b.SQT"}, "LEEG", 1)
    s.import_song(src, {"SQT": "c.SQT"}, "KAPOT", 1)
    s.save()
    return st


class SessionTests(unittest.TestCase):
    def test_tunes_of_a_song(self):
        s = CardSession.open(card())
        self.assertEqual([(t.kind, t.name) for t in s.tunes(1, 1)], [("recording", "OPNAME"), ("rhythm", "MY RHYTHM")])
        self.assertEqual(s.tunes(1, 2), [])
        with self.assertRaises(KN7Error):
            s.tunes(1, 3)
        with self.assertRaises(KN7Error):
            s.tunes(1, 9)


@have_sound
class SynthTests(unittest.TestCase):
    def setUp(self):
        self.tune = playback.rhythm_tune(composer.read_styles(tcmp({0: MAIN}))[0], 120)

    def test_sound_mute_seek_and_end(self):
        r = synth.Renderer(self.tune, 22050)
        loud = array("f", r.render(22050))
        self.assertEqual(len(loud), 2 * 22050)
        self.assertGreater(max(loud), 0.05)
        self.assertLess(max(loud), 1.0)
        for v in range(len(self.tune.voices)):
            r.mute(v, True)
        r.seek(0.0)
        self.assertEqual(max(array("f", r.render(22050))), 0.0)
        r.seek(1.0)
        self.assertAlmostEqual(r.position, 1.0, 3)
        while not r.finished:
            self.assertTrue(r.render(4096))
        self.assertEqual(r.render(4096), b"")


@gui_test
@unittest.skipUnless(importlib.util.find_spec("PySide6.QtMultimedia") if importlib.util.find_spec("PySide6") else None,
                     "QtMultimedia not available")
@have_sound
class DialogTests(unittest.TestCase):
    def setUp(self):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtCore import QSettings
        from PySide6.QtWidgets import QApplication
        from kn_songboek.gui.qt_app import MainWindow
        self.app = QApplication.instance() or QApplication([])
        self.tmp = tempfile.TemporaryDirectory()
        st = card()
        self.w = MainWindow(QSettings(os.path.join(self.tmp.name, "s.ini"), QSettings.IniFormat))
        self.w.presenter._opener = lambda path: CardSession.open(st)
        self.w.presenter.open_card("c")

    def tearDown(self):
        self.w.close()
        self.tmp.cleanup()

    def test_window(self):
        from kn_songboek.gui.player import PlayDialog, to_int16
        d = PlayDialog(self.w, "MET OPNAME", self.w.presenter.tunes((1, 1)))
        self.assertEqual([d.pick.itemText(i) for i in range(2)], ["Opname: OPNAME", "Eigen ritme: MY RHYTHM"])
        self.assertEqual(len(d.boxes), 2)
        self.assertTrue(d.boxes[0].text().startswith("Rechterhand 1 - "))
        d.boxes[0].setChecked(False)
        self.assertEqual(d.player.renderer.muted, {0})
        d.pick.setCurrentIndex(1)
        self.assertEqual([b.text() for b in d.boxes], ["Ritme, partij 1 - drums", "Ritme, partij 2 - Finger Bass"])
        self.assertEqual(d.player.renderer.muted, set())
        d.player.seek(1.0)
        self.assertEqual(d.place.value(), 10)
        d.reject()
        self.assertEqual(list(array("h", to_int16(array("f", [0.0, 1.0, -2.0]).tobytes()))), [0, 32767, -32767])

    def test_plays_to_the_end_on_a_loudspeaker(self):
        """With a stand-in for the loudspeaker: play, stop and go on, and stop by itself at the end."""
        from kn_songboek.gui.player import Player
        p = Player()
        p._sink = sink = FakeSink()
        p._float = True
        p.load(playback.rhythm_tune(composer.read_styles(tcmp({0: MAIN}))[0], 240))
        ended = []
        p.stopped.connect(lambda: ended.append(1))
        p.play()
        self.assertTrue(p.playing)
        sink.drain(3000)
        p.stop()
        self.assertAlmostEqual(p.renderer.position, 3000 / p.rate, 3)     # made ahead but not heard: again
        p.play()
        for _ in range(500):
            if not p.playing:
                break
            sink.drain(3000)
            p._feed()
        self.assertEqual((ended, p.playing), ([1], False))
        self.assertGreater(sink.total, int(p.renderer.tune.duration * p.rate))


class FakeSink:
    """The parts of QAudioSink that Player uses, with a buffer of 8000 frames emptied by drain()."""
    SIZE = 8000 * 8

    def __init__(self):
        self.held = self.total = 0

    def format(self):
        return self

    def bytesPerFrame(self):
        return 8

    def bufferSize(self):
        return self.SIZE

    def bytesFree(self):
        return self.SIZE - self.held

    def setVolume(self, _share):
        pass

    def start(self):
        return self

    def write(self, data):
        n = min(len(data), self.bytesFree())
        self.held += n
        return n

    def error(self):
        from PySide6.QtMultimedia import QAudio
        return QAudio.NoError

    def reset(self):
        self.held = 0

    def drain(self, frames):
        n = min(self.held, frames * 8)
        self.held -= n
        self.total += n // 8


class PresenterTests(unittest.TestCase):
    def test_words(self):
        with tempfile.TemporaryDirectory() as tmp:
            st, view = card(), FakeView()
            p = MainPresenter(view, opener=lambda path: CardSession.open(st), backup_dir=tmp)
            p.open_card("card")
            rec, own = p.tunes((1, 1))
            self.assertIn("begeleiding", p.tune_warning(rec))
            self.assertEqual(p.tune_warning(own), "")
            self.assertEqual(p.voice_line(rec.voices[1]), ("Akkoorden voor de begeleiding", False))
            self.assertIn("Oranje", p.tune_note(own))
            self.assertEqual(p.tunes((1, 2)), [])
            self.assertIsNone(p.tunes((1, 3)))
            self.assertEqual(len(view.errors), 1)
