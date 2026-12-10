"""Stale-node alerts, driven by an explicit `now` (no sleeping, no wall clock)."""

import app
from conftest import active_keys, alert_rows, at, insert_light, insert_motion, insert_sensor


def evaluate(connection, seconds_after_t0):
    app.evaluate_stale_alerts(connection, now=at(seconds_after_t0))
    connection.commit()


def test_both_nodes_stale_when_nothing_has_reported(connection):
    evaluate(connection, 0)

    assert active_keys(connection) == {"node1_stale", "node2_stale"}
    [node1] = alert_rows(connection, "node1_stale")
    [node2] = alert_rows(connection, "node2_stale")
    assert node1["device"] == "environment_node_01"
    assert node1["message"] == "No environment readings have been received."
    assert node2["device"] == "sensor_node_02"
    assert node2["message"] == "No light readings have been received from sensor node 2."
    assert node1["severity"] == node2["severity"] == "warning"
    assert node1["alert_type"] == node2["alert_type"] == "node_stale"


def test_environment_node_30_seconds_old_is_not_stale(connection):
    insert_sensor(connection, at_time=at(0))

    evaluate(connection, 30)

    assert "node1_stale" not in active_keys(connection)
    assert alert_rows(connection, "node1_stale") == []


def test_environment_node_31_seconds_old_is_stale(connection):
    insert_sensor(connection, at_time=at(0))

    evaluate(connection, 31)

    [row] = alert_rows(connection, "node1_stale")
    assert row["active"] == 1
    assert row["message"] == "Environment node stale: last reading 31 seconds ago."


def test_fresh_reading_resolves_environment_stale_alert(connection):
    evaluate(connection, 0)
    assert "node1_stale" in active_keys(connection)

    insert_sensor(connection, at_time=at(40))
    evaluate(connection, 41)

    [row] = alert_rows(connection, "node1_stale")
    assert row["active"] == 0
    assert row["resolved_at"] == at(41).isoformat()


def test_sensor_node_2_30_seconds_old_is_not_stale(connection):
    insert_light(connection, at_time=at(0), lux=200.0)

    evaluate(connection, 30)

    assert "node2_stale" not in active_keys(connection)
    assert alert_rows(connection, "node2_stale") == []


def test_sensor_node_2_31_seconds_old_is_stale(connection):
    insert_light(connection, at_time=at(0), lux=200.0)

    evaluate(connection, 31)

    [row] = alert_rows(connection, "node2_stale")
    assert row["active"] == 1
    assert row["message"] == "Sensor node 2 stale: last light reading 31 seconds ago."


def test_sensor_node_2_freshness_comes_from_light_readings_not_motion(connection):
    insert_light(connection, at_time=at(0), lux=200.0)
    insert_motion(connection, at_time=at(60), motion=True)

    evaluate(connection, 61)

    assert "node2_stale" in active_keys(connection)


def test_fresh_light_reading_resolves_node_2_stale_alert(connection):
    evaluate(connection, 0)

    insert_light(connection, at_time=at(100), lux=200.0)
    evaluate(connection, 100)

    [row] = alert_rows(connection, "node2_stale")
    assert row["active"] == 0
    assert row["resolved_at"] == at(100).isoformat()


def test_nodes_are_judged_independently(connection):
    insert_sensor(connection, at_time=at(0))

    evaluate(connection, 10)

    assert active_keys(connection) == {"node2_stale"}
