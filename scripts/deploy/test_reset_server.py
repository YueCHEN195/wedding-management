"""Run with python scripts/deploy/test_reset_server.py; never touches Docker or a server."""

from contextlib import contextmanager
import importlib.util
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from deployment_support import reset_business_data

spec = importlib.util.spec_from_file_location(
    "reset_server", Path(__file__).with_name("reset-server-data.py")
)
reset_server = importlib.util.module_from_spec(spec)
spec.loader.exec_module(reset_server)


@contextmanager
def database(path):
    connection = sqlite3.connect(path)
    try:
        with connection:
            yield connection
    finally:
        connection.close()


class ResetServerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.project = Path(self.temp.name) / "project"
        (self.project / "data").mkdir(parents=True)
        (self.project / ".env").write_text("example", encoding="utf-8")
        self.db = self.project / "data/wedding.db"
        with database(self.db) as connection:
            connection.executescript(
                """
                CREATE TABLE users (id INTEGER PRIMARY KEY AUTOINCREMENT, username TEXT, role TEXT);
                CREATE TABLE __drizzle_migrations (id INTEGER PRIMARY KEY, hash TEXT);
                CREATE TABLE guests (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT);
                CREATE TABLE rsvps (id INTEGER PRIMARY KEY AUTOINCREMENT, guest_name TEXT);
                CREATE TABLE checkins (id INTEGER PRIMARY KEY AUTOINCREMENT, guest_name TEXT);
                CREATE TABLE checkin_submissions (key_hash TEXT PRIMARY KEY, checkin_id INTEGER);
                CREATE TABLE gifts (id INTEGER PRIMARY KEY AUTOINCREMENT, amount INTEGER);
                CREATE TABLE operation_logs (id INTEGER PRIMARY KEY AUTOINCREMENT, reason TEXT);
                """
            )
            connection.execute("INSERT INTO users(username, role) VALUES ('admin', 'admin')")
            connection.execute("INSERT INTO users(username, role) VALUES ('staff', 'staff')")
            connection.execute("INSERT INTO __drizzle_migrations VALUES (1, 'migration')")
            connection.execute("INSERT INTO guests(name) VALUES ('旧婚礼宾客')")
            connection.execute("INSERT INTO rsvps(guest_name) VALUES ('旧婚礼宾客')")
            connection.execute("INSERT INTO checkins(guest_name) VALUES ('旧婚礼宾客')")
            connection.execute("INSERT INTO checkin_submissions VALUES ('key', 1)")
            connection.execute("INSERT INTO gifts(amount) VALUES (60000)")
            connection.execute("INSERT INTO operation_logs(reason) VALUES ('旧婚礼记录')")

    def test_confirm_is_required_before_stopping_app(self):
        reset = reset_server.ServerReset(self.project)
        with patch.object(reset, "preflight") as preflight:
            with self.assertRaisesRegex(RuntimeError, "confirm"):
                reset.clear(confirm=False)
        preflight.assert_not_called()

    def test_success_clears_data_keeps_accounts_backs_up_and_recreates_app(self):
        reset = reset_server.ServerReset(self.project)
        with (
            patch.object(reset, "preflight"),
            patch.object(reset, "compose") as compose,
            patch.object(reset, "healthy", return_value=True),
        ):
            reset.clear(confirm=True)
        calls = [call.args for call in compose.call_args_list]
        self.assertEqual(calls[0], ("stop", "app"))
        self.assertEqual(
            calls[-1], ("up", "-d", "--no-build", "--no-deps", "--force-recreate", "app")
        )
        receipt = json.loads((self.project / "reset-state.json").read_text(encoding="utf-8"))
        backup = Path(receipt["backup"])
        self.assertTrue(backup.exists())
        self.assertEqual(receipt["keptUsers"], 2)
        self.assertEqual(receipt["removed"]["guests"], 1)
        self.assertTrue((backup.parent / "reset.json").exists())
        with database(backup) as snapshot:
            self.assertEqual(snapshot.execute("SELECT count(*) FROM guests").fetchone()[0], 1)
        with database(self.db) as connection:
            self.assertEqual(connection.execute("SELECT count(*) FROM guests").fetchone()[0], 0)
            self.assertEqual(connection.execute("SELECT count(*) FROM users").fetchone()[0], 2)

    def test_reset_failure_restarts_previous_app_and_rolls_back(self):
        reset = reset_server.ServerReset(self.project)
        with (
            patch.object(reset, "preflight"),
            patch.object(reset, "compose") as compose,
            patch.object(
                reset_server, "reset_business_data", side_effect=RuntimeError("write failed")
            ),
        ):
            with self.assertRaisesRegex(RuntimeError, "write failed"):
                reset.clear(confirm=True)
        calls = [call.args for call in compose.call_args_list]
        self.assertIn(("start", "app"), calls)
        with database(self.db) as connection:
            self.assertEqual(connection.execute("SELECT count(*) FROM guests").fetchone()[0], 1)

    def test_unhealthy_new_app_reports_backup_and_keeps_backup_receipt(self):
        reset = reset_server.ServerReset(self.project)
        with (
            patch.object(reset, "preflight"),
            patch.object(reset, "compose"),
            patch.object(reset, "healthy", return_value=False),
        ):
            with self.assertRaisesRegex(RuntimeError, "cleared but app did not become healthy"):
                reset.clear(confirm=True)
        backups = list((self.project / "backups").glob("reset-*"))
        self.assertEqual(len(backups), 1)
        self.assertTrue((backups[0] / "wedding.db").exists())
        self.assertTrue((backups[0] / "reset-failed.json").exists())

    def test_helper_refuses_missing_schema(self):
        with database(self.db) as connection:
            connection.execute("DROP TABLE gifts")
        with self.assertRaisesRegex(RuntimeError, "missing tables"):
            reset_business_data(self.db)


if __name__ == "__main__":
    unittest.main()
