"""Parser tests, with HTTP dependencies stubbed out."""
import importlib.util
from pathlib import Path
import sys
import types
import unittest
from unittest.mock import AsyncMock, patch

ROOT = Path(__file__).parents[1] / "custom_components/enea"


def load_api():
    package = types.ModuleType("enea_test")
    package.__path__ = [str(ROOT)]
    bs4 = types.ModuleType("bs4")
    bs4.BeautifulSoup = object
    yarl = types.ModuleType("yarl")
    yarl.URL = str
    with patch.dict(sys.modules, {"enea_test": package, "aiohttp": types.ModuleType("aiohttp"), "bs4": bs4, "yarl": yarl}):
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


class DateResponseTests(unittest.IsolatedAsyncioTestCase):
    def client(self, records):
        api = load_api()
        client = object.__new__(api.EneaApiClient)
        client._ensure_session = lambda: None
        client._is_logged_in = True
        client._point_of_delivery_id = "test"
        client._fetch_json_data = AsyncMock(return_value=records)
        return api, client

    async def test_clamped_day_is_reported_instead_of_imported(self):
        api, client = self.client([{"dateFrom": "2022-07-01T00:00:00", "aecasb": 1}])
        with self.assertRaises(api.EneaDateOutOfRange) as error:
            await client._async_download_csv("20.12.2019")
        self.assertEqual(error.exception.returned.isoformat(), "2022-07-01")

    async def test_multiple_returned_dates_are_rejected(self):
        api, client = self.client([
            {"dateFrom": "2022-07-01T23:00:00", "aecasb": 1},
            {"dateFrom": "2022-07-02T00:00:00", "aecasb": 1},
        ])
        with self.assertRaises(ValueError):
            await client._async_download_csv("01.07.2022")


class FakeJar:
    def __init__(self):
        self.ebook = False

    def clear_domain(self, domain):
        self.ebook = False

    def filter_cookies(self, url):
        if "ebok.enea.pl" in str(url):
            return {"EBOK_SESSION": types.SimpleNamespace(value="ebok")} if self.ebook else {}
        return {"PHPSESSID": types.SimpleNamespace(value="sso")}


class FakeResponse:
    def __init__(self, status, location=None):
        self.status = status
        self.headers = {"Location": location} if location else {}

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return False

    def raise_for_status(self):
        if self.status >= 400:
            raise RuntimeError(f"HTTP {self.status}")


class FakeSession:
    def __init__(self, responses):
        self.responses = iter(responses)
        self.cookie_jar = FakeJar()
        self.urls = []

    def get(self, url, **kwargs):
        self.urls.append(url)
        response = next(self.responses)
        if "/signin-oidc?" in url:
            self.cookie_jar.ebook = True
        return response


class LoginTests(unittest.IsolatedAsyncioTestCase):
    def client(self, responses):
        api = load_api()
        client = object.__new__(api.EneaApiClient)
        client._session = FakeSession(responses)
        client._sso_cookies = {"PHPSESSID": "sso"}
        client._on_cookies_changed = None
        client._ebok_session = None
        client._on_ebok_session_changed = None
        client._is_logged_in = False
        return api, client

    async def test_browser_ebok_session_can_log_in_directly(self):
        api, client = self.client([FakeResponse(200)])
        client._ebok_session = "browser-session"
        client._session.cookie_jar.ebook = True
        await client.async_login()
        self.assertTrue(client._is_logged_in)
        self.assertEqual(client._session.urls, ["https://ebok.enea.pl/dashboard"])

    async def test_expired_ebok_session_requests_reauthentication(self):
        api, client = self.client([FakeResponse(302, "/")])
        client._ebok_session = "expired-session"
        client._sso_cookies = {}
        with self.assertRaises(api.EneaAuthError):
            await client.async_login()
        self.assertFalse(client._is_logged_in)

    async def test_signed_in_sso_is_exchanged_for_ebok_session(self):
        api, client = self.client([
            FakeResponse(302, "https://moja.enea.pl/pl/Logowanie?state=x"),
            FakeResponse(302, "https://ebok.enea.pl/signin-oidc?code=example&state=x"),
            FakeResponse(302, "/dashboard"),
            FakeResponse(200),
        ])
        await client.async_login()
        self.assertTrue(client._is_logged_in)
        self.assertEqual(len(client._session.urls), 4)

    async def test_login_accepts_enea_sso_subdomain(self):
        api, client = self.client([
            FakeResponse(302, "https://moja.enea.pl/pl/Logowanie?state=x"),
            FakeResponse(302, "https://sso.moja.enea.pl/auth"),
            FakeResponse(302, "https://ebok.enea.pl/signin-oidc?code=example&state=x"),
            FakeResponse(302, "/dashboard"),
            FakeResponse(200),
        ])
        await client.async_login()
        self.assertTrue(client._is_logged_in)
        self.assertEqual(len(client._session.urls), 5)

    async def test_sso_subdomain_login_page_requires_reauth(self):
        api, client = self.client([
            FakeResponse(302, "https://moja.enea.pl/pl/Logowanie"),
            FakeResponse(302, "https://sso.moja.enea.pl/auth"),
            FakeResponse(200),
        ])
        with self.assertRaises(api.EneaAuthError) as error:
            await client.async_login()
        self.assertIn("sso.moja.enea.pl", str(error.exception))

    async def test_expired_sso_requests_reauthentication(self):
        api, client = self.client([
            FakeResponse(302, "https://moja.enea.pl/pl/Logowanie?state=x"),
            FakeResponse(200),
        ])
        with self.assertRaises(api.EneaAuthError):
            await client.async_login()
        self.assertFalse(client._is_logged_in)

    async def test_redirect_to_external_host_is_never_followed(self):
        api, client = self.client([FakeResponse(302, "https://evil.example/secret-path?code=secret")])
        with self.assertRaises(api.EneaAuthError) as error:
            await client.async_login()
        self.assertIn("evil.example", str(error.exception))
        self.assertNotIn("secret", str(error.exception))
        self.assertEqual(client._session.urls, [api.LOGIN_URL])

    async def test_sso_callback_must_contain_authorization_code(self):
        api, client = self.client([
            FakeResponse(302, "https://moja.enea.pl/pl/Logowanie"),
            FakeResponse(302, "https://ebok.enea.pl/signin-oidc?error=denied"),
        ])
        with self.assertRaises(api.EneaAuthError):
            await client.async_login()
