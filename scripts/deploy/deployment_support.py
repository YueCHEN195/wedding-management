"""Release validation and SQLite snapshots; never restores business data."""

import hashlib
import json
import re
import sqlite3
from pathlib import Path


def load_manifest(bundle):
    manifest = json.loads((bundle / "release.json").read_text(encoding="utf-8"))
    version = manifest.get("version", "")
    if not re.fullmatch(r"wedding-\d{8}-\d{6}-[a-f0-9]{8}", version):
        raise ValueError("Invalid release version")
    if manifest.get("image") != "wedding-management:" + version:
        raise ValueError("Image tag does not match release version")
    if manifest.get("platform") != "linux/amd64":
        raise ValueError("Only linux/amd64 is supported")
    if manifest.get("archive") != "image.tar":
        raise ValueError("Expected image.tar inside release folder")
    if not re.fullmatch(r"sha256:[a-f0-9]{64}", manifest.get("imageId", "")):
        raise ValueError("Invalid Docker image ID")
    if not re.fullmatch(r"[a-f0-9]{64}", manifest.get("sha256", "")):
        raise ValueError("Invalid archive checksum")
    with (bundle / "image.tar").open("rb") as stream:
        actual = hashlib.file_digest(stream, "sha256").hexdigest()
    if actual != manifest["sha256"]:
        raise ValueError("Image archive checksum mismatch; upload again")
    return manifest


def read_database(path):
    return sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True, timeout=30)


def migration_fingerprint(path):
    connection = read_database(path)
    try:
        schema = connection.execute(
            "SELECT name, sql FROM sqlite_master WHERE sql IS NOT NULL ORDER BY name"
        ).fetchall()
        migrations = []
        if any(name == "__drizzle_migrations" for name, _ in schema):
            migrations = connection.execute(
                "SELECT * FROM __drizzle_migrations ORDER BY id"
            ).fetchall()
        return hashlib.sha256(json.dumps([schema, migrations]).encode()).hexdigest()
    finally:
        connection.close()


def backup_database(source, target):
    # SQLite backup includes committed WAL contents; plain file copying does not.
    with Path(target).open("xb"):
        pass
    source_connection = read_database(source)
    destination = sqlite3.connect(target)
    try:
        source_connection.backup(destination)
        if destination.execute("PRAGMA quick_check").fetchone()[0] != "ok":
            raise RuntimeError("Backup integrity check failed")
    finally:
        destination.close()
        source_connection.close()


def write_atomic(path, content):
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(content, encoding="utf-8")
    temporary.replace(path)


BUSINESS_TABLES = (
    "checkin_submissions",
    "gifts",
    "checkins",
    "rsvps",
    "operation_logs",
    "guests",
)


def reset_business_data(path):
    """Delete one wedding's operational data while preserving accounts and migrations.

    Returns per-table row counts removed and the number of preserved accounts.
    The caller must stop the app and create a verified backup first.
    """
    path = Path(path).resolve()
    connection = sqlite3.connect(path.as_uri() + "?mode=rw", uri=True, timeout=30)
    try:
        connection.execute("PRAGMA foreign_keys = ON")
        tables = {
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            ).fetchall()
        }
        required = ("users", "__drizzle_migrations", *BUSINESS_TABLES)
        missing = [name for name in required if name not in tables]
        if missing:
            raise RuntimeError("Database is not ready for reset; missing tables: " + ", ".join(missing))
        admin_count = connection.execute(
            "SELECT count(*) FROM users WHERE role = 'admin'"
        ).fetchone()[0]
        if admin_count < 1:
            raise RuntimeError("No admin account found; refusing to clear data and lock out the console")
        removed = {
            table: connection.execute(f'SELECT count(*) FROM "{table}"').fetchone()[0]
            for table in BUSINESS_TABLES
        }
        kept_users = connection.execute("SELECT count(*) FROM users").fetchone()[0]
        with connection:
            for table in BUSINESS_TABLES:
                connection.execute(f'DELETE FROM "{table}"')
            if "sqlite_sequence" in tables:
                placeholders = ", ".join("?" for _ in BUSINESS_TABLES)
                connection.execute(
                    f"DELETE FROM sqlite_sequence WHERE name IN ({placeholders})",
                    BUSINESS_TABLES,
                )
        if connection.execute("PRAGMA quick_check").fetchone()[0] != "ok":
            raise RuntimeError("Database integrity check failed after reset")
        remaining = {
            table: connection.execute(f'SELECT count(*) FROM "{table}"').fetchone()[0]
            for table in BUSINESS_TABLES
        }
        if any(remaining.values()):
            raise RuntimeError("Business tables are not empty after reset")
        return {"removed": removed, "keptUsers": kept_users}
    finally:
        connection.close()
