"""Turns a Tune (core/playback.py) into sound samples, with the instruments in sounds/FluidR3Mono_GM.sf3.

Needs the package tinysoundfont (the extra "sound"); without it available() is False and the rest of the app
works as always. No Qt here: gui/player.py sends the samples to the loudspeaker."""
from __future__ import annotations

import importlib.util
import math
import os
from array import array
from typing import Set

from .playback import Tune

SOUNDS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "sounds", "FluidR3Mono_GM.sf3")
BYTES_PER_FRAME = 8                  # stereo, 32-bit float
PEAK = 0.45                          # how loud a tune is made: room for a louder passage than the ones measured
MAX_GAIN_DB = 36.0
MAX_VOICES = 256
_loaded = None                       # the instruments: read once (about 1.5 s), shared by every tune


def available() -> bool:
    return importlib.util.find_spec("tinysoundfont") is not None and os.path.isfile(SOUNDS)


def _instruments():
    global _loaded
    if _loaded is None:
        from tinysoundfont import _tinysoundfont as tsf       # not the package's own player: that needs PyAudio
        with open(SOUNDS, "rb") as f:
            _loaded = tsf.SoundFont(f.read())
        _loaded.set_max_voices(MAX_VOICES)
    return _loaded


class Renderer:
    """Plays one tune: render() gives the next samples, seek() jumps. One at a time (they share the instruments)."""

    def __init__(self, tune: Tune, rate: int):
        from tinysoundfont import _tinysoundfont as tsf
        self.tune, self.rate = tune, rate
        self.font = _instruments()
        self.muted: Set[int] = set()
        self.end = int((tune.duration + 1.5) * rate)          # the last notes die out
        self._at = [int(tune.seconds(e[0]) * rate) for e in tune.events]
        self.font.set_output(tsf.OutputMode.StereoInterleaved, rate, 0.0)
        gain = PEAK / max(self._peak(), 1e-4)
        self.font.set_output(tsf.OutputMode.StereoInterleaved, rate, min(MAX_GAIN_DB, 20 * math.log10(gain)))
        self.seek(0.0)

    def _peak(self) -> float:
        """The loudest sample in four short pieces of the tune: some songs are recorded very softly."""
        top = 0.0
        for part in (0.02, 0.3, 0.55, 0.8):
            self.seek(part * self.end / self.rate)
            samples = array("f", self.render(2 * self.rate))
            if samples:
                top = max(top, max(samples), -min(samples))
        return top

    @property
    def position(self) -> float:
        return self.frame / self.rate

    @property
    def finished(self) -> bool:
        return self.frame >= self.end

    def seek(self, seconds: float) -> None:
        """Go to this moment: every instrument and controller as it is there; notes start from there on."""
        self.frame = max(0, min(int(seconds * self.rate), self.end))
        self.next = 0
        self.font.reset()
        self.font.render(bytearray(self.rate // 20 * BYTES_PER_FRAME))      # what still sounded fades out unheard
        while self.next < len(self._at) and self._at[self.next] < self.frame:
            event = self.tune.events[self.next]
            if event[2] not in ("on", "off"):
                self._do(event)
            self.next += 1

    def mute(self, voice: int, on: bool) -> None:
        if on:
            self.muted.add(voice)
            self.font.channel_midi_control(voice, 123, 0)     # all notes off
        else:
            self.muted.discard(voice)

    def _do(self, event) -> None:
        _, _, kind, voice, a, b = event
        if kind == "on":
            if voice not in self.muted:
                self.font.channel_note_on(voice, a, b / 127.0)
        elif kind == "off":
            self.font.channel_note_off(voice, a)
        elif kind == "program":
            self.font.channel_set_preset_number(voice, a, bool(b))
        elif kind == "control":
            self.font.channel_midi_control(voice, a, b)
        elif kind == "bend":
            self.font.channel_set_pitch_wheel(voice, a)

    def render(self, frames: int) -> bytes:
        """The next samples, at most this many frames (fewer at the end of the tune)."""
        stop, out = min(self.frame + frames, self.end), bytearray()
        while self.frame < stop:
            while self.next < len(self._at) and self._at[self.next] <= self.frame:
                self._do(self.tune.events[self.next])
                self.next += 1
            until = min(stop, self._at[self.next]) if self.next < len(self._at) else stop
            part = bytearray((until - self.frame) * BYTES_PER_FRAME)
            self.font.render(part)
            out += part
            self.frame = until
        return bytes(out)
