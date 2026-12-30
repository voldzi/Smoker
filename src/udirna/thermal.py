from math import isfinite

def _valid(value):
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and isfinite(value)
    )

def _round(value):
    if value is None or not isfinite(value):
        return None
    result = round(value, 2)
    return 0.0 if result == 0 else result

def _validate(begin, end, lower, upper, gap_s):
    if not all(_valid(v) for v in (begin, end, lower, upper, gap_s)):
        raise ValueError("All parameters must be finite numbers")
    if end < begin:
        raise ValueError("End must not precede begin")
    if lower > upper:
        raise ValueError("Lower must not exceed upper")
    if gap_s <= 0:
        raise ValueError("gap_s must be positive")

def _samples(points):
    """Require chronological order; the last duplicate timestamp wins."""
    pending = None
    last_time = None

    for t, value in points:
        if not _valid(t):
            if pending is not None:
                yield pending
                pending = None
            yield None
            continue

        if last_time is not None and t < last_time:
            raise ValueError("Points must be in chronological order")

        if pending is not None and t != pending[0]:
            yield pending

        pending = (t, value if _valid(value) else None)
        last_time = t

    if pending is not None:
        yield pending

def _segments(points, begin, end, gap_s):
    """Yield clipped, nonoverlapping valid linear segments."""
    previous = None

    for sample in _samples(points):
        if sample is None or sample[1] is None:
            previous = None
            continue

        t1, y1 = sample

        if previous is not None:
            t0, y0 = previous
            dt = t1 - t0

            if 0 < dt <= gap_s and t1 > begin and t0 < end:
                a = max(t0, begin)
                b = min(t1, end)

                if b > a:
                    ya = y0 if a == t0 else y0 + (y1 - y0) * ((a - t0) / dt)
                    yb = y1 if b == t1 else y0 + (y1 - y0) * ((b - t0) / dt)
                    yield a, b, ya, yb

        previous = sample

def _crossing(a, b, ya, yb, level):
    if ya == level:
        return a
    if yb == level:
        return b
    return a + (b - a) * ((level - ya) / (yb - ya))

def _parts(a, b, ya, yb, lower, upper):
    """Split a linear segment exactly at band crossings."""
    cuts = [(a, ya)]

    if ya != yb:
        levels = (lower, upper) if ya < yb else (upper, lower)
        for level in levels:
            if min(ya, yb) < level < max(ya, yb):
                if cuts[-1][1] != level:
                    cuts.append((_crossing(a, b, ya, yb, level), level))

    cuts.append((b, yb))

    for (s, x), (e, y) in zip(cuts, cuts[1:]):
        if e <= s:
            continue

        mid = (x + y) / 2
        if mid < lower:
            state = -1
        elif mid > upper:
            state = 1
        else:
            state = 0

        yield s, e, x, y, state

def metrics(points, begin, end, lower, upper, gap_s):
    """
    Integrate valid piecewise-linear observations over [begin, end].

    Band limits are inclusive. Degree-minutes measure total excursion
    beyond either band limit. Peak overage is relative to the upper
    limit. Missing intervals interrupt outside runs. Percent within
    uses observed time; coverage uses the full monitoring duration.

    Points must be chronological. No extrapolation is performed.
    """
    _validate(begin, end, lower, upper, gap_s)

    duration = end - begin
    within = below = above = 0.0
    degree_seconds = 0.0
    peak = None
    longest = 0.0
    outside_start = None
    previous_end = None
    previous_state = None

    for a, b, ya, yb in _segments(points, begin, end, gap_s):
        if previous_end != a:
            outside_start = None
            previous_state = None

        segment_peak = max(0.0, ya - upper, yb - upper)
        peak = segment_peak if peak is None else max(peak, segment_peak)

        for s, e, x, y, state in _parts(a, b, ya, yb, lower, upper):
            dt = e - s

            if state == 0:
                within += dt
                outside_start = None
            else:
                if state < 0:
                    below += dt
                    excursion_x = max(0.0, lower - x)
                    excursion_y = max(0.0, lower - y)
                else:
                    above += dt
                    excursion_x = max(0.0, x - upper)
                    excursion_y = max(0.0, y - upper)

                degree_seconds += dt * (excursion_x + excursion_y) / 2

                if outside_start is None or previous_state != state:
                    outside_start = s

                longest = max(longest, e - outside_start)

            previous_state = state

        previous_end = b

    observed = min(duration, within + below + above)
    missing = max(0.0, duration - observed)

    return {
        "observed_s": _round(observed),
        "missing_s": _round(missing),
        "within_s": _round(within),
        "below_s": _round(below),
        "above_s": _round(above),
        "degree_minutes": _round(degree_seconds / 60) if observed else None,
        "peak_over_c": _round(peak),
        "longest_outside_s": _round(longest) if observed else None,
        "coverage_pct": _round(100 * observed / duration) if duration else None,
        "within_pct": _round(min(100.0, 100 * within / observed))
        if observed else None,
    }

def _at_or_below(a, b, ya, yb, level):
    """First observed time at or below a level."""
    if ya <= level:
        return a
    if yb <= level:
        return _crossing(a, b, ya, yb, level)
    return None

def _at_or_above(a, b, ya, yb, level):
    """First observed time at or above a level."""
    if ya >= level:
        return a
    if yb >= level:
        return _crossing(a, b, ya, yb, level)
    return None

def _above_interval(a, b, ya, yb, level):
    """Closed portion of a segment at or above a level."""
    if ya >= level and yb >= level:
        return a, b
    if ya < level and yb < level:
        return None
    crossing = _crossing(a, b, ya, yb, level)
    return (crossing, b) if ya < level else (a, crossing)

def _band_interval(a, b, ya, yb, lower, upper):
    """Closed portion of a segment inside the inclusive band."""
    if max(ya, yb) < lower or min(ya, yb) > upper:
        return None

    if ya == yb:
        return a, b

    start, finish = a, b

    if ya < lower:
        start = _crossing(a, b, ya, yb, lower)
    elif ya > upper:
        start = _crossing(a, b, ya, yb, upper)

    if yb < lower:
        finish = _crossing(a, b, ya, yb, lower)
    elif yb > upper:
        finish = _crossing(a, b, ya, yb, upper)

    return start, finish

def _sustained(interval, run_start, run_end, seconds=60):
    """Track contiguous qualifying time and report its onset."""
    if interval is None:
        return None, None, None

    start, finish = interval

    if run_start is None or run_end != start:
        run_start = start

    if finish - run_start >= seconds:
        return run_start, finish, run_start

    return run_start, finish, None

def effect(points, when, stop, lower, upper, goal, gap_s):
    """
    Measure a refuelling intervention over [when, min(stop, when + 900)].

    All reported times are seconds relative to when. The initial
    temperature must be observed or validly interpolated at when.
    The nadir is the earliest observed minimum.

    rise_s: onset of a continuous 60-second rise of at least 0.5 C
            above the nadir, following the nadir.
    return_s: first recovery to initial temperature after a drop.
    band_s: onset of the first continuous 60-second in-band interval,
            or zero if the complete window is always in band.
    goal_s: first sustained temperature at or above goal after the nadir.
    overshoot_c: maximum observed excursion above upper limit.

    mixed indicates truncation by stop. incomplete indicates missing
    coverage within the evaluated window. Missing intervals never
    count toward sustained conditions. Results are based only on
    observed segments; unavailable measurements are None.

    Points must be a chronological, reiterable sequence.
    """
    _validate(when, stop, lower, upper, gap_s)

    if not _valid(goal):
        raise ValueError("goal must be a finite number")

    end = min(stop, when + 900)
    mixed = stop < when + 900

    initial = None
    nadir = None
    bottom = None
    goal_time = goal_start = goal_end = None
    high = upper
    band_time = None
    band_start = None
    band_end = None
    always_in_band = True
    cursor = when
    incomplete = end <= when

    for a, b, ya, yb in _segments(points, when, end, gap_s):
        if a != cursor:
            incomplete = True

        if a == when:
            initial = ya

        if nadir is None or ya < nadir:
            nadir, bottom = ya, a

        if yb < nadir:
            nadir, bottom = yb, b

        high = max(high, ya, yb)

        if min(ya, yb) < lower or max(ya, yb) > upper:
            always_in_band = False

        if band_time is None and not always_in_band:
            interval = _band_interval(a, b, ya, yb, lower, upper)
            band_start, band_end, band_time = _sustained(
                interval, band_start, band_end
            )

        cursor = b

    if cursor != end or nadir is None:
        incomplete = True

    if always_in_band and not incomplete:
        band_time = when

    drop = None
    overshoot = None
    rise_time = None
    return_time = return_start = return_end = None
    rise_start = None
    rise_end = None

    if nadir is not None:
        overshoot = max(0.0, high - upper)

        if initial is not None:
            drop = max(0.0, initial - nadir)

        for a, b, ya, yb in _segments(points, bottom, end, gap_s):
            if goal_time is None:
                goal_start, goal_end, goal_time = _sustained(
                    _above_interval(a, b, ya, yb, goal), goal_start, goal_end)
            if rise_time is None:
                interval = _above_interval(a, b, ya, yb, nadir + 0.5)
                rise_start, rise_end, rise_time = _sustained(
                    interval, rise_start, rise_end
                )

            if return_time is None and drop is not None and drop > 0:
                return_start, return_end, return_time = _sustained(
                    _above_interval(a, b, ya, yb, initial), return_start, return_end)

    def relative(t):
        return _round(t - when) if t is not None else None

    return {
        "drop_c": _round(drop),
        "bottom_s": relative(bottom),
        "rise_s": relative(rise_time),
        "return_s": relative(return_time),
        "band_s": relative(band_time),
        "goal_s": relative(goal_time),
        "overshoot_c": _round(overshoot),
        "always_in_band": always_in_band and not incomplete and not mixed,
        "mixed": mixed,
        "incomplete": incomplete,
    }
