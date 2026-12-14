import unittest
from datetime import date

from date_plan_concierge.chat_service import DEFAULT_GEMINI_MODEL
from date_plan_concierge.settings import (
    GeminiSettings,
    gemini_settings,
    positive_int_setting,
    today_in_manila,
    webhook_secret,
)


class SettingsTests(unittest.TestCase):
    def test_positive_int_setting(self):
        self.assertEqual(positive_int_setting("N", 7, {}), 7)
        self.assertEqual(positive_int_setting("N", 7, {"N": "  "}), 7)
        self.assertEqual(positive_int_setting("N", 7, {"N": "5"}), 5)
        for bad in ("0", "-1", "lots", "٣", "1.5"):
            with self.subTest(value=bad):
                with self.assertRaisesRegex(ValueError, "^N must be a positive whole number.$"):
                    positive_int_setting("N", 7, {"N": bad})

    def test_gemini_settings(self):
        self.assertIsNone(gemini_settings({}))
        self.assertIsNone(gemini_settings({"GEMINI_API_KEY": "  "}))
        self.assertEqual(
            gemini_settings({"GEMINI_API_KEY": " key "}),
            GeminiSettings("key", DEFAULT_GEMINI_MODEL, 10, 200),
        )
        self.assertEqual(
            gemini_settings(
                {
                    "GEMINI_API_KEY": "key",
                    "GEMINI_MODEL": "m",
                    "GEMINI_MAX_PER_MINUTE": "3",
                    "GEMINI_MAX_PER_DAY": "50",
                }
            ),
            GeminiSettings("key", "m", 3, 50),
        )

    def test_webhook_secret(self):
        self.assertIsNone(webhook_secret({}))
        self.assertIsNone(webhook_secret({"TELEGRAM_WEBHOOK_SECRET": " "}))
        self.assertEqual(
            webhook_secret({"TELEGRAM_WEBHOOK_SECRET": "abc_DEF-123"}), "abc_DEF-123"
        )
        for bad in ("has space", "x" * 257, "semi;colon"):
            with self.subTest(value=bad[:20]):
                with self.assertRaisesRegex(ValueError, "TELEGRAM_WEBHOOK_SECRET"):
                    webhook_secret({"TELEGRAM_WEBHOOK_SECRET": bad})

    def test_today_in_manila_is_a_date(self):
        self.assertIsInstance(today_in_manila(), date)


if __name__ == "__main__":
    unittest.main()
