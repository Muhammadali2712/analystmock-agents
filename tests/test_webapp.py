import hashlib
import hmac
import json
from time import time
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import Mock
from urllib.parse import urlencode

from aiohttp.test_utils import TestClient, TestServer

from analystmock.webapp import create_web_app

TOKEN = "123:miniapp-test"


def signed_data(user_id=11, *, age=0):
    values = {
        "auth_date": str(int(time()) - age),
        "user": json.dumps({"id": user_id, "first_name": "Анна"}),
        "query_id": "test",
    }
    check_string = "\n".join(f"{key}={value}" for key, value in sorted(values.items()))
    secret = hmac.digest(b"WebAppData", TOKEN.encode(), hashlib.sha256)
    return urlencode({**values, "hash": hmac.digest(secret, check_string.encode(), hashlib.sha256).hex()})


class MiniAppTests(IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.settings = SimpleNamespace(telegram_token=TOKEN, public_access=False, allowed_user_ids={11})
        self.store = Mock()
        self.store.statistics.return_value = {
            "completed": 1, "answers": 3, "topics": [{"topic": "SQL", "count": 3, "average": 8.0}],
        }
        self.store.history.side_effect = lambda user_id: [{"id": user_id}]
        self.client = TestClient(TestServer(create_web_app(self.settings, self.store, None, "AnalystMockBot")))
        await self.client.start_server()
        self.addAsyncCleanup(self.client.close)

    async def test_profile_uses_signed_identity_and_is_not_cached(self):
        response = await self.client.post("/api/overview?user_id=99", data=signed_data())
        self.assertEqual(response.status, 200)
        self.assertEqual(response.headers["Cache-Control"], "no-store")
        profile = await response.json()
        self.assertEqual(profile["history"], [{"id": 11}])
        self.assertEqual(profile["average"], 8.0)
        self.assertEqual(profile["topics"][0]["state"], "confirmed")
        self.assertEqual(profile["topics"][1]["state"], "unmeasured")
        self.store.statistics.assert_called_once_with(11)

    async def test_hero_uses_webp_media_type(self):
        response = await self.client.get("/hero.webp")
        self.assertEqual(response.status, 200)
        self.assertEqual(response.content_type, "image/webp")
        self.assertEqual((await response.read())[8:12], b"WEBP")

    async def test_invalid_expired_and_disallowed_data_cannot_read_profile(self):
        link = "/api/overview"
        edited = signed_data().replace("%3A+11%2C", "%3A+99%2C")
        self.assertEqual((await self.client.post(link, data=edited)).status, 401)
        self.assertEqual((await self.client.post(link, data="hash=%D1%8F")).status, 401)
        self.assertEqual((await self.client.post(link, data=signed_data(age=3601))).status, 401)
        self.assertEqual((await self.client.post(link, data=signed_data(99))).status, 403)
        self.store.statistics.assert_not_called()
