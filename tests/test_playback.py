import importlib.util
import os
import tempfile
import unittest
from array import array

from helpers import gui_test
from kn_songboek.core import CardSession, KN7Error, playback, synth
from kn_songboek.formats import composer, container, rhythm, songdata, sqt
from kn_songboek.gui.presenter import MainPresenter
from kn_songboek.storage.memory import MemoryStorage

from test_composer import MAIN, tcmp
from test_presenter import FakeView
from test_songdata import make_pmt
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
        self.assertEqual([playback.to_chord(36, (r, "")) for r in (7, 8, 9, 11)], [43, 44, 33, 35])    # up to G sharp, then down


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


def button(number=1, rhythm_=None, style=None, variation=0, sounds=(("R1", 73, 100), ("R2", 40, 90), ("L", 48, 80)), tempo=90):
    return playback.Button("A", number, "KNOP", tempo, rhythm_, variation, style,
                           [songdata.PartSound(p, n, 0, 32, v) for p, n, v in sounds])


class ButtonTests(unittest.TestCase):
    def test_own_rhythm_with_the_sounds_of_the_button(self):
        style = composer.read_styles(tcmp({0: MAIN, 3: MAIN}))[0]
        t = playback.button_tune(button(rhythm_=OWN, style=style, variation=1))
        self.assertEqual((t.kind, t.tempo, t.rhythm, t.missing_rhythm, t.length), ("button", 90, "MY RHYTHM", "", 9 * 384))
        self.assertEqual([(v.part, v.sound) for v in t.voices],
                         [("style1", ""), ("style2", "Finger Bass"), ("R1", "Flute"), ("R2", "Violin"), ("L", "String Ensemble 1")])
        self.assertEqual([k for _, k in notes(t, 1)], [36, 33, 41, 43] * 2)           # the bass follows C, Am, F, G
        self.assertLess(max(n[0] for n in notes(t, 2)), 4 * 384)                      # first half RIGHT 1,
        self.assertGreaterEqual(min(n[0] for n in notes(t, 3)), 4 * 384)              # second half RIGHT 2
        self.assertTrue(t.voices[1].sure)
        self.assertTrue(all(0 <= e[0] <= t.length for e in t.events))

    def test_empty_variation_takes_another_and_is_not_sure(self):
        style = composer.read_styles(tcmp({3: MAIN}))[0]
        t = playback.button_tune(button(rhythm_=OWN, style=style, variation=3))
        self.assertTrue(notes(t, 1))
        self.assertFalse(t.voices[1].sure)

    def test_rhythm_in_the_keyboard_gives_only_the_sounds(self):
        t = playback.button_tune(button(rhythm_=BUILT_IN, sounds=(("R1", 73, 0), ("R2", 40, 90), ("L", 48, 0))))
        self.assertEqual((t.rhythm, t.missing_rhythm, [v.part for v in t.voices]), ("", "16 Beat Rock", ["R2"]))
        self.assertEqual((notes(t, 0)[0], notes(t, 0)[-1]), ((0, 76), (8 * 384, 72)))        # alone: the whole melody

    def test_three_beats_in_a_bar(self):
        waltz = composer.read_styles(tcmp({0: MAIN}, beats_per_bar=3))[0]
        t = playback.button_tune(button(rhythm_=OWN, style=waltz))
        self.assertEqual(t.length, 9 * 288)
        self.assertEqual(len([n for n in notes(t, 4) if n[0] == 288]), 3)             # a new chord every three beats

    def test_instruments_in_a_rhythm(self):
        style = composer.read_styles(tcmp({0: MAIN}))[0]
        self.assertEqual([(v.part, v.sound, v.drums, v.sure) for v, _ in playback.rhythm_parts(style, 0)],
                         [("style1", "", True, False), ("style2", "Finger Bass", False, True)])
        self.assertEqual([v.sure for v, _ in playback.rhythm_parts(style, 2)], [False, False])      # another variation
        self.assertEqual(playback.rhythm_parts(composer.ComposerStyle(1, "", []), 0), [])

    def test_drums_of_a_rhythm(self):
        """Key 111 is a cowbell and key 0 silent, but not in the effects kit."""
        beat = b"\xf4\x00\x90\x6f\x64\x08\x00\x00\x90\x00\x64\x08\x00\x00\xf4\xf4\xf4\xf5"
        for program, want in ((0, {56}), (playback.EFFECTS_KIT, {42, 38})):
            style = composer.read_styles(tcmp({0: beat}))[0]
            style.patterns[0].parts[0].program = program
            t = playback.button_tune(button(rhythm_=OWN, style=style))
            self.assertEqual({k for _, k in notes(t, 0)}, want)

    def test_melodies_fill_their_bars(self):
        for melody, beats in ((playback.MELODY_4, 4), (playback.MELODY_3, 3)):
            self.assertEqual([sum(n for _, _, n in bar) for bar in melody], [beats] * 8)

    def test_what_is_played_first(self):
        style = composer.read_styles(tcmp({0: MAIN}))[0]
        built_in, own, empty = button(1, BUILT_IN), button(2, OWN, style), button(3, sounds=())
        self.assertFalse(empty.playable)
        self.assertIs(playback.Listening([], [[empty, built_in, own]]).first, own)
        self.assertIs(playback.Listening([], [[empty, built_in]]).first, built_in)
        self.assertIsNone(playback.Listening([], [[empty]]).first)


def card():
    """Song 1: a recording; its buttons cannot be read, so its rhythm is shown. Song 2: nothing. Song 3: damaged.
    Song 4: buttons with a rhythm of the keyboard, and one own rhythm that no button uses."""
    st = MemoryStorage()
    s = CardSession.create(st)
    p1 = record(name=b"OPNAME", tracks={0: 1, 4: 2})
    sq = container.build_kd2(p1, cell(0, 0xFFFF, RIGHT) + cell(0, 0xFFFF, CHORDS))
    src = MemoryStorage({"a.SQT": sq, "a.CMP": container.build_kd(tcmp({0: MAIN})),
                         "b.SQT": container.build_kd2(record(), b""), "c.SQT": b"stuk",
                         "d.PMT": container.build_kd(make_pmt())})
    s.import_song(src, {"SQT": "a.SQT", "CMP": "a.CMP"}, "MET OPNAME", 1)
    s.import_song(src, {"SQT": "b.SQT"}, "LEEG", 1)
    s.import_song(src, {"SQT": "c.SQT"}, "KAPOT", 1)
    s.import_song(src, {"PMT": "d.PMT", "CMP": "a.CMP"}, "KNOPPEN", 1)
    s.save()
    return st


class SessionTests(unittest.TestCase):
    def test_what_a_song_holds(self):
        s = CardSession.open(card())
        got = s.listening(1, 1)
        self.assertEqual([(t.kind, t.name) for t in got.tunes], [("recording", "OPNAME"), ("rhythm", "MY RHYTHM")])
        self.assertEqual((got.first, got.banks), (got.tunes[0], []))
        self.assertIsNone(s.listening(1, 2).first)
        for song_ in (3, 9):
            with self.assertRaises(KN7Error):
                s.listening(1, song_)

    def test_buttons_of_a_song(self):
        got = CardSession.open(card()).listening(1, 4)
        self.assertEqual((got.tunes, [len(b) for b in got.banks]), ([], [8, 8, 8]))
        b = got.banks[1][2]
        self.assertEqual((b.bank, b.number, b.name, b.tempo, b.variation, b.style), ("B", 3, "Memory 23", 122, 0, None))
        self.assertIs(got.first, got.banks[0][0])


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
class BarTests(unittest.TestCase):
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

    def bar(self, row):
        """The bar with this song chosen and read, with a stand-in for the loudspeaker."""
        from kn_songboek.gui import player
        made = player.Player

        def silent(parent=None):
            p = made(parent)
            p._sink, p.has_output, p._float = FakeSink(), True, True
            return p
        player.Player = silent
        self.addCleanup(setattr, player, "Player", made)
        self.w.presenter.page = "organize"
        self.w.show_page("organize")
        self.w.songs.selectRow(row)
        self.w.player_bar._read()
        return self.w.player_bar

    def test_bar_follows_the_list_and_stays_with_what_plays(self):
        bar = self.bar(0)
        self.assertEqual((bar.name, bar.pick._full), ("MET OPNAME", "De opname \u25be"))
        self.assertIn("zonder begeleiding", bar._line)
        bar.toggle()
        self.assertTrue(bar.playing)
        self.assertEqual(self.w.acts["play"].text(), "Stoppen")
        self.w.songs.selectRow(3)                                          # looking on while it plays
        self.assertEqual(bar.name, "MET OPNAME")
        self.w.acts["play"].trigger()
        self.assertEqual((bar.playing, bar.name, bar.tune), (False, "KNOPPEN", None))
        self.w.songs.clearSelection()
        self.assertFalse(bar.button.isEnabled())

    def test_stop_keeps_the_place_of_the_same_song(self):
        bar = self.bar(0)
        bar.toggle()
        bar.seek(1.0)
        bar.toggle()
        self.w.presenter.refresh()
        self.assertEqual((bar.place.value(), bar.name), (10, "MET OPNAME"))

    def test_choose_a_button_and_silence_an_instrument(self):
        bar = self.bar(3)
        self.assertEqual(bar.pick._full, "Knop A1 \u25be")
        pop = bar.choices
        pop.toggle()
        self.assertEqual([b.text() for b in pop.bank_buttons], ["Bank A", "Bank B", "Bank C"])
        pop.bank_buttons[1].click()
        self.assertTrue(pop.buttons[2].text().startswith("3  Memory 23\n"))
        self.assertIn("(in keyboard)", pop.buttons[2].toolTip())
        pop.buttons[2].click()
        self.assertEqual((bar.pick._full, bar.playing), ("Knop B3 \u25be", True))
        self.assertIn("alleen de klanken", bar._line)
        bar.instruments.toggle()
        self.assertEqual([b.text() for b in bar.instruments.boxes][0], "Rechterhand 1 - Flute")
        bar.instruments.boxes[0].setChecked(False)
        self.assertEqual(bar.player.renderer.muted, {0})
        bar.stop()

    def test_windows_of_the_bar_stay_on_the_screen(self):
        """Also after another bank is chosen (the window then used to run down behind the Dock), with the app
        low on the screen, and on a small screen, where the rest is reached by scrolling."""
        from unittest import mock
        from PySide6.QtCore import QRect
        bar = self.bar(3)
        self.w.show()
        real = bar.pick.screen()
        for screen, top in ((QRect(0, 25, 1440, 800), 20), (QRect(0, 25, 1280, 620), 0), (QRect(0, 25, 1000, 400), 0),
                            (QRect(0, 25, 1280, 620), -500)):
            self.w.move(0, top)
            self.app.processEvents()
            at = mock.Mock(wraps=real)
            at.availableGeometry.side_effect = lambda s=screen: s
            for pop, opener in ((bar.choices, bar.pick), (bar.instruments, bar.tracks)):
                pop.closed_at = 0.0
                with mock.patch.object(opener, "screen", lambda at=at: at):
                    pop.toggle()
                    for n in (1, 2) if pop is bar.choices else ():
                        pop.bank_buttons[n].click()
                    self.app.processEvents()
                    self.assertTrue(screen.contains(pop.geometry()), (screen, pop.geometry()))
                    whole = pop.scroll.verticalScrollBar().maximum() == 0
                    self.assertTrue(whole or pop.height() >= min(300, screen.height()) - 10, (screen, pop.geometry()))
                pop.close()

    def test_silent_without_a_card_and_on_the_start_page(self):
        bar = self.bar(0)
        bar.toggle()
        self.w.presenter.page = "start"
        self.w.show_page("start")
        self.assertFalse(bar.playing or bar.isVisibleTo(self.w.work_page))

    def test_nothing_to_play_is_said(self):
        from unittest import mock
        bar = self.bar(1)
        self.assertEqual(bar._line, "niets om af te spelen")
        with mock.patch("kn_songboek.gui.player.QMessageBox.information") as said:
            bar.toggle()
        self.assertIn("niets om af te spelen", said.call_args[0][2])
        self.assertFalse(bar.playing)

    def test_instruments_of_the_rhythm_in_the_info_panel(self):
        """At the button, under the left hand, in the same words as under Instrumenten; in the list only when
        the button is folded open. A button with a rhythm of the keyboard has none."""
        self.bar(3)
        info, p = self.w.info, self.w.presenter
        d = p.song_panel((1, 4))
        self.assertEqual(d["banks"][0]["memories"][0]["band"], [])
        m = dict(d["banks"][0]["memories"][0])
        style = composer.read_styles(tcmp({0: MAIN}))[0]
        m["band"] = [(*p.voice_words(v), n) for v, n in playback.rhythm_parts(style, 0)]
        html, unsure = info._memory_html(m, 0)
        self.assertLess(html.index("Linkerhand"), html.index("Ritme, partij 1"))
        self.assertIn("Finger Bass", html)
        self.assertTrue(unsure)
        self.assertNotIn("Ritme, partij", info._memory_html(m, 0, link="mem:0:0")[0])
        self.assertIn("Ritme, partij 2", info._memory_html(m, 0, link="mem:0:0", unfolded=True)[0])

    def test_samples_for_a_plain_loudspeaker(self):
        from kn_songboek.gui.player import to_int16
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
            rec, own = p.listening((1, 1)).tunes
            self.assertIn("begeleiding", p.tune_warning(rec))
            self.assertEqual(p.tune_warning(own), "")
            self.assertEqual(p.voice_line(rec.voices[1]), ("Akkoorden voor de begeleiding", False))
            self.assertIn("Oranje", p.tune_note(own))
            b = p.listening((1, 4)).banks[0][0]
            self.assertIn("melodie is verzonnen", p.tune_about(playback.button_tune(b)))
            self.assertIn("in het keyboard", p.tune_warning(playback.button_tune(b)))
            self.assertIsNone(p.listening((1, 3), quiet=True))
            self.assertEqual(view.errors, [])
            self.assertIsNone(p.listening((1, 3)))
            self.assertEqual(len(view.errors), 1)
