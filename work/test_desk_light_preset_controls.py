import sys
import unittest
from concurrent.futures import Future
from unittest.mock import Mock, patch

from PySide6.QtCore import QEvent, QPoint, Qt, QTimer
from PySide6.QtGui import QKeySequence
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLabel, QPushButton, QSlider, QStyle, QStyleOptionSlider

from desk_light.desktop import AutoPresetsDialog, SettingsDialog, Window
from desk_light.rules import Config
from desk_light.style import STYLE


def drag_to_right(slider):
    option = QStyleOptionSlider()
    slider.initStyleOption(option)
    handle = slider.style().subControlRect(QStyle.ComplexControl.CC_Slider, option,
                                          QStyle.SubControl.SC_SliderHandle, slider)
    start = handle.center()
    end = QPoint(min(slider.width() - 6, start.x() + 34), start.y())
    QTest.mousePress(slider, Qt.MouseButton.LeftButton, pos=start)
    QTest.mouseMove(slider, end)
    QTest.mouseRelease(slider, Qt.MouseButton.LeftButton, pos=end)


class PresetControlsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setStyle("Fusion")
        cls.app.setStyleSheet(STYLE)

    def dispose_widget(self, widget):
        widget.close()
        widget.deleteLater()
        self.app.sendPostedEvents(widget, QEvent.Type.DeferredDelete)

    def test_dragging_both_sliders_updates_right_hand_values_and_overrides(self):
        dialog = AutoPresetsDialog({})
        self.addCleanup(self.dispose_widget, dialog)
        dialog.show()
        self.app.processEvents()
        brightness, temperature = dialog.controls["game"]
        self.assertIsInstance(brightness, QSlider)
        self.assertIsInstance(temperature, QSlider)
        bright_label, temp_label = dialog.value_labels["game"]

        drag_to_right(brightness)
        drag_to_right(temperature)

        self.assertGreater(brightness.value(), 32)
        self.assertGreater(temperature.value(), 3750)
        self.assertEqual(bright_label.text(), f"{brightness.value()}%")
        self.assertEqual(temp_label.text(), f"{temperature.value()} K")
        self.assertEqual(dialog.overrides(), {
            "game": {"brightness": brightness.value(), "temperature": temperature.value()},
        })
        dialog.reset_button.click()
        self.assertEqual((bright_label.text(), temp_label.text()), ("32%", "3750 K"))
        self.assertEqual(dialog.overrides(), {})

    def test_dawn_following_controls_slider_and_value(self):
        dialog = AutoPresetsDialog({"dawn": {"temperature": 2900}})
        self.addCleanup(self.dispose_widget, dialog)
        temperature = dialog.controls["dawn"][1]
        shown = dialog.value_labels["dawn"][1]
        self.assertTrue(temperature.isEnabled())
        self.assertEqual(shown.text(), "2900 K")
        dialog.reset_button.click()
        self.assertFalse(temperature.isEnabled())
        self.assertEqual(shown.text(), "—")
        dialog.follow_scene.click()
        temperature.setValue(3050)
        self.assertTrue(temperature.isEnabled())
        self.assertEqual(shown.text(), "3050 K")
        self.assertEqual(dialog.overrides(), {"dawn": {"temperature": 3050}})

    def test_reading_lighting_help_keeps_unsaved_slider_edits(self):
        dialog = AutoPresetsDialog({})
        self.addCleanup(self.dispose_widget, dialog)
        dialog.show()
        dialog.controls["game"][0].setValue(57)
        observed = {}

        def read_help():
            help_dialog = self.app.activeModalWidget()
            if help_dialog is None or help_dialog is dialog:
                return
            observed["title"] = help_dialog.windowTitle()
            observed["text"] = "\n".join(label.text() for label in help_dialog.findChildren(QLabel))
            for button in help_dialog.findChildren(QPushButton):
                if button.text() == "返回个性化":
                    button.click()
                    return
            help_dialog.close()

        QTimer.singleShot(0, read_help)
        dialog.help_button.click()
        self.assertEqual(observed.get("title"), "自动场景调光说明")
        for branch in ("当前是什么时段？", "白天时段", "夜间时段", "白天默认", "夜间默认", "非凌晨", "凌晨"):
            self.assertIn(branch, observed["text"])
        self.assertIn("夜间上限", observed["text"])
        self.assertIn("跟随场景", observed["text"])
        for result in ("82% · 4500 K", "40% · 3800 K", "1% · 3800 K"):
            self.assertIn(result, observed["text"])
        self.assertTrue(dialog.isVisible())
        self.assertEqual(dialog.overrides(), {"game": {"brightness": 57}})

    def test_time_settings_and_default_scene_labels_are_distinct(self):
        panel = Window(preview=True)
        self.addCleanup(self.dispose_widget, panel)
        self.assertIn("白天时段", panel.periods.text())
        self.assertIn("夜间时段", panel.periods.text())
        buttons = {button.accessibleName() for button in panel.scene_buttons}
        self.assertTrue({"白天默认场景", "夜间默认场景"}.issubset(buttons))

        settings = SettingsDialog(Config())
        self.addCleanup(self.dispose_widget, settings)
        self.assertEqual(settings.activity.text(), "智能选景：按前台应用和播放状态选场景")
        self.assertEqual(settings.away.text(), "自动关灯：锁屏、息屏或空闲时关灯")
        self.assertEqual(settings.weather.text(), "补光：白天阴雨时为白天默认和专注补光")
        self.assertEqual(settings.startup.text(), "登录自启动：登录 Windows 后在托盘启动")
        editor = AutoPresetsDialog({"day": {"brightness": 56}, "night": {"temperature": 3001}})
        self.addCleanup(self.dispose_widget, editor)
        self.assertEqual(editor.controls["day"][0].accessibleName(), "白天默认亮度")
        self.assertEqual(editor.controls["night"][1].accessibleName(), "夜间默认色温")
        self.assertEqual(editor.overrides(), {"day": {"brightness": 56}, "night": {"temperature": 3001}})

    def test_settings_reset_keeps_existing_personalized_presets_and_waits_for_save(self):
        presets = {"game": {"brightness": 57}}
        original = Config(automatic=True, morning="08:00", city="测试城市", activity_mode="qwen",
                          auto_presets=presets, voice_shortcut="")
        with (
            patch("desk_light.desktop.autostart_enabled", return_value=True),
            patch("desk_light.desktop.set_autostart") as startup,
            patch("desk_light.desktop.settings.save") as save,
        ):
            dialog = SettingsDialog(original)
            self.addCleanup(self.dispose_widget, dialog)
            dialog.show()
            self.assertTrue(dialog.default_status.isHidden())
            dialog.reset_button.click()
            self.assertFalse(dialog.default_status.isHidden())
            self.assertEqual(dialog.default_status.text(), "当前设置为系统默认")
            self.assertEqual(dialog.draft_config(), Config(automatic=True, auto_presets=presets))
            self.assertEqual(dialog.config, original)
            save.assert_not_called()
            startup.assert_not_called()
            dialog.commit()
            save.assert_called_once_with(Config(automatic=True, auto_presets=presets))
            startup.assert_called_once_with(False)

    def test_occupied_voice_shortcut_does_not_save_other_changes(self):
        hotkey = Mock(shortcut=Config().voice_shortcut)
        hotkey.set_shortcut.side_effect = ValueError("这组语音快捷键已被占用，请换一组。")
        with (
            patch("desk_light.desktop.autostart_enabled", return_value=False),
            patch("desk_light.desktop.set_autostart") as startup,
            patch("desk_light.desktop.settings.save") as save,
        ):
            dialog = SettingsDialog(Config(), voice_hotkey=hotkey)
            self.addCleanup(self.dispose_widget, dialog)
            dialog.voice_shortcut.setKeySequence(QKeySequence("Ctrl+Shift+F8"))
            dialog.startup.setChecked(True)
            dialog.commit()
            hotkey.set_shortcut.assert_called_once_with("Ctrl+Shift+F8")
            self.assertIn("已被占用", dialog.error.text())
            startup.assert_not_called()
            save.assert_not_called()

    def test_saving_retries_the_saved_shortcut_without_blocking_other_settings(self):
        config = Config()
        for error in (None, ValueError("这组语音快捷键已被占用，请换一组。")):
            with (
                self.subTest(error=error),
                patch("desk_light.desktop.autostart_enabled", return_value=False),
                patch("desk_light.desktop.settings.save") as save,
            ):
                hotkey = Mock(shortcut="")
                hotkey.set_shortcut.side_effect = error
                dialog = SettingsDialog(config, voice_hotkey=hotkey)
                self.addCleanup(self.dispose_widget, dialog)
                dialog.city.setText("测试城市")
                dialog.commit()
                save.assert_called_once()
                hotkey.set_shortcut.assert_called_once_with(config.voice_shortcut)
                self.assertEqual(dialog.result(), 1)
                self.assertEqual(dialog.config.city, "测试城市")
                self.assertEqual(dialog.shortcut_warning, str(error) if error else "")

    def test_voice_shortcut_rolls_back_when_settings_cannot_be_saved(self):
        old_shortcut = Config().voice_shortcut
        hotkey = Mock(shortcut=old_shortcut)
        with (
            patch("desk_light.desktop.autostart_enabled", return_value=False),
            patch("desk_light.desktop.settings.save", side_effect=OSError("无法写入设置")),
        ):
            dialog = SettingsDialog(Config(), voice_hotkey=hotkey)
            self.addCleanup(self.dispose_widget, dialog)
            dialog.voice_shortcut.clear()
            dialog.commit()
            self.assertEqual([call.args for call in hotkey.set_shortcut.call_args_list], [("",), (old_shortcut,)])
            self.assertIn("无法写入设置", dialog.error.text())

    def test_holding_voice_shortcut_sends_recognized_command_on_release(self):
        panel = Window(preview=True)
        self.addCleanup(self.dispose_widget, panel)
        panel.voice = Mock(stream=None)
        panel.prompt.setText("未发送的草稿")
        panel.runtime = Mock()
        recognized = Future()
        recognized.set_result("亮度调到40%。")

        def submit(task):
            if task is not panel.runtime.command.return_value:
                task.close()
            return recognized

        panel.background = Mock(submit=Mock(side_effect=submit))
        self.assertTrue(panel.recording_overlay.isHidden())
        self.assertTrue(panel.record_from_hotkey())
        self.assertTrue(panel.recording_overlay.isVisible())
        self.assertTrue(panel.isHidden())
        panel.voice.start.assert_called_once_with(max_seconds=None)
        self.assertFalse(panel.record_timer.isActive())
        panel.send_command()
        panel.runtime.command.assert_not_called()
        panel.voice.stop.return_value = ([], 16000)
        panel.stop_recording()
        self.assertTrue(panel.recording_overlay.isHidden())
        QTest.qWait(200)
        panel.runtime.command.assert_called_once_with("亮度调到40%。")
        self.assertEqual(panel.prompt.text(), "未发送的草稿")

    def test_missing_voice_component_says_only_voice_is_unavailable(self):
        panel = Window(preview=True)
        self.addCleanup(self.dispose_widget, panel)
        with patch.dict(sys.modules, {"desk_light.voice": None}):
            self.assertFalse(panel.record_from_hotkey())
        self.assertIn("语音组件未安装", panel.notice.text())
        self.assertNotIn("麦克风", panel.notice.text())

    def test_recording_loads_the_recognizer_while_the_user_speaks(self):
        panel = Window(preview=True)
        self.addCleanup(self.dispose_widget, panel)
        panel.voice = Mock(stream=None, recognizer=None)
        loading = []

        def submit(task):
            loading.append(task.cr_frame.f_locals.get("function"))
            task.close()
            return Future()

        panel.background = Mock(submit=Mock(side_effect=submit))
        self.assertTrue(panel.record_from_hotkey())
        self.assertEqual(loading, [panel.voice.prepare])

    def test_personalization_status_stays_in_its_own_dialog(self):
        original = Config(morning="08:00", auto_presets={"game": {"brightness": 57}})
        with patch("desk_light.desktop.autostart_enabled", return_value=False):
            settings = SettingsDialog(original)
        self.addCleanup(self.dispose_widget, settings)
        settings.show()
        observed = {}

        def reset_presets():
            editor = self.app.activeModalWidget()
            if not isinstance(editor, AutoPresetsDialog):
                return
            observed["custom_hidden"] = editor.default_status.isHidden()
            editor.reset_button.click()
            observed["default_shown"] = not editor.default_status.isHidden()
            editor.follow_scene.setChecked(False)
            observed["changed_hidden"] = editor.default_status.isHidden()
            editor.follow_scene.setChecked(True)
            observed["default_shown_again"] = not editor.default_status.isHidden()
            editor.accept()

        QTimer.singleShot(0, reset_presets)
        settings.personalize_button.click()
        self.assertEqual(observed, dict.fromkeys(
            ("custom_hidden", "default_shown", "changed_hidden", "default_shown_again"), True))
        self.assertTrue(settings.default_status.isHidden())
        self.assertEqual(settings.morning.text(), "08:00")
        self.assertEqual(settings.auto_presets, {})
        settings.morning.setText(Config().morning)
        self.assertFalse(settings.default_status.isHidden())

