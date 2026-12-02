from unittest.mock import patch

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication

from desk_light.desktop import Window
from desk_light.rules import Config
from desk_light.style import STYLE


def main():
    app = QApplication([])
    app.setStyle("Fusion")
    app.setStyleSheet(STYLE)
    app.setQuitOnLastWindowClosed(False)
    with patch("desk_light.desktop.settings.load", return_value=Config()):
        window = Window()
    app.aboutToQuit.connect(window.shutdown)
    window.show()
    result = []

    def check():
        state = window.live_state
        if state and "数据已确认" in window.connection.text() and "本地规则" in window.activity_label.text():
            assert window.brightness.value() == state["brightness"]
            assert window.temperature.value() == state["temperature"]
            assert window.switch.isChecked() == bool(state["power"])
            assert not window.auto_switch.isChecked()
            result.append(True)
            print("Native desktop -> Windows background Bluetooth -> real lamp state -> sliders", flush=True)
            window.quit()

    probe = QTimer(interval=250)
    probe.timeout.connect(check)
    probe.start()
    QTimer.singleShot(65000, window.quit)
    app.exec()
    return 0 if result else 1


if __name__ == "__main__":
    raise SystemExit(main())
