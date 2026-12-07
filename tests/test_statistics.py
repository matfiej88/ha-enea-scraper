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

    def test_rebuild_checks_both_boundaries_and_gaps(self):
        with self.assertRaises(ValueError):
            build_statistics([reading(0, 1), reading(2, 1)], [], "consumed", rebuild=True)
        with self.assertRaises(ValueError):
            build_statistics([reading(1, 1)], [old(0, 5), old(2, 10)], "consumed", rebuild=True)
        with self.assertRaises(ValueError):
            build_statistics([reading(2, 1)], [old(0, 5)], "consumed", rebuild=True)

    def test_rebuild_returned_uses_independent_anchor(self):
        result = build_statistics([reading(0, 1), reading(1, 2)], [old(1, 20)], "returned", rebuild=True)
        self.assertEqual([row["sum"] for row in result], [16, 20])


if __name__ == "__main__":
    unittest.main()
