import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from desk_light.rules import Config
from desk_light.settings import load, save


class AutomaticPresetSettingsTest(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "settings.json"

    def test_older_settings_keep_their_values_and_use_system_presets(self):
        self.path.write_text('{"automatic": true, "morning": "08:15"}', encoding="utf-8")
        self.assertEqual(load(self.path), Config(automatic=True, morning="08:15", auto_presets={}))

    def test_custom_and_restored_presets_round_trip_in_the_existing_settings(self):
        customized = Config(automatic=True, auto_presets={"film": {"brightness": 18},
                                                         "dawn": {"brightness": 6, "temperature": 2850}})
        save(customized, self.path)
        self.assertEqual(load(self.path), customized)
        save(Config(automatic=True), self.path)
        self.assertEqual(load(self.path).auto_presets, {})
        self.assertTrue(load(self.path).automatic)

    def test_invalid_custom_presets_do_not_remove_other_saved_preferences(self):
        self.path.write_text('{"automatic": true, "morning": "08:15",'
                             '"auto_presets": {"film": {"brightness": 500}}}', encoding="utf-8")
        result = load(self.path)
        self.assertTrue(result.automatic)
        self.assertEqual(result.morning, "08:15")
        self.assertEqual(result.auto_presets, {})

    def test_invalid_new_presets_cannot_be_saved(self):
        with self.assertRaises(ValueError):
            save(Config(auto_presets={"day": {"temperature": None}}), self.path)
        self.assertFalse(self.path.exists())

    def test_custom_and_disabled_voice_shortcuts_survive_relaunch(self):
        for shortcut in ("Ctrl+Shift+F8", ""):
            with self.subTest(shortcut=shortcut):
                save(Config(voice_shortcut=shortcut), self.path)
                self.assertEqual(load(self.path).voice_shortcut, shortcut)
