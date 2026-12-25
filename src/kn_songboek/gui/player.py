"""Listening to a song: Player sends a tune (core/playback.py, made into sound by core/synth.py) to the
loudspeaker, PlayerBar is the bar at the bottom of the window. On its own, so it is easy to take out: the
rest of the app only makes the bar and tells it which song is chosen (qt_app.MainWindow._follow_player)."""
from __future__ import annotations

import time
from array import array
from typing import TYPE_CHECKING, List, Optional, Set, Tuple, Union

from PySide6.QtCore import QObject, QPoint, QSize, Qt, QTimer, Signal
from PySide6.QtWidgets import (QApplication, QCheckBox, QFrame, QGridLayout, QHBoxLayout, QLabel, QMessageBox, QPushButton,
                               QScrollArea, QSizePolicy, QSlider, QVBoxLayout, QWidget)

from ..core import synth
from ..core.playback import Button, Listening, Tune, button_tune
from . import icons, style
from .widgets import ShrinkButton

if TYPE_CHECKING:
    from .qt_app import MainWindow

TICK_MS = 40                         # how often new samples go to the loudspeaker
BUFFER_MS = 400                      # what is made ahead: covers a busy moment of the window
READ_MS = 200                        # a song is read when the choice rests on it, not while walking down the list

Choice = Union[Tune, Button]         # a recording (or loose rhythm), or a button of the keyboard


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


class _Popup(QFrame):
    """A small window that folds open above the bar; a click beside it shuts it."""

    def __init__(self, bar: "PlayerBar", opener: QPushButton):
        super().__init__(bar, Qt.Popup)
        self.bar, self.opener = bar, opener
        self.setObjectName("playpopup")
        self.closed_at = 0.0
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self.scroll = QScrollArea(self)                  # for a small screen
        self.scroll.setFrameShape(QFrame.NoFrame)
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        lay.addWidget(self.scroll)
        self.page: Optional[QWidget] = None

    def new_page(self) -> QVBoxLayout:
        self.page = QWidget()                            # place() puts it in the window, once it is filled
        lay = QVBoxLayout(self.page)
        lay.setContentsMargins(style.px(16), style.px(14), style.px(16), style.px(14))
        lay.setSpacing(style.px(8))
        return lay

    def words(self, text: str, role: str = "", bold: bool = False) -> QLabel:
        lab = QLabel(text, self.page)
        lab.setTextFormat(Qt.PlainText)
        lab.setWordWrap(True)
        lab.setFixedWidth(style.px(self.WIDTH))
        if bold:
            f = lab.font()
            f.setBold(True)
            lab.setFont(f)
        if role:
            style.mark(lab, role=role)
        lab.setFixedHeight(lab.heightForWidth(style.px(self.WIDTH)))       # wrapped words get the lines they need
        return lab

    WIDTH = 460

    def fill(self) -> None:
        raise NotImplementedError

    def toggle(self) -> None:
        if time.monotonic() - self.closed_at < 0.25:    # the click that shut it was on its own button
            return
        self.fill()
        self.place()
        self.show()

    def place(self) -> None:
        """Above the bar and always whole on the screen (without the Dock or the taskbar); what does not fit
        is reached by scrolling."""
        if self.page is None:
            return
        self.scroll.setWidget(self.page)                 # lets go of the page that was there
        self.page.ensurePolished()
        want = self.page.sizeHint()
        gap, screen = style.px(10), self.opener.screen().availableGeometry()
        at = self.opener.mapToGlobal(QPoint(0, 0))
        bottom = min(at.y() - gap, screen.bottom())
        if bottom - screen.top() < min(want.height() + 2, style.px(300)):       # hardly any room above the bar
            bottom = screen.bottom()
        height = min(want.height() + 2, bottom - screen.top())
        bar = self.scroll.verticalScrollBar().sizeHint().width() if height < want.height() + 2 else 0
        width = min(want.width() + 2 + bar, screen.width())
        self.setFixedSize(width, height)
        self.setGeometry(max(screen.left(), min(at.x(), screen.right() + 1 - width)), bottom - height, width, height)

    def hideEvent(self, ev) -> None:
        self.closed_at = time.monotonic()
        super().hideEvent(ev)


class ChoicePopup(_Popup):
    """Wat wil je horen? The recording, or a button of the keyboard: bank A, B or C, 1 to 8."""

    WIDTH = 760

    def __init__(self, bar: "PlayerBar", opener: QPushButton):
        super().__init__(bar, opener)
        self.bank = 0
        self.tune_buttons: List[QPushButton] = []
        self.bank_buttons: List[QPushButton] = []
        self.buttons: List[QPushButton] = []

    def toggle(self) -> None:
        """Opens at the bank of what is chosen now."""
        now, heard = self.bar.choice, self.bar.listening
        if heard is not None and isinstance(now, Button):
            self.bank = next((i for i, row in enumerate(heard.banks) if any(b is now for b in row)), 0)
        else:
            self.bank = next((i for i, row in enumerate(heard.banks if heard else []) if any(b.playable for b in row)), 0)
        super().toggle()

    def fill(self) -> None:
        p, heard, lay = self.bar.win.presenter, self.bar.listening or Listening(), self.new_page()
        t = p.t
        lay.addWidget(self.words(t("play_what"), bold=True))
        self.tune_buttons, self.bank_buttons, self.buttons = [], [], []
        for tune in heard.tunes:
            self.tune_buttons.append(self._choice(tune, p.tune_title(tune), p.tune_about(tune)))
            lay.addWidget(self.tune_buttons[-1])
        if not heard.banks:
            return
        lay.addSpacing(style.px(4))
        lay.addWidget(self.words(t("play_or_button" if heard.tunes else "play_a_button"), bold=True))
        lay.addWidget(self.words(t("play_button_info"), role="muted"))
        chips = QGridLayout()
        chips.setSpacing(style.px(6))
        self.bank = min(self.bank, len(heard.banks) - 1)
        for i, row in enumerate(heard.banks):
            chip = QPushButton(t("play_bank", bank=row[0].bank if row else i + 1), self.page)
            chip.setObjectName("bankchip")
            chip.setCheckable(True)
            chip.setChecked(i == self.bank)
            chip.clicked.connect(lambda _=False, n=i: self.show_bank(n))
            chips.addWidget(chip, i // 5, i % 5, Qt.AlignLeft)
            self.bank_buttons.append(chip)
        chips.setColumnStretch(5, 1)
        lay.addLayout(chips)
        grid = QGridLayout()
        grid.setSpacing(style.px(8))
        for i, b in enumerate(heard.banks[self.bank]):
            self.buttons.append(self._choice(b, *p.button_lines(b), width=(style.px(self.WIDTH) - grid.spacing()) // 2))
            grid.addWidget(self.buttons[-1], i // 2, i % 2)
        lay.addLayout(grid)

    def _choice(self, what: Choice, title: str, about: str, width: int = 0) -> QPushButton:
        b = QPushButton(self.page)
        b.setObjectName("playchoice")
        b.setCheckable(True)
        b.setChecked(what is self.bar.choice)
        b.setFixedWidth(width or style.px(self.WIDTH))
        room = b.width() - style.px(26)
        b.ensurePolished()                               # its own letter size, to measure with
        b.setText("\n".join(b.fontMetrics().elidedText(x, Qt.ElideRight, room).replace("&", "&&") for x in (title, about)))
        b.setToolTip(title + "\n" + about)
        b.setAccessibleName(title + ", " + about)
        if isinstance(what, Button) and not what.playable:
            b.setEnabled(False)
        b.clicked.connect(lambda: self._chosen(what))
        return b

    def show_bank(self, n: int) -> None:
        self.bank = n
        self.fill()
        self.place()

    def _chosen(self, what: Choice) -> None:
        self.close()
        self.bar.choose(what)


class InstrumentsPopup(_Popup):
    """What plays now: a tick per instrument to hear it or not, and what is not sure (orange)."""

    def __init__(self, bar: "PlayerBar", opener: QPushButton):
        super().__init__(bar, opener)
        self.boxes: List[QCheckBox] = []

    def fill(self) -> None:
        bar, lay = self.bar, self.new_page()
        p, tune = bar.win.presenter, bar.tune
        self.boxes = []
        if tune is None:
            return
        lay.addWidget(self.words(p.tune_about(tune)))
        if p.tune_warning(tune):
            lay.addWidget(self.words(p.tune_warning(tune), role="warn"))
        lay.addWidget(self.words(p.t("play_tracks"), bold=True))
        for i, voice in enumerate(tune.voices):
            text, sure = p.voice_line(voice)
            box = QCheckBox(text, self.page)
            box.setChecked(i not in bar.muted)
            if not sure:
                box.setStyleSheet("QCheckBox { color: %s; }" % style.colours()["warn"])
            box.toggled.connect(lambda on, n=i: bar.mute(n, not on))
            self.boxes.append(box)
            lay.addWidget(box)
        lay.addWidget(self.words(p.tune_note(tune), role="muted"))


class PlayerBar(QFrame):
    """The bar under the card: play or stop, the song, what you hear of it, the place in the song, the
    volume and the instruments. It follows the song chosen in the list; while something plays it stays
    with that song until it stops."""

    changed = Signal()               # started or stopped

    def __init__(self, win: "MainWindow"):
        super().__init__(win)
        self.win = win
        self.setObjectName("player")
        self.slot: Optional[Tuple[int, int]] = None
        self.name = ""
        self.key: object = None                          # which song this is
        self.wanted: Tuple[object, Optional[Tuple[int, int]], str] = (None, None, "")
        self.listening: Optional[Listening] = None       # None: not read (yet)
        self.choice: Optional[Choice] = None
        self.tune: Optional[Tune] = None
        self.muted: Set[int] = set()
        self.player: Optional[Player] = None             # made at the first Play
        lay = QHBoxLayout(self)
        lay.setContentsMargins(style.px(12), style.px(6), style.px(12), style.px(6))
        lay.setSpacing(style.px(12))
        self.button = QPushButton(self)
        self.button.setObjectName("playround")
        self.button.setFixedSize(style.px(48), style.px(48))
        self.button.setIconSize(QSize(style.px(24), style.px(24)))
        self.button.clicked.connect(self.toggle)
        lay.addWidget(self.button)
        words = QVBoxLayout()
        words.setSpacing(0)
        self.title, self.about = QLabel(self), QLabel(self)
        for lab in (self.title, self.about):
            lab.setTextFormat(Qt.PlainText)
            lab.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
            lab.setMinimumWidth(style.px(170))
            words.addWidget(lab)
        f = self.title.font()
        f.setBold(True)
        self.title.setFont(f)
        lay.addLayout(words, 5)
        self.pick = ShrinkButton(self)
        self.pick.clicked.connect(lambda: self.choices.toggle())
        lay.addWidget(self.pick)
        self.now = QLabel(self)
        lay.addWidget(self.now)
        self.place = QSlider(Qt.Horizontal, self)
        self.place.setMinimumWidth(style.px(70))
        self.place.sliderReleased.connect(lambda: self.seek(self.place.value() / 10))
        self.place.actionTriggered.connect(self._jump)
        lay.addWidget(self.place, 4)
        self.total = QLabel(self)
        lay.addWidget(self.total)
        self.volume_box = QWidget(self)
        vol = QHBoxLayout(self.volume_box)
        vol.setContentsMargins(0, 0, 0, 0)
        self.volume_label = QLabel(self.volume_box)
        vol.addWidget(self.volume_label)
        self.volume = QSlider(Qt.Horizontal, self.volume_box)
        self.volume.setRange(0, 100)
        self.volume.setFixedWidth(style.px(80))
        self.volume.setValue(int(win.settings.value("play_volume", 80)))
        self.volume.valueChanged.connect(self._set_volume)
        vol.addWidget(self.volume)
        lay.addWidget(self.volume_box)
        self.tracks = ShrinkButton(self)
        self.tracks.clicked.connect(lambda: self.instruments.toggle())
        lay.addWidget(self.tracks)
        self.choices = ChoicePopup(self, self.pick)
        self.instruments = InstrumentsPopup(self, self.tracks)
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(READ_MS)
        self._timer.timeout.connect(self._read)
        self.retranslate()

    # ------------------------------------------------------------------------- which song
    @property
    def playing(self) -> bool:
        return self.player is not None and self.player.playing

    def follow(self, key: object, slot: Optional[Tuple[int, int]], name: str) -> None:
        """This song is chosen in the list now (slot None: none, or more than one)."""
        self.wanted = (key, slot, name)
        if not self.playing:
            self._take()

    def _take(self) -> None:
        key, slot, name = self.wanted
        self.slot = slot
        if key == self.key:                              # the same song: where you were stays
            return
        self.key, self.name = key, name
        self.listening = self.choice = self.tune = None
        self.muted = set()
        self.choices.hide()
        self.instruments.hide()
        if slot is not None:
            self._timer.start()
        else:
            self._timer.stop()
        self._show()

    def _read(self) -> None:
        """Read what the chosen song holds, without a word when that fails: pressing Play says it."""
        if self.slot is None or self.listening is not None:
            return
        got = self.win.presenter.listening(self.slot, quiet=True)
        if got is not None:
            self.listening = got
            self._set_choice(got.first)

    def _set_choice(self, what: Optional[Choice]) -> None:
        self.choice = what
        self.tune = button_tune(what) if isinstance(what, Button) else what
        self.muted = set()
        if self.player is not None:
            self.player.renderer = None
        self._show()

    # ------------------------------------------------------------------------- playing
    def toggle(self) -> None:
        self.stop() if self.playing else self.start()

    def start(self) -> None:
        p, t = self.win.presenter, self.win.presenter.t
        if self.slot is None:
            return
        self._timer.stop()
        if self.listening is None:
            got = p.listening(self.slot)
            if got is None:                              # said by the presenter
                return
            self.listening = got
            self._set_choice(got.first)
        if self.tune is None:
            QMessageBox.information(self.win, t("play_title"), t("play_nothing", name=self.name))
            return
        if not available():
            QMessageBox.information(self.win, t("play_title"), t("play_not_installed"))
            return
        if self.player is None:
            self.player = Player(self)
            self.player.moved.connect(self._moved)
            self.player.stopped.connect(self._ended)
            self._set_volume(self.volume.value())
        if not self.player.has_output:
            QMessageBox.information(self.win, t("play_title"), t("play_no_output"))
            self.player.deleteLater()
            self.player = None                           # look again next time: headphones plugged in
            return
        if self.player.renderer is None:
            at = self.place.value() / 10
            QApplication.setOverrideCursor(Qt.WaitCursor)       # the first time the instruments are read
            try:
                self.player.load(self.tune)
            finally:
                QApplication.restoreOverrideCursor()
            for v in self.muted:
                self.player.mute(v, True)
            if at:
                self.player.seek(at)
        self.player.play()
        self._show()
        self.changed.emit()

    def stop(self) -> None:
        if not self.playing or self.player is None:
            return
        self.player.stop()
        self._ended()

    def _ended(self) -> None:
        self._take()                                     # another song was chosen meanwhile: that one now
        self._show()
        self.changed.emit()

    def choose(self, what: Choice) -> None:
        """Chosen in "Wat wil je horen?": heard at once."""
        if self.playing and self.player is not None:
            self.player.stop()
        self.place.setValue(0)
        self._set_choice(what)
        self.start()

    def mute(self, voice: int, on: bool) -> None:
        self.muted.add(voice) if on else self.muted.discard(voice)
        if self.player is not None:
            self.player.mute(voice, on)

    def seek(self, seconds: float) -> None:
        if self.player is not None and self.player.renderer is not None:
            self.player.seek(seconds)
        else:
            self._moved(seconds)

    def _jump(self, _action: int) -> None:
        """A click beside the handle or an arrow key (dragging is handled when the handle is let go)."""
        if not self.place.isSliderDown():
            self.seek(self.place.sliderPosition() / 10)

    def _set_volume(self, n: int) -> None:
        self.win.settings.setValue("play_volume", n)
        if self.player is not None:
            self.player.set_volume((n / 100) ** 2)       # even steps for the ear

    # ------------------------------------------------------------------------- what you see
    def retranslate(self) -> None:
        t = self.win.presenter.t
        self.place.setAccessibleName(t("play_place"))
        self.volume.setAccessibleName(t("play_volume"))
        self.volume_label.setText(t("play_volume"))
        self.tracks.setText(t("play_instruments"))
        self._show()

    def _show(self) -> None:
        p, tune = self.win.presenter, self.tune
        t, on = p.t, self.playing
        self.button.setIcon(icons.icon("stop" if on else "play", style.colour("on_accent")))
        self.button.setToolTip(t("play_stop" if on else "play_start"))
        self.button.setAccessibleName(self.button.toolTip())
        self.button.setEnabled(self.slot is not None or on)
        self._name, self._line = self.name if self.key is not None else t("play_none"), ""
        if tune is not None and self.choice is not None:
            self._line = p.choice_line(self.choice, tune)
        elif self.listening is not None:
            self._line = t("play_empty")
        warn = tune is not None and bool(p.tune_warning(tune))
        style.mark(self.about, role="warn" if warn else "muted")
        self.about.setToolTip(p.tune_warning(tune) if tune is not None and warn else "")
        self._elide()
        many = self.listening is not None and tune is not None
        self.pick.setText((p.choice_title(self.choice) if self.choice is not None else t("play_pick")) + " \u25be")
        self.pick.setEnabled(many)
        self.tracks.setEnabled(tune is not None)
        self.place.setEnabled(tune is not None)
        self.place.setRange(0, int(tune.duration * 10) if tune is not None else 0)
        self.place.setPageStep(100)
        self.total.setText(clock(tune.duration) if tune is not None else "0:00")
        r = self.player.renderer if self.player is not None else None
        self._moved(r.position if r is not None and r.tune is tune and self.player is not None else self.place.value() / 10)

    def _elide(self) -> None:
        for lab, text in ((self.title, self._name), (self.about, self._line)):
            lab.setText(lab.fontMetrics().elidedText(text, Qt.ElideRight, max(lab.width(), style.px(170))))

    def _moved(self, seconds: float) -> None:
        if not self.place.isSliderDown():
            self.place.setValue(int(seconds * 10))
        self.now.setText(clock(min(seconds, self.tune.duration) if self.tune is not None else 0))

    def resizeEvent(self, ev) -> None:
        super().resizeEvent(ev)
        self.volume_box.setVisible(self.width() >= style.px(860))      # no room: the computer's own volume does
        self._elide()

    def minimumSizeHint(self) -> QSize:
        """Never the reason that the window cannot be made smaller: the volume goes first."""
        s = super().minimumSizeHint()
        gone = self.volume_box.sizeHint().width() + self.layout().spacing() if self.volume_box.isVisibleTo(self) else 0
        return QSize(s.width() - gone, s.height())
