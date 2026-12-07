"""Build cumulative statistics while preserving existing recorder values."""
from datetime import datetime, timezone
import math
import logging

_LOGGER = logging.getLogger(__name__)


def _timestamp(value):
    return value.timestamp() if isinstance(value, datetime) else float(value)


def build_statistics(readings, existing, data_key, *, rebuild=False):
    """Prepend against a common hour and append after the last recorded hour.

    Daily updates preserve existing statistics. A historical rebuild replaces the
    covered hours and anchors them to the last existing sum where possible.
    Neither mode invents readings for missing hours.
    """
    values = {}
    for reading in readings:
        timestamp = _timestamp(reading["start"])
        value = float(reading[data_key])
        if not math.isfinite(value) or value < 0:
            raise ValueError(f"Invalid {data_key} reading at {reading['start']}")
        if timestamp in values:
            raise ValueError(f"Duplicate reading at {reading['start']}")
        values[timestamp] = value
    if not values:
        return []

    old = {_timestamp(stat["start"]): stat["sum"] for stat in existing}
    if any(value is None or not math.isfinite(float(value)) for value in old.values()):
        raise ValueError("Existing statistics have no valid cumulative sum")
    times = sorted(values)
    if rebuild:
        return _rebuild_statistics(times, values, old)
    result = []

    if old:
        first, last = min(old), max(old)
        before = [t for t in times if t < first]
        if before:
            if first not in values:
                raise ValueError("Historical data does not overlap the first existing statistic")
            # Walk backwards from the common measurement. The value in each
            # hour is the energy consumed during that hour, so subtract the
            # later hour's value to obtain the previous cumulative sum.
            current = float(old[first])
            next_time = first
            backwards = []
            for timestamp in reversed(before):
                if next_time - timestamp != 3600:
                    raise ValueError("Missing hourly readings before the historical overlap")
                current -= values[next_time]
                backwards.append((timestamp, current))
                next_time = timestamp
            result.extend(reversed(backwards))
        current = float(old[last])
        previous = last
        after = [t for t in times if t > last]
    else:
        current = 0.0
        previous = times[0] - 3600
        after = times

    for timestamp in after:
        if timestamp - previous != 3600:
            _LOGGER.warning("Missing Enea hourly reading after %s; later readings will be retried", datetime.fromtimestamp(previous, timezone.utc))
            break
        current += values[timestamp]
        result.append((timestamp, current))
        previous = timestamp

    return _as_statistics(result)


def _rebuild_statistics(times, values, old):
    """Recalculate every imported hour, including previously recorded hours."""
    if any(b - a != 3600 for a, b in zip(times, times[1:])):
        raise ValueError("Historical data contains missing hourly readings")

    first, last = times[0], times[-1]
    if any(timestamp > last for timestamp in old):
        raise ValueError("Existing statistics extend beyond the imported history")

    prior = [timestamp for timestamp in old if timestamp < first]
    if prior:
        previous = max(prior)
        if first - previous != 3600:
            raise ValueError("Historical data does not follow the preceding statistic")
        current = float(old[previous])
    elif old:
        # Keep the latest recorded total fixed; replace any erroneous earlier
        # totals and fill gaps so future daily imports continue from this total.
        anchor = max(old)
        if anchor not in values:
            raise ValueError("Historical data does not overlap the latest existing statistic")
        anchor_index = times.index(anchor)
        current = float(old[anchor])
        backwards = [(anchor, current)]
        for index in range(anchor_index - 1, -1, -1):
            current -= values[times[index + 1]]
            backwards.append((times[index], current))
        result = list(reversed(backwards))
        current = float(old[anchor])
        for timestamp in times[anchor_index + 1:]:
            current += values[timestamp]
            result.append((timestamp, current))
        return _as_statistics(result)
    else:
        current = 0.0

    result = []
    for timestamp in times:
        current += values[timestamp]
        result.append((timestamp, current))
    return _as_statistics(result)


def _as_statistics(result):
    return [
        {"start": datetime.fromtimestamp(timestamp, timezone.utc), "sum": total, "state": total}
        for timestamp, total in result
    ]
