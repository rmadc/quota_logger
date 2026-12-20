import contextlib
import datetime as dt
import io
import pathlib
import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock

from quota_logger import config, history, settings, task_manager
from quota_logger.database import open_database, record_sample
from quota_logger.display import date_separator, pressure_rgb
from quota_logger.models import QuotaWindow


FIVE_RESET = int(dt.datetime(2026, 11, 14, 15, tzinfo=dt.timezone.utc).timestamp())
WEEKLY_RESET = int(dt.datetime(2026, 11, 21, 10, tzinfo=dt.timezone.utc).timestamp())
DAILY_RESET = int(dt.datetime(2026, 11, 15, 10, tzinfo=dt.timezone.utc).timestamp())


class HistoryUiTests(unittest.TestCase):
    def test_history_renders_codex_and_claude_in_side_by_side_panes(self):
        with tempfile.TemporaryDirectory() as temp:
            path = pathlib.Path(temp) / "history.sqlite3"
            conn = open_database(path)
            try:
                record_sample(conn, "codex", "Codex", "2026-11-14T10:00:00Z",
                              windows=[
                                  QuotaWindow("five_hour", "5h", 12, FIVE_RESET, 18_000),
                                  QuotaWindow("weekly", "7D", 42, WEEKLY_RESET, 604_800),
                              ])
                record_sample(conn, "claude", "Claude", "2026-11-14T10:00:05Z",
                              windows=[
                                  QuotaWindow("five_hour", "5h", 20, FIVE_RESET, 18_000),
                                  QuotaWindow("weekly", "7D", 55, WEEKLY_RESET, 604_800),
                              ])
                record_sample(conn, "future_llm", "Future LLM", "2026-11-14T10:00:10Z",
                              windows=[QuotaWindow("daily", "24h", 8, DAILY_RESET, 86_400)])

                providers = history.provider_definitions(conn)
                self.assertEqual([provider[1] for provider in providers],
                                 ["codex", "claude", "future_llm"])
                codex, claude, future = providers
                self.assertEqual([window.key for window in codex[3]], ["five_hour", "weekly"])
                self.assertEqual([window.key for window in claude[3]], ["five_hour", "weekly"])
                self.assertEqual([window.key for window in future[3]], ["daily"])
                self.assertEqual(history.pane_header(codex[3])[1], 32)
                self.assertEqual(history.pane_header(codex[3])[0],
                                 "Time    5h   7D   5h ETA  7D ETA")
                codex_sample = history.fetch_samples(conn, provider_id=codex[0])[0]
                claude_sample = history.fetch_samples(conn, provider_id=claude[0])[0]
                left = history.pane_row(conn, codex_sample, codex[3], False)
                right = history.pane_row(conn, claude_sample, claude[3], False)
                paired = history._paired(left, right, [32, 32])
                self.assertIn(" | ", paired)
                self.assertIn("12%", paired)
                self.assertIn("20%", paired)
                self.assertEqual(len(left), 32)
                self.assertNotIn("Provider", history.pane_header(codex[3])[0])
            finally:
                conn.close()

    def test_alignment_preserves_both_panes_with_different_line_counts(self):
        rows = history._aligned_rows(
            [["old-left", "mid-left", "new-left"], ["new-right"]], [12, 12])
        self.assertEqual(len(rows), 3)
        self.assertIn("old-left", rows[0])
        self.assertIn("mid-left", rows[1])
        self.assertIn("new-left", rows[2])
        self.assertIn("new-right", rows[2])
        self.assertTrue(all(" | " in row and row.strip() for row in rows))

    def test_follow_redraws_only_latest_changes_from_both_providers(self):
        with tempfile.TemporaryDirectory() as temp:
            path = pathlib.Path(temp) / "history.sqlite3"
            conn = open_database(path)
            def add(provider, minute, value):
                record_sample(conn, provider, provider.title(),
                              f"2026-11-14T10:{minute:02d}:00Z",
                              windows=[QuotaWindow("five_hour", "5h", value, FIVE_RESET, 18_000)])
            try:
                for provider in ("codex", "claude"):
                    add(provider, 0, 0)
                    add(provider, 1, 1)
                updates = iter([(p, n, n) for p in ("codex", "claude")
                                for n in range(2, 6)])
                rendered = []
                def advance(_seconds):
                    try:
                        add(*next(updates))
                    except StopIteration:
                        raise KeyboardInterrupt
                def capture(_database_line, _providers, panes, widths):
                    rendered.append(history._aligned_rows(panes, widths))
                with mock.patch.object(history.time, "sleep", side_effect=advance), \
                     mock.patch.object(history, "_redraw_paired", side_effect=capture), \
                     contextlib.redirect_stdout(io.StringIO()):
                    self.assertEqual(history.main(["--db", str(path), "--count", "2", "--follow"]), 0)
                uneven = rendered[3]
                self.assertTrue(any(history.local_time("2026-11-14T10:04:00Z") in row for row in uneven))
                self.assertTrue(any(history.local_time("2026-11-14T10:05:00Z") in row for row in uneven))
                self.assertFalse(any(history.local_time("2026-11-14T10:00:00Z") in row.split(" | ")[0]
                                     for row in uneven))
                self.assertTrue(all(" | " in row for row in rendered[-1]))
            finally:
                conn.close()

    def test_history_settings_default_save_and_validate(self):
        with tempfile.TemporaryDirectory() as temp:
            path = pathlib.Path(temp) / "settings.json"
            self.assertEqual(settings.history_count(path), 100)
            settings.save_history_count(45, path)
            self.assertEqual(settings.history_count(path), 45)
            with self.assertRaises(ValueError):
                settings.save_history_count(0, path)
            path.write_text("invalid", encoding="utf-8")
            self.assertEqual(settings.history_count(path), 100)

    def test_saved_history_count_and_explicit_override(self):
        with tempfile.TemporaryDirectory() as temp:
            path = pathlib.Path(temp) / "history.sqlite3"
            conn = open_database(path)
            try:
                record_sample(conn, "codex", "Codex", "2026-11-14T10:00:00Z",
                              windows=[QuotaWindow("five_hour", "5h", 1, FIVE_RESET, 18_000)])
            finally:
                conn.close()
            with mock.patch.object(settings, "history_count", return_value=42), \
                 mock.patch.object(history, "recent_provider_samples",
                                   wraps=history.recent_provider_samples) as recent, \
                 contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(history.main(["--db", str(path)]), 0)
                self.assertEqual(recent.call_args.args[2], 42)
                self.assertEqual(history.main(["--db", str(path), "--count", "7"]), 0)
                self.assertEqual(recent.call_args.args[2], 7)

    def test_redraw_clears_scrollback_for_terminal(self):
        stream = io.StringIO()
        with mock.patch.object(stream, "isatty", return_value=True), \
             contextlib.redirect_stdout(stream), \
             mock.patch.object(history, "print_paired"):
            history._redraw_paired("Database", [], [], [])
        self.assertTrue(stream.getvalue().startswith("\x1b[3J\x1b[2J\x1b[HDatabase"))

    def test_errors_are_hidden_by_default_and_can_be_included(self):
        with tempfile.TemporaryDirectory() as temp:
            conn = open_database(pathlib.Path(temp) / "history.sqlite3")
            try:
                record_sample(conn, "codex", "Codex", "2026-11-14T10:00:00Z",
                              error="fixture request failed")
                record_sample(conn, "claude", "Claude", "2026-11-14T10:01:00Z",
                              windows=[QuotaWindow("five_hour", "5h", 0, None, 18_000)])
                self.assertEqual(len(history.fetch_samples(conn, limit=10)), 1)
                visible = history.fetch_samples(conn, limit=10, include_errors=True)
                self.assertEqual(len(visible), 2)
                self.assertFalse(visible[0].ok)
                self.assertTrue(visible[1].ok)
            finally:
                conn.close()

    def test_codex_neutral_band_and_day_legend(self):
        self.assertEqual(pressure_rgb(0.9), (255, 255, 255))
        self.assertEqual(pressure_rgb(1.1), (255, 255, 255))
        legend = date_separator("2026-11-15", 48, False)
        self.assertIn("0.5x", legend)
        self.assertIn("◆ 15/11/26 ◆", legend)
        self.assertIn("1.5x", legend)


class ConfigAndTaskUiTests(unittest.TestCase):
    def test_config_saves_one_history_limit(self):
        with tempfile.TemporaryDirectory() as temp:
            path = pathlib.Path(temp) / "settings.json"
            with mock.patch.object(settings, "SETTINGS_FILE", path), \
                 mock.patch.object(config.task_manager, "status", return_value="Running"), \
                 mock.patch("builtins.input", side_effect=["h", "42", "q"]), \
                 contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(config.app_main(["--db", str(path.parent / "missing.db")]), 0)
                self.assertEqual(settings.history_count(), 42)

    def test_config_status_reads_latest_sample_per_provider(self):
        with tempfile.TemporaryDirectory() as temp:
            path = pathlib.Path(temp) / "history.sqlite3"
            conn = open_database(path)
            try:
                record_sample(conn, "codex", "Codex", "2026-11-14T10:00:00Z",
                              windows=[QuotaWindow("five_hour", "5h", 14, None, 18_000)])
            finally:
                conn.close()
            statuses = config.provider_statuses(path)
            indexed = {row[0]: row for row in statuses}
            self.assertIsNotNone(indexed["codex"][2])
            self.assertTrue(indexed["codex"][3])
            self.assertIsNone(indexed["claude"][2])

    def test_config_dashboard_uses_mocked_task_status(self):
        with tempfile.TemporaryDirectory() as temp:
            path = pathlib.Path(temp) / "history.sqlite3"
            conn = open_database(path)
            conn.close()
            output = io.StringIO()
            with mock.patch.object(config.task_manager, "status", return_value="Running"), \
                 contextlib.redirect_stdout(output):
                state = config.show_status(path)
            self.assertEqual(state, "Running")
            self.assertIn("Background logger task: Running", output.getvalue())
            self.assertIn("waiting for first sample", output.getvalue())

    def test_task_status_calls_are_mocked_and_read_only_by_design(self):
        mocked = SimpleNamespace(returncode=0, stdout="MISSING", stderr="")
        with mock.patch.object(task_manager.subprocess, "run", return_value=mocked) as run:
            self.assertEqual(task_manager.status(), "MISSING")
        self.assertEqual(run.call_count, 1)
        self.assertIn("Get-ScheduledTask", run.call_args.args[0][-1])

    def test_task_registration_can_be_verified_without_power_shell_execution(self):
        mocked = SimpleNamespace(returncode=0, stdout="", stderr="")
        with tempfile.TemporaryDirectory() as temp:
            database = pathlib.Path(temp) / "new" / "quota.sqlite3"
            with mock.patch.object(task_manager, "_collector_command",
                                   return_value=("fake-collector.exe", "--quiet", temp)), \
                 mock.patch.object(task_manager.subprocess, "run", return_value=mocked) as run:
                task_manager.register(database)
            self.assertTrue(database.parent.is_dir())
            self.assertIn("Register-ScheduledTask", run.call_args.args[0][-1])
            self.assertEqual(run.call_args.kwargs["env"]["QUOTA_LOGGER_COLLECTOR"],
                             "fake-collector.exe")


if __name__ == "__main__":
    unittest.main()
