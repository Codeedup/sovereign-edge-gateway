"""Measurement alert rules: temperature, humidity, light and motion in darkness.

Threshold values are written out as literals (not read from ``app``) so that a
change to a constant in ``app.py`` makes these tests fail.
"""

import re

import pytest

import app
from conftest import (
    REPO_ROOT,
    active_keys,
    alert_rows,
    at,
    environment_payload,
    insert_light,
    insert_motion,
    read_alerts,
)


def active_alert(database_path, key):
    rows = [row for row in read_alerts(database_path, key) if row["active"] == 1]
    assert len(rows) <= 1
    return rows[0] if rows else None


# --- Temperature -----------------------------------------------------------


@pytest.mark.parametrize("temperature", [30.1, 45.0])
def test_temperature_above_30_raises_high_temperature(client, database_path, temperature):
    client.post("/sensor", json=environment_payload(temperature=temperature))

    alert = active_alert(database_path, "high_temperature")
    assert alert is not None
    assert alert["alert_type"] == "temperature"
    assert alert["severity"] == "warning"
    assert alert["device"] == "environment_node_01"
    assert alert["message"] == f"High temperature: {temperature:.1f} C exceeds 30.0 C."
    assert active_alert(database_path, "low_temperature") is None


def test_temperature_of_exactly_30_does_not_raise_high_temperature(client, database_path):
    client.post("/sensor", json=environment_payload(temperature=30.0))

    assert read_alerts(database_path, "high_temperature") == []


@pytest.mark.parametrize("temperature", [9.9, -5.0])
def test_temperature_below_10_raises_low_temperature(client, database_path, temperature):
    client.post("/sensor", json=environment_payload(temperature=temperature))

    alert = active_alert(database_path, "low_temperature")
    assert alert is not None
    assert alert["alert_type"] == "temperature"
    assert alert["severity"] == "info"
    assert alert["device"] == "environment_node_01"
    assert alert["message"] == f"Low temperature: {temperature:.1f} C below 10.0 C."
    assert active_alert(database_path, "high_temperature") is None


def test_temperature_of_exactly_10_does_not_raise_low_temperature(client, database_path):
    client.post("/sensor", json=environment_payload(temperature=10.0))

    assert read_alerts(database_path, "low_temperature") == []


def test_in_range_reading_raises_no_measurement_alert(client, database_path):
    client.post("/sensor", json=environment_payload(temperature=20.0, humidity=50.0))

    assert read_alerts(database_path) == []


@pytest.mark.parametrize(
    "key, bad, good",
    [("high_temperature", 35.0, 20.0), ("low_temperature", 5.0, 20.0)],
)
def test_temperature_alert_resolves_when_value_returns_to_range(
    client, database_path, key, bad, good
):
    client.post("/sensor", json=environment_payload(temperature=bad))
    assert active_alert(database_path, key) is not None

    client.post("/sensor", json=environment_payload(temperature=good))

    rows = read_alerts(database_path, key)
    assert len(rows) == 1
    assert rows[0]["active"] == 0
    assert rows[0]["resolved_at"] is not None


def test_alert_shows_in_active_alert_list(client):
    client.post("/sensor", json=environment_payload(temperature=35.0))

    alerts = client.get("/alerts").json()["alerts"]

    high = [a for a in alerts if a["alert_key"] == "high_temperature"]
    assert len(high) == 1
    assert high[0]["active"] is True
    assert high[0]["acknowledged"] is False


# --- Humidity --------------------------------------------------------------


def test_humidity_above_75_raises_high_humidity(client, database_path):
    client.post("/sensor", json=environment_payload(humidity=75.1))

    alert = active_alert(database_path, "high_humidity")
    assert alert is not None
    assert alert["alert_type"] == "humidity"
    assert alert["severity"] == "warning"
    assert alert["device"] == "environment_node_01"
    assert alert["message"] == "High humidity: 75% exceeds 75%."


def test_humidity_of_exactly_75_does_not_raise_high_humidity(client, database_path):
    client.post("/sensor", json=environment_payload(humidity=75.0))

    assert read_alerts(database_path, "high_humidity") == []


def test_missing_humidity_does_not_raise_high_humidity(client, database_path):
    payload = environment_payload()
    del payload["humidity"]
    client.post("/sensor", json=payload)

    assert read_alerts(database_path, "high_humidity") == []


def test_high_humidity_resolves_when_value_returns_to_range(client, database_path):
    client.post("/sensor", json=environment_payload(humidity=90.0))
    client.post("/sensor", json=environment_payload(humidity=40.0))

    rows = read_alerts(database_path, "high_humidity")
    assert len(rows) == 1
    assert rows[0]["active"] == 0
    assert rows[0]["resolved_at"] is not None


# --- Light -----------------------------------------------------------------


def test_light_below_20_lux_raises_low_light(client, database_path):
    client.post("/light", json={"device": "sensor_node_02", "lux": 19.9})

    alert = active_alert(database_path, "low_light")
    assert alert is not None
    assert alert["alert_type"] == "light"
    assert alert["severity"] == "info"
    assert alert["device"] == "sensor_node_02"
    assert alert["message"] == "Low light: 19.9 lux below 20.0 lux."


def test_light_of_exactly_20_lux_does_not_raise_low_light(client, database_path):
    client.post("/light", json={"device": "sensor_node_02", "lux": 20.0})

    assert read_alerts(database_path, "low_light") == []


def test_low_light_resolves_when_light_returns(client, database_path):
    client.post("/light", json={"device": "sensor_node_02", "lux": 5.0})
    client.post("/light", json={"device": "sensor_node_02", "lux": 300.0})

    rows = read_alerts(database_path, "low_light")
    assert len(rows) == 1
    assert rows[0]["active"] == 0
    assert rows[0]["resolved_at"] is not None


# --- Motion in darkness (time controlled with an explicit `now`) ----------


def evaluate(connection, seconds_after_t0):
    app.evaluate_measurement_alerts(connection, now=at(seconds_after_t0))
    connection.commit()


def test_motion_in_darkness_raised_when_both_readings_are_exactly_30_seconds_old(connection):
    insert_light(connection, at_time=at(0), lux=5.0)
    insert_motion(connection, at_time=at(0), motion=True)

    evaluate(connection, 30)

    rows = alert_rows(connection, "motion_in_darkness")
    assert len(rows) == 1
    assert rows[0]["active"] == 1
    assert rows[0]["alert_type"] == "motion"
    assert rows[0]["severity"] == "critical"
    assert rows[0]["device"] == "sensor_node_02"
    assert rows[0]["message"] == "Motion detected while light is 5.0 lux."


def test_motion_in_darkness_resolves_once_readings_are_older_than_30_seconds(connection):
    insert_light(connection, at_time=at(0), lux=5.0)
    insert_motion(connection, at_time=at(0), motion=True)
    evaluate(connection, 30)

    evaluate(connection, 31)

    rows = alert_rows(connection, "motion_in_darkness")
    assert len(rows) == 1
    assert rows[0]["active"] == 0
    assert rows[0]["resolved_at"] == at(31).isoformat()


@pytest.mark.parametrize(
    "light_at, lux, motion_at, motion",
    [
        (0, 5.0, 0, False),   # no motion
        (0, 20.0, 0, True),   # light is exactly the threshold, not below it
        (0, 150.0, 0, True),  # bright
        (0, 5.0, -1, True),   # motion reading 31 s old at evaluation time
        (-1, 5.0, 0, True),   # light reading 31 s old at evaluation time
    ],
    ids=["motion-false", "lux-20", "bright", "motion-too-old", "light-too-old"],
)
def test_motion_in_darkness_not_raised(connection, light_at, lux, motion_at, motion):
    insert_light(connection, at_time=at(light_at), lux=lux)
    insert_motion(connection, at_time=at(motion_at), motion=motion)

    evaluate(connection, 30)

    assert "motion_in_darkness" not in active_keys(connection)
    assert alert_rows(connection, "motion_in_darkness") == []


def test_motion_in_darkness_not_raised_without_any_light_reading(connection):
    insert_motion(connection, at_time=at(0), motion=True)

    evaluate(connection, 0)

    assert alert_rows(connection, "motion_in_darkness") == []


def test_motion_in_darkness_uses_the_latest_motion_event(connection):
    insert_light(connection, at_time=at(0), lux=5.0)
    insert_motion(connection, at_time=at(0), motion=True)
    insert_motion(connection, at_time=at(1), motion=False)

    evaluate(connection, 2)

    assert "motion_in_darkness" not in active_keys(connection)


# --- Thresholds match the README -------------------------------------------


def test_readme_alert_triggers_match_the_code():
    readme = (REPO_ROOT / "README.md").read_text(encoding="utf-8")
    section = readme.split("### Alert Triggers", 1)[1].split("###", 1)[0]

    def documented(pattern):
        match = re.search(pattern, section)
        assert match, f"README Alert Triggers is missing: {pattern}"
        return float(match.group(1))

    assert documented(r"`node1_stale`: .*?older than (\d+) seconds") == app.NODE_1_STALE_SECONDS == 30
    assert documented(r"`node2_stale`: .*?older than (\d+) seconds") == app.NODE_2_STALE_SECONDS == 30
    assert documented(r"`high_temperature`: temperature above ([\d.]+) C") == app.HIGH_TEMPERATURE_C == 30.0
    assert documented(r"`low_temperature`: temperature below ([\d.]+) C") == app.LOW_TEMPERATURE_C == 10.0
    assert documented(r"`high_humidity`: humidity above ([\d.]+)%") == app.HIGH_HUMIDITY_PERCENT == 75.0
    assert documented(r"`low_light`: light below ([\d.]+) lux") == app.LOW_LIGHT_LUX == 20.0
    assert documented(r"`motion_in_darkness`: .*?within (\d+) seconds") == app.MOTION_DARK_WINDOW_SECONDS == 30
