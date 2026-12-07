"""Tests for parsing browser session input without running shell commands."""
import importlib.util
from pathlib import Path
import unittest

spec = importlib.util.spec_from_file_location(
    "enea_session", Path(__file__).parents[1] / "custom_components/enea/session.py"
)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


class BrowserSessionTests(unittest.TestCase):
    def test_chrome_command(self):
        cookies, agent = module.parse_browser_session(
            "curl 'https://moja.enea.pl/pl/Pulpit' -H 'User-Agent: Mozilla/5.0 test' "
            "-b 'PHPSESSID=example; TS123456=ignore; other=value'"
        )
        self.assertEqual(cookies, {"PHPSESSID": "example", "other": "value"})
        self.assertEqual(agent, "Mozilla/5.0 test")

    def test_firefox_command(self):
        cookies, agent = module.parse_browser_session(
            "curl 'https://moja.enea.pl/pl/Pulpit' -H 'Cookie: PHPSESSID=example' "
            "-H 'user-agent: Mozilla/5.0 test'"
        )
        self.assertEqual(cookies["PHPSESSID"], "example")
        self.assertEqual(agent, "Mozilla/5.0 test")

    def test_bad_input_rejected(self):
        for command in (
            "curl 'https://evil.example/' -H 'Cookie: PHPSESSID=example' -A test",
            "curl 'https://moja.enea.pl/pl/Pulpit' -H 'Cookie: PHPSESSID=example'",
            "curl 'https://moja.enea.pl/pl/Pulpit' -A test",
            "not a curl command",
        ):
            with self.subTest(command=command), self.assertRaises(ValueError):
                module.parse_browser_session(command)
