import unittest

from date_plan_concierge.upstash import StoreUnavailable, UpstashClient
from tests.fake_upstash import TOKEN, FakeRedis, client_for


class UpstashClientTests(unittest.TestCase):
    def test_pipeline_sends_commands_and_returns_results(self):
        fake = FakeRedis()
        client = client_for(fake)
        results = client.pipeline([["SET", "dpc:a", "1"], ["GET", "dpc:a"], ["INCR", "dpc:n"]])
        self.assertEqual(results, ["OK", "1", 1])
        self.assertEqual(fake.commands[0], ["SET", "dpc:a", "1"])

    def test_errors_become_store_unavailable_without_token(self):
        for failure in ("http401", "http500", "timeout", "garbage", "short", "error"):
            with self.subTest(failure=failure):
                fake = FakeRedis()
                fake.fail = failure
                with self.assertRaises(StoreUnavailable) as caught:
                    client_for(fake).pipeline([["GET", "dpc:a"]])
                message = str(caught.exception)
                self.assertNotIn(TOKEN, message)
                self.assertNotIn("fake-db", message)
                self.assertIsInstance(caught.exception, OSError)
                self.assertTrue(caught.exception.__suppress_context__)

    def test_from_env(self):
        good = {
            "UPSTASH_REDIS_REST_URL": "https://x.upstash.io",
            "UPSTASH_REDIS_REST_TOKEN": "tok",
        }
        self.assertIsInstance(UpstashClient.from_env(good), UpstashClient)
        for missing in (
            {},
            {"UPSTASH_REDIS_REST_URL": "https://x.upstash.io"},
            {**good, "UPSTASH_REDIS_REST_TOKEN": "  "},
            {**good, "UPSTASH_REDIS_REST_URL": ""},
        ):
            with self.subTest(env=missing):
                self.assertIsNone(UpstashClient.from_env(missing))


if __name__ == "__main__":
    unittest.main()
