"""Measure weather-conditioned refuelling predictions alongside the operating alarm."""
from statistics import median

MAX_WEATHER_AGE_S = 45 * 60
MAX_FOLLOWUP_S = 60 * 60


def weather_context(store, epoch):
    place = store.weather_location()
    if not place:
        return None
    sample = store.latest_weather(place["id"])
    if (not sample or not 0 <= epoch - sample["observed_utc"] <= MAX_WEATHER_AGE_S
            or sample["fetched_utc"] > epoch):
        return None
    return {"location_id": place["id"], "name": place["name"], **sample}


def analogue_prediction(case, history):
    """Estimate timing bias from similar conditions in independent finished sessions."""
    weather = case["weather"]
    if not weather or weather["wind_speed_10m"] is None or case["ambient_c"] is None:
        return None, 0
    candidates = []
    for item in history:
        previous = item["case"]
        conditions = previous["weather"]
        if case.get("product_id") and previous.get("product_id"):
            same_product = case["product_id"] == previous["product_id"]
        else:
            same_product = (previous.get("product") or "").casefold() == (case.get("product") or "").casefold()
        if (not conditions or conditions["location_id"] != weather["location_id"]
                or conditions["wind_speed_10m"] is None or previous["ambient_c"] is None
                or not same_product
                or abs(previous["minimum_c"] - case["minimum_c"]) > 3):
            continue
        temperature = abs(previous["ambient_c"] - case["ambient_c"])
        wind = abs(conditions["wind_speed_10m"] - weather["wind_speed_10m"])
        timing = abs(previous["baseline_min"] - case["baseline_min"])
        if temperature > 8 or wind > 12 or timing > 10:
            continue
        candidates.append((temperature / 8 + wind / 12 + timing / 10, item))
    matches = {}
    for _, item in sorted(candidates, key=lambda match: match[0]):
        matches.setdefault(item["session_id"], item)
        if len(matches) == 12:
            break
    if len(matches) < 6:
        return None, len(matches)
    bias = median(item["actual_min"] - item["case"]["baseline_min"] for item in matches.values())
    baseline = case["baseline_min"]
    limit = min(4, baseline * 0.2)
    return round(max(0, baseline + max(-limit, min(limit, bias))), 2), len(matches)


def study_summary(results):
    """Compare only forecasts recorded before outcome, with equal weight per session."""
    errors = {}
    for item in results:
        case = item["case"]
        projected = case.get("shadow_min")
        if projected is None:
            continue
        actual = item["actual_min"]
        errors.setdefault(item["session_id"], (abs(actual - case["baseline_min"]), abs(actual - projected)))
    count = len(errors)
    if not count:
        return {"sessions": 0}
    baseline, shadow = zip(*errors.values())
    return {"sessions": count, "baseline_mae": round(sum(baseline) / count, 1),
            "shadow_mae": round(sum(shadow) / count, 1)}

def adaptive_summary(results, responses):
    """Use only paired forecasts made before the outcome, averaged within each batch first."""
    def measure(pairs):
        batches = {}
        for identifier, baseline, prediction, actual in pairs:
            batches.setdefault(identifier, []).append((abs(baseline - actual), abs(prediction - actual)))
        if not batches:
            return {"sessions": 0}
        def error(index):
            return round(sum(sum(p[index] for p in batch) / len(batch) for batch in batches.values())
                         / len(batches), 1)
        return {"sessions": len(batches), "baseline_mae": error(0), "model_mae": error(1)}

    limits = []
    for event in results:
        pair = event["case"].get("comparison")
        if pair and event["actual_min"] > pair["offset_min"]:
            limits.append((event["session_id"], pair["baseline_min"], pair["limit_min"],
                           event["actual_min"] - pair["offset_min"]))
    recoveries = [(event["session_id"], 5, event["predicted_delay_min"], event["delay_s"] / 60)
                  for event in responses if event.get("predicted_delay_min") is not None
                  and event.get("delay_s") is not None]
    return {"limit": measure(limits), "response": measure(recoveries)}
