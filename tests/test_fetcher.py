"""Tests for missing days and request failures."""
import importlib.util
from datetime import date
from pathlib import Path
import unittest

spec = importlib.util.spec_from_file_location(
    "enea_utils", Path(__file__).parents[1] / "custom_components/enea/utils.py"
)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


class Client:
    def __init__(self, responses):
        self.responses = responses
        self.calls = []

    async def async_download_csv(self, day):
        self.calls.append(day)
        response = self.responses[day]
        if isinstance(response, Exception):
            raise response
        return response


class FetcherTests(unittest.IsolatedAsyncioTestCase):
    async def test_empty_day_stops_before_newer_days(self):
        client = Client({"01.01.2025": [1], "02.01.2025": []})
        result = await module.EneaDataFetcher(client).fetch_for_date_range(date(2025, 1, 1), date(2025, 1, 3))
        self.assertEqual(result, {date(2025, 1, 1): [1]})
        self.assertEqual(client.calls, ["01.01.2025", "02.01.2025"])

    async def test_error_is_not_an_empty_day(self):
        client = Client({"01.01.2025": TimeoutError("timeout")})
        with self.assertRaises(TimeoutError):
            await module.EneaDataFetcher(client).fetch_for_date_range(date(2025, 1, 1), date(2025, 1, 2))

    async def test_historical_gap_is_reported(self):
        client = Client({"01.01.2025": [1], "02.01.2025": []})
        with self.assertRaises(ValueError):
            await module.EneaDataFetcher(client).fetch_for_date_range(
                date(2025, 1, 1), date(2025, 1, 3), fail_on_gap=True
            )

    async def test_history_can_finish_before_delayed_last_day(self):
        client = Client({"01.01.2025": [1], "02.01.2025": []})
        result = await module.EneaDataFetcher(client).fetch_for_date_range(
            date(2025, 1, 1), date(2025, 1, 2), fail_on_gap=True
        )
        self.assertEqual(result, {date(2025, 1, 1): [1]})

    async def test_no_data_yet_can_skip_initial_empty_days(self):
        client = Client({"01.01.2025": [], "02.01.2025": [1]})
        result = await module.EneaDataFetcher(client).fetch_for_date_range(date(2025, 1, 1), date(2025, 1, 2))
        self.assertEqual(result, {date(2025, 1, 2): [1]})

    async def test_existing_series_stops_on_first_empty_day(self):
        client = Client({"01.01.2025": []})
        result = await module.EneaDataFetcher(client).fetch_for_date_range(date(2025, 1, 1), date(2025, 1, 2), stop_on_empty=True)
        self.assertEqual(result, {})
        self.assertEqual(len(client.calls), 1)
