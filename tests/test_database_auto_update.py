from __future__ import annotations

import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from settings_window import DATABASE_PATH, MainWindow


class DatabaseAutoUpdateTests(unittest.TestCase):
    def test_update_available_is_applied_without_prompt(self):
        status = Mock()
        applied = []
        window = SimpleNamespace(
            database_status_label=status,
            _apply_database_update=lambda result: applied.append(result),
        )
        result = {
            "database_count": 10,
            "source_rows": 12,
            "source_unique_count": 11,
            "update_available": True,
            "added_count": 1,
            "replaced_count": 0,
        }

        MainWindow._on_database_check_done(window, result)

        self.assertEqual(applied, [result])
        status.setText.assert_called_once()

    def test_successful_update_restarts_a_running_engine(self):
        status = Mock()
        button = Mock()
        window = SimpleNamespace(
            _engine=object(),
            database_status_label=status,
            start_stop_button=button,
            _stop_engine=Mock(),
            _start_engine=Mock(return_value=True),
            hide=Mock(),
        )
        result = {
            "source_records": [{"en": "New Rune", "ru": "Новая руна"}],
        }
        update = {
            "changed": True,
            "added_count": 1,
            "replaced_count": 0,
            "removed_count": 0,
            "new_count": 11,
            "backup_path": "database.json.bak",
        }

        with patch("settings_window.update_database", return_value=update) as apply:
            MainWindow._apply_database_update(window, result)

        apply.assert_called_once_with(DATABASE_PATH, result["source_records"])
        window._stop_engine.assert_called_once()
        window._start_engine.assert_called_once()
        button.setText.assert_called_once_with("Стоп")
        window.hide.assert_called_once()
        self.assertIn("автоматически обновлена", status.setText.call_args.args[0])

    def test_update_failure_keeps_current_engine_running_and_shows_no_dialog(self):
        status = Mock()
        window = SimpleNamespace(
            _engine=object(),
            database_status_label=status,
            _stop_engine=Mock(),
            _start_engine=Mock(),
        )
        result = {"source_records": []}

        with patch(
            "settings_window.update_database",
            side_effect=OSError("database is read-only"),
        ):
            MainWindow._apply_database_update(window, result)

        window._stop_engine.assert_not_called()
        window._start_engine.assert_not_called()
        self.assertIn("предыдущая версия", status.setText.call_args.args[0])


if __name__ == "__main__":
    unittest.main()
