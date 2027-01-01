"""Power interpolation in UTC seconds for raw readings and daily summaries."""

MAX_GAP_SECONDS = 3600
GENERATION = 'inverter_ac_power'
CONSUMPTION = 'power_consumption'
BALANCE_METRICS = (GENERATION, CONSUMPTION)


def power_intervals(previous, current, ranges):
    """Yield seconds and mean watts after clipping a linear interval to each range."""
    start, end = previous[0], current[0]
    elapsed = end - start
    bounds = ((start, end),) if ranges is None else ranges
    for lower, upper in bounds:
        left, right = max(start, lower), min(end, upper)
        if left >= right:
            continue
        midpoint = ((left - start) + (right - start)) / (2 * elapsed)
        yield right - left, [
            first + (last - first) * midpoint if first is not None and last is not None else None
            for first, last in zip(previous[1:], current[1:])
        ]
