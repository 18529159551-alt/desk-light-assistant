import argparse
import contextlib
import hashlib
import subprocess
import sys
import winreg

from PySide6.QtCore import QLockFile, QObject, QSignalBlocker, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QCursor, QFont, QIcon, QKeySequence, QLinearGradient, QPainter, QPen, QPixmap
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFormLayout,
    QFrame, QGridLayout, QHBoxLayout, QKeySequenceEdit, QLabel, QLineEdit, QMainWindow, QMenu,
    QPushButton, QScrollArea, QSizePolicy, QSlider, QSpinBox, QSystemTrayIcon, QVBoxLayout, QWidget,
)

from . import settings
from .commands import MAX_COMMAND_LENGTH
from .diagnostics import record, start_diagnostics
from .hotkey import GlobalVoiceHotkey, SHORTCUT_FORMAT, shortcut_codes
from .paths import DATA_DIR, autostart_arguments
from .rules import AUTO_PRESET_DEFAULTS, PRESET_LIMITS, Config, SCENES, automatic_preset, scene_values, validate_config
from .runtime import NO_SHUTDOWN_TIMER_TEXT, BackgroundLoop, Coordinator, run_blocking
from .style import STYLE

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_NAME = "DeskLight-Bluetooth"
DEFAULT_AUTOSTART = False
SERVER_NAME = "DeskLight-" + hashlib.sha256(str(DATA_DIR).casefold().encode()).hexdigest()[:12]
LIGHTING_BRANCH_GAP = 14


def autostart_enabled():
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
            return bool(winreg.QueryValueEx(key, RUN_NAME)[0])
    except FileNotFoundError:
        return DEFAULT_AUTOSTART


def set_autostart(enabled):
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
        if enabled:
            command = subprocess.list2cmdline(autostart_arguments())
            winreg.SetValueEx(key, RUN_NAME, 0, winreg.REG_SZ, command)
        else:
            with contextlib.suppress(FileNotFoundError):
                winreg.DeleteValue(key, RUN_NAME)


def label(text, **properties):
    widget = QLabel(text)
    for key, value in properties.items():
        widget.setProperty(key, value)
    return widget


def horizontal_slider(name, low, high):
    rail = QSlider(Qt.Orientation.Horizontal)
    rail.setRange(low, high)
    rail.setAccessibleName(name)
    return rail


def action(text, handler, **properties):
    button = QPushButton(text)
    button.clicked.connect(handler)
    for key, value in properties.items():
        button.setProperty(key, value)
    return button


def settings_footer(buttons, reset):
    row = QHBoxLayout()
    reset_button = action("恢复系统默认", reset)
    reset_button.setAutoDefault(False)
    row.addWidget(reset_button)
    default_status = label("当前设置为系统默认", muted=True)
    row.addWidget(default_status)
    row.addStretch()
    row.addWidget(buttons)
    return row, reset_button, default_status


def card():
    frame = QFrame()
    frame.setProperty("card", True)
    layout = QVBoxLayout(frame)
    layout.setContentsMargins(20, 17, 20, 18)
    layout.setSpacing(11)
    return frame, layout


def app_icon():
    pix = QPixmap(64, 64)
    pix.fill(Qt.GlobalColor.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor("#382b34"))
    p.drawRoundedRect(2, 2, 60, 60, 17, 17)
    pen = QPen(QColor("#f0c28a"), 5)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    p.setPen(pen)
    p.drawLine(13, 33, 51, 33)
    p.drawLine(22, 43, 42, 43)
    p.end()
    return QIcon(pix)


class LampPreview(QFrame):
    def __init__(self):
        super().__init__()
        self.setObjectName("lampPreview")
        self.setMinimumHeight(120)
        self.power, self.brightness, self.temperature = False, 1, 2700

    def paintEvent(self, event):
        super().paintEvent(event)
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        x, y = 24, self.height() // 2
        width = self.width() - 2 * x
        warmth = (self.temperature - 2700) / 3800
        color = QColor.fromRgbF(1 - 0.22 * warmth, 0.68 + 0.22 * warmth, 0.40 + 0.57 * warmth)
        if self.power:
            strength = 0.24 + 0.76 * self.brightness / 100
            glow = QLinearGradient(0, y - 42, 0, y + 42)
            for position, alpha in ((0, 0), (0.5, round(122 * strength)), (1, 0)):
                shade = QColor(color)
                shade.setAlpha(alpha)
                glow.setColorAt(position, shade)
            p.fillRect(x, y - 42, width, 84, glow)
        pen = QPen(color if self.power else QColor("#66535a"), 4)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        p.setPen(pen)
        p.drawLine(x, y, x + width, y)
        p.end()


class TimeBranches(QWidget):
    def __init__(self, *, split_night=False):
        super().__init__()
        self.split_night = split_night
        self.setFixedHeight(22)

    def paintEvent(self, event):
        super().paintEvent(event)
        painter = QPainter(self)
        painter.setPen(QPen(QColor("#a1877b"), 1))
        width = self.width()
        column = (width - 2 * LIGHTING_BRANCH_GAP) / 3
        day, late, dawn = (round(column / 2 + i * (column + LIGHTING_BRANCH_GAP)) for i in range(3))
        night = (late + dawn) // 2
        bottom = self.height() - 1
        middle = bottom // 2
        if self.split_night:
            painter.drawLine(day, 0, day, bottom)
            parent, left, right = night, late, dawn
        else:
            parent, left, right = width // 2, day, night
        painter.drawLine(parent, 0, parent, middle)
        painter.drawLine(left, middle, right, middle)
        for branch in (left, right):
            painter.drawLine(branch, middle, branch, bottom)
        painter.end()


class LightingHelpDialog(QDialog):
    def __init__(self, parent):
        super().__init__(parent)
        self.setWindowTitle("自动场景调光说明")
        outer = QVBoxLayout(self)
        outer.setContentsMargins(22, 18, 22, 18)
        outer.setSpacing(12)
        outer.addWidget(label("灯光是怎么调节的？", heading=True))

        scroll = QScrollArea()
        scroll.setObjectName("lightingHelpScroll")
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setAccessibleName("自动场景调光流程")
        content = QWidget()
        content.setObjectName("surface")
        body = QVBoxLayout(content)
        body.setContentsMargins(0, 0, 5, 0)
        body.setSpacing(10)
        diagram = QGridLayout()
        diagram.setHorizontalSpacing(LIGHTING_BRANCH_GAP)
        diagram.setVerticalSpacing(0)
        for column in range(3):
            diagram.setColumnStretch(column, 1)
        diagram.addWidget(self.node("当前是什么时段？", "按 Windows 时间和设置里的昼夜切换时间", "root"),
                          0, 0, 1, 3)
        diagram.addWidget(TimeBranches(), 1, 0, 1, 3)
        diagram.addWidget(self.node("白天时段", "", "day"), 2, 0)
        diagram.addWidget(self.node("夜间时段", "", "night"), 2, 1, 1, 2)
        diagram.addWidget(TimeBranches(split_night=True), 3, 0, 1, 3)

        paths = (
            (
                ("按电脑状态选场景", "普通桌面用「白天默认」。"),
                ("检查阴雨补光", "补光已开启、天气符合条件，且用「白天默认」或「专注」时，亮度 +12 个百分点，最高 100%。色温沿用场景值。"),
            ),
            (
                ("非凌晨", ""),
                ("按电脑状态选场景", "普通桌面用「夜间默认」。"),
                ("应用夜间上限", "仅专注、游戏、休息受限。亮度和色温分别取「场景值」与「上限」中较低的值。"),
            ),
            (
                ("凌晨", "从 00:00 起，最迟到 06:00。白天提前开始时也会提前结束。"),
                ("选场景，再套夜间上限", "选法和夜间相同。"),
                ("亮度取「凌晨」滑条", "默认最低 1%，可自行调整。"),
                ("色温「跟随场景」？", "勾选 → 用场景算出的色温，含适用的夜间上限。\n取消 → 用「凌晨」色温滑条。"),
            ),
        )
        for column, path in enumerate(paths):
            branch = QVBoxLayout()
            branch.setSpacing(0)
            for index, (title, detail) in enumerate(path):
                if index:
                    arrow = QLabel("↓")
                    arrow.setAlignment(Qt.AlignmentFlag.AlignCenter)
                    arrow.setFixedHeight(18)
                    arrow.setProperty("muted", True)
                    branch.addWidget(arrow)
                branch.addWidget(self.node(title, detail))
            branch.addStretch()
            diagram.addLayout(branch, 4, column)
        body.addLayout(diagram)

        mapping = label("电脑状态 → 场景    学习工作／会议 → 专注    游戏 → 游戏    观影 → 观影    阅读 → 休息", muted=True)
        mapping.setWordWrap(True)
        body.addWidget(mapping)
        example_title = label("同一个学习场景，三个结果", heading=True)
        body.addWidget(example_title)
        example_note = label("假设专注设为 70% / 4500 K，夜间上限为 40% / 3800 K，凌晨亮度用默认的 1%。", muted=True)
        example_note.setWordWrap(True)
        body.addWidget(example_note)
        examples = QHBoxLayout()
        examples.setSpacing(LIGHTING_BRANCH_GAP)
        for title, values, detail in (
            ("14:00 · 白天阴雨", "82% · 4500 K", "开启阴雨补光，70% 加 12 个百分点。"),
            ("23:00 · 夜间非凌晨", "40% · 3800 K", "专注的亮度和色温都降到上限。"),
            ("02:00 · 凌晨", "1% · 3800 K", "勾选「跟随场景」，色温沿用夜间结果。"),
        ):
            example = self.node(title, values, "result")
            cause = label(detail, muted=True)
            cause.setWordWrap(True)
            example.layout().addWidget(cause)
            examples.addWidget(example, 1)
        body.addLayout(examples)
        note = label("启用「自动关灯」后，满足锁屏、息屏或空闲关灯条件会优先关灯。手动调节暂缓自动切换，可在主面板点「恢复自动」。", muted=True)
        note.setWordWrap(True)
        body.addWidget(note)
        body.addStretch()
        scroll.setWidget(content)
        outer.addWidget(scroll, 1)

        buttons = QDialogButtonBox()
        buttons.addButton("返回个性化", QDialogButtonBox.ButtonRole.AcceptRole)
        buttons.accepted.connect(self.accept)
        outer.addWidget(buttons)
        available = parent.screen().availableGeometry()
        self.resize(min(920, available.width() - 40), min(805, available.height() - 60))

    @staticmethod
    def node(title, detail, style="step"):
        frame = QFrame()
        frame.setProperty("lightingNode", style)
        frame.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        layout = QVBoxLayout(frame)
        layout.setContentsMargins(12, 8, 12, 8)
        layout.setSpacing(3)
        title_label = label(title, accent=True)
        title_label.setWordWrap(True)
        if style in {"root", "day", "night"}:
            title_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(title_label)
        if detail:
            text = label(detail, muted=style != "result")
            text.setWordWrap(True)
            if style == "root":
                text.setAlignment(Qt.AlignmentFlag.AlignCenter)
            if style == "result":
                text.setObjectName("lightingResult")
            layout.addWidget(text)
        return frame


class AutoPresetsDialog(QDialog):
    def __init__(self, overrides, parent=None):
        super().__init__(parent)
        self.setWindowTitle("自动场景个性化")
        self.setMinimumWidth(660)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(24, 20, 24, 24)
        outer.setSpacing(12)
        heading = QHBoxLayout()
        heading.addWidget(label("自动场景个性化", heading=True))
        heading.addStretch()
        self.help_button = action("调光说明", self.show_lighting_help)
        self.help_button.setAutoDefault(False)
        heading.addWidget(self.help_button)
        outer.addLayout(heading)

        rows = QGridLayout()
        rows.setHorizontalSpacing(14)
        rows.setVerticalSpacing(15)
        rows.setColumnStretch(1, 1)
        rows.setColumnStretch(3, 1)
        for column, title in ((0, "场景"), (1, "亮度"), (3, "色温")):
            rows.addWidget(label(title, muted=True), 0, column)
        self.controls = {}
        self.value_labels = {}
        self.follow_scene = QCheckBox("跟随场景")
        self.follow_scene.setToolTip("取消勾选可单独调节凌晨色温")
        for row, (key, (name, _, _)) in enumerate(AUTO_PRESET_DEFAULTS.items(), 1):
            brightness = horizontal_slider(f"{name}亮度", *PRESET_LIMITS["brightness"])
            temperature = horizontal_slider(f"{name}色温", *PRESET_LIMITS["temperature"])
            brightness.setMinimumWidth(120)
            temperature.setMinimumWidth(120)
            temperature.setSingleStep(100)
            temperature.setPageStep(400)
            brightness_value = self.slider_value(brightness, "%", "100%")
            temperature_value = self.slider_value(temperature, " K", "6500 K")
            rows.addWidget(label(name), row, 0)
            rows.addWidget(brightness, row, 1)
            rows.addWidget(brightness_value, row, 2)
            rows.addWidget(temperature, row, 3)
            rows.addWidget(temperature_value, row, 4)
            if key == "dawn":
                rows.addWidget(self.follow_scene, row, 5)
            self.controls[key] = (brightness, temperature)
            self.value_labels[key] = (brightness_value, temperature_value)
        self.follow_scene.toggled.connect(self.update_dawn_temperature)
        outer.addLayout(rows)
        note = label("调好后点「确定」，再回到「自动场景设置」点「保存」。", muted=True)
        note.setWordWrap(True)
        outer.addWidget(note)

        buttons = QDialogButtonBox()
        buttons.addButton("确定", QDialogButtonBox.ButtonRole.AcceptRole)
        buttons.addButton("取消", QDialogButtonBox.ButtonRole.RejectRole)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        footer, self.reset_button, self.default_status = settings_footer(buttons, lambda: self.set_values({}))
        outer.addLayout(footer)
        self.set_values(overrides)
        for brightness, temperature in self.controls.values():
            brightness.valueChanged.connect(self.update_default_status)
            temperature.valueChanged.connect(self.update_default_status)
        self.follow_scene.toggled.connect(self.update_default_status)
        self.update_default_status()
        self.resize(760, self.sizeHint().height())

    def show_lighting_help(self):
        LightingHelpDialog(self).exec()

    @staticmethod
    def slider_value(slider, suffix, widest):
        text = label(f"{slider.value()}{suffix}")
        text.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        text.setMinimumWidth(text.fontMetrics().horizontalAdvance(widest) + 4)
        slider.valueChanged.connect(lambda value: text.setText(f"{value}{suffix}"))
        return text

    def update_dawn_temperature(self, following):
        temperature = self.controls["dawn"][1]
        temperature.setDisabled(following)
        self.value_labels["dawn"][1].setText("—" if following else f"{temperature.value()} K")

    def set_values(self, overrides):
        for key, (brightness, temperature) in self.controls.items():
            bright, temp = automatic_preset(key, overrides)
            brightness.setValue(bright)
            temperature.setValue(temp if temp is not None else PRESET_LIMITS["temperature"][0])
            if key == "dawn":
                self.follow_scene.setChecked(temp is None)
                self.update_dawn_temperature(temp is None)

    def update_default_status(self):
        self.default_status.setVisible(not self.overrides())

    def overrides(self):
        result = {}
        for key, (brightness, temperature) in self.controls.items():
            defaults = AUTO_PRESET_DEFAULTS[key][1:]
            values = (brightness.value(), None if key == "dawn" and self.follow_scene.isChecked()
                      else temperature.value())
            changed = {prop: value for prop, value, default in zip(("brightness", "temperature"), values, defaults)
                       if value != default}
            if changed:
                result[key] = changed
        return result


class SettingsDialog(QDialog):
    def __init__(self, config, parent=None, *, voice_hotkey=None):
        super().__init__(parent)
        self.setWindowTitle("自动场景设置")
        self.setMinimumWidth(540)
        self.config = config
        self.voice_hotkey = voice_hotkey
        self.shortcut_warning = ""
        self.auto_presets = config.auto_presets
        outer = QVBoxLayout(self)
        outer.setContentsMargins(24, 20, 24, 24)
        outer.setSpacing(12)
        heading = QHBoxLayout()
        heading.addWidget(label("自动场景设置", heading=True))
        heading.addStretch()
        self.personalize_button = action("个性化", self.open_personalization)
        heading.addWidget(self.personalize_button)
        outer.addLayout(heading)
        form = QFormLayout()
        form.setVerticalSpacing(10)
        outer.addLayout(form)
        self.morning = QLineEdit()
        self.evening = QLineEdit()
        self.city = QLineEdit()
        self.city.setPlaceholderText("例如 成都、Shanghai 或 Vancouver")
        self.model = QComboBox()
        self.model.setEditable(True)
        models = list(dict.fromkeys([config.model, "qwen3.5:0.8b", "qwen2.5:0.5b", "qwen3.5:9b"]))
        self.model.addItems(models)
        self.activity_model = QComboBox()
        self.activity_model.setEditable(True)
        self.activity_model.addItems(list(dict.fromkeys(
            [config.activity_model, "qwen3.5:0.8b", "qwen2.5:0.5b", "qwen3.5:9b"])))
        self.games = QLineEdit()
        self.games.setPlaceholderText("例如 game.exe; another.exe")
        self.mode = QComboBox()
        self.mode.addItem("仅本地规则", "rules")
        self.mode.addItem("本地 Qwen · 规则即时兜底", "qwen")
        self.idle = QSpinBox()
        self.idle.setRange(1, 120)
        self.idle.setSuffix(" 分钟")
        self.voice_shortcut = QKeySequenceEdit()
        self.voice_shortcut.setMaximumSequenceLength(1)
        self.voice_shortcut.setAccessibleName("语音快捷键")
        self.voice_shortcut.setToolTip("点击后按新组合。按住录音，松开自动发送。助手在托盘时也可使用。")
        self.voice_shortcut.findChild(QLineEdit).setPlaceholderText("按下新的组合键")
        shortcut_row = QHBoxLayout()
        shortcut_row.addWidget(self.voice_shortcut, 1)
        shortcut_row.addWidget(action("清除", self.voice_shortcut.clear))
        self.activity = QCheckBox("智能选景：按前台应用和播放状态选场景")
        self.away = QCheckBox("自动关灯：锁屏、息屏或空闲时关灯")
        self.weather = QCheckBox("补光：白天阴雨时为白天默认和专注补光")
        self.startup = QCheckBox("登录自启动：登录 Windows 后在托盘启动")
        self.set_values(config, autostart_enabled())
        for name, widget in (("白天时段开始", self.morning), ("夜间时段开始", self.evening), ("天气城市", self.city),
                             ("识别方式", self.mode), ("活动识别模型", self.activity_model),
                             ("自然语言模型", self.model), ("额外游戏进程", self.games),
                             ("空闲时限", self.idle)):
            form.addRow(name, widget)
        form.addRow("语音快捷键", shortcut_row)
        for control in (self.activity, self.away, self.weather, self.startup):
            form.addRow("", control)
        note = label("时段使用 Windows 本机时间。Qwen 模式只把活动线索送给本机 Ollama。", muted=True)
        note.setWordWrap(True)
        outer.addWidget(note)
        self.error = label("", accent=True)
        self.error.setWordWrap(True)
        if voice_hotkey is not None and config.voice_shortcut and not voice_hotkey.shortcut:
            self.error.setText("当前语音快捷键不可用，请在上方更换或清除后保存。")
        outer.addWidget(self.error)
        buttons = QDialogButtonBox()
        buttons.addButton("保存", QDialogButtonBox.ButtonRole.AcceptRole)
        buttons.addButton("取消", QDialogButtonBox.ButtonRole.RejectRole)
        buttons.accepted.connect(self.commit)
        buttons.rejected.connect(self.reject)
        footer, self.reset_button, self.default_status = settings_footer(buttons, self.restore_defaults)
        outer.addLayout(footer)
        for control in (self.morning, self.evening, self.city, self.games):
            control.textChanged.connect(self.update_default_status)
        self.model.currentTextChanged.connect(self.update_default_status)
        self.activity_model.currentTextChanged.connect(self.update_default_status)
        self.mode.currentIndexChanged.connect(self.update_default_status)
        self.idle.valueChanged.connect(self.update_default_status)
        self.voice_shortcut.keySequenceChanged.connect(self.update_default_status)
        for control in (self.activity, self.away, self.weather, self.startup):
            control.toggled.connect(self.update_default_status)
        self.update_default_status()

    def set_values(self, config, startup):
        self.morning.setText(config.morning)
        self.evening.setText(config.evening)
        self.city.setText(config.city)
        self.games.setText(config.games)
        self.model.setCurrentText(config.model)
        self.activity_model.setCurrentText(config.activity_model)
        self.mode.setCurrentIndex(self.mode.findData(config.activity_mode))
        self.idle.setValue(config.idle_minutes)
        self.voice_shortcut.setKeySequence(QKeySequence.fromString(config.voice_shortcut, SHORTCUT_FORMAT))
        self.activity.setChecked(config.activity_enabled)
        self.away.setChecked(config.away_enabled)
        self.weather.setChecked(config.weather_enabled)
        self.startup.setChecked(startup)

    def restore_defaults(self):
        self.set_values(Config(), DEFAULT_AUTOSTART)
        self.error.clear()

    def update_default_status(self):
        defaults = Config(automatic=self.config.automatic, auto_presets=self.auto_presets)
        self.default_status.setVisible(self.draft_config() == defaults and self.startup.isChecked() == DEFAULT_AUTOSTART)

    def open_personalization(self):
        editor = AutoPresetsDialog(self.auto_presets, self)
        if editor.exec() == QDialog.DialogCode.Accepted:
            self.auto_presets = editor.overrides()

    def draft_config(self):
        return Config(
            automatic=self.config.automatic, morning=self.morning.text().strip(),
            evening=self.evening.text().strip(), city=self.city.text().strip(),
            model=self.model.currentText().strip(), activity_model=self.activity_model.currentText().strip(),
            games=self.games.text().strip(), activity_mode=self.mode.currentData(), idle_minutes=self.idle.value(),
            activity_enabled=self.activity.isChecked(), away_enabled=self.away.isChecked(),
            weather_enabled=self.weather.isChecked(), auto_presets=self.auto_presets,
            voice_shortcut=self.voice_shortcut.keySequence().toString(SHORTCUT_FORMAT),
        )

    def commit(self):
        try:
            config = validate_config(self.draft_config())
            if config.voice_shortcut:
                shortcut_codes(config.voice_shortcut)
            startup = self.startup.isChecked()
            previous_startup = autostart_enabled()
            shortcut_changed = self.voice_hotkey is not None and config.voice_shortcut != self.config.voice_shortcut
            if shortcut_changed:
                previous_shortcut = self.voice_hotkey.shortcut
                self.voice_hotkey.set_shortcut(config.voice_shortcut)
            try:
                if startup != previous_startup:
                    set_autostart(startup)
                try:
                    settings.save(config)
                except OSError:
                    if startup != previous_startup:
                        set_autostart(previous_startup)
                    raise
            except OSError:
                if shortcut_changed:
                    self.voice_hotkey.set_shortcut(previous_shortcut)
                raise
        except (ValueError, OSError) as exc:
            self.error.setText(str(exc))
            return
        if self.voice_hotkey and not shortcut_changed and config.voice_shortcut != self.voice_hotkey.shortcut:
            try:
                self.voice_hotkey.set_shortcut(config.voice_shortcut)
            except ValueError as error:
                self.shortcut_warning = str(error)
        self.config = config
        self.accept()


class Events(QObject):
    changed = Signal(str, object)


class RecordingOverlay(QWidget):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("正在录音")
        self.setWindowFlags(
            Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.WindowDoesNotAcceptFocus | Qt.WindowType.WindowTransparentForInput
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WidgetAttribute.WA_QuitOnClose, False)
        surface = QFrame()
        surface.setObjectName("recordingOverlay")
        shell = QHBoxLayout(self)
        shell.setContentsMargins(0, 0, 0, 0)
        shell.addWidget(surface)
        layout = QHBoxLayout(surface)
        layout.setContentsMargins(14, 8, 14, 8)
        layout.setSpacing(8)
        dot = QFrame()
        dot.setObjectName("recordingDot")
        dot.setFixedSize(8, 8)
        layout.addWidget(dot)
        layout.addWidget(label("正在录音"))

    def show_recording(self):
        screen = QApplication.screenAt(QCursor.pos()) or QApplication.primaryScreen()
        area = screen.availableGeometry()
        self.adjustSize()
        self.move(area.x() + (area.width() - self.width()) // 2, area.y() + 20)
        self.show()


class Window(QMainWindow):
    def __init__(self, *, preview=False, preserve_manual=False):
        super().__init__()
        self.preview_mode = preview
        self.config = settings.load()
        self.live_state = {}
        self.quitting = False
        self.command_busy = False
        self.voice_command_active = False
        self.voice = None
        self.voice_hotkey = None
        self.recording_overlay = RecordingOverlay()
        self.runtime = None
        self.background = None
        self.start_future = None
        self.tray = None
        self.setWindowTitle("桌前灯带")
        self.setWindowIcon(app_icon())
        self.setMinimumSize(825, 600)
        self.resize(1000, 690)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        surface = QWidget()
        surface.setObjectName("surface")
        scroll.setWidget(surface)
        self.setCentralWidget(scroll)
        root = QVBoxLayout(surface)
        root.setContentsMargins(28, 21, 28, 22)
        root.setSpacing(16)

        header = QHBoxLayout()
        logo = QLabel()
        logo.setPixmap(app_icon().pixmap(50, 50))
        header.addWidget(logo)
        title = label("桌前灯带")
        title.setObjectName("title")
        header.addWidget(title)
        header.addStretch()
        self.connection = label("正在初始化蓝牙…")
        self.connection.setObjectName("connectionChip")
        header.addWidget(self.connection)
        header.addWidget(action("设置", self.open_settings))
        root.addLayout(header)

        middle = QHBoxLayout()
        middle.setSpacing(15)
        root.addLayout(middle, 1)
        left = QVBoxLayout()
        left.setSpacing(15)
        right = QVBoxLayout()
        right.setSpacing(15)
        middle.addLayout(left, 6)
        middle.addLayout(right, 5)

        frame, controls = card()
        left.addWidget(frame, 1)
        first = QHBoxLayout()
        first.addWidget(label("灯光", heading=True))
        first.addStretch()
        self.switch = QCheckBox("开灯")
        self.switch.toggled.connect(self.update_preview)
        first.addWidget(self.switch)
        controls.addLayout(first)
        self.lamp_view = LampPreview()
        controls.addWidget(self.lamp_view, 1)
        self.brightness, self.brightness_label = self.slider(controls, "亮度", 1, 100)
        self.temperature, self.temperature_label = self.slider(controls, "色温", 2700, 6500)
        self.temperature.setSingleStep(100)
        self.temperature.setPageStep(400)
        self.brightness.setValue(1)
        self.temperature.setValue(2700)
        self.update_preview()
        inputs = QHBoxLayout()
        self.refresh = action("读取灯带", self.refresh_lamp)
        self.apply = action("应用设置", self.apply_lamp, primary=True)
        inputs.addWidget(self.refresh)
        inputs.addStretch()
        inputs.addWidget(self.apply)
        controls.addLayout(inputs)

        frame, conversation = card()
        left.addWidget(frame)
        conversation.addWidget(label("文字和语音", heading=True))
        row = QHBoxLayout()
        self.prompt = QLineEdit()
        self.prompt.setMaxLength(MAX_COMMAND_LENGTH)
        self.prompt.setAccessibleName("调灯指令")
        self.prompt.setPlaceholderText("例如：灯暖一点，或者 20 分钟后关灯")
        self.prompt.returnPressed.connect(self.send_command)
        self.mic = action("说话", self.toggle_recording)
        self.send = action("发送", self.send_command, primary=True)
        row.addWidget(self.prompt, 1)
        row.addWidget(self.mic)
        row.addWidget(self.send)
        conversation.addLayout(row)

        frame, scenes = card()
        right.addWidget(frame)
        scenes.addWidget(label("一键场景", heading=True))
        grid = QGridLayout()
        grid.setSpacing(8)
        self.scene_buttons = []
        for index, key in enumerate(("work", "game", "film", "day", "night", "break")):
            title, bright, warmth = SCENES[key]
            button = action(f"{title}   {bright}% · {warmth} K", lambda _, name=key: self.use_scene(name), scene=True)
            button.setAccessibleName(f"{title}场景")
            grid.addWidget(button, index // 2, index % 2)
            self.scene_buttons.append(button)
        scenes.addLayout(grid)

        frame, auto = card()
        right.addWidget(frame, 1)
        row = QHBoxLayout()
        row.addWidget(label("自动场景", heading=True))
        row.addStretch()
        self.auto_switch = QCheckBox("启用")
        self.auto_switch.setChecked(self.config.automatic)
        self.auto_switch.toggled.connect(self.toggle_automatic)
        row.addWidget(self.auto_switch)
        auto.addLayout(row)
        self.rule = label("自动控制已关闭", accent=True)
        self.rule.setWordWrap(True)
        auto.addWidget(self.rule)
        self.activity_label = label("正在读取电脑活动…", muted=True)
        self.weather_label = label("尚未设置天气城市", muted=True)
        self.timer = label(NO_SHUTDOWN_TIMER_TEXT, muted=True)
        for item in (self.activity_label, self.weather_label, self.timer):
            item.setWordWrap(True)
            auto.addWidget(item)
        self.periods = label("", muted=True)
        auto.addWidget(self.periods)
        mode_row = QHBoxLayout()
        mode_row.addWidget(label("活动识别", muted=True))
        self.quick_mode = QComboBox()
        self.quick_mode.addItem("仅本地规则", "rules")
        self.quick_mode.addItem("使用本地 Qwen", "qwen")
        self.quick_mode.setAccessibleName("活动识别方式")
        self.quick_mode.setCurrentIndex(self.quick_mode.findData(self.config.activity_mode))
        self.quick_mode.currentIndexChanged.connect(self.change_activity_mode)
        mode_row.addWidget(self.quick_mode, 1)
        auto.addLayout(mode_row)
        self.update_periods()
        auto.addStretch()
        auto_actions = QHBoxLayout()
        auto_actions.addWidget(action("活动、时间和天气设置", self.open_settings), 1)
        self.resume_auto = action("恢复自动", self.restore_automatic, primary=True)
        self.resume_auto.setToolTip("结束手动暂缓，立即应用当前自动场景")
        self.resume_auto.setEnabled(self.config.automatic)
        auto_actions.addWidget(self.resume_auto)
        auto.addLayout(auto_actions)
        self.notice = label("等待灯带首次连接", muted=True)
        self.notice.setWordWrap(True)
        root.addWidget(self.notice)

        self.events = Events(self)
        self.events.changed.connect(self.update_event)
        self.record_timer = QTimer(self, singleShot=True, interval=12000)
        self.record_timer.timeout.connect(self.stop_recording)
        self.controls = [self.switch, self.brightness, self.temperature, self.apply, *self.scene_buttons]
        self.refresh_controls()
        if not preview:
            self.background = BackgroundLoop()
            self.runtime = Coordinator(self.config, self.events.changed.emit)
            self.start_future = self.background.submit(self.runtime.start(preserve_manual=preserve_manual))
            self.add_tray()
            self.voice_hotkey = GlobalVoiceHotkey(QApplication.instance(), self.record_from_hotkey, self.stop_recording)
            try:
                self.voice_hotkey.set_shortcut(self.config.voice_shortcut)
            except ValueError as error:
                self.notice.setText(f"{error} 可在设置里更改。")

    def slider(self, parent, name, low, high):
        row = QHBoxLayout()
        row.addWidget(label(name))
        row.addStretch()
        value = label("")
        value.setObjectName("meterValue")
        row.addWidget(value)
        parent.addLayout(row)
        rail = horizontal_slider(name, low, high)
        rail.valueChanged.connect(self.update_preview)
        parent.addWidget(rail)
        return rail, value

    def update_preview(self, *_args):
        if not hasattr(self, "temperature_label"):
            return
        self.brightness_label.setText(f"{self.brightness.value()}%")
        self.temperature_label.setText(f"{self.temperature.value()} K")
        self.lamp_view.power, self.lamp_view.brightness = self.switch.isChecked(), self.brightness.value()
        self.lamp_view.temperature = self.temperature.value()
        self.lamp_view.update()

    def paint_state(self, state):
        previously = self.live_state
        self.live_state = state
        fields = [(self.switch, bool(state["power"]), bool(previously.get("power", 0))),
                  (self.brightness, state["brightness"], previously.get("brightness", 1)),
                  (self.temperature, state["temperature"], previously.get("temperature", 2700))]
        for widget, new, old in fields:
            toggle = widget is self.switch
            current = widget.isChecked() if toggle else widget.value()
            if not previously or current == old:
                with QSignalBlocker(widget):
                    (widget.setChecked if toggle else widget.setValue)(new)
        self.update_preview()
        self.refresh_controls()

    def refresh_controls(self):
        for widget in self.controls:
            widget.setEnabled(bool(self.live_state))
        self.send.setEnabled(not (self.command_busy or self.voice_command_active))

    def update_event(self, kind, value):
        if kind == "state":
            self.paint_state(value)
        elif kind == "command_busy":
            self.command_busy = value
            self.refresh_controls()
        elif kind == "transcription":
            self.prompt.setText(value)
            self.prompt.setFocus()
            self.notice.setText("语音已识别，可在发送前修改。")
        else:
            fields = {"weather": self.weather_label, "activity": self.activity_label, "rule": self.rule,
                      "timer": self.timer, "connection": self.connection, "notice": self.notice}
            if kind in fields:
                fields[kind].setText(value)

    def apply_lamp(self):
        if self.runtime:
            self.background.submit(self.runtime.manual({"brightness": self.brightness.value(),
                "temperature": self.temperature.value(), "power": int(self.switch.isChecked())}, "手动设置"))

    def use_scene(self, name):
        if self.runtime:
            self.background.submit(self.runtime.manual(scene_values(name), SCENES[name][0]))

    def refresh_lamp(self):
        if self.runtime:
            self.live_state = {}
            self.background.submit(self.runtime.refresh())

    def update_periods(self):
        self.periods.setText(f"白天时段 {self.config.morning} 开始 · 夜间时段 {self.config.evening} 开始")
        self.periods.setWordWrap(True)

    def change_activity_mode(self):
        from dataclasses import replace
        updated = replace(self.config, activity_mode=self.quick_mode.currentData())
        try:
            settings.save(updated)
        except (ValueError, OSError) as error:
            self.notice.setText(str(error))
            with QSignalBlocker(self.quick_mode):
                self.quick_mode.setCurrentIndex(self.quick_mode.findData(self.config.activity_mode))
            return
        self.config = updated
        if self.runtime:
            self.background.submit(self.runtime.configure(updated))

    def send_command(self):
        if not self.voice_command_active:
            self.submit_command(self.prompt.text())

    def submit_command(self, text):
        text = text.strip()
        if self.runtime and text and not self.command_busy:
            self.command_busy = True
            self.refresh_controls()
            self.notice.setText("正在处理指令…")
            self.background.submit(self.runtime.command(text))

    def toggle_automatic(self, enabled):
        from dataclasses import replace
        updated = replace(self.config, automatic=enabled)
        try:
            settings.save(updated)
        except (ValueError, OSError) as exc:
            self.notice.setText(str(exc))
            with QSignalBlocker(self.auto_switch):
                self.auto_switch.setChecked(self.config.automatic)
            return
        self.config = updated
        self.resume_auto.setEnabled(enabled)
        if self.runtime:
            self.background.submit(self.runtime.configure(updated))

    def restore_automatic(self):
        if self.runtime and self.config.automatic:
            self.background.submit(self.runtime.resume_automatic())

    def open_settings(self):
        dialog = SettingsDialog(self.config, self, voice_hotkey=self.voice_hotkey)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self.config = dialog.config
            self.update_periods()
            with QSignalBlocker(self.quick_mode):
                self.quick_mode.setCurrentIndex(self.quick_mode.findData(self.config.activity_mode))
            if self.runtime:
                self.background.submit(self.runtime.configure(self.config))
            notice = "自动场景设置已保存"
            if dialog.shortcut_warning:
                notice += f"。{dialog.shortcut_warning}"
            self.notice.setText(notice)

    def record_from_hotkey(self):
        if self.quitting or not self.mic.isEnabled() or QApplication.activeModalWidget() is not None:
            return False
        if self.voice is not None and self.voice.stream is not None:
            return False
        if self.command_busy:
            self.notice.setText("上一条指令还在处理，请稍后再按快捷键。")
            return False
        return self.start_recording(automatic_send=True)

    def toggle_recording(self):
        if not self.mic.isEnabled():
            return
        if self.voice is not None and self.voice.stream is not None:
            self.stop_recording()
            return
        self.start_recording()

    def start_recording(self, *, automatic_send=False):
        try:
            if self.voice is None:
                from .voice import VoiceInput
                self.voice = VoiceInput()
            self.voice.start(max_seconds=None if automatic_send else 15)
        except ImportError as error:
            record("voice_unavailable", error)
            self.notice.setText("语音组件未安装，暂时不能录音。文字输入和调灯不受影响。")
            return False
        except Exception as error:
            record("voice_start_failed", error)
            self.notice.setText(str(error) if isinstance(error, ValueError) else f"无法打开麦克风。{error}")
            return False
        if self.background and self.voice.recognizer is None:
            # The first load takes about 1 s; overlap it with speaking instead of adding it after release.
            self.background.submit(run_blocking(self.voice.prepare))
        self.voice_command_active = automatic_send
        if automatic_send:
            self.mic.setEnabled(False)
            self.notice.setText("正在录音 · 松开快捷键自动发送")
            self.refresh_controls()
            self.recording_overlay.show_recording()
        else:
            self.mic.setText("结束录音")
            self.notice.setText("正在录音 · 最多 12 秒")
            self.record_timer.start()
        return True

    def stop_recording(self):
        self.record_timer.stop()
        self.recording_overlay.hide()
        self.mic.setEnabled(False)
        self.mic.setText("说话")
        try:
            recording = self.voice.stop()
        except Exception as error:
            record("voice_stop_failed", error)
            self.notice.setText("录音未能完成。请检查麦克风后重试。")
            self.finish_voice_input()
            return
        self.notice.setText("正在本机识别语音…")
        task = self.background.submit(run_blocking(self.voice.transcribe, *recording))

        def poll():
            if not task.done():
                QTimer.singleShot(100, poll)
                return
            automatic_send = self.voice_command_active
            self.finish_voice_input()
            try:
                text = task.result()
                if automatic_send:
                    self.submit_command(text)
                else:
                    self.update_event("transcription", text)
            except Exception as error:
                record("voice_recognition_failed", error)
                self.notice.setText(str(error))
        QTimer.singleShot(100, poll)

    def finish_voice_input(self):
        self.voice_command_active = False
        self.mic.setEnabled(True)
        self.refresh_controls()

    def add_tray(self):
        if not QSystemTrayIcon.isSystemTrayAvailable():
            return
        self.tray = QSystemTrayIcon(self.windowIcon(), self)
        menu = QMenu(self)
        menu.addAction("打开桌前灯带", self.show_window)
        menu.addAction("退出", self.quit)
        self.tray.setContextMenu(menu)
        self.tray.setToolTip("桌前灯带 · 后台控制")
        self.tray.activated.connect(lambda reason: self.show_window()
                                    if reason == QSystemTrayIcon.ActivationReason.Trigger else None)
        self.tray.show()

    def show_window(self):
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def quit(self):
        self.quitting = True
        QApplication.instance().quit()

    def closeEvent(self, event):
        if self.tray and not self.quitting:
            self.hide()
            event.ignore()
        else:
            super().closeEvent(event)

    def shutdown(self):
        self.recording_overlay.close()
        if self.voice_hotkey is not None:
            self.voice_hotkey.close()
            self.voice_hotkey = None
        if self.voice is not None and self.voice.stream is not None:
            with contextlib.suppress(Exception):
                self.voice.stop()
        if self.background:
            if self.start_future and not self.start_future.done():
                self.start_future.cancel()
            try:
                self.background.submit(self.runtime.stop()).result(timeout=3)
            except Exception as error:
                record("app_shutdown_failed", error)
            self.background.close()
            record("app_stopped")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--minimized", action="store_true")
    parser.add_argument("--preserve-manual", action="store_true")
    parser.add_argument("--preview")
    args = parser.parse_args()
    app = QApplication([sys.argv[0]])
    app.setApplicationName("桌前灯带")
    app.setStyle("Fusion")
    app.setFont(QFont("Microsoft YaHei UI", 10))
    app.setStyleSheet(STYLE)
    if not args.preview:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
    lock = QLockFile(str(DATA_DIR / "desk-light-session.lock"))
    if not args.preview and not lock.tryLock(100):
        if not args.minimized:
            socket = QLocalSocket()
            socket.connectToServer(SERVER_NAME)
            socket.waitForConnected(350)
        return 0
    if not args.preview:
        start_diagnostics()
        record("app_started")
    window = Window(preview=bool(args.preview), preserve_manual=args.preserve_manual)
    server = QLocalServer(window)
    if not args.preview:
        QLocalServer.removeServer(SERVER_NAME)
        if server.listen(SERVER_NAME):
            def open_existing():
                socket = server.nextPendingConnection()
                if socket is not None:
                    socket.disconnectFromServer()
                    socket.deleteLater()
                window.show_window()
            server.newConnection.connect(open_existing)
    app.setQuitOnLastWindowClosed(window.tray is None)
    app.aboutToQuit.connect(window.shutdown)
    if not args.minimized or window.tray is None:
        window.show()
    if args.preview:
        window.update_event("state", {"power": 1, "brightness": 66, "temperature": 4650})
        window.update_event("connection", "蓝牙已连接 · 数据已确认")
        window.update_event("activity", "学习工作 · 本地规则")
        window.update_event("notice", "已应用 · 专注")
        def capture():
            window.grab().save(args.preview)
            app.quit()
        QTimer.singleShot(150, capture)
    return app.exec()
