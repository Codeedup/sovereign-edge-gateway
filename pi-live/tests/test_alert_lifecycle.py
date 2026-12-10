"""Alert lifecycle: acknowledgement, de-duplication and idempotent start-up."""

import sqlite3

import app
from conftest import (
    alert_rows,
    at,
    count_rows,
    environment_payload,
    insert_sensor,
    read_alerts,
)


def raise_high_temperature(client, database_path):
    client.post("/sensor", json=environment_payload(temperature=35.0))
    [row] = read_alerts(database_path, "high_temperature")
    return row["id"]


# --- Acknowledge -----------------------------------------------------------


def test_acknowledge_sets_acknowledged_and_leaves_alert_active(client, database_path):
    alert_id = raise_high_temperature(client, database_path)

    response = client.post(f"/alerts/{alert_id}/acknowledge")

    assert response.status_code == 200
    assert response.json() == {"status": "acknowledged", "alert_id": alert_id}
    [row] = read_alerts(database_path, "high_temperature")
    assert row["id"] == alert_id
    assert row["acknowledged"] == 1
    assert row["active"] == 1
    assert row["resolved_at"] is None


def test_acknowledged_alert_is_still_listed_as_active(client, database_path):
    alert_id = raise_high_temperature(client, database_path)
    client.post(f"/alerts/{alert_id}/acknowledge")

    alerts = client.get("/alerts").json()["alerts"]

    [listed] = [a for a in alerts if a["id"] == alert_id]
    assert listed["active"] is True
    assert listed["acknowledged"] is True


def test_acknowledging_unknown_alert_returns_404_and_changes_nothing(client, database_path):
    alert_id = raise_high_temperature(client, database_path)
    before = read_alerts(database_path)

    response = client.post(f"/alerts/{alert_id + 999}/acknowledge")

    assert response.status_code == 404
    assert response.json() == {"detail": "Alert not found"}
    assert read_alerts(database_path) == before


def test_acknowledged_alert_still_resolves_when_condition_clears(client, database_path):
    alert_id = raise_high_temperature(client, database_path)
    client.post(f"/alerts/{alert_id}/acknowledge")

    client.post("/sensor", json=environment_payload(temperature=20.0))

    [row] = read_alerts(database_path, "high_temperature")
    assert row["active"] == 0
    assert row["resolved_at"] is not None
    assert row["acknowledged"] == 1


# --- No duplicate alerts ---------------------------------------------------


def test_repeated_condition_updates_the_one_active_alert(client, database_path):
    alert_id = raise_high_temperature(client, database_path)

    client.post("/sensor", json=environment_payload(temperature=36.0))
    client.post("/sensor", json=environment_payload(temperature=37.0))

    rows = read_alerts(database_path, "high_temperature")
    assert len(rows) == 1
    assert rows[0]["id"] == alert_id
    assert rows[0]["active"] == 1
    assert rows[0]["message"] == "High temperature: 37.0 C exceeds 30.0 C."


def test_repeated_stale_evaluation_keeps_one_row_and_refreshes_updated_at(connection):
    for seconds in (0, 5, 10):
        app.evaluate_stale_alerts(connection, now=at(seconds))
    connection.commit()

    [row] = alert_rows(connection, "node1_stale")
    assert row["active"] == 1
    assert row["created_at"] == at(0).isoformat()
    assert row["updated_at"] == at(10).isoformat()


def test_condition_returning_after_resolution_opens_a_new_alert(client, database_path):
    first_id = raise_high_temperature(client, database_path)
    client.post("/sensor", json=environment_payload(temperature=20.0))

    client.post("/sensor", json=environment_payload(temperature=35.0))

    rows = read_alerts(database_path, "high_temperature")
    assert [row["id"] for row in rows][0] == first_id
    assert [row["active"] for row in rows] == [0, 1]


# --- Idempotent start-up ---------------------------------------------------


def test_initialise_database_again_keeps_existing_rows(client, database_path, connection):
    """Re-running schema set-up on a populated database loses nothing.

    This is what happens at module import on every service start. It is not a
    reboot test: power-cycle recovery is still checked manually on the Pi.
    """
    client.post("/sensor", json=environment_payload(temperature=35.0))
    client.post("/motion", json={"device": "sensor_node_02", "motion": True})
    client.post("/light", json={"device": "sensor_node_02", "lux": 5.0})
    insert_sensor(connection, at_time=at(0))
    tables = ("sensor_readings", "motion_events", "light_readings", "alerts")
    before = {table: count_rows(database_path, table) for table in tables}
    alerts_before = read_alerts(database_path)
    assert all(before.values())

    app.initialise_database()
    app.initialise_database()

    assert {table: count_rows(database_path, table) for table in tables} == before
    assert read_alerts(database_path) == alerts_before


def test_initialise_database_adds_humidity_column_to_an_older_database(
    tmp_path, monkeypatch
):
    """A database created before humidity existed is upgraded in place."""
    old_path = tmp_path / "pre-humidity.db"
    con = sqlite3.connect(old_path)
    con.execute(
        "CREATE TABLE sensor_readings (id INTEGER PRIMARY KEY AUTOINCREMENT,"
        " device TEXT NOT NULL, temperature REAL NOT NULL,"
        " pressure REAL NOT NULL, received_at TEXT NOT NULL)"
    )
    con.execute(
        "INSERT INTO sensor_readings (device, temperature, pressure, received_at)"
        " VALUES ('environment_node_01', 21.5, 1012.0, ?)",
        (at(0).isoformat(),),
    )
    con.commit()
    con.close()
    monkeypatch.setattr(app, "DATABASE_PATH", old_path)

    app.initialise_database()

    con = sqlite3.connect(old_path)
    try:
        columns = {row[1] for row in con.execute("PRAGMA table_info(sensor_readings)")}
        rows = con.execute(
            "SELECT temperature, pressure, humidity FROM sensor_readings"
        ).fetchall()
    finally:
        con.close()
    assert "humidity" in columns
    assert rows == [(21.5, 1012.0, None)]
