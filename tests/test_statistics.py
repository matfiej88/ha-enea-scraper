"""Tests for the pure statistics import planner (no Home Assistant required)."""
import importlib.util
from datetime import datetime, timedelta, timezone
from pathlib import Path
import unittest

spec = importlib.util.spec_from_file_location(
    "enea_statistics", Path(__file__).parents[1] / "custom_components/enea/statistics.py"
)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
build_statistics = module.build_statistics

START = datetime(2025, 1, 1, tzinfo=timezone.utc)


def reading(hour, value):
    return {"start": START + timedelta(hours=hour), "consumed": value, "returned": value * 2}


def old(hour, total):
    return {"start": (START + timedelta(hours=hour)).timestamp(), "sum": total}


class StatisticsTests(unittest.TestCase):
    def test_prepend_matches_overlap_and_preserves_existing(self):
        readings = [reading(0, 1), reading(1, 2), reading(2, 3), reading(3, 4)]
        result = build_statistics(readings, [old(2, 10), old(3, 14)], "consumed")
        self.assertEqual([row["sum"] for row in result], [5, 7])
        self.assertEqual(result[-1]["sum"] + readings[2]["consumed"], 10)
        self.assertEqual([row["sum"] for row in build_statistics(readings, [old(2, 20), old(3, 28)], "returned")], [10, 14])

    def test_append_is_idempotent_and_uses_last_sum(self):
        readings = [reading(1, 2), reading(2, 3), reading(3, 4)]
        result = build_statistics(readings, [old(1, 10)], "consumed")
        self.assertEqual([row["sum"] for row in result], [13, 17])
        self.assertEqual(build_statistics(readings, [old(1, 10), old(2, 13), old(3, 17)], "consumed"), [])

    def test_negative_historical_sums_are_allowed(self):
        result = build_statistics([reading(0, 4), reading(1, 5)], [old(1, 1)], "consumed")
        self.assertEqual(result[0]["sum"], -4)

    def test_no_overlap_or_gap_rejected(self):
        with self.assertRaises(ValueError):
            build_statistics([reading(0, 1)], [old(2, 3)], "consumed")
        with self.assertRaises(ValueError):
            build_statistics([reading(0, 1), reading(2, 3)], [old(2, 3)], "consumed")

    def test_append_stops_at_missing_hour(self):
        result = build_statistics([reading(1, 1), reading(3, 5)], [old(0, 10)], "consumed")
        self.assertEqual([row["sum"] for row in result], [11])

    def test_new_series_and_invalid_values(self):
        self.assertEqual([row["sum"] for row in build_statistics([reading(0, 2), reading(1, 3)], [], "consumed")], [2, 5])
        with self.assertRaises(ValueError):
            build_statistics([reading(0, float("nan"))], [], "consumed")
        with self.assertRaises(ValueError):
            build_statistics([reading(0, 1), reading(0, 2)], [], "consumed")

    def test_history_rebuild_repairs_existing_skips_and_daily_continues(self):
        readings = [reading(0, 1), reading(1, 2), reading(2, 3), reading(3, 4)]
        # The old 100 -> 10 jump is replaced, keeping the latest sum fixed.
        result = build_statistics(readings, [old(1, 100), old(2, 10)], "consumed", rebuild=True)
        self.assertEqual([row["sum"] for row in result], [5, 7, 10, 14])
        next_day = build_statistics([reading(3, 4), reading(4, 5)], result, "consumed")
        self.assertEqual([row["sum"] for row in next_day], [19])
        self.assertEqual(build_statistics(readings, result, "consumed", rebuild=True), result)

    def test_rebuild_uses_preceding_statistic_when_available(self):
        result = build_statistics([reading(1, 2), reading(2, 3)], [old(0, 100), old(1, 999)], "consumed", rebuild=True)
        self.assertEqual([row["sum"] for row in result], [102, 105])

    def test_rebuild_aligns_last_historical_sum_to_first_later_statistic(self):
        readings = [reading(0, 1), reading(1, 2), reading(2, 3)]
        existing = [old(1, 999), old(4, 20), old(5, 23)]
        result = build_statistics(readings, existing, "consumed", rebuild=True)
        self.assertEqual([row["sum"] for row in result], [15, 17, 20])
        self.assertEqual(result[-1]["sum"], existing[1]["sum"])
        self.assertTrue(all(row["start"].timestamp() < existing[1]["start"] for row in result))
        future = build_statistics([reading(5, 3), reading(6, 4)], existing, "consumed")
        self.assertEqual([row["sum"] for row in future], [27])

    def test_rebuild_between_existing_boundaries_only_when_they_match(self):
        result = build_statistics([reading(1, 2)], [old(0, 5), old(2, 7)], "consumed", rebuild=True)
        self.assertEqual([row["sum"] for row in result], [7])

    def test_historical_join_then_delayed_daily_data_repairs_boundary(self):
        historic = [reading(0, 1), reading(1, 2), reading(2, 3)]
        existing = [old(4, 20)]
        imported = build_statistics(historic, existing, "consumed", rebuild=True)
        self.assertEqual(imported[-1]["sum"], 20)
        # Enea later supplies the previously unavailable hours 3 and 4.
        daily = [reading(3, 1), reading(4, 2), reading(5, 3)]
        updated = build_statistics(daily, [*imported, *existing], "consumed", rebuild=True)
        self.assertEqual([row["sum"] for row in updated], [21, 23, 26])
        self.assertEqual(updated[0]["sum"] - imported[-1]["sum"], 1)

    def test_daily_rebuild_replaces_old_placeholder_when_data_arrives(self):
        existing = [old(0, 100), old(1, 100)]
        result = build_statistics([reading(1, 2), reading(2, 3)], existing, "consumed", rebuild=True)
        self.assertEqual([row["sum"] for row in result], [102, 105])
        repeated = build_statistics([reading(1, 2), reading(2, 3)], [old(0, 100), *result], "consumed", rebuild=True)
        self.assertEqual(result, repeated)

    def test_rebuild_imports_available_readings_despite_gaps(self):
        result = build_statistics([reading(0, 1), reading(2, 1)], [], "consumed", rebuild=True)
        self.assertEqual([row["sum"] for row in result], [1, 2])
        self.assertEqual(len(result), 2)  # No fabricated reading for hour 1.

    def test_adjustment_aligns_first_later_sum_and_preserves_later_deltas(self):
        existing = [old(0, 5), old(2, 10), old(3, 12)]
        result = build_statistics([reading(1, 1)], existing, "consumed", rebuild=True)
        start, delta = module.later_statistics_adjustment(result, existing)
        self.assertEqual(start, START + timedelta(hours=2))
        self.assertEqual(delta, -4)
        self.assertEqual(existing[1]["sum"] + delta, result[-1]["sum"])
        self.assertEqual((existing[2]["sum"] + delta) - (existing[1]["sum"] + delta), 2)

    def test_prior_anchor_can_be_separated_by_missing_hours(self):
        result = build_statistics([reading(2, 1)], [old(0, 5)], "consumed", rebuild=True)
        self.assertEqual([row["sum"] for row in result], [6])

    def test_day_by_day_import_remains_aligned_and_can_retry(self):
        existing = [old(6, 20), old(7, 22)]

        def save_day(readings):
            nonlocal existing
            data = build_statistics(readings, existing, "consumed", rebuild=True)
            adjustment = module.later_statistics_adjustment(data, existing)
            replaced = {row["start"].timestamp() for row in data}
            existing = [row for row in existing if row["start"] not in replaced]
            existing.extend({"start": row["start"].timestamp(), "sum": row["sum"]} for row in data)
            if adjustment:
                start, delta = adjustment
                for row in existing:
                    if row["start"] >= start.timestamp():
                        row["sum"] += delta
            existing.sort(key=lambda row: row["start"])
            return data

        first = save_day([reading(0, 1), reading(1, 2), reading(2, 3)])
        self.assertEqual(first[-1]["sum"], 20)
        self.assertEqual(existing[-2]["sum"], 20)
        second = save_day([reading(3, 1), reading(4, 2), reading(5, 3)])
        self.assertEqual([row["sum"] for row in second], [21, 23, 26])
        self.assertEqual(existing[-2]["sum"], 26)
        self.assertEqual(existing[-1]["sum"] - existing[-2]["sum"], 2)
        snapshot = [dict(row) for row in existing]
        save_day([reading(3, 1), reading(4, 2), reading(5, 3)])
        self.assertEqual(existing, snapshot)

    def test_rebuild_returned_uses_independent_anchor(self):
        result = build_statistics([reading(0, 1), reading(1, 2)], [old(1, 20)], "returned", rebuild=True)
        self.assertEqual([row["sum"] for row in result], [16, 20])


if __name__ == "__main__":
    unittest.main()
