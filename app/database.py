import os
import sqlite3
import threading
import uuid
from datetime import datetime, timezone

DB_PATH = os.path.join(os.environ.get("DATA_DIR", "./data"), "db.sqlite")

_lock = threading.Lock()
_conn = None


def init_db():
    """Initialize the database and create tables."""
    global _conn
    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
    _conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    _conn.row_factory = sqlite3.Row
    _conn.execute("PRAGMA journal_mode=WAL")
    _conn.executescript("""
        CREATE TABLE IF NOT EXISTS maps (
            id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            original_filename TEXT NOT NULL,
            bounds_west REAL,
            bounds_south REAL,
            bounds_east REAL,
            bounds_north REAL,
            min_zoom INTEGER DEFAULT 0,
            max_zoom INTEGER DEFAULT 0,
            status TEXT DEFAULT 'processing',
            error_message TEXT,
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS settings (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS projects (
            id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
    """)

    # Migration: maps created before projects existed have no project_id column.
    columns = [r["name"] for r in _conn.execute("PRAGMA table_info(maps)")]
    if "project_id" not in columns:
        _conn.execute("ALTER TABLE maps ADD COLUMN project_id TEXT")
    _conn.commit()

    orphans = _conn.execute(
        "SELECT COUNT(*) AS n FROM maps WHERE project_id IS NULL"
    ).fetchone()["n"]
    if orphans:
        default_id = get_or_create_default_project()
        _execute(
            "UPDATE maps SET project_id=? WHERE project_id IS NULL",
            (default_id,),
            commit=True,
        )


def _execute(query, params=(), commit=False):
    with _lock:
        cursor = _conn.execute(query, params)
        if commit:
            _conn.commit()
        return cursor


DEFAULT_PROJECT_NAME = "General"


def insert_project(project_id, name, created_at):
    _execute(
        "INSERT INTO projects (id, name, created_at) VALUES (?, ?, ?)",
        (project_id, name, created_at),
        commit=True,
    )


def get_or_create_default_project():
    row = _execute(
        "SELECT id FROM projects WHERE name=? ORDER BY created_at LIMIT 1",
        (DEFAULT_PROJECT_NAME,),
    ).fetchone()
    if row:
        return row["id"]
    project_id = uuid.uuid4().hex[:8]
    insert_project(project_id, DEFAULT_PROJECT_NAME, datetime.now(timezone.utc).isoformat())
    return project_id


def get_all_projects():
    """Projects, newest first, each with its map count and a cover map (newest ready map)."""
    projects = [dict(r) for r in _execute(
        """SELECT p.*, (SELECT COUNT(*) FROM maps m WHERE m.project_id = p.id) AS map_count
           FROM projects p ORDER BY p.created_at DESC"""
    ).fetchall()]
    covers = {}
    for r in _execute(
        "SELECT * FROM maps WHERE status='ready' ORDER BY created_at DESC"
    ).fetchall():
        covers.setdefault(r["project_id"], dict(r))
    for p in projects:
        p["cover"] = covers.get(p["id"])
    return projects


def get_project(project_id):
    row = _execute("SELECT * FROM projects WHERE id=?", (project_id,)).fetchone()
    return dict(row) if row else None


def update_project_name(project_id, name):
    _execute("UPDATE projects SET name=? WHERE id=?", (name, project_id), commit=True)


def delete_project_record(project_id):
    _execute("DELETE FROM projects WHERE id=?", (project_id,), commit=True)


def get_project_maps(project_id):
    rows = _execute(
        "SELECT * FROM maps WHERE project_id=? ORDER BY created_at DESC", (project_id,)
    ).fetchall()
    return [dict(r) for r in rows]


def update_map_project(map_id, project_id):
    _execute("UPDATE maps SET project_id=? WHERE id=?", (project_id, map_id), commit=True)


def insert_map(map_id, name, filename, created_at, project_id):
    _execute(
        "INSERT INTO maps (id, name, original_filename, status, created_at, project_id) VALUES (?, ?, ?, 'processing', ?, ?)",
        (map_id, name, filename, created_at, project_id),
        commit=True,
    )


def update_map_ready(map_id, bounds, min_zoom, max_zoom):
    _execute(
        """UPDATE maps SET status='ready',
           bounds_west=?, bounds_south=?, bounds_east=?, bounds_north=?,
           min_zoom=?, max_zoom=?
           WHERE id=?""",
        (bounds["west"], bounds["south"], bounds["east"], bounds["north"],
         min_zoom, max_zoom, map_id),
        commit=True,
    )


def update_map_error(map_id, error_msg):
    _execute(
        "UPDATE maps SET status='error', error_message=? WHERE id=?",
        (error_msg, map_id),
        commit=True,
    )


def update_map_name(map_id, name):
    _execute(
        "UPDATE maps SET name=? WHERE id=?",
        (name, map_id),
        commit=True,
    )


def get_all_maps():
    rows = _execute("SELECT * FROM maps ORDER BY created_at DESC").fetchall()
    return [dict(r) for r in rows]


def get_map(map_id):
    row = _execute("SELECT * FROM maps WHERE id=?", (map_id,)).fetchone()
    return dict(row) if row else None


def delete_map_record(map_id):
    _execute("DELETE FROM maps WHERE id=?", (map_id,), commit=True)


def get_setting(key, default=None):
    row = _execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    return row["value"] if row else default


def set_setting(key, value):
    _execute(
        "INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        (key, value),
        commit=True,
    )
