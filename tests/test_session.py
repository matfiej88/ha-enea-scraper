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
        cookies, agent, host = module.parse_browser_session(
            "curl 'https://moja.enea.pl/pl/Pulpit' -H 'User-Agent: Mozilla/5.0 test' "
            "-b 'PHPSESSID=example; TS123456=ignore; other=value'"
        )
        self.assertEqual(cookies, {"PHPSESSID": "example", "other": "value"})
        self.assertEqual(agent, "Mozilla/5.0 test")
        self.assertEqual(host, "moja.enea.pl")

    def test_firefox_command(self):
        cookies, agent, host = module.parse_browser_session(
            "curl 'https://moja.enea.pl/pl/Pulpit' -H 'Cookie: PHPSESSID=example' "
            "-H 'user-agent: Mozilla/5.0 test'"
        )
        self.assertEqual(cookies["PHPSESSID"], "example")
        self.assertEqual(agent, "Mozilla/5.0 test")

    def test_chrome_url_argument_and_flattened_line_continuations(self):
        cookies, agent, host = module.parse_browser_session(
            "curl --url 'https://moja.enea.pl/pl/Pulpit' \\   "
            "-H 'Accept: text/html' \\   "
            "-b 'CookieConsent={stamp:%27ABC+DEF/G==%27%2Cnecessary:true}; "
            "kc_ctx=example%3D; PHPSESSID=example; TS0181a7ed=ignore' \\   "
            "-H 'User-Agent: Mozilla/5.0 test'"
        )
        self.assertEqual(cookies["PHPSESSID"], "example")
        self.assertEqual(cookies["kc_ctx"], "example%3D")
        self.assertEqual(agent, "Mozilla/5.0 test")

    def test_ebok_ansi_c_quoted_browser_command(self):
        cookies, agent, host = module.parse_browser_session(
            "curl --url 'https://ebok.enea.pl/invoices/invoice-history' "
            "-b $'CookieConsent={stamp:%27ABC%27}; EBOK_SESSION=example; TS123=other' "
            "-H 'User-Agent: Mozilla/5.0 test'"
        )
        self.assertEqual(cookies, {"EBOK_SESSION": "example"})
        self.assertEqual(agent, "Mozilla/5.0 test")
        self.assertEqual(host, "ebok.enea.pl")

    def test_ebok_curl_ignores_escaped_other_cookie(self):
        cookies, agent, host = module.parse_browser_session(
            "curl --url 'https://ebok.enea.pl/invoices/invoice-history' \\   "
            "-b $'CookieConsent={stamp:%27ABC%27}; "
            "k123=\\u0021example+value=; EBOK_SESSION=example; TS01=other' \\   "
            "-H 'User-Agent: Mozilla/5.0 test'"
        )
        self.assertEqual(cookies, {"EBOK_SESSION": "example"})
        self.assertEqual(agent, "Mozilla/5.0 test")
        self.assertEqual(host, "ebok.enea.pl")

    def test_bad_input_rejected(self):
        for command in (
            "curl 'https://evil.example/' -H 'Cookie: PHPSESSID=example' -A test",
            "curl 'https://moja.enea.pl/pl/Pulpit' -H 'Cookie: PHPSESSID=example'",
            "curl 'https://moja.enea.pl/pl/Pulpit' -A test",
            "curl 'https://ebok.enea.pl/dashboard' -b 'PHPSESSID=example' -A test",
            "not a curl command",
        ):
            with self.subTest(command=command), self.assertRaises(ValueError):
                module.parse_browser_session(command)
