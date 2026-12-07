"""Parser tests, with HTTP dependencies stubbed out."""
import importlib.util
from pathlib import Path
import sys
import types
import unittest
from unittest.mock import patch

ROOT = Path(__file__).parents[1] / "custom_components/enea"


def load_api():
    package = types.ModuleType("enea_test")
    package.__path__ = [str(ROOT)]
    bs4 = types.ModuleType("bs4")
    bs4.BeautifulSoup = object
    with patch.dict(sys.modules, {"enea_test": package, "aiohttp": types.ModuleType("aiohttp"), "bs4": bs4}):
        spec = importlib.util.spec_from_file_location("enea_test.api", ROOT / "api.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module


class ParserTests(unittest.TestCase):
    def test_autumn_dst_two_identical_local_hours(self):
        api = load_api()
        client = object.__new__(api.EneaApiClient)
        data = [
            {"dateFrom": "2025-10-26T02:00:00", "aecasb": 1},
            {"dateFrom": "2025-10-26T02:00:00", "aecasb": 2},
        ]
        readings = client._parse_json_data(data)
        self.assertEqual(len(readings), 2)
        self.assertEqual((readings[1]["start"] - readings[0]["start"]).total_seconds(), 3600)
        self.assertEqual([r["consumed"] for r in readings], [1, 2])

    def test_offset_and_unavailable_values(self):
        client = object.__new__(load_api().EneaApiClient)
        readings = client._parse_json_data([
            {"dateFrom": "2025-01-01T12:00:00+01:00", "aecasb": 1},
            {"dateFrom": "2025-01-01T13:00:00", "aecasb": None, "eaecasb": None},
        ])
        self.assertEqual(len(readings), 1)
        self.assertEqual(readings[0]["start"].hour, 11)
        with self.assertRaises(ValueError):
            client._parse_json_data({})
