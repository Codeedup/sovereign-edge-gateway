"""Shared fixtures for the gateway backend tests.

Safety rules these fixtures enforce:

* ``app.py`` calls ``initialise_database()`` at import time, which would
  create ``pi-live/gateway.db``. The import below redirects that one call to
  an in-memory database, so collecting the tests never touches the real file.
* After import, ``app.DATABASE_PATH`` points at a directory that does not
  exist, so any code path that runs without the per-test fixture fails loudly
  instead of writing to the real database.
* Every test gets its own fresh SQLite file under ``tmp_path`` (a copy of an
  empty database built once by ``initialise_database()``), and a session
  check fails the run if the real ``gateway.db`` changed.

``app.py`` commits but never closes its connections, so Python can emit
``ResourceWarning: unclosed database``. That is existing app behaviour, out of
scope for this suite; do not turn warnings into errors without handling it.

No test sleeps or reads the wall clock to decide an outcome: time-based rules
are driven through ``evaluate_*_alerts(connection, now=...)`` with rows whose
``received_at`` is fixed.
"""

from datetime import datetime, timedelta, timezone
from pathlib import Path
import shutil
import sqlite3

import pytest
from starlette.testclient import TestClient


PI_LIVE_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = PI_LIVE_DIR.parent
REAL_DATABASE = PI_LIVE_DIR / "gateway.db"
UNPATCHED_DATABASE = PI_LIVE_DIR / "tests" / "no-such-dir" / "unpatched.db"

# A fixed instant used as "time zero" by the time-based tests.
T0 = datetime(2026, 1, 1, 12, 0, 0, tzinfo=timezone.utc)


def _real_database_state():
    if not REAL_DATABASE.exists():
        return None
    stat = REAL_DATABASE.stat()
    return (stat.st_size, stat.st_mtime_ns)


_REAL_DATABASE_BEFORE = _real_database_state()


def _import_app_without_touching_real_database():
    real_connect = sqlite3.connect

    def in_memory_connect(_database, *args, **kwargs):
        return real_connect(":memory:", *args, **kwargs)

    sqlite3.connect = in_memory_connect
    try:
        import app as gateway_app
    finally:
        sqlite3.connect = real_connect

    gateway_app.DATABASE_PATH = UNPATCHED_DATABASE

    if _real_database_state() != _REAL_DATABASE_BEFORE:
        raise RuntimeError(
            f"importing app.py created or modified {REAL_DATABASE}; "
            "the import guard in conftest.py no longer works"
        )
    return gateway_app


app = _import_app_without_touching_real_database()


@pytest.fixture(scope="session", autouse=True)
def real_database_untouched():
    # Note: on the Pi, a running gateway service writing to gateway.db would
    # also trip this check. Run the suite on a development machine or in CI.
    yield
    assert _real_database_state() == _REAL_DATABASE_BEFORE, (
        f"{REAL_DATABASE} was created or modified by the test run"
    )


@pytest.fixture(scope="session")
def empty_database_template(tmp_path_factory):
    """An empty database built once by the app's own initialise_database()."""
    path = (tmp_path_factory.mktemp("template") / "template.db").resolve()
    original = app.DATABASE_PATH
    app.DATABASE_PATH = path
    try:
        app.initialise_database()
    finally:
        app.DATABASE_PATH = original
    return path


@pytest.fixture(autouse=True)
def database_path(tmp_path, monkeypatch, empty_database_template):
    """Point the app at a fresh, empty database inside this test's tmp_path.

    Copying the template is equivalent to calling initialise_database() on a
    new file, but much faster on Windows, where every CREATE is a synced write.
    """
    path = (tmp_path / "test.db").resolve()

    if path.parent != tmp_path.resolve() or path == REAL_DATABASE.resolve():
        pytest.fail(f"refusing to run against {path}: not under {tmp_path}")

    shutil.copyfile(empty_database_template, path)
    monkeypatch.setattr(app, "DATABASE_PATH", path)
    assert app.DATABASE_PATH == path
    yield path


@pytest.fixture
def client(database_path):
    with TestClient(app.app) as test_client:
        yield test_client


@pytest.fixture
def connection(database_path):
    """A connection to the per-test database, for direct rule evaluation."""
    con = app.get_database_connection()
    try:
        yield con
    finally:
        con.close()


def at(seconds: float) -> datetime:
    """T0 shifted by a number of seconds."""
    return T0 + timedelta(seconds=seconds)


def insert_sensor(con, *, at_time, temperature=21.0, pressure=1013.0, humidity=50.0):
    con.execute(
        "INSERT INTO sensor_readings (device, temperature, pressure, humidity, received_at)"
        " VALUES (?, ?, ?, ?, ?)",
        (app.ENVIRONMENT_DEVICE, temperature, pressure, humidity, at_time.isoformat()),
    )
    con.commit()


def insert_light(con, *, at_time, lux):
    con.execute(
        "INSERT INTO light_readings (device, lux, received_at) VALUES (?, ?, ?)",
        (app.SENSOR_NODE_2, lux, at_time.isoformat()),
    )
    con.commit()


def insert_motion(con, *, at_time, motion):
    con.execute(
        "INSERT INTO motion_events (device, motion, received_at) VALUES (?, ?, ?)",
        (app.SENSOR_NODE_2, int(motion), at_time.isoformat()),
    )
    con.commit()


def alert_rows(con, alert_key=None):
    """All alert rows (optionally for one key), oldest first, as dicts."""
    if alert_key is None:
        rows = con.execute("SELECT * FROM alerts ORDER BY id").fetchall()
    else:
        rows = con.execute(
            "SELECT * FROM alerts WHERE alert_key = ? ORDER BY id",
            (alert_key,),
        ).fetchall()
    return [dict(row) for row in rows]


def active_keys(con):
    return {
        row["alert_key"]
        for row in con.execute("SELECT alert_key FROM alerts WHERE active = 1")
    }


def read_alerts(database_path, alert_key=None):
    """Read alert rows through a fresh connection (sees what the API committed)."""
    con = sqlite3.connect(database_path)
    con.row_factory = sqlite3.Row
    try:
        return alert_rows(con, alert_key)
    finally:
        con.close()


def count_rows(database_path, table):
    con = sqlite3.connect(database_path)
    try:
        return con.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
    finally:
        con.close()


def environment_payload(**overrides):
    payload = {
        "device": "environment_node_01",
        "temperature": 21.0,
        "pressure": 1013.0,
        "humidity": 50.0,
    }
    payload.update(overrides)
    return payload
