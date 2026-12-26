"""Archive model-based local conditions without depending on the phone."""
import asyncio
import csv
import io
import json
import logging
import math
import sqlite3
from datetime import datetime, timezone
from typing import Annotated
from urllib.parse import urlencode
from urllib.request import HTTPRedirectHandler, build_opener

from pydantic import Field, StringConstraints

from .models import StrictModel

SOURCE = "Open-Meteo"
FIELDS = ("temperature_2m", "relative_humidity_2m", "wind_speed_10m",
          "wind_direction_10m", "precipitation", "surface_pressure")
LOG = logging.getLogger(__name__)


class WeatherLocation(StrictModel):
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
    latitude: float = Field(ge=-90, le=90, allow_inf_nan=False)
    longitude: float = Field(ge=-180, le=180, allow_inf_nan=False)


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def read_weather(place, api_key: str | None = None):
    endpoint = "customer-api.open-meteo.com" if api_key else "api.open-meteo.com"
    parameters = {
        "latitude": place["latitude"], "longitude": place["longitude"], "current": ",".join(FIELDS),
        "timeformat": "unixtime", "timezone": "GMT", "wind_speed_unit": "kmh",
    }
    if api_key:
        parameters["apikey"] = api_key
    query = urlencode(parameters)
    with build_opener(NoRedirect()).open(f"https://{endpoint}/v1/forecast?{query}", timeout=8) as response:
        payload = response.read(65537)
    if len(payload) > 65536:
        raise ValueError("Weather response is too large")
    result = json.loads(payload)["current"]
    observed = result["time"]
    fetched = int(datetime.now(timezone.utc).timestamp())
    if type(observed) is not int or not fetched - 5400 <= observed <= fetched + 900:
        raise ValueError("Weather response time is outside the expected window")
    values = {}
    for key in FIELDS:
        value = result.get(key)
        values[key] = value if type(value) in (float, int) and math.isfinite(value) else None
    if all(value is None for value in values.values()):
        raise ValueError("Weather response has no model values")
    return {"observed_utc": observed, "fetched_utc": fetched, **values}


async def collect_weather(engine, stop, api_key: str | None = None):
    """Retry independently of the sensor loop and ignore results for a changed location."""
    last_location = None
    due = 0.0
    while not stop.is_set():
        loop = asyncio.get_running_loop()
        with engine.lock:
            place = engine.store.weather_location()
            recording = not (engine.recording_paused or engine.persistence_error)
        if place and recording and (place["id"] != last_location or loop.time() >= due):
            last_location = place["id"]
            due = loop.time() + 120
            try:
                sample = await asyncio.to_thread(read_weather, place, api_key)
                with engine.lock:
                    current = engine.store.weather_location()
                    if (current and current["id"] == place["id"] and
                            not engine.recording_paused and not engine.persistence_error):
                        engine.store.save_weather(place["id"], sample)
                due = loop.time() + 900
            except (OSError, ValueError, TypeError, KeyError, sqlite3.Error):
                LOG.info("Modelové počasí je dočasně nedostupné.")
        try:
            await asyncio.wait_for(stop.wait(), timeout=10)
        except TimeoutError:
            pass


def render_csv(rows):
    output = io.StringIO(newline="")
    writer = csv.writer(output)
    writer.writerow(("location", "latitude", "longitude", "source", "observed_utc", "fetched_utc", *FIELDS))
    for place, sample in rows:
        timestamps = [datetime.fromtimestamp(sample[key], timezone.utc).isoformat()
                      for key in ("observed_utc", "fetched_utc")]
        name = place["name"]
        if name.startswith(("=", "+", "-", "@")):
            name = "'" + name
        writer.writerow((name, place["latitude"], place["longitude"], SOURCE, *timestamps,
                         *(sample[key] for key in FIELDS)))
    return output.getvalue()
