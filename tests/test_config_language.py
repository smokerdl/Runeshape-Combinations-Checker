from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from config import AppConfig, Region, load, save


class ClientLanguageConfigTests(unittest.TestCase):
    def test_language_is_saved_and_loaded(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "config.json"
            config = AppConfig(
                league_name="Test League",
                region=Region(x=10, y=20, width=300, height=200),
                start_stop_hotkey="f6",
                client_language="en",
            )
            save(config, str(path))
            loaded = load(str(path))
            self.assertEqual(loaded.client_language, "en")
            self.assertEqual(loaded.region, config.region)
            self.assertEqual(loaded.start_stop_hotkey, "f6")

    def test_old_config_defaults_to_russian(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "config.json"
            path.write_text('{"start_stop_hotkey":"f5"}', encoding="utf-8")
            loaded = load(str(path))
            self.assertEqual(loaded.client_language, "ru")

    def test_invalid_language_falls_back_to_russian(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "config.json"
            path.write_text('{"client_language":"fr"}', encoding="utf-8")
            loaded = load(str(path))
            self.assertEqual(loaded.client_language, "ru")


if __name__ == "__main__":
    unittest.main()
