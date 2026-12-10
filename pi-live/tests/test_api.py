"""HTTP API behaviour: health, ingestion, read-back, validation and status."""

import pytest

from conftest import count_rows, environment_payload


def test_health_reports_ok_and_connected_database(client):
    response = client.get("/health")

    assert response.status_code == 200
    body = response.json()
    assert set(body) == {"status", "database", "timestamp"}
    assert body["status"] == "ok"
    assert body["database"] == "connected"


def test_valid_sensor_reading_is_stored_and_returned_by_latest_and_history(
    client, database_path
):
    payload = environment_payload(temperature=23.3, pressure=1020.56, humidity=48.0)

    response = client.post("/sensor", json=payload)

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "received"
    stored = body["data"]
    for field in ("device", "temperature", "pressure", "humidity"):
        assert stored[field] == payload[field]
    assert count_rows(database_path, "sensor_readings") == 1

    latest = client.get("/latest").json()["latest_reading"]
    assert latest == stored

    history = client.get("/history").json()
    assert history["count"] == 1
    assert history["readings"] == [stored]


def test_history_returns_newest_first_and_filters_by_device(client):
    client.post("/sensor", json=environment_payload(temperature=20.0))
    client.post("/sensor", json=environment_payload(device="other_node", temperature=22.0))

    history = client.get("/history").json()
    assert [r["temperature"] for r in history["readings"]] == [22.0, 20.0]

    filtered = client.get("/history", params={"device": "environment_node_01"}).json()
    assert filtered["count"] == 1
    assert filtered["readings"][0]["temperature"] == 20.0

    latest = client.get("/latest", params={"device": "environment_node_01"}).json()
    assert latest["latest_reading"]["temperature"] == 20.0


def test_latest_is_null_before_any_reading(client):
    assert client.get("/latest").json() == {"latest_reading": None}


@pytest.mark.parametrize(
    "payload",
    [
        {"device": "environment_node_01", "pressure": 1013.0, "humidity": 50.0},
        environment_payload(temperature="hot"),
        environment_payload(pressure=None),
        {"temperature": 21.0, "pressure": 1013.0},
    ],
    ids=["missing-temperature", "non-numeric-temperature", "null-pressure", "missing-device"],
)
def test_invalid_sensor_reading_is_rejected_and_not_stored(client, database_path, payload):
    response = client.post("/sensor", json=payload)

    assert response.status_code == 422
    assert count_rows(database_path, "sensor_readings") == 0
    assert client.get("/history").json()["count"] == 0


def test_humidity_is_optional_and_stored_as_null(client, database_path):
    payload = environment_payload()
    del payload["humidity"]

    response = client.post("/sensor", json=payload)

    assert response.status_code == 200
    assert response.json()["data"]["humidity"] is None
    assert client.get("/latest").json()["latest_reading"]["humidity"] is None
    assert count_rows(database_path, "sensor_readings") == 1


def test_motion_event_is_stored_and_returned(client):
    response = client.post("/motion", json={"device": "sensor_node_02", "motion": True})

    assert response.status_code == 200
    stored = response.json()["data"]
    assert stored["motion"] is True

    assert client.get("/motion/latest").json()["latest_motion"] == stored
    history = client.get("/motion/history").json()
    assert history["count"] == 1
    assert history["events"] == [stored]


def test_light_reading_is_stored_and_returned(client):
    response = client.post("/light", json={"device": "sensor_node_02", "lux": 125.5})

    assert response.status_code == 200
    stored = response.json()["data"]
    assert stored["lux"] == 125.5

    assert client.get("/light/latest").json()["latest_light"] == stored
    history = client.get("/light/history").json()
    assert history["count"] == 1
    assert history["readings"] == [stored]


def test_invalid_motion_and_light_are_rejected_and_not_stored(client, database_path):
    assert client.post("/motion", json={"device": "sensor_node_02"}).status_code == 422
    assert client.post("/light", json={"device": "sensor_node_02", "lux": "dark"}).status_code == 422

    assert count_rows(database_path, "motion_events") == 0
    assert count_rows(database_path, "light_readings") == 0


@pytest.mark.parametrize(
    "path, limit",
    [
        ("/alerts", 0),
        ("/alerts", 201),
        ("/alerts/history", 0),
        ("/alerts/history", 501),
        ("/history", 0),
        ("/history", 1001),
    ],
)
def test_out_of_range_limit_is_rejected(client, path, limit):
    response = client.get(path, params={"limit": limit})

    assert response.status_code == 422
    errors = response.json()["detail"]
    assert [error["loc"] for error in errors] == [["query", "limit"]]


# An empty database has exactly two alerts once evaluated: both stale nodes.
@pytest.mark.parametrize(
    "path, limit, expected_count",
    [("/alerts", 1, 1), ("/alerts", 200, 2), ("/alerts/history", 1, 1), ("/alerts/history", 500, 2)],
)
def test_limit_at_the_bounds_is_accepted_and_applied(client, path, limit, expected_count):
    response = client.get(path, params={"limit": limit})

    assert response.status_code == 200
    body = response.json()
    assert body["count"] == expected_count
    assert len(body["alerts"]) == expected_count


def test_inactive_alert_list_returns_resolved_alerts_only(client):
    client.post("/sensor", json=environment_payload(temperature=35.0))
    client.post("/sensor", json=environment_payload(temperature=20.0))

    resolved = client.get("/alerts", params={"active": "false"}).json()["alerts"]

    assert [a["alert_key"] for a in resolved] == ["high_temperature"]
    assert resolved[0]["active"] is False
    assert resolved[0]["resolved_at"] is not None


def test_system_status_with_no_readings_reports_empty_database_and_stale_nodes(client):
    response = client.get("/system/status")

    assert response.status_code == 200
    body = response.json()
    assert body["api"] == {"status": "online"}
    assert body["database"]["status"] == "online"
    assert body["database"]["sensor_readings"] == 0
    assert body["database"]["motion_events"] == 0
    assert body["database"]["light_readings"] == 0
    for node in ("environment_node_01", "sensor_node_02"):
        assert body["nodes"][node] == {
            "status": "stale",
            "last_seen": None,
            "age_seconds": None,
        }
    # Both stale-node alerts are raised when nothing has reported.
    assert body["database"]["alerts"] == 2
    assert "uptime_seconds" in body["gateway"]


def test_system_status_counts_rows_and_reports_last_seen(client):
    sensor = client.post("/sensor", json=environment_payload()).json()["data"]
    light = client.post("/light", json={"device": "sensor_node_02", "lux": 300.0}).json()["data"]
    client.post("/motion", json={"device": "sensor_node_02", "motion": False})

    body = client.get("/system/status").json()

    assert body["database"]["sensor_readings"] == 1
    assert body["database"]["motion_events"] == 1
    assert body["database"]["light_readings"] == 1
    assert body["nodes"]["environment_node_01"]["last_seen"] == sensor["received_at"]
    assert body["nodes"]["sensor_node_02"]["last_seen"] == light["received_at"]
