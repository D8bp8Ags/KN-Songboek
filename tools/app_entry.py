"""Start of the built app (tools/build_app.py): the window, as `kn-songboek` does.

`--self-test` (used by the GitHub build) opens the main window and the manual and stops: exit code 0 when the
packed app has everything it needs, 1 when not. `--self-test --screenshot FILE` also saves a picture of the
window, to see how it looks on that system."""
import sys


def sound_ok() -> bool:
    """Make a second of sound from a tiny tune: the instruments and the synthesizer are in the app."""
    from kn_songboek.core import playback, synth
    from kn_songboek.gui import player
    if not player.available():
        return False
    tune = playback.Tune("rhythm", "", 120, 192, [playback.Voice("1", "")],
                         [(0, 1, "program", 0, 0, 0), (0, 5, "on", 0, 60, 100), (96, 4, "off", 0, 60, 0)]).finish()
    return any(synth.Renderer(tune, 44100).render(44100))


def self_test(argv) -> int:
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QApplication

    from kn_songboek.gui.dialogs import HelpDialog
    from kn_songboek.gui.qt_app import MainWindow
    app = QApplication(argv[:1])
    win = MainWindow()
    win.resize(1280, 800)
    win.show()
    for _ in range(20):
        app.processEvents()
    if "--screenshot" in argv:
        out = argv[argv.index("--screenshot") + 1]
        loop_done = []
        QTimer.singleShot(1500, lambda: loop_done.append(win.grab().save(out)))
        while not loop_done:
            app.processEvents()
        print("self-test: screenshot %s" % ("saved" if loop_done[0] else "FAILED"), flush=True)
    manual = HelpDialog(win, "start")
    ok = bool(manual.text)
    sound = sound_ok()
    print("self-test: window ok, manual %s, sound %s" % ("ok" if ok else "MISSING", "ok" if sound else "MISSING"), flush=True)
    return 0 if ok and sound else 1


if __name__ == "__main__":
    if "--self-test" in sys.argv:
        sys.exit(self_test(sys.argv))
    from kn_songboek.gui.qt_app import main
    sys.exit(main())
