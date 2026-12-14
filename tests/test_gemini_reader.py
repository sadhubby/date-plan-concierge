import asyncio
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from date_plan_concierge.chat_logic import READING_SCHEMA, SYSTEM_INSTRUCTION
from date_plan_concierge.chat_reply import WRITER_INSTRUCTION
from date_plan_concierge.gemini_reader import GeminiReader, GeminiWriter, ReaderUnavailable


def fake_client(**kwargs):
    generate = AsyncMock(**kwargs)
    client = SimpleNamespace(aio=SimpleNamespace(models=SimpleNamespace(generate_content=generate)))
    return client, generate


class GeminiReaderTests(unittest.IsolatedAsyncioTestCase):
    async def test_read_sends_model_prompt_and_schema_and_parses_json(self):
        client, generate = fake_client(return_value=SimpleNamespace(text='{"intent": "other"}'))

        result = await GeminiReader("KEY", "gemini-test", client=client).read("PROMPT")

        self.assertEqual(result, {"intent": "other"})
        kwargs = generate.await_args.kwargs
        self.assertEqual(kwargs["model"], "gemini-test")
        self.assertEqual(kwargs["contents"], "PROMPT")
        config = kwargs["config"]
        self.assertEqual(config.response_mime_type, "application/json")
        self.assertEqual(config.response_json_schema, READING_SCHEMA)
        self.assertEqual(config.system_instruction, SYSTEM_INSTRUCTION)

    async def test_failures_become_reader_unavailable_without_details(self):
        async def slow(**_kwargs):
            await asyncio.sleep(1)

        cases = [
            ({"side_effect": Exception("bad key AIzaSECRET")}, 15.0),
            ({"side_effect": slow}, 0.01),
            ({"return_value": SimpleNamespace(text="not json")}, 15.0),
            ({"return_value": SimpleNamespace(text='["list"]')}, 15.0),
            ({"return_value": SimpleNamespace(text=None)}, 15.0),
        ]
        for kwargs, timeout in cases:
            with self.subTest(kwargs=kwargs):
                client, _ = fake_client(**kwargs)
                reader = GeminiReader("KEY", "m", timeout=timeout, client=client)
                with self.assertRaises(ReaderUnavailable) as caught:
                    await reader.read("PROMPT")
                self.assertNotIn("AIzaSECRET", str(caught.exception))

    async def test_reason_includes_http_status_but_not_message(self):
        class ApiError(Exception):
            code = 429

        client, _ = fake_client(side_effect=ApiError("quota for key AIzaSECRET"))
        with self.assertRaises(ReaderUnavailable) as caught:
            await GeminiReader("KEY", "m", client=client).read("PROMPT")
        self.assertEqual(str(caught.exception), "ApiError 429")
        self.assertNotIn("AIzaSECRET", str(caught.exception))

    def test_builds_real_client_with_key(self):
        with patch("date_plan_concierge.gemini_reader.genai.Client") as client_class:
            GeminiReader("KEY", "m")
        client_class.assert_called_once_with(api_key="KEY")



class GeminiWriterTests(unittest.IsolatedAsyncioTestCase):
    async def test_writer_returns_text(self):
        client, generate = fake_client(return_value=SimpleNamespace(text="Here you go!"))
        text = await GeminiWriter("KEY", "gemini-test", client=client).write("PROMPT")
        self.assertEqual(text, "Here you go!")
        kwargs = generate.await_args.kwargs
        self.assertEqual((kwargs["model"], kwargs["contents"]), ("gemini-test", "PROMPT"))
        self.assertEqual(kwargs["config"].system_instruction, WRITER_INSTRUCTION)
        self.assertIsNone(kwargs["config"].response_mime_type)

    async def test_writer_wraps_errors_and_timeout(self):
        async def slow(**_kwargs):
            await asyncio.sleep(1)

        class ApiError(Exception):
            code = 403

        for kwargs, timeout in (({"side_effect": ApiError("key AIzaSECRET")}, 10.0), ({"side_effect": slow}, 0.01)):
            with self.subTest(kwargs=kwargs):
                client, _ = fake_client(**kwargs)
                with self.assertRaises(ReaderUnavailable) as caught:
                    await GeminiWriter("KEY", "m", timeout=timeout, client=client).write("PROMPT")
                self.assertNotIn("AIzaSECRET", str(caught.exception))

    def test_writer_default_timeout_is_ten_seconds(self):
        client, _ = fake_client()
        self.assertEqual(GeminiWriter("KEY", "m", client=client)._timeout, 10.0)

if __name__ == "__main__":
    unittest.main()
