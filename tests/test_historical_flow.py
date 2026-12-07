"""Exercise the historical progress flow without a Home Assistant install."""
import asyncio
import datetime
import importlib.util
from pathlib import Path
import sys
import types
import unittest
from unittest.mock import patch

ROOT = Path(__file__).parents[1] / "custom_components/enea"


class ConfigFlowStub:
    def __init_subclass__(cls, **kwargs):
        super().__init_subclass__()


class OptionsFlowStub:
    def async_show_progress(self, **kwargs):
        return {"type": "progress", **kwargs}

    def async_show_progress_done(self, **kwargs):
        return {"type": "progress_done", **kwargs}

    def async_show_form(self, **kwargs):
        return {"type": "form", **kwargs}

    def async_create_entry(self, **kwargs):
        return {"type": "create_entry", **kwargs}

    def async_update_progress(self, value):
        self.progress.append(value)


def load_flow():
    package = types.ModuleType("enea_flow_test")
    package.__path__ = [str(ROOT)]
    ha = types.ModuleType("homeassistant")
    entries = types.ModuleType("homeassistant.config_entries")
    entries.ConfigFlow = ConfigFlowStub
    entries.OptionsFlow = OptionsFlowStub
    ha.config_entries = entries
    const = types.ModuleType("homeassistant.const")
    const.CONF_ID = "id"
    helpers = types.ModuleType("homeassistant.helpers")
    helpers.selector = types.ModuleType("homeassistant.helpers.selector")
    voluptuous = types.ModuleType("voluptuous")
    voluptuous.Schema = lambda value: value
    voluptuous.Required = lambda value, **kwargs: value
    api = types.ModuleType("enea_flow_test.api")
    api.EneaApiClient = object
    session = types.ModuleType("enea_flow_test.session")
    session.parse_browser_session = lambda value: value
    modules = {
        "enea_flow_test": package, "enea_flow_test.api": api,
        "enea_flow_test.session": session, "homeassistant": ha,
        "homeassistant.config_entries": entries, "homeassistant.const": const,
        "homeassistant.helpers": helpers, "voluptuous": voluptuous,
    }
    with patch.dict(sys.modules, modules):
        spec = importlib.util.spec_from_file_location("enea_flow_test.config_flow", ROOT / "config_flow.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module


class HistoricalFlowTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.flow = load_flow().EneaOptionsFlowHandler()
        self.flow.hass = types.SimpleNamespace(async_create_task=asyncio.create_task)
        self.flow.config_entry = types.SimpleNamespace(options={"existing": "option"})
        self.flow.progress = []

    async def test_progress_then_explicit_success(self):
        gate = asyncio.Event()

        async def import_data(start_date):
            await gate.wait()
            self.flow._update_historical_progress(0.5)

        self.flow._async_import_historical_data = import_data
        result = await self.flow.async_step_historical_date({"start_date": "2022-07-01"})
        self.assertEqual(result["type"], "progress")
        self.assertIs(result["progress_task"], self.flow._historical_task)
        gate.set()
        await self.flow._historical_task
        self.assertEqual(self.flow.progress, [0.47])
        result = await self.flow.async_step_historical_progress()
        self.assertEqual(result["next_step_id"], "historical_success")
        self.assertEqual((await self.flow.async_step_historical_success())["type"], "form")
        result = await self.flow.async_step_historical_success({})
        self.assertEqual(result["data"], {"existing": "option"})

    async def test_failure_goes_to_failure_form(self):
        async def import_data(start_date):
            raise ValueError("simulated error")

        self.flow._async_import_historical_data = import_data
        await self.flow.async_step_historical_date({"start_date": "2022-07-01"})
        with self.assertRaises(ValueError):
            await self.flow._historical_task
        result = await self.flow.async_step_historical_progress()
        self.assertEqual(result["next_step_id"], "historical_failed")
        self.assertEqual((await self.flow.async_step_historical_failed())["type"], "form")

    async def test_each_day_is_committed_and_retry_resumes(self):
        now = datetime.datetime.now(datetime.timezone.utc)
        today = now.astimezone(load_flow().TIMEZONE).date()
        start = today - datetime.timedelta(days=3)
        second = start + datetime.timedelta(days=1)
        third = start + datetime.timedelta(days=2)
        events = []
        persisted = {}

        class FakeStore:
            def __init__(self, hass, version, key):
                pass

            async def async_load(self):
                return dict(persisted)

            async def async_save(self, data):
                persisted.clear()
                persisted.update(data)
                events.append(("checkpoint", data["last_day"]))

            async def async_remove(self):
                persisted.clear()

        class FakeRecorder:
            async def async_block_till_done(self):
                events.append(("recorder_flushed",))

        class FakeSensor:
            async def async_prepare_day(self, entity_id, readings):
                return readings, None

            def async_write_day(self, entity_id, statistics, adjustment):
                events.append(("write", entity_id, statistics[0]["day"]))

            async def async_verify_day(self, entity_id, statistics, adjustment):
                events.append(("verified", entity_id, statistics[0]["day"]))

        class FakeClient:
            def __init__(self):
                self.fail = True

            async def async_download_csv(self, day):
                parsed = datetime.datetime.strptime(day, "%d.%m.%Y").date()
                events.append(("fetch", parsed.isoformat()))
                if parsed == second and self.fail:
                    raise TimeoutError("simulated interruption")
                return [{"day": parsed.isoformat()}]

        spec = importlib.util.spec_from_file_location("test_flow_fetcher", ROOT / "utils.py")
        utils = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(utils)
        client = FakeClient()
        recorder = FakeRecorder()
        sensor = FakeSensor()
        coordinator = types.SimpleNamespace(import_lock=asyncio.Lock(), data_fetcher=utils.EneaDataFetcher(client))
        self.flow.config_entry = types.SimpleNamespace(entry_id="entry", data={"id": "ppe"}, options={})
        self.flow.hass.data = {"enea": {"entry": coordinator}}
        self.flow._historical_progress_percent = -1

        async def find_entities(hass, entry):
            return ["sensor.one", "sensor.two"]

        entity_utils = types.ModuleType("enea_flow_test.entity_utils")
        entity_utils.find_enea_sensor_entities = find_entities
        entity_utils.get_entity_component_sensor = lambda hass, entity_id: sensor
        recorder_module = types.ModuleType("homeassistant.components.recorder")
        recorder_module.get_instance = lambda hass: recorder
        storage = types.ModuleType("homeassistant.helpers.storage")
        storage.Store = FakeStore
        modules = {
            "homeassistant": types.ModuleType("homeassistant"),
            "homeassistant.components": types.ModuleType("homeassistant.components"),
            "homeassistant.components.recorder": recorder_module,
            "homeassistant.helpers": types.ModuleType("homeassistant.helpers"),
            "homeassistant.helpers.storage": storage,
            "enea_flow_test.entity_utils": entity_utils,
        }
        with patch.dict(sys.modules, modules):
            with self.assertRaises(TimeoutError):
                await self.flow._async_import_historical_data(start)
            self.assertEqual(persisted["last_day"], start.isoformat())
            self.assertLess(events.index(("checkpoint", start.isoformat())), events.index(("fetch", second.isoformat())))
            self.assertEqual(sum(event[0] == "write" for event in events), 2)

            client.fail = False
            await self.flow._async_import_historical_data(start)
            self.assertEqual(sum(event == ("fetch", start.isoformat()) for event in events), 1)
            self.assertEqual(sum(event[0] == "write" for event in events), 6)
            self.assertIn(("checkpoint", third.isoformat()), events)
            self.assertEqual(persisted, {})
