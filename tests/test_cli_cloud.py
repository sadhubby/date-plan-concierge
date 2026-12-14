"""CLI commands for the hosted bot: ``sync --to upstash`` and ``webhook``."""

import unittest
from contextlib import redirect_stdout
from datetime import datetime, timezone
from io import StringIO
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from telegram.error import NetworkError

from date_plan_concierge.cli import main
from date_plan_concierge.cloud_store import UpstashSpotSource
from tests.factories import make_spot
from tests.fake_upstash import FakeRedis, client_for

SECRET = "s3cret_value-1"
TOKEN = "123456:TOKEN-VALUE"


def run_cli(args, env):
    stdout, stderr = StringIO(), StringIO()
    with patch.dict("os.environ", env, clear=True), patch("sys.stderr", stderr), redirect_stdout(stdout):
        code = main(args)
    return code, stdout.getvalue(), stderr.getvalue()


class SyncToUpstashTests(unittest.TestCase):
    def setUp(self):
        self.fake = FakeRedis()
        self.client = client_for(self.fake)
        patcher = patch(
            "date_plan_concierge.upstash.UpstashClient.from_env", return_value=self.client
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_sync_to_upstash_writes_once_after_full_read(self):
        spots = [make_spot(), make_spot(id="SP-0002")]
        with patch("date_plan_concierge.cli.load_spots_from_sheet", return_value=spots):
            code, out, _ = run_cli(
                ["sync", "--to", "upstash"], {"SPOTS_SPREADSHEET_ID": "sheet"}
            )
        self.assertEqual(code, 0)
        self.assertEqual(out.strip(), "Synced 2 listings to Upstash")
        sets = [c for c in self.fake.commands if c[0] == "SET"]
        self.assertEqual([c[1] for c in sets], ["dpc:spots"])
        self.assertEqual(UpstashSpotSource(self.client).load(), spots)

    def test_sync_failure_leaves_store_untouched(self):
        old = [make_spot(id="OLD")]
        UpstashSpotSource(self.client).save(old, datetime(2026, 12, 1, tzinfo=timezone.utc))
        with patch(
            "date_plan_concierge.cli.load_spots_from_sheet",
            side_effect=RuntimeError("Google said no"),
        ):
            code, _, err = run_cli(
                ["sync", "--to", "upstash"], {"SPOTS_SPREADSHEET_ID": "sheet"}
            )
        self.assertEqual(code, 2)
        self.assertIn("Google said no", err)
        self.assertEqual(UpstashSpotSource(self.client).load(), old)

    def test_sync_reports_upstash_failure(self):
        self.fake.fail = "http500"
        with patch("date_plan_concierge.cli.load_spots_from_sheet", return_value=[make_spot()]):
            code, _, err = run_cli(
                ["sync", "--to", "upstash"], {"SPOTS_SPREADSHEET_ID": "sheet"}
            )
        self.assertEqual(code, 2)
        self.assertIn("Error: Upstash unavailable (HTTP 500)", err)

    def test_sync_to_upstash_requires_settings(self):
        with patch("date_plan_concierge.upstash.UpstashClient.from_env", return_value=None), \
             patch("date_plan_concierge.cli.load_spots_from_sheet") as load:
            code, _, err = run_cli(
                ["sync", "--to", "upstash"], {"SPOTS_SPREADSHEET_ID": "sheet"}
            )
        self.assertEqual(code, 2)
        self.assertIn(
            "Set UPSTASH_REDIS_REST_URL and UPSTASH_REDIS_REST_TOKEN to sync to Upstash.",
            err,
        )
        load.assert_not_called()


class WebhookCommandTests(unittest.TestCase):
    ENV = {"TELEGRAM_BOT_TOKEN": TOKEN, "TELEGRAM_WEBHOOK_SECRET": SECRET}

    def setUp(self):
        # ``async with Bot`` would call getMe; keep tests off the network.
        for name in ("initialize", "shutdown"):
            patcher = patch(f"telegram.Bot.{name}", new_callable=AsyncMock)
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_webhook_set(self):
        with patch("telegram.Bot.set_webhook", new_callable=AsyncMock) as set_webhook:
            code, out, _ = run_cli(
                ["webhook", "set", "https://bot.example.vercel.app/api/telegram"], self.ENV
            )
        self.assertEqual(code, 0)
        self.assertIn("Webhook set to https://bot.example.vercel.app/api/telegram", out)
        args, kwargs = set_webhook.await_args
        self.assertEqual(
            (args, kwargs),
            (
                ("https://bot.example.vercel.app/api/telegram",),
                {"secret_token": SECRET, "allowed_updates": ["message", "callback_query"]},
            ),
        )

    def test_webhook_set_rejects_bad_input(self):
        cases = [
            (["webhook", "set", "http://insecure.example/api"], self.ENV, "https://"),
            (["webhook", "set", "https://ok.example/api"], {"TELEGRAM_BOT_TOKEN": TOKEN},
             "TELEGRAM_WEBHOOK_SECRET"),
            (["webhook", "set", "https://ok.example/api"],
             {"TELEGRAM_WEBHOOK_SECRET": SECRET}, "TELEGRAM_BOT_TOKEN"),
        ]
        for args, env, expected in cases:
            with self.subTest(expected=expected):
                with patch("telegram.Bot.set_webhook", new_callable=AsyncMock) as set_webhook:
                    code, _, err = run_cli(args, env)
                self.assertEqual(code, 2)
                self.assertIn(expected, err)
                set_webhook.assert_not_awaited()

    def test_webhook_delete(self):
        with patch("telegram.Bot.delete_webhook", new_callable=AsyncMock) as delete:
            code, out, _ = run_cli(["webhook", "delete"], {"TELEGRAM_BOT_TOKEN": TOKEN})
        self.assertEqual(code, 0)
        delete.assert_awaited_once()
        self.assertIn("Webhook removed; you can run the bot locally again.", out)

    def test_webhook_info_never_prints_token(self):
        info = SimpleNamespace(
            url="https://bot.example.vercel.app/api/telegram",
            pending_update_count=3,
            last_error_message="Wrong response from the webhook: 401 Unauthorized",
        )
        with patch("telegram.Bot.get_webhook_info", new_callable=AsyncMock, return_value=info):
            code, out, err = run_cli(["webhook", "info"], {"TELEGRAM_BOT_TOKEN": TOKEN})
        self.assertEqual(code, 0)
        self.assertIn("https://bot.example.vercel.app/api/telegram", out)
        self.assertIn("3", out)
        self.assertIn("401 Unauthorized", out)
        self.assertNotIn(TOKEN, out + err)

    def test_webhook_telegram_error_exits_2_with_type_name(self):
        with patch(
            "telegram.Bot.delete_webhook",
            new_callable=AsyncMock,
            side_effect=NetworkError(f"failed for {TOKEN}"),
        ):
            code, out, err = run_cli(["webhook", "delete"], {"TELEGRAM_BOT_TOKEN": TOKEN})
        self.assertEqual(code, 2)
        self.assertIn("Error: Telegram request failed: NetworkError", err)
        self.assertNotIn(TOKEN, out + err)


if __name__ == "__main__":
    unittest.main()
