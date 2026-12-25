"""Listening to a song: Player sends a tune (core/playback.py, made into sound by core/synth.py) to the
loudspeaker, PlayDialog is its window. On its own, so it is easy to take out: the rest of the app only opens
PlayDialog (qt_app.MainWindow._play)."""
from __future__ import annotations

from array import array
from typing import TYPE_CHECKING, List, Optional

from PySide6.QtCore import QObject, Qt, QTimer, Signal
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFrame, QHBoxLayout, QLabel, QPushButton,
                               QScrollArea, QSlider, QVBoxLayout, QWidget)

from ..core import synth
from . import icons, style
from .widgets import gap

if TYPE_CHECKING:
    from .qt_app import MainWindow

TICK_MS = 40                         # how often new samples go to the loudspeaker
BUFFER_MS = 400                      # what is made ahead: covers a busy moment of the window


def available() -> bool:
    """True when the sound part (the extra "sound") is installed."""
    if not synth.available():
        return False
    try:
        from PySide6 import QtMultimedia  # noqa: F401
    except ImportError:
        return False
    return True


class Player(QObject):
    """Plays one tune at a time on the computer's own loudspeaker."""

    moved = Signal(float)            # the moment being heard, in seconds
    stopped = Signal()               # at the end, or when the loudspeaker is gone

    def __init__(self, parent=None):
        super().__init__(parent)
        from PySide6.QtMultimedia import QAudioFormat, QAudioSink, QMediaDevices
        self.renderer: Optional[synth.Renderer] = None
        self._sink = self._out = None
        self._rest = b""
        self._volume = 1.0
        device = QMediaDevices.defaultAudioOutput()
        self.has_output = not device.isNull()
        self.rate = 44100
        self._float = True
        if self.has_output:
            f = QAudioFormat()
            f.setSampleRate(device.preferredFormat().sampleRate() or 44100)
            f.setChannelCount(2)
            f.setSampleFormat(QAudioFormat.Float)
            if not device.isFormatSupported(f):
                f.setSampleFormat(QAudioFormat.Int16)
                self._float = False
            self.rate = f.sampleRate()
            self._sink = QAudioSink(device, f, self)
            self._sink.setBufferSize(f.bytesForDuration(BUFFER_MS * 1000))
        self._timer = QTimer(self)
        self._timer.setInterval(TICK_MS)
        self._timer.timeout.connect(self._feed)

    @property
    def playing(self) -> bool:
        return self._timer.isActive()

    def load(self, tune) -> None:
        self.stop()
        self.renderer = synth.Renderer(tune, self.rate)

    def play(self) -> None:
        if self.renderer is None or self._sink is None or self.playing:
            return
        if self.renderer.finished:
            self.renderer.seek(0.0)
        self._sink.setVolume(self._volume)
        self._out = self._sink.start()
        self._timer.start()
        self._feed()

    def stop(self) -> None:
        """Silence at once; play() goes on from the moment last heard."""
        if not self.playing:
            return
        heard = self.heard
        self._halt()
        self.renderer.seek(heard)

    def _halt(self) -> None:
        self._timer.stop()
        self._sink.reset()
        self._out, self._rest = None, b""

    def seek(self, seconds: float) -> None:
        if self.renderer is None:
            return
        again = self.playing
        if again:
            self._halt()
        self.renderer.seek(seconds)
        self.moved.emit(self.renderer.position)
        if again:
            self.play()

    def mute(self, voice: int, on: bool) -> None:
        if self.renderer is not None:
            self.renderer.mute(voice, on)

    def set_volume(self, share: float) -> None:
        self._volume = share
        if self._sink is not None:
            self._sink.setVolume(share)

    @property
    def heard(self) -> float:
        """The moment that comes out of the loudspeaker: what is made ahead has not been heard yet."""
        if self.renderer is None:
            return 0.0
        ahead = 0
        if self.playing:
            size = self._sink.format().bytesPerFrame()
            ahead = (self._sink.bufferSize() - self._sink.bytesFree() + len(self._rest)) // size
        return max(0.0, self.renderer.position - ahead / self.rate)

    def _feed(self) -> None:
        from PySide6.QtMultimedia import QAudio
        free = self._sink.bytesFree()
        size = self._sink.format().bytesPerFrame()
        frames = (free - len(self._rest)) // size
        if frames > 0 and not self.renderer.finished:
            data = self.renderer.render(frames)
            self._rest += data if self._float else to_int16(data)
        if self._rest:
            sent = self._out.write(self._rest)
            self._rest = self._rest[max(0, sent):]
        gone = self._sink.error() not in (QAudio.NoError, QAudio.UnderrunError)
        if gone or (self.renderer.finished and not self._rest and self._sink.bytesFree() >= self._sink.bufferSize()):
            self._halt()
            self.moved.emit(self.renderer.position)
            self.stopped.emit()
            return
        self.moved.emit(self.heard)


def to_int16(data: bytes) -> bytes:
    return array("h", (int(max(-1.0, min(1.0, x)) * 32767) for x in array("f", data))).tobytes()


def clock(seconds: float) -> str:
    return "%d:%02d" % (int(seconds) // 60, int(seconds) % 60)


class PlayDialog(QDialog):
    """Song afspelen: what to listen to (the recording, an own rhythm), Afspelen/Stoppen, where you are, the
    volume, and every track with its instrument and a tick to hear it or not. Orange: not sure."""

    def __init__(self, win: "MainWindow", name: str, tunes: List):
        super().__init__(win)
        self.win, self.tunes = win, tunes
        p = win.presenter
        t = self.t = p.t
        self.setWindowTitle(t("play_title"))
        lay = QVBoxLayout(self)
        lay.setSpacing(style.px(10))
        head = QLabel(name, self)
        f = head.font()
        f.setPointSize(int(f.pointSize() * 1.4))
        f.setBold(True)
        head.setFont(f)
        head.setTextFormat(Qt.PlainText)
        lay.addWidget(head)
        self.pick = QComboBox(self)
        self.pick.addItems([p.tune_title(x) for x in tunes])
        self.pick.setVisible(len(tunes) > 1)
        lay.addWidget(self.pick)
        self.about = QLabel(self)
        self.about.setWordWrap(True)
        lay.addWidget(self.about)
        self.warning = QLabel(self)
        self.warning.setWordWrap(True)
        self.warning.setTextFormat(Qt.PlainText)
        style.mark(self.warning, role="warn")
        lay.addWidget(self.warning)

        row = QHBoxLayout()
        self.button = QPushButton(self)
        self.button.setDefault(True)
        self.button.setMinimumHeight(style.px(40))
        self.button.setMinimumWidth(style.px(140))
        self.button.clicked.connect(self._toggle)
        row.addWidget(self.button)
        self.place = QSlider(Qt.Horizontal, self)
        self.place.setAccessibleName(t("play_place"))
        self.place.sliderReleased.connect(lambda: self.player.seek(self.place.value() / 10))
        self.place.actionTriggered.connect(self._jump)
        row.addWidget(self.place, 1)
        self.time = QLabel(self)
        row.addWidget(self.time)
        lay.addLayout(row)
        vol = QHBoxLayout()
        vol.addWidget(QLabel(t("play_volume"), self))
        self.volume = QSlider(Qt.Horizontal, self)
        self.volume.setRange(0, 100)
        self.volume.setAccessibleName(t("play_volume"))
        self.volume.setFixedWidth(style.px(180))
        vol.addWidget(self.volume)
        vol.addStretch(1)
        lay.addLayout(vol)

        lay.addWidget(QLabel(t("play_tracks"), self))
        self.scroll = QScrollArea(self)
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.NoFrame)
        self.scroll.setMinimumWidth(style.px(520))
        lay.addWidget(self.scroll, 1)
        self.boxes: List[QCheckBox] = []
        self.note = QLabel(self)
        self.note.setWordWrap(True)
        style.mark(self.note, role="muted")
        lay.addWidget(self.note)
        bb = QDialogButtonBox(QDialogButtonBox.Close, self)
        bb.button(QDialogButtonBox.Close).setText(t("close"))
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

        self.player = Player(self)
        self.player.moved.connect(self._moved)
        self.player.stopped.connect(self._show_button)
        self.volume.valueChanged.connect(lambda n: self.player.set_volume((n / 100) ** 2))     # even steps for the ear
        self.volume.setValue(int(win.settings.value("play_volume", 80)))
        self.pick.currentIndexChanged.connect(self._load)
        self.finished.connect(self._closed)
        self._load(0)

    def _load(self, index: int) -> None:
        p, t, tune = self.win.presenter, self.t, self.tunes[index]
        self.player.load(tune)
        self.tune = tune
        self.about.setText(p.tune_about(tune))
        self.warning.setText(p.tune_warning(tune) if self.player.has_output else t("play_no_output"))
        self.warning.setVisible(bool(self.warning.text()))
        self.button.setEnabled(self.player.has_output)
        self.place.setRange(0, int(tune.duration * 10))
        self.place.setPageStep(100)
        page = QWidget()
        col = QVBoxLayout(page)
        col.setContentsMargins(0, 0, 0, 0)
        self.boxes = []
        for i, voice in enumerate(tune.voices):
            text, sure = p.voice_line(voice)
            box = QCheckBox(text, page)
            box.setChecked(True)
            if not sure:
                box.setStyleSheet("QCheckBox { color: %s; }" % style.colours()["warn"])
            box.toggled.connect(lambda on, n=i: self.player.mute(n, not on))
            self.boxes.append(box)
            col.addWidget(box)
        col.addStretch(1)
        self.scroll.setWidget(page)
        self.scroll.setMinimumHeight(min(page.sizeHint().height() + style.px(6), style.px(300)))
        self.note.setText(p.tune_note(tune))
        for label in (self.about, self.warning, self.note):       # wrapped words get the lines they need
            label.setFixedWidth(style.px(520))
            label.setFixedHeight(label.heightForWidth(style.px(520)))
        self.adjustSize()
        self._moved(0.0)
        self._show_button()

    def _toggle(self) -> None:
        self.player.stop() if self.player.playing else self.player.play()
        self._show_button()

    def _show_button(self) -> None:
        on = self.player.playing
        self.button.setText(gap(self.t("play_stop" if on else "play_start")))
        self.button.setIcon(icons.icon("stop" if on else "play"))

    def _jump(self, _action: int) -> None:
        """A click beside the handle or an arrow key (dragging is handled when the handle is let go)."""
        if not self.place.isSliderDown():
            self.player.seek(self.place.sliderPosition() / 10)

    def _moved(self, seconds: float) -> None:
        if not self.place.isSliderDown():
            self.place.setValue(int(seconds * 10))
        self.time.setText("%s / %s" % (clock(min(seconds, self.tune.duration)), clock(self.tune.duration)))

    def _closed(self) -> None:
        self.player.stop()
        self.win.settings.setValue("play_volume", self.volume.value())
