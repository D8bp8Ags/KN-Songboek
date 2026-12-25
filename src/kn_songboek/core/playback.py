"""A song as something to listen to: notes with their time and instrument, read straight from the song's own
files (no MIDI file in between). gui/player.py turns a Tune into sound.

Three kinds of tunes:

- A recording (.SQT): every track plays the sound the song gives it. A song recorded with the automatic
  accompaniment only holds the player's own notes and the chords; when its rhythm is one of the song's own
  (COMPOSER, .CMP), that rhythm is played along with those chords, as the keyboard does. The notes of a
  built-in rhythm are in the keyboard, not on the card: the tune then plays without (Tune.missing_rhythm).
- A button (a panel memory, .PMT): its rhythm in its variation and tempo over the chords C - Am - F - G,
  with a made-up melody that lets its sounds be heard: first RIGHT 1, then RIGHT 2, and LEFT holding the
  chords. With a rhythm of the keyboard itself only the melody and the chords.
- An own rhythm (.CMP) of a song whose buttons cannot be read: intro, the four variations with a fill-in,
  and an ending, over the same chords.

What is a guess is marked (Voice.sure): sounds outside the General MIDI banks, the drum keys that differ
from General MIDI, and which variation a recording used."""
from __future__ import annotations

from bisect import bisect_right
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional, Sequence, Tuple

from ..formats import composer, kn5000, songdata, sqt
from ..formats.rhythm import SOURCE_MEMORY, SOURCE_NAMES, Rhythm

TICKS_PER_BEAT = 96
DRUM_MSB = (38, 120)                 # the drum kits of rhythms and of recordings
GM2_MSB = 121
DEFAULT_TEMPO = 120

# Drum keys that are not the General MIDI ones -> the General MIDI drum that comes nearest (0: no sound). The
# keys of a rhythm follow the keyboard's Standard Kit 1, which most kits share; checked against where in the bar
# they are played in the own rhythms of 2 collections (2026-12). The effects kit has other sounds on its keys:
# those, and the keys of recordings, are worked out from their place in the bar only.
RHYTHM_DRUMS = {**dict.fromkeys((0, 1, *range(117, 128)), 0), 2: 40, 3: 45, 4: 47, 5: 50, 6: 54, 7: 36, 8: 38, 9: 49,
                10: 82, 11: 38, 18: 42, 19: 42, 20: 42, 21: 46, 24: 40, 25: 38, 26: 39, 89: 52, 92: 63, 93: 64, 94: 62,
                95: 63, 96: 64, 97: 60, 98: 60, 99: 61, 100: 65, 101: 66, 104: 82, 105: 82, 106: 70, 107: 70, 108: 54,
                109: 54, 110: 76, **dict.fromkeys(range(111, 117), 56)}
EFFECTS_KIT = 56                     # program
EFFECTS_DRUMS = {0: 38, 111: 42}
RECORDING_DRUMS = {37: 41, 40: 38, 41: 42, 42: 49, 43: 45, 45: 47, 50: 36, 61: 70}

Chord = Tuple[int, str]              # (root 0..11, kind from CHORDS)
CHORDS = {"": (0, 4, 7), "m": (0, 3, 7), "7": (0, 4, 7, 10), "m7": (0, 3, 7, 10), "maj7": (0, 4, 7, 11),
          "m7b5": (0, 3, 6, 10), "sus4": (0, 5, 7)}
DEMO_CHORDS: Sequence[Chord] = ((0, ""), (9, "m"), (5, ""), (7, ""))

# Events: (tick, order, kind, voice, a, b). At one tick the lowest order goes first.
# "tempo" a=bpm; "program" a=program b=drums; "control" a=controller b=value; "bend" a=0..16383;
# "off" a=key; "on" a=key b=velocity
Event = Tuple[int, int, str, int, int, int]
_ORDER = {"tempo": 0, "program": 1, "control": 2, "bend": 3, "off": 4, "on": 5}


@dataclass
class Voice:
    """One track or part of the tune, on a synthesizer channel of its own (its place in Tune.voices)."""
    part: str                        # "R1", "R2", "L", "1".."16", or "style1".."style8" for a rhythm's part
    sound: str                       # General MIDI name, "" for drums
    drums: bool = False
    sure: bool = True                # False: the keyboard's own sound or drum may be another one
    chords: bool = False             # the chords for the accompaniment, played only when that is missing
    notes: int = 0


@dataclass
class Tune:
    kind: str                        # "recording", "button" or "rhythm"
    name: str
    tempo: int
    length: int                      # ticks
    voices: List[Voice] = field(default_factory=list)
    events: List[Event] = field(default_factory=list)
    missing_rhythm: str = ""         # the built-in or custom rhythm that cannot be played, "" when complete
    rhythm: str = ""                 # own rhythm played along with a recording or a button
    model: str = ""                  # the keyboard a recording was made on
    _times: List[Tuple[int, float, int]] = field(default_factory=list, repr=False)

    def finish(self) -> "Tune":
        """Sort the events and work out the tempo changes; called once by the builders."""
        self.events.sort(key=lambda e: (e[0], e[1]))
        self._times, tempo = [(0, 0.0, self.tempo)], self.tempo
        for tick, _, kind, _, bpm, _ in self.events:
            if kind == "tempo" and bpm != tempo:
                last, sec, _ = self._times[-1]
                self._times.append((tick, sec + (tick - last) * 60.0 / (tempo * TICKS_PER_BEAT), bpm))
                tempo = bpm
        return self

    def seconds(self, tick: int) -> float:
        at, sec, bpm = self._times[max(0, bisect_right([x[0] for x in self._times], tick) - 1)]
        return sec + (tick - at) * 60.0 / (bpm * TICKS_PER_BEAT)

    @property
    def duration(self) -> float:
        return self.seconds(self.length)


@dataclass
class Button:
    """One registration button of a song (bank A, B, C; 1-8), as far as listening goes."""
    bank: str
    number: int
    name: str
    tempo: Optional[int] = None
    rhythm: Optional[Rhythm] = None
    variation: int = 0               # 0..3
    style: Optional[composer.ComposerStyle] = None      # its rhythm when that is one of the song's own
    sounds: List[songdata.PartSound] = field(default_factory=list)

    @property
    def playable(self) -> bool:
        return self.style is not None or any(x.volume for x in self.sounds)


@dataclass
class Listening:
    """What there is to listen to in one song."""
    tunes: List[Tune] = field(default_factory=list)             # recordings; own rhythms without readable buttons
    banks: List[List[Button]] = field(default_factory=list)

    @property
    def first(self) -> "Tune | Button | None":
        """What to play when nothing was chosen: the recording, else the first button with an own rhythm."""
        buttons = [b for bank in self.banks for b in bank if b.playable]
        return next(iter(self.tunes + [b for b in buttons if b.style is not None] + buttons), None)


# ------------------------------------------------------------------------------------------ chords
def find_chord(keys: Sequence[int]) -> Chord:
    """The chord these keys form: the kind that explains most of them; the lowest key breaks a tie."""
    pcs, low = {k % 12 for k in keys}, min(keys) % 12
    best, found = None, (low, "")
    for root in range(12):
        for kind, steps in CHORDS.items():
            want = {(root + s) % 12 for s in steps}
            score = 2 * len(want & pcs) - 2 * len(pcs - want) - 1.5 * len(want - pcs) + (0.6 if root == low else 0)
            if best is None or score > best:
                best, found = score, (root, kind)
    return found


def played_chords(notes: Sequence[Tuple[int, int]], one_finger: bool = False) -> List[Tuple[int, Chord]]:
    """The chords in a chord track's (tick, key) notes, as [(tick, chord)]. Keys pressed almost together
    are one chord, moved to the nearest quarter of a beat. Fewer than three different keys are not a
    chord, except in one-finger mode, where a single key is its major chord."""
    groups: List[Tuple[int, List[int]]] = []
    for tick, key in sorted(notes):
        if groups and tick - groups[-1][0] <= TICKS_PER_BEAT // 4:
            groups[-1][1].append(key)
        else:
            groups.append((tick, [key]))
    out: List[Tuple[int, Chord]] = []
    for tick, keys in groups:
        different = len({k % 12 for k in keys})
        if different >= 3:
            chord = find_chord(keys)
        elif one_finger and different == 1:
            chord = (keys[0] % 12, "")
        else:
            continue
        if not out or out[-1][1] != chord:
            out.append((round(tick / 24) * 24, chord))
    return out


def to_chord(key: int, chord: Chord) -> int:
    """A rhythm's note (recorded in C major) moved to the chord being played: up for C to G sharp, down for
    A, A sharp and B, as the keyboard does."""
    root, kind = chord
    step = key % 12
    if step == 4 and kind in ("m", "m7", "m7b5"):
        key -= 1
    elif step == 4 and kind == "sus4":
        key += 1
    elif step == 7 and kind == "m7b5":
        key -= 1
    elif step == 11 and kind in ("7", "m7", "m7b5"):
        key -= 1
    return key + (root if root <= 8 else root - 12)


# ------------------------------------------------------------------------------------------ sounds
def _sound(program: int, msb: int) -> Tuple[str, bool]:
    if msb == songdata.DRAWBAR_MSB:
        return songdata.GM_NAMES[16], False
    return songdata.GM_NAMES[program & 0x7F], msb in (songdata.GM_MSB, GM2_MSB)


def _ev(tick: int, kind: str, voice: int, a: int, b: int = 0) -> Event:
    return tick, _ORDER[kind], kind, voice, a, b


# ------------------------------------------------------------------------------------------ rhythm
class _Band:
    """A rhythm's parts as voices of a tune; play() adds one pattern."""

    def __init__(self, tune: Tune, style: composer.ComposerStyle):
        self.tune, self.style = tune, style
        self.patterns = {p.slot: p for p in style.patterns}
        self.voice: Dict[int, int] = {}

    def _voice(self, part: int, ps: composer.PartSetting) -> int:
        if part not in self.voice:
            drums = ps.msb in DRUM_MSB
            name, sure = ("", False) if drums else _sound(ps.program, ps.msb)
            self.voice[part] = len(self.tune.voices)
            self.tune.voices.append(Voice("style%d" % (part + 1), name, drums, sure))
        return self.voice[part]

    def play(self, slot: int, start: int, end: int, chord_at: Callable[[int], Optional[Chord]]) -> None:
        """The pattern from tick start, cut off at end. Bass and chord parts follow chord_at(tick); without a
        chord (None) only the drums play. A note stops where the chord changes."""
        p, ev = self.patterns[slot], self.tune.events
        stop = min(end, start + p.beats * TICKS_PER_BEAT)
        grid = [t for t in range(start + 24, stop, 24) if chord_at(t) != chord_at(t - 24)] + [stop]
        used = {st & 0xF for _, st, _ in p.events if st >> 4 == 0x9 and st & 0xF < len(p.parts)}
        for part in sorted(used):
            ps = p.parts[part]
            v = self._voice(part, ps)
            ev += [_ev(start, "program", v, ps.program, ps.msb in DRUM_MSB), _ev(start, "control", v, 7, ps.volume),
                   _ev(start, "control", v, 64, 0), _ev(start, "bend", v, 0x2000)]
        for time, st, d in p.events:
            part, kind, tick = st & 0xF, st >> 4, start + time
            if part not in used or tick >= stop:
                continue
            v = self.voice[part]
            if kind == 0xB:
                ev.append(_ev(tick, "control", v, d[0] & 0x7F, d[1] & 0x7F))
            elif kind == 0xE:
                ev.append(_ev(tick, "bend", v, (d[0] & 0x7F) | (d[1] & 0x7F) << 7))
            elif kind == 0x9 and d[1] & 0x7F:
                key, until = d[0] & 0x7F, tick + max(1, d[3] * TICKS_PER_BEAT + d[2])
                if self.tune.voices[v].drums:
                    key = (EFFECTS_DRUMS if p.parts[part].program == EFFECTS_KIT else RHYTHM_DRUMS).get(key, key)
                    if not key:
                        continue
                else:
                    chord = chord_at(tick)
                    if chord is None:
                        continue
                    key = to_chord(key, chord)
                    until = min(until, max(tick + 12, next((t for t in grid if t > tick), stop)))
                if 0 <= key <= 127:
                    ev += [_ev(tick, "on", v, key, d[1] & 0x7F), _ev(min(until, max(stop, tick + 1)), "off", v, key)]
                    self.tune.voices[v].notes += 1


def rhythm_tune(style: composer.ComposerStyle, tempo: Optional[int] = None) -> Tune:
    """An own rhythm to listen to: intro, variation 1 to 4 (a fill-in before each next one), ending."""
    tune = Tune("rhythm", style.name, tempo or DEFAULT_TEMPO, 0)
    band = _Band(tune, style)
    now = 0
    for slot in (composer.INTRO_1, 0, 1, 3, 4, 6, 7, 9, composer.ENDING_1):
        p = band.patterns.get(slot)
        if p is None:
            continue
        bar, begin = p.beats_per_bar * TICKS_PER_BEAT, now
        if slot in composer.MAIN_SLOTS:
            def chord_at(tick: int, begin=begin, bar=bar) -> Chord:
                return DEMO_CHORDS[(tick - begin) // bar % len(DEMO_CHORDS)]
        else:
            def chord_at(tick: int) -> Chord:            # type: ignore[misc]
                return DEMO_CHORDS[0]
        now += p.beats * TICKS_PER_BEAT
        band.play(slot, begin, now, chord_at)
    tune.length = now
    return tune.finish()


# ------------------------------------------------------------------------------------------ button
# A made-up melody of eight bars over DEMO_CHORDS twice, and a last note: (beat, key, beats) per bar.
MELODY_4 = (((0, 76, 1.5), (1.5, 74, .5), (2, 72, 1), (3, 67, 1)), ((0, 69, 1), (1, 72, 1), (2, 76, 2)),
            ((0, 77, 1.5), (1.5, 76, .5), (2, 72, 1), (3, 69, 1)), ((0, 71, 1), (1, 74, 1), (2, 79, 2)),
            ((0, 76, 1), (1, 79, 1), (2, 84, 1.5), (3.5, 79, .5)), ((0, 81, 1), (1, 76, 1), (2, 72, 2)),
            ((0, 81, 1), (1, 79, 1), (2, 77, 1), (3, 74, 1)), ((0, 74, 1), (1, 71, 1), (2, 79, 2)))
MELODY_3 = (((0, 76, 2), (2, 72, 1)), ((0, 69, 1), (1, 72, 1), (2, 76, 1)), ((0, 77, 2), (2, 72, 1)),
            ((0, 71, 1), (1, 74, 1), (2, 79, 1)), ((0, 76, 1), (1, 79, 1), (2, 84, 1)), ((0, 81, 2), (2, 76, 1)),
            ((0, 81, 1), (1, 79, 1), (2, 77, 1)), ((0, 74, 2), (2, 71, 1)))
LAST_NOTE = 72
HELD_CHORDS = {(0, ""): (52, 55, 60), (9, "m"): (52, 57, 60), (5, ""): (53, 57, 60), (7, ""): (50, 55, 59)}


def _main_pattern(style: composer.ComposerStyle, variation: int) -> Tuple[Optional[composer.Pattern], bool]:
    """The pattern of this variation, and True; when that one is empty the first that has notes, and False."""
    patterns = {p.slot: p for p in style.patterns}
    slot = composer.MAIN_SLOTS[variation]
    if slot in patterns:
        return patterns[slot], True
    return next((patterns[x] for x in (*composer.MAIN_SLOTS, *sorted(patterns)) if x in patterns), None), False


def rhythm_parts(style: composer.ComposerStyle, variation: int) -> List[Tuple[Voice, int]]:
    """The instruments that play in this variation of an own rhythm, each with its volume."""
    pattern, sure = _main_pattern(style, variation)
    if pattern is None:
        return []
    band = _Band(Tune("rhythm", style.name, DEFAULT_TEMPO, 0), style)
    parts = sorted({part for _, part, _, velocity, _ in composer.iter_notes(pattern) if velocity and part < len(pattern.parts)})
    out = [(band.tune.voices[band._voice(part, pattern.parts[part])], pattern.parts[part].volume) for part in parts]
    for voice, _ in out:
        voice.sure &= sure
    return out


def button_tune(b: Button) -> Tune:
    """What a button sounds like: see the top of this file."""
    tune = Tune("button", b.name, b.tempo or DEFAULT_TEMPO, 0)
    beats = (b.rhythm.beats if b.rhythm is not None else None) or 4
    pattern, sure = _main_pattern(b.style, b.variation) if b.style is not None else (None, True)
    if pattern is not None:
        beats = pattern.beats_per_bar
    bar = (beats if beats >= 3 else 4) * TICKS_PER_BEAT  # a chord and a bar of melody last at least 3 beats
    end = len(MELODY_4) * bar

    def chord_at(tick: int) -> Chord:
        return DEMO_CHORDS[tick // bar % len(DEMO_CHORDS)]

    if pattern is not None and b.style is not None:
        tune.rhythm = b.style.name
        band = _Band(tune, b.style)
        for start in range(0, end, max(1, pattern.beats) * TICKS_PER_BEAT):
            band.play(pattern.slot, start, end, chord_at)
        for v in band.voice.values():
            tune.voices[v].sure &= sure
    elif b.rhythm is not None:
        tune.missing_rhythm = str(b.rhythm.label)
    _melody(tune, {x.part: x for x in b.sounds if x.volume}, bar, end, chord_at)
    tune.length = end + bar
    return tune.finish()


def _melody(tune: Tune, sounds: Dict[str, songdata.PartSound], bar: int, end: int,
            chord_at: Callable[[int], Chord]) -> None:
    """The right hand: RIGHT 1 plays the first half, RIGHT 2 the second (one of them alone: all of it); the
    left hand holds the chords. A part whose volume is 0 is silent on the keyboard too."""
    lines: Dict[str, List[Tuple[int, int, int, int]]] = {"R1": [], "R2": [], "L": []}      # tick, key, ticks, velocity
    melody = MELODY_3 if bar == 3 * TICKS_PER_BEAT else MELODY_4
    right = [x for x in ("R1", "R2") if x in sounds]
    if right:
        for i, notes in enumerate(melody):
            part = right[i * len(right) // len(melody)]
            lines[part] += [(i * bar + int(at * TICKS_PER_BEAT), key, int(n * TICKS_PER_BEAT) - 6, 96) for at, key, n in notes]
        lines[right[-1]].append((end, LAST_NOTE, bar - 6, 96))
    if "L" in sounds:
        for start in range(0, end + bar, bar):
            lines["L"] += [(start, key, bar - 6, 64) for key in HELD_CHORDS[chord_at(start)]]
    for part, line in lines.items():
        if not line:
            continue
        ps, v = sounds[part], len(tune.voices)
        drums = ps.msb in DRUM_MSB
        name, sure = ("", False) if drums else _sound(ps.program, ps.msb)
        tune.voices.append(Voice(part, name, drums, sure, notes=len(line)))
        tune.events += [_ev(0, "program", v, ps.program, drums), _ev(0, "control", v, 7, ps.volume)]
        for tick, key, ticks, velocity in line:
            tune.events += [_ev(tick, "on", v, key, velocity), _ev(tick + ticks, "off", v, key)]


# --------------------------------------------------------------------------------------- recording
_ACCOMP = (0x85, 0x86, 0xF1, 0xF2, 0xF3)       # rhythm start/stop and accompaniment events


def _panel(song: sqt.SQTSong) -> Tuple[Dict[int, songdata.PartSound], bool]:
    """The sounds in the song's panel memory by part (0-15, 0x10 R1, 0x11 R2, 0x12 L), and whether its
    chord mode is one finger."""
    parts, one_finger = {}, False
    if song.model == kn5000.MODEL:           # its sounds have numbers we cannot name yet: a piano, marked as a guess
        return parts, one_finger
    try:
        for tag, d in songdata.blocks(song.record, 0x140):
            if tag <= 0x12 and len(d) >= 4:
                parts[tag] = songdata.PartSound(songdata.PARTS.get(tag, str(tag + 1)), d[0] & 0x7F, d[1], d[2],
                                                d[3] & 0x7F)
            elif tag == 0x42 and len(d) > 3:
                one_finger = d[3] & 0x0F == 1
    except songdata.FormatError:
        pass
    return parts, one_finger


def _track_part(number: int, events, auto: bool) -> int:
    """The panel part a track plays: named in its controller events, else guessed from its number."""
    for _, st, d in events:
        if st in (0xB0, 0xA1) and d[0] <= 0x12:
            return d[0]
    return 0x0F + number if auto and number <= 3 else number - 1


def recording_tune(song: sqt.SQTSong, rhythm: Optional[Rhythm] = None,
                   styles: Sequence[composer.ComposerStyle] = ()) -> Tune:
    """A recorded song. rhythm: the rhythm in the song's settings; styles: the song's own rhythms."""
    tune = Tune("recording", song.name, song.tempo or DEFAULT_TEMPO, song.beats * TICKS_PER_BEAT,
                model=song.model)
    tracks = {n: list(sqt.iter_events(d)) for n, d in sorted(song.track_data.items())}
    auto = any(st in _ACCOMP for evs in tracks.values() for _, st, _ in evs)
    panel, one_finger = _panel(song)
    own = None
    if auto and rhythm is not None and rhythm.source == SOURCE_MEMORY:
        own = composer.find_style(list(styles), rhythm.number + 1)
        if own is not None and not any(p.slot in composer.MAIN_SLOTS for p in own.patterns):
            own = None
    if auto and own is None:
        tune.missing_rhythm = str(rhythm.label) if rhythm is not None and rhythm.source in SOURCE_NAMES else "?"
    chord_notes: List[Tuple[int, int]] = []
    for number, evs in tracks.items():
        for tick, st, d in evs:
            if st == 0x80 and 20 <= d[0] | d[1] << 7 <= 300:
                tune.events.append(_ev(tick, "tempo", 0, d[0] | d[1] << 7))
        if not any(st == 0x90 and d[1] & 0x7F for _, st, d in evs):
            continue
        is_chords = auto and any(st in _ACCOMP for _, st, _ in evs)
        if is_chords:
            chord_notes += [(tick, d[0] & 0x7F) for tick, st, d in evs if st == 0x90 and d[1] & 0x7F]
            if own is not None:
                continue                               # these keys steer the rhythm
        _track(tune, number, evs, panel, auto, is_chords)
    first = next((e for e in sorted(tune.events) if e[2] == "tempo"), None)
    if first is not None:
        tune.tempo = first[4]
    if own is not None:
        _accompany(tune, own, tracks, played_chords(chord_notes, one_finger))
    return tune.finish()


def _track(tune: Tune, number: int, evs, panel, auto: bool, is_chords: bool) -> None:
    part = _track_part(number, evs, auto)
    first = next((d for _, st, d in evs if st == 0xC0), None)
    ps = panel.get(part)
    if first is not None:
        program, msb, sure = first[0] & 0x7F, first[2], True
    elif ps is not None and not is_chords:
        program, msb, sure = ps.program, ps.msb, False
    else:
        program, msb, sure = 0, songdata.GM_MSB, False       # chord keys: a piano to hear them
    drums = msb in DRUM_MSB
    name, known = ("", False) if drums else _sound(program, msb)
    v = len(tune.voices)
    voice = Voice(songdata.PARTS.get(part, str(part + 1)), name, drums, sure and known, is_chords)
    tune.voices.append(voice)
    ev = tune.events
    ev.append(_ev(0, "program", v, program, drums))
    if first is None:
        ev.append(_ev(0, "control", v, 7, ps.volume if ps is not None and not is_chords else 80))
    for tick, st, d in evs:
        if st == 0x90 and d[1] & 0x7F:
            key = d[0] & 0x7F
            key = RECORDING_DRUMS.get(key, key) if drums else key
            ev += [_ev(tick, "on", v, key, d[1] & 0x7F),
                   _ev(tick + max(1, d[3] * TICKS_PER_BEAT + d[2]), "off", v, key)]
            voice.notes += 1
        elif st == 0xB0 and d[1] not in (0, 32):
            ev.append(_ev(tick, "control", v, d[1] & 0x7F, d[2] & 0x7F))
        elif st == 0xC0:
            ev.append(_ev(tick, "program", v, d[0] & 0x7F, d[2] in DRUM_MSB))
        elif st >> 4 == 0xE:
            ev.append(_ev(tick, "bend", v, (d[0] & 0x7F) | (d[1] & 0x7F) << 7))


def _accompany(tune: Tune, style: composer.ComposerStyle, tracks, chords: List[Tuple[int, Chord]]) -> None:
    """Play the song's own rhythm from each "rhythm starts" to the next "rhythm stops" (or the end)."""
    tune.rhythm = style.name
    band = _Band(tune, style)
    slot = next(s for s in composer.MAIN_SLOTS if s in band.patterns)      # which variation: not known yet
    ticks = [t for t, _ in chords]

    def chord_at(tick: int) -> Optional[Chord]:
        i = bisect_right(ticks, tick) - 1
        return chords[i][1] if i >= 0 else None

    switches = sorted({(t, st == 0x85) for evs in tracks.values() for t, st, _ in evs if st in (0x85, 0x86)})
    spans, on = [], None
    for tick, starts in switches:
        if starts and on is None:
            on = tick
        elif not starts and on is not None:
            spans.append((on, tick))
            on = None
    if on is not None:
        spans.append((on, tune.length))
    size = band.patterns[slot].beats * TICKS_PER_BEAT
    for begin, end in spans:
        for start in range(begin, end, size):
            band.play(slot, start, end, chord_at)
    for v in band.voice.values():
        tune.voices[v].sure = False
