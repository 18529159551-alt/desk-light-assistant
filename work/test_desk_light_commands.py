import unittest
from datetime import datetime
from unittest.mock import patch

from desk_light.commands import interpret, parse_simple, validate_command


class CommandsTest(unittest.TestCase):
    def test_fast_path_sets_only_requested_properties(self):
        self.assertEqual(parse_simple("把亮度调到50%").values, {"brightness": 50})
        self.assertEqual(parse_simple("关灯").values, {"power": 0})
        self.assertEqual(parse_simple("色温 4000K").values, {"temperature": 4000})
        self.assertEqual(parse_simple("20分钟后关灯").timer.delay_seconds, 1200)

    def test_shutdown_delay_preserves_seconds_without_asking_the_model(self):
        with patch("desk_light.commands.local_json") as model:
            for words, seconds in (("10秒钟后关灯", 10), ("20秒后关灯", 20), ("半分钟后关灯", 30),
                                   ("帮我，十秒钟以后把灯关掉！", 10), ("半小时后关闭灯带", 1800)):
                with self.subTest(words=words):
                    command, _ = interpret(words, "test", {})
                    self.assertEqual(command.timer.delay_seconds, seconds)
            model.assert_not_called()

    def test_shutdown_clock_uses_the_next_matching_local_time(self):
        with patch("desk_light.commands.local_json") as model:
            for words, now, expected in (
                ("五点18分关灯", datetime(2026, 12, 2, 10), datetime(2026, 12, 2, 17, 18)),
                ("五点十八分关灯", datetime(2026, 12, 2, 20), datetime(2026, 12, 3, 5, 18)),
                ("下午5点18分关灯", datetime(2026, 12, 2, 18), datetime(2026, 12, 3, 17, 18)),
                ("05:18 关灯", datetime(2026, 12, 2, 7), datetime(2026, 12, 3, 5, 18)),
            ):
                with self.subTest(words=words, now=now):
                    command, _ = interpret(words, "test", {})
                    self.assertEqual(command.timer.next_clock_time(now), expected)
            model.assert_not_called()

    def test_timer_model_can_recognize_colloquial_switching_without_changing_time(self):
        with patch("desk_light.commands.local_json", return_value={"action": "shutdown"}) as model:
            command, source = interpret("十秒钟后关下灯。", "test", {})
            self.assertEqual((command.action, command.timer.delay_seconds, source), ("timer", 10, "本地 Qwen"))
            model.assert_called_once()
        with patch("desk_light.commands.local_json", return_value={"action": "shutdown"}):
            for words in ("到下午五点十八分帮我熄灯", "到下午5:18帮我熄灯"):
                with self.subTest(words=words):
                    command, _ = interpret(words, "test", {})
                    now = datetime(2026, 12, 2, 10)
                    self.assertEqual(command.timer.next_clock_time(now), datetime(2026, 12, 2, 17, 18))
        with patch("desk_light.commands.local_json", return_value={"action": "cancel"}):
            command, _ = interpret("之前那个倒计时就算了吧", "test", {})
            self.assertEqual(command.action, "cancel_timer")

    def test_invalid_times_and_unverified_model_results_do_not_substitute_an_action(self):
        with patch("desk_light.commands.local_json") as model:
            for words in ("半秒后关灯", "25点关灯"):
                with self.subTest(words=words), self.assertRaises(ValueError):
                    interpret(words, "test", {})
            model.assert_not_called()
        for words, prediction in (
            ("10秒之后开灯", {"action": "invalid"}),
            ("五点关下灯还是十点关下灯", {"action": "shutdown"}),
            ("明早8点关下灯", {"action": "shutdown"}),
            ("过0.5分钟关下灯", {"action": "shutdown"}),
            ("5点18秒关下灯", {"action": "shutdown"}),
            ("十秒钟后关下灯", {"action": "shutdown", "minutes": 10}),
            ("十秒钟后关下灯", {"action": "cancel"}),
            ("先别设十秒后关灯", {"action": "cancel"}),
            ("不要取消关灯定时", {"action": "cancel"}),
        ):
            with self.subTest(words=words), patch("desk_light.commands.local_json", return_value=prediction) as model:
                with self.assertRaises(ValueError):
                    interpret(words, "test", {})
                model.assert_called_once()
        with self.assertRaises(ValueError):
            validate_command({"action": "timer", "minutes": 10})

    def test_colloquial_brightness_still_uses_the_general_model(self):
        with patch("desk_light.commands.local_json", return_value={"action": "set", "brightness": 50}):
            command, _ = interpret("请把灯调亮一点", "test", {"brightness": 40})
        self.assertEqual(command.values, {"brightness": 50})

    def test_casual_timer_cancellation_is_a_direct_command(self):
        with patch("desk_light.commands.local_json") as model:
            for words in ("关闭定时", "取消定时关灯！", "请把关灯定时关掉吧",
                          "帮我，停止关灯倒计时。", "把定时关了", "不要定时关灯了", "取消关灯定时"):
                with self.subTest(words=words):
                    command, source = interpret(words, "test", {})
                    self.assertEqual((command.action, command.values, source), ("cancel_timer", {}, "快捷指令"))
            model.assert_not_called()
        self.assertIsNone(parse_simple("不要取消关灯定时"))
        self.assertEqual(parse_simple("关灯").values, {"power": 0})
    def test_model_cannot_invent_actions_or_out_of_range_settings(self):
        for command in ({"action": "shell"}, {"action": "set", "brightness": 120},
                        {"action": "set", "power": True, "execute": "not allowed"}):
            with self.subTest(command=command), self.assertRaises(ValueError):
                validate_command(command)

    def test_null_fields_are_not_written(self):
        command = validate_command({"action": "set", "power": None, "brightness": 65, "temperature": None})
        self.assertEqual(command.values, {"brightness": 65})

    def test_short_chinese_compound_command_is_parsed_without_model(self):
        current = {"power": 1, "brightness": 60, "temperature": 4100}
        command = parse_simple("把书桌灯调到四成亮，颜色暖一点", current)
        self.assertEqual(command.values, {"brightness": 40, "temperature": 3700})

    def test_default_scene_names_and_short_aliases_are_direct_commands(self):
        cases = (
            ("切换到白天默认", "day"),
            ("切换到白天", "day"),
            ("请把灯切换为「白天」场景吧。", "day"),
            ("切换到夜间默认场景。", "night"),
            ("切换到夜间", "night"),
            ("切换到黑夜", "night"),
            ("黑夜默认", "night"),
        )
        with patch("desk_light.commands.local_json") as model:
            for words, key in cases:
                with self.subTest(words=words):
                    command, source = interpret(words, "test", {})
                    self.assertEqual((command.action, command.scene, source), ("scene", key, "快捷指令"))
            model.assert_not_called()
