"""The notes of the rhythms made with the COMPOSER (.CMP, "TCMP"). Read-only.

Own implementation from measurements on real cards (2026-11-20); no code copied (ADR-0004).

    +0x70  3 style records of 0x80: name (16), 4 variation names (16 each), +0x50 20 variation numbers
    +0x1F0 60 variation records of 0xE0:
           +0x11  meter: low 3 bits = beats in a bar - 1
           +0x14  u32 big-endian: where the variation's event stream starts
           +0x20  8 part records of 0x18: +1 volume, +2 program, +3 bank LSB, +4 bank MSB
    event stream: 4-byte head {variation, 0, u16 length}, then events up to F5:
           a byte below 0x80 = tick within the beat (0-95; stays until the next one)
           F4 = a beat starts (the first one too: the stream opens with F4)
           9p key velocity duration-ticks duration-beats flags   note on part p
           Bp controller value                                     (1 = modulation, 0x40 = sustain)
           Ep lsb msb                                              pitch bend (00 40 = centre)
           Cp program bank / Dp value / Ap key value               (never seen; lengths assumed)

A rhythm is recorded in C: the keyboard moves its bass and chord parts to the chord being played.
The 20 slots: four times {variation, fill-in 1, fill-in 2}, then intro 1, ending 1, intro 2 and ending 2, each
in a major and a minor version. The keyboard's manual lists these pieces; which place is an intro and which an
ending was measured (39 rhythms, 2026-12-25: slots 15 and 19 run out into silence, slots 13 and 17 do not).
"""
from __future__ import annotations

import struct
from dataclasses import dataclass, field
from typing import Iterator, List, Optional, Tuple

from .songdata import FormatError

STYLES = 0x70
STYLE_SIZE = 0x80
VARS = STYLES + 3 * STYLE_SIZE
VAR_SIZE = 0xE0
N_VARS = 60
N_PARTS = 8
PART_SIZE = 0x18
TICKS_PER_BEAT = 96
MAIN_SLOTS = (0, 3, 6, 9)
INTRO_1, ENDING_1, INTRO_2, ENDING_2 = 12, 14, 16, 18      # the major versions; minor is the next slot
_LEN = {0x9: 5, 0xB: 2, 0xE: 2, 0xC: 2, 0xD: 1, 0xA: 2}

Event = Tuple[int, int, bytes]       # (time in ticks from the start of the pattern, status, data)


@dataclass
class PartSetting:
    part: int                    # 0..7 (0 = drums, 1 = bass, then the chord and phrase parts)
    volume: int
    program: int
    lsb: int
    msb: int


@dataclass
class Pattern:
    slot: int                    # 0..19 inside the style
    variation: int               # 0..59, the record it uses
    beats_per_bar: int
    beats: int                   # length of the pattern in beats
    parts: List[PartSetting] = field(default_factory=list)
    events: List[Event] = field(default_factory=list)
    complete: bool = True        # False: an unknown event stopped the reading

    @property
    def notes(self) -> int:
        return sum(1 for _, st, _ in self.events if st >> 4 == 0x9)


@dataclass
class ComposerStyle:
    number: int                  # 1..3
    name: str
    variation_names: List[str]
    patterns: List[Pattern] = field(default_factory=list)

    @property
    def notes(self) -> int:
        return sum(p.notes for p in self.patterns)


def _text(b: bytes) -> str:
    return b.split(b"\0")[0].decode("latin-1").strip()


def read_events(data: bytes, start: int) -> Tuple[List[Event], int, bool]:
    """The events of one stream (start = its 4-byte head): (events, number of beats, read to the end)."""
    i, beat, tick = start + 4, -1, 0              # the first F4 opens beat 0
    out: List[Event] = []
    while i < len(data):
        b = data[i]
        if b < 0x80:
            tick = b
            i += 1
        elif b == 0xF4:
            beat, tick = beat + 1, 0
            i += 1
        elif b == 0xF5:
            return out, beat + 1, True
        else:
            n = _LEN.get(b >> 4)
            if n is None or i + 1 + n > len(data):
                return out, beat + 1, False
            out.append((max(beat, 0) * TICKS_PER_BEAT + tick, b, data[i + 1:i + 1 + n]))
            i += 1 + n
    return out, beat + 1, False


def _parts(rec: bytes) -> List[PartSetting]:
    out = []
    for p in range(N_PARTS):
        r = rec[0x20 + p * PART_SIZE:0x20 + (p + 1) * PART_SIZE]
        out.append(PartSetting(p, r[1] & 0x7F, r[2] & 0x7F, r[3] & 0x7F, r[4] & 0x7F))
    return out


def read_styles(payload: bytes) -> List[ComposerStyle]:
    """The three styles with every pattern that holds notes. A KN5000's notes are not read yet: no styles."""
    if payload[:4] == b"H\0K\0":
        return []
    if payload[:4] != b"TCMP" or len(payload) < VARS + N_VARS * VAR_SIZE:
        raise FormatError("not a composer file")
    out = []
    for k in range(3):
        r = payload[STYLES + k * STYLE_SIZE:STYLES + (k + 1) * STYLE_SIZE]
        style = ComposerStyle(k + 1, _text(r[:16]), [_text(r[16 * j:16 * j + 16]) for j in range(1, 5)])
        for slot in range(20):
            v = r[0x50 + slot]
            if v >= N_VARS:
                continue
            rec = payload[VARS + v * VAR_SIZE:VARS + (v + 1) * VAR_SIZE]
            start = struct.unpack_from(">I", rec, 0x14)[0]
            if start + 4 > len(payload) or start < VARS + N_VARS * VAR_SIZE:
                continue
            events, beats, complete = read_events(payload, start)
            p = Pattern(slot, v, (rec[0x11] & 7) + 1, beats, _parts(rec), events, complete)
            if p.notes:
                style.patterns.append(p)
        out.append(style)
    return out


def iter_notes(p: Pattern) -> Iterator[Tuple[int, int, int, int, int]]:
    """(time, part, key, velocity, length in ticks) of every note in a pattern."""
    for time, st, d in p.events:
        if st >> 4 == 0x9:
            yield time, st & 0xF, d[0] & 0x7F, d[1] & 0x7F, max(1, d[3] * TICKS_PER_BEAT + d[2])


def find_style(styles: List[ComposerStyle], number: int) -> Optional[ComposerStyle]:
    return next((s for s in styles if s.number == number), None)
