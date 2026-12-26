from udirna.fuel_study import analogue_prediction


def test_weather_analogues_require_independent_sessions_and_bound_adjustment():
    case = {"weather": {"location_id": 1, "wind_speed_10m": 10},
            "ambient_c": 6, "minimum_c": 65, "baseline_min": 10}
    history = [{"case": case, "session_id": "same", "actual_min": 2}] * 20
    assert analogue_prediction(case, history) == (None, 1)
    history = [{"case": case, "session_id": str(index), "actual_min": 2} for index in range(6)]
    assert analogue_prediction(case, history) == (8, 6)
    assert analogue_prediction(case | {"weather": {"location_id": 2, "wind_speed_10m": 10}}, history) == (None, 0)


def test_catalog_analogues_prefer_stable_id_and_accept_legacy_name():
    case = {"weather": {"location_id": 1, "wind_speed_10m": 10}, "ambient_c": 6,
            "minimum_c": 65, "baseline_min": 10, "product": "Vepřový bok", "product_id": "pork-belly"}
    renamed = case | {"product": "Bůček"}
    different = case | {"product_id": "other-cut"}
    legacy = {key: value for key, value in case.items() if key != "product_id"}
    history = [{"case": record, "session_id": str(index), "actual_min": 8}
               for index, record in enumerate([renamed, different, legacy])]
    assert analogue_prediction(case, history) == (None, 2)


def test_refuel_censors_forecast_and_threshold_creates_result(rig):
    rig.engine.time_quality = lambda: "trusted"
    session = rig.warm()
    rig.db.set_weather_location({"name": "Zkouška", "latitude": 50.12, "longitude": 17.38})
    place = rig.db.weather_location()
    epoch = int(rig.clock.epoch())
    rig.db.save_weather(place["id"], {"observed_utc": epoch, "fetched_utc": epoch,
                                      "wind_speed_10m": 3.0})
    for i in range(61):
        rig.tick(chamber=80 - 0.13 * i, ambient=6)
    case = rig.engine.fuel_case
    assert case and case["weather"]["location_id"] == place["id"]
    rig.engine.mutate("test-first-action", "intervention", lambda: rig.engine.intervene(session, "refuel"))
    events = rig.db.events(session)
    assert any(item["event"] == "intervention" and item["context"]["forecast_id"] == case["id"] for item in events)
    assert any(item["event"] == "fuel_forecast_censored" and item["reason"] == "intervention" for item in events)
    assert rig.engine.fuel_case is None

    for _ in range(64):
        rig.tick(chamber=80, ambient=6)
    for i in range(120):
        rig.tick(chamber=80 - 0.13 * i, ambient=6)
    rig.engine.mutate("test-finish-action", "finish", lambda: rig.engine.finish(session))
    result = rig.db.fuel_results("another")
    assert result and result[0]["actual_min"] > 0
    assert result[0]["case"]["id"] != case["id"]


def test_product_metadata_and_distinct_refuels_within_protection(rig):
    rig.tick()
    batch = {"product": "Vepřový bok", "mass_kg": 1.5, "note": "Zkušební dávka"}
    session = rig.engine.mutate("test-batch", "start", lambda: rig.engine.start(batch))
    for delay in (0, 0, 20):
        rig.clock.step(delay)
        key = f"test-refuel-{delay}-{rig.db.last_event_sequence(session['id'])}"
        rig.engine.mutate(key, "refuel", lambda: rig.engine.intervene(session["id"], "refuel"))
    assert rig.db.session(session["id"])["batch"] == batch
    events = [item for item in rig.db.events(session["id"]) if item["event"] == "intervention"]
    assert len(events) == 2
    assert rig.engine.session["protection_until"] == rig.clock.monotonic() + rig.settings.intervention_s
