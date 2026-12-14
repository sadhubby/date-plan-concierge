import json
import logging
import unittest
from datetime import datetime, timezone
from unittest.mock import AsyncMock, patch

from telegram import Bot, User

from date_plan_concierge import webhook_app
from date_plan_concierge.cloud_store import UpstashSpotSource
from tests.factories import make_spot
from tests.fake_upstash import TOKEN, URL, FakeRedis, client_for

SECRET = "hook-secret_123"
MESSAGE_TEXT = "my private date plans"
ENV = {
    "TELEGRAM_BOT_TOKEN": "123456:TEST-TOKEN",
    "TELEGRAM_WEBHOOK_SECRET": SECRET,
    "UPSTASH_REDIS_REST_URL": URL,
    "UPSTASH_REDIS_REST_TOKEN": TOKEN,
}


def text_update(text: str = MESSAGE_TEXT) -> dict:
    return {
        "update_id": 1,
        "message": {
            "message_id": 7,
            "date": 1765700000,
            "chat": {"id": 42, "type": "private"},
            "from": {"id": 42, "is_bot": False, "first_name": "A"},
            "text": text,
        },
    }


async def call(app, *, method="POST", body=b"", secret=SECRET, events=None):
    """Drive ``app`` with one HTTP request; return (status, body)."""
    headers = [(b"content-type", b"application/json")]
    if secret is not None:
        headers.append((b"x-telegram-bot-api-secret-token", secret.encode()))
    scope = {
        "type": "http",
        "method": method,
        "path": "/api/telegram",
        "headers": headers,
    }
    if isinstance(body, dict):
        body = json.dumps(body).encode()
    messages = [{"type": "http.request", "body": body, "more_body": False}]
    sent = [] if events is None else events

    async def receive():
        return messages.pop(0) if messages else {"type": "http.disconnect"}

    async def send(message):
        sent.append(message)

    await app(scope, receive, send)
    start = next(m for m in sent if isinstance(m, dict) and m["type"] == "http.response.start")
    payload = b"".join(
        m.get("body", b"")
        for m in sent
        if isinstance(m, dict) and m["type"] == "http.response.body"
    )
    return start["status"], payload


class FakeApp:
    def __init__(self, error: Exception | None = None) -> None:
        self.events: list = []
        self.error = error
        self.bot = None

    async def __aenter__(self):
        self.events.append("enter")
        return self

    async def __aexit__(self, *exc):
        self.events.append("exit")
        return False

    async def process_update(self, update):
        self.events.append(("process", update.update_id))
        if self.error is not None:
            raise self.error


class Builder:
    def __init__(self, error: Exception | None = None) -> None:
        self.error = error
        self.apps: list[FakeApp] = []

    def __call__(self):
        app = FakeApp(self.error)
        self.apps.append(app)
        return app


class WebhookAppTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        patcher = patch.object(webhook_app, "configure_logging")
        self.configure_logging = patcher.start()
        self.addCleanup(patcher.stop)

    async def test_rejects_missing_or_wrong_secret(self):
        for secret in (None, "wrong-secret"):
            with self.subTest(secret=secret):
                build = Builder()
                app = webhook_app.create_app(ENV, build=build)
                status, _ = await call(app, body=text_update(), secret=secret)
                self.assertEqual(status, 401)
                self.assertEqual(build.apps, [])

    async def test_refuses_everything_when_secret_unset(self):
        env = {k: v for k, v in ENV.items() if k != "TELEGRAM_WEBHOOK_SECRET"}
        build = Builder()
        app = webhook_app.create_app(env, build=build)
        for secret in (SECRET, "", None):
            with self.subTest(secret=secret):
                status, _ = await call(app, body=text_update(), secret=secret)
                self.assertEqual(status, 401)
        self.assertEqual(build.apps, [])

    async def test_rejects_non_post_and_bad_json(self):
        build = Builder()
        app = webhook_app.create_app(ENV, build=build)
        status, _ = await call(app, method="GET")
        self.assertEqual(status, 405)
        for body in (b"not json", b'{"message": {}}', b"[1, 2]", b'{"update_id": "1"}'):
            with self.subTest(body=body):
                status, _ = await call(app, body=body)
                self.assertEqual(status, 400)
        self.assertEqual(build.apps, [])

    async def test_valid_update_is_processed_and_returns_200(self):
        build = Builder()
        app = webhook_app.create_app(ENV, build=build)
        status, payload = await call(app, body=text_update())
        self.assertEqual((status, payload), (200, b"ok"))
        self.assertEqual(len(build.apps), 1)
        self.assertEqual(build.apps[0].events, ["enter", ("process", 1), "exit"])
        self.configure_logging.assert_called_once()
        secrets = self.configure_logging.call_args.args
        self.assertIn(ENV["TELEGRAM_BOT_TOKEN"], secrets)
        self.assertIn(SECRET, secrets)
        self.assertIn(TOKEN, secrets)
        self.assertNotIn("", secrets)

    async def test_each_request_builds_a_fresh_application(self):
        build = Builder()
        app = webhook_app.create_app(ENV, build=build)
        await call(app, body=text_update())
        await call(app, body=text_update())
        self.assertEqual(len(build.apps), 2)
        self.configure_logging.assert_called_once()

    async def test_handler_exception_still_returns_200_without_body_in_logs(self):
        build = Builder(RuntimeError("boom"))
        app = webhook_app.create_app(ENV, build=build)
        with self.assertLogs(level=logging.ERROR) as logs:
            status, _ = await call(app, body=text_update())
        self.assertEqual(status, 200)
        output = "\n".join(logs.output)
        self.assertNotIn(MESSAGE_TEXT, output)

    async def test_unconfigured_returns_500(self):
        for missing in ("TELEGRAM_BOT_TOKEN", "UPSTASH_REDIS_REST_URL", "UPSTASH_REDIS_REST_TOKEN"):
            with self.subTest(missing=missing):
                env = {k: v for k, v in ENV.items() if k != missing}
                build = Builder()
                app = webhook_app.create_app(env, build=build)
                with self.assertLogs(level=logging.ERROR) as logs:
                    status, _ = await call(app, body=text_update())
                self.assertEqual(status, 500)
                self.assertIn("bot is not configured", "\n".join(logs.output))
                self.assertEqual(build.apps, [])

    async def test_lifespan_is_acknowledged(self):
        app = webhook_app.create_app(ENV, build=Builder())
        incoming = [{"type": "lifespan.startup"}, {"type": "lifespan.shutdown"}]
        sent = []

        async def receive():
            return incoming.pop(0)

        async def send(message):
            sent.append(message["type"])

        await app({"type": "lifespan"}, receive, send)
        self.assertEqual(
            sent, ["lifespan.startup.complete", "lifespan.shutdown.complete"]
        )


class EndToEndTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        patcher = patch.object(webhook_app, "configure_logging")
        patcher.start()
        self.addCleanup(patcher.stop)

    async def test_text_update_is_fully_handled_before_response(self):
        fake = FakeRedis()
        client = client_for(fake)
        self.addCleanup(client._http.close)
        UpstashSpotSource(client).save([make_spot()], datetime.now(timezone.utc))
        events: list = []

        async def fake_send(*args, **kwargs):
            events.append("send_message")

        class Reader:
            async def read(self, prompt):
                return {"intent": "other"}

        class Writer:
            def __init__(self):
                self.prompts = []

            async def write(self, prompt):
                self.prompts.append(prompt)
                return "Hi there!"

        writer = Writer()
        env = {**ENV, "GEMINI_API_KEY": "gemini-test-key"}
        me = User(id=1, is_bot=True, first_name="Bot", username="test_bot")
        with patch.object(Bot, "get_me", AsyncMock(return_value=me)), patch.object(
            Bot, "send_message", AsyncMock(side_effect=fake_send)
        ) as send_message:
            app = webhook_app.create_app(
                env,
                build=lambda: webhook_app.build_bot(
                    env, client=client, reader=Reader(), writer=writer
                ),
            )
            status, _ = await call(app, body=text_update(), events=events)

        self.assertEqual(status, 200)
        send_message.assert_awaited_once()
        self.assertEqual(send_message.await_args.kwargs["chat_id"], 42)
        first_response = next(
            i
            for i, e in enumerate(events)
            if isinstance(e, dict) and e["type"] == "http.response.start"
        )
        self.assertLess(events.index("send_message"), first_response)
        self.assertTrue(any(c[0] == "INCR" for c in fake.commands))
        self.assertEqual(len(writer.prompts), 1)
        self.assertTrue(send_message.await_args.kwargs["text"].endswith("\n\nHi there!"))

    async def test_one_upstash_connection_pool_per_request(self):
        """A typed message makes several Upstash calls; they share one
        connection pool (one TLS handshake), which is closed afterwards."""
        import httpx

        from tests.fake_upstash import transport

        fake = FakeRedis()
        real_client = httpx.Client
        created: list[httpx.Client] = []

        def make_client(*args, **kwargs):
            kwargs.pop("transport", None)
            client = real_client(*args, transport=transport(fake), **kwargs)
            created.append(client)
            return client

        with patch("httpx.Client", make_client):
            seed = make_client()
            from date_plan_concierge.upstash import UpstashClient

            UpstashSpotSource(UpstashClient(URL, TOKEN, http=seed)).save(
                [make_spot()], datetime.now(timezone.utc)
            )
            seed.close()
            created.clear()

            class Reader:
                async def read(self, prompt):
                    return {"intent": "other"}

            class Writer:
                async def write(self, prompt):
                    return "Hi there!"

            env = {**ENV, "GEMINI_API_KEY": "gemini-test-key"}
            me = User(id=1, is_bot=True, first_name="Bot", username="test_bot")
            with patch.object(Bot, "get_me", AsyncMock(return_value=me)), patch.object(
                Bot, "send_message", AsyncMock()
            ) as send_message:
                app = webhook_app.create_app(
                    env,
                    build=lambda: webhook_app.build_bot(
                        env, reader=Reader(), writer=Writer()
                    ),
                )
                status, _ = await call(app, body=text_update())

        self.assertEqual(status, 200)
        send_message.assert_awaited_once()
        self.assertGreater(len(fake.commands), 3)
        self.assertEqual(len(created), 1)
        self.assertTrue(created[0].is_closed)


if __name__ == "__main__":
    unittest.main()
