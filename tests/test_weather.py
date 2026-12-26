from fastapi.testclient import TestClient

from udirna.weather import FIELDS
from udirna.web import password_hash, service_app


def test_weather_location_archive_and_export(rig):
    rig.engine.simulated = False
    origin = "https://192.168.18.25:8445"
    salt = "01" * 16
    client = TestClient(service_app(rig.engine, origin, None, salt, password_hash("service-test", salt), None),
                        base_url=origin, headers={"Origin": origin})
    site = {"name": "Zkušební místo", "latitude": 50.0755, "longitude": 14.4378}
    assert client.post("/weather/location", json={"location": site}).status_code == 401
    assert client.post("/login", json={"password": "service-test"}).status_code == 200
    assert client.post("/weather/location", json={"location": site | {"latitude": 99}}).status_code == 422
    assert client.post("/weather/location", json={"location": site}).status_code == 200
    place = rig.db.weather_location()
    sample = dict.fromkeys(FIELDS, 1)
    sample.update(observed_utc=1795842000, fetched_utc=1795842010)
    rig.db.save_weather(place["id"], sample)
    rig.db.save_weather(place["id"], sample)
    data = client.get("/weather/export.csv").text
    assert data.count(site["name"]) == 1
    assert "Open-Meteo" in data
    assert client.post("/weather/location", json={"location": None}).status_code == 200
    rig.reopen("new-boot")
    assert rig.db.weather_location() is None
    assert len(rig.db.weather_export()) == 1
