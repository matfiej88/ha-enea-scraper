"""Exercise the daily recorder planning without importing Home Assistant."""
import importlib.util
from datetime import datetime, timedelta, timezone
from pathlib import Path
import sys
import types
import unittest
from unittest.mock import patch

ROOT = Path(__file__).parents[1] / "custom_components/enea"
START = datetime(2025, 1, 1, tzinfo=timezone.utc)


def load_sensor(recorder):
    package = types.ModuleType("enea_recorder_test")
    package.__path__ = [str(ROOT)]
    fake = {name: types.ModuleType(name) for name in (
        "homeassistant", "homeassistant.components", "homeassistant.components.recorder",
        "homeassistant.components.recorder.models", "homeassistant.components.recorder.statistics",
        "homeassistant.components.sensor", "homeassistant.const", "homeassistant.core",
        "homeassistant.helpers", "homeassistant.helpers.start", "homeassistant.helpers.update_coordinator",
    )}
    fake["homeassistant.components.recorder"].get_instance = lambda hass: recorder
    models = fake["homeassistant.components.recorder.models"]
    models.StatisticMeanType = types.SimpleNamespace(NONE=0)
    models.StatisticMetaData = dict
    stats = fake["homeassistant.components.recorder.statistics"]
    stats.async_import_statistics = lambda *args: None
    stats.statistics_during_period = recorder.query
    sensor = fake["homeassistant.components.sensor"]
    sensor.SensorDeviceClass = types.SimpleNamespace(ENERGY="energy")
    sensor.SensorStateClass = types.SimpleNamespace(TOTAL_INCREASING="total_increasing")
    sensor.SensorEntity = type("SensorEntity", (), {})
    fake["homeassistant.const"].UnitOfEnergy = types.SimpleNamespace(KILO_WATT_HOUR="kWh")
    fake["homeassistant.core"].callback = lambda method: method
    fake["homeassistant.helpers.start"].async_at_started = lambda *args: None
    fake["homeassistant.helpers.update_coordinator"].CoordinatorEntity = type("CoordinatorEntity", (), {})
    fake["enea_recorder_test"] = package
    with patch.dict(sys.modules, fake):
        spec = importlib.util.spec_from_file_location("enea_recorder_test.sensor", ROOT / "sensor.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module


class Recorder:
    def __init__(self, rows):
        self.rows = rows
        self.adjustments = []

    async def async_add_executor_job(self, target, *args):
        return target(*args)

    def query(self, hass, start, end, ids, period, units, types_):
        result = [row for row in self.rows if row["start"] >= start.timestamp()
                  and (end is None or row["start"] < end.timestamp())]
        return {next(iter(ids)): result}

    def async_adjust_statistics(self, statistic_id, start, delta, unit):
        self.adjustments.append((statistic_id, start, delta, unit))


def old(hour, total):
    return {"start": (START + timedelta(hours=hour)).timestamp(), "sum": total}


def reading(hour, value):
    return {"start": START + timedelta(hours=hour), "consumed": value, "returned": 0}


class DailyRecorderTests(unittest.IsolatedAsyncioTestCase):
    async def test_daily_plan_rebases_later_statistics(self):
        recorder = Recorder([old(0, 5), old(4, 20), old(5, 22)])
        module = load_sensor(recorder)
        sensor = object.__new__(module.EneaBaseSensor)
        sensor.hass = object()
        sensor._data_key = "consumed"
        stats, adjustment = await sensor.async_prepare_day("sensor.enea", [reading(1, 1), reading(2, 2)])
        self.assertEqual([row["sum"] for row in stats], [6, 8])
        self.assertEqual(adjustment, (START + timedelta(hours=4), -12))
        sensor.async_write_statistics = lambda statistic_id, statistics: None
        module.get_instance = lambda hass: recorder
        sensor.async_write_day("sensor.enea", stats, adjustment)
        self.assertEqual(recorder.adjustments, [("sensor.enea", START + timedelta(hours=4), -12, "kWh")])

    async def test_first_day_matches_first_existing_later_statistic(self):
        recorder = Recorder([old(30, 20)])
        module = load_sensor(recorder)
        sensor = object.__new__(module.EneaBaseSensor)
        sensor.hass = object()
        sensor._data_key = "consumed"
        stats, adjustment = await sensor.async_prepare_day("sensor.enea", [reading(0, 1), reading(1, 2)])
        self.assertEqual([row["sum"] for row in stats], [18, 20])
        self.assertIsNone(adjustment)

    async def test_first_later_statistic_can_be_far_in_the_future(self):
        recorder = Recorder([old(15000, 20)])
        module = load_sensor(recorder)
        sensor = object.__new__(module.EneaBaseSensor)
        sensor.hass = object()
        sensor._data_key = "consumed"
        stats, adjustment = await sensor.async_prepare_day("sensor.enea", [reading(0, 1), reading(1, 2)])
        self.assertEqual(stats[-1]["sum"], 20)
        self.assertIsNone(adjustment)

    async def test_verification_detects_missing_or_unaligned_data(self):
        recorder = Recorder([old(1, 6), old(2, 8), old(4, 8)])
        module = load_sensor(recorder)
        sensor = object.__new__(module.EneaBaseSensor)
        sensor.hass = object()
        stats = [{"start": START + timedelta(hours=1), "sum": 6},
                 {"start": START + timedelta(hours=2), "sum": 8}]
        await sensor.async_verify_day("sensor.enea", stats, (START + timedelta(hours=4), -12))
        recorder.rows[-1]["sum"] = 20
        with self.assertRaises(RuntimeError):
            await sensor.async_verify_day("sensor.enea", stats, (START + timedelta(hours=4), -12))
        recorder.rows = [old(1, 6)]
        with self.assertRaises(RuntimeError):
            await sensor.async_verify_day("sensor.enea", stats, None)
