import unittest
from datetime import datetime

from desk_light.rules import Activity, Config, Weather, compute_scene, scene_values


def local(hour, minute=0):
    return datetime(2026, 1, 1, hour, minute)


class RulesTest(unittest.TestCase):
    def test_quiet_hours_wrap_midnight(self):
        self.assertEqual(compute_scene(Config(), local(23), Activity()).scene, "night")
        self.assertEqual(compute_scene(Config(), local(5), Activity()).scene, "night")
        self.assertEqual(compute_scene(Config(), local(12), Activity()).scene, "day")

    def test_game_and_film_have_distinct_precedence(self):
        self.assertEqual(compute_scene(Config(), local(12), Activity(kind="game")).scene, "game")
        self.assertEqual(compute_scene(Config(), local(23), Activity(kind="film")).scene, "film")
        self.assertEqual(compute_scene(Config(), local(12), Activity(kind="work")).scene, "work")

    def test_overnight_uses_minimum_brightness_for_every_active_scene(self):
        rain = Weather("测试", 61, 95, True)
        for activity in ("desktop", "work", "game", "film", "reading", "call"):
            for hour, minute in ((0, 0), (5, 59)):
                with self.subTest(activity=activity, time=(hour, minute)):
                    result = compute_scene(Config(), local(hour, minute), Activity(kind=activity), rain)
                    self.assertEqual(result.values["brightness"], 1)
                    self.assertIn("凌晨最低亮度", result.reason)

    def test_overnight_limit_ends_at_six_or_an_earlier_configured_morning(self):
        game = Activity(kind="game")
        self.assertEqual(compute_scene(Config(), local(6), game).values["brightness"], 32)
        self.assertEqual(compute_scene(Config(morning="05:30"), local(5, 30), game).values["brightness"], 32)
        self.assertEqual(compute_scene(Config(), local(23, 59), game).values["brightness"], 32)
        self.assertEqual(compute_scene(Config(), local(2), Activity(locked=True)).values, {"power": 0})

    def test_dark_weather_brightens_daytime_work_only(self):
        clear, dark = Weather("测试", 0, 10, True), Weather("测试", 61, 94, True)
        day = compute_scene(Config(), local(14), Activity(kind="work"), clear)
        rain = compute_scene(Config(), local(14), Activity(kind="work"), dark)
        self.assertGreater(rain.values["brightness"], day.values["brightness"])
        self.assertEqual(compute_scene(Config(), local(22), Activity(), dark).scene, "night")
        self.assertEqual(compute_scene(Config(), local(14), Activity(kind="film"), dark).values,
                         compute_scene(Config(), local(14), Activity(kind="film"), clear).values)

    def test_lock_and_persistent_idle_do_not_interrupt_playback(self):
        self.assertEqual(compute_scene(Config(), local(14), Activity(locked=True)).values, {"power": 0})
        self.assertEqual(compute_scene(Config(), local(14), Activity(display_off=True)).scene, "away")
        self.assertEqual(compute_scene(Config(), local(14), Activity(idle_seconds=1800)).scene, "away")
        self.assertEqual(compute_scene(Config(), local(14), Activity(kind="film", idle_seconds=1800)).scene, "film")

    def test_custom_game_values_apply_to_automation_and_follow_the_custom_night_limit(self):
        config = Config(auto_presets={"game": {"brightness": 70, "temperature": 4900},
                                      "night_limit": {"brightness": 50, "temperature": 4300}})
        game = Activity(kind="game")
        self.assertEqual(compute_scene(config, local(14), game).values,
                         {"power": 1, "brightness": 70, "temperature": 4900})
        self.assertEqual(compute_scene(config, local(23), game).values,
                         {"power": 1, "brightness": 50, "temperature": 4300})
        self.assertEqual(scene_values("game"), {"power": 1, "brightness": 32, "temperature": 3750})

    def test_custom_dawn_values_can_set_a_temperature_or_follow_the_scene(self):
        config = Config(auto_presets={"dawn": {"brightness": 6, "temperature": 2850}})
        self.assertEqual(compute_scene(config, local(3), Activity(kind="game")).values,
                         {"power": 1, "brightness": 6, "temperature": 2850})
        self.assertEqual(compute_scene(Config(), local(3), Activity(kind="film")).values["temperature"], 2900)

    def test_weather_boost_respects_the_device_maximum_after_customization(self):
        config = Config(auto_presets={"day": {"brightness": 98}})
        weather = Weather("测试", 61, 95, True)
        self.assertEqual(compute_scene(config, local(14), Activity(), weather).values["brightness"], 100)
