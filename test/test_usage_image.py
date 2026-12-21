import io
import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from PIL import Image

import usage_image
from api_usage import DeepSeekUsageError, GptUsageError


GPT_USAGE = {
    "5h": {
        "remaining_percent": 25.0,
        "used_percent": 75.0,
        "reset_time": "12-15 17:29",
        "reset_in": "3h4m",
    },
    "week": {
        "remaining_percent": 67.5,
        "used_percent": 32.5,
        "reset_time": "12-22 00:21",
        "reset_in": "6d9h",
    },
    "user_level": "PLUS",
}

GPT_METRICS = {
    "cycle_cost_usd": 2.50,
    "cost_usd": 6.64,
    "cycle_tokens": 12_700_000,
    "cycle_cache_hit_percent": 94.81,
    "keys": [
        {"label": "wdy", "cycle_cost_usd": 2.50, "cost_usd": 6.637},
        {"label": "myh", "cycle_cost_usd": 0.0, "cost_usd": 0.003},
    ],
}

DEEPSEEK_USAGE = {
    "month": {
        "tokens": "1.1B",
        "cost_cny": 109.08,
    },
    "today": {
        "tokens": "143.1M",
        "cost_cny": 12.44,
    },
    "3d": {
        "cache_hit_percent": 98.65,
    },
}

AGY_USAGE = {
    "gemini": {
        "5h": {
            "remaining_percent": 90.37,
            "used_percent": 9.63,
            "reset_time": "2026-11-17T15:20:57Z",
            "reset_in": "4h",
        },
        "week": {
            "remaining_percent": 96.71,
            "used_percent": 3.29,
            "reset_time": "2026-11-24T10:20:57Z",
            "reset_in": "6d23h",
        },
    },
    "claude_gpt": {
        "5h": {
            "remaining_percent": 100.0,
            "used_percent": 0.0,
            "reset_time": "2026-11-17T16:46:43Z",
            "reset_in": "5h",
        },
        "week": {
            "remaining_percent": 92.1,
            "used_percent": 7.9,
            "reset_time": "2026-11-24T11:46:43Z",
            "reset_in": "7d0h",
        },
    },
}


class UsageImageTests(unittest.TestCase):
    def test_lists_the_registered_default_design(self):
        self.assertEqual(
            [design.name for design in usage_image.list_designs()],
            ["daily-grid", "ring-gauge", "big", "agy"],
        )

    def test_ring_gauge_design_renders_400x300(self):
        png = usage_image.render_usage_image(
            GPT_USAGE,
            DEEPSEEK_USAGE,
            updated_at=datetime(
                2026,
                7,
                17,
                14,
                30,
                tzinfo=timezone.utc,
            ),
            design="ring-gauge",
        )

        with Image.open(io.BytesIO(png)) as image:
            self.assertEqual(image.size, (400, 300))
            self.assertEqual(image.mode, "1")
            self.assertEqual(image.getpixel((0, 160)), 0)

    def test_big_design_renders_400x300_with_full_width_black_usage_band(self):
        png = usage_image.render_usage_image(
            GPT_USAGE,
            DEEPSEEK_USAGE,
            gpt_metrics=GPT_METRICS,
            updated_at=datetime(
                2026,
                7,
                17,
                14,
                30,
                tzinfo=timezone.utc,
            ),
            design="big",
        )

        with Image.open(io.BytesIO(png)) as image:
            self.assertEqual(image.size, (400, 300))
            self.assertEqual(image.mode, "1")
            self.assertEqual(image.getpixel((105, 240)), 0)
            self.assertEqual(image.getpixel((105, 282)), 0)
            self.assertEqual(image.getpixel((0, 240)), 0)
            self.assertEqual(image.getpixel((399, 299)), 0)

    def test_big_cpa_band_shows_aggregates_and_each_key(self):
        canvas = usage_image._Canvas()
        usage_image._draw_v3_cpa_metrics(
            canvas, GPT_METRICS, datetime(2026, 12, 15, tzinfo=timezone.utc)
        )
        text = [operation[1] for operation in canvas._text_ops]
        for value in (
            "USAGE", "CYCLE", "TOTAL", "CYCLE TOKENS", "12.7M", "CACHE HIT", "94.8%",
            "WDY", "MYH", "$0.0", "<$0.1",
        ):
            self.assertIn(value, text)
        self.assertEqual(text.count("$2.5"), 2)
        self.assertEqual(text.count("$6.6"), 2)
        self.assertNotIn("BY KEY", text)
        self.assertNotIn("LAST 3 DAYS", text)

    def test_big_cpa_band_rotates_extra_keys(self):
        labels = [f"KEY {index:02d}" for index in range(1, 7)]
        metrics = {
            **GPT_METRICS,
            "keys": [{"label": label, "cost_usd": 0} for label in labels],
        }
        moment = datetime(2026, 12, 15, tzinfo=timezone.utc)
        screens = []
        for when in (moment, moment + timedelta(minutes=15)):
            canvas = usage_image._Canvas()
            usage_image._draw_v3_cpa_metrics(canvas, metrics, when)
            screens.append({operation[1] for operation in canvas._text_ops})

        self.assertEqual(set(labels) & (screens[0] | screens[1]), set(labels))
        self.assertFalse(set(labels) & screens[0] & screens[1])

    def test_big_design_shows_rounded_weekly_quota_and_reset_without_five_hours(self):
        canvas = usage_image._Canvas()
        usage_image._draw_v3_gpt(canvas, {**GPT_USAGE, "user_level": "PROLITE"})

        text_values = [operation[1] for operation in canvas._text_ops]
        for value in ("GPT", "WEEKLY", "PRO", "68", "REMAINING", "RESET", "6D9H"):
            self.assertIn(value, text_values)
        for value in ("25", "67.5", "3H4M", "RESETS IN", "12-22 00:21  UTC+8"):
            self.assertNotIn(value, text_values)

    def test_rejects_unknown_and_duplicate_designs(self):
        current = datetime(2026, 7, 18, tzinfo=timezone.utc)
        with self.assertRaisesRegex(ValueError, "unknown design"):
            usage_image.resolve_design_name("missing", current)

        duplicate_designs = (
            usage_image._FunctionDesign("same", "", lambda context: b""),
            usage_image._FunctionDesign("same", "", lambda context: b""),
        )
        with self.assertRaisesRegex(ValueError, "duplicate design name"):
            usage_image.resolve_design_name(
                "rotate",
                current,
                designs=duplicate_designs,
            )

    def test_reset_units_are_rendered_in_uppercase(self):
        canvas = usage_image._Canvas()
        usage_image._draw_progress(
            canvas,
            left=14,
            right=190,
            top=79,
            label="5 HOUR",
            percent=25.0,
            reset_in="5d13h",
        )

        text_values = [operation[1] for operation in canvas._text_ops]
        self.assertIn("RESET 5D13H", text_values)

    def test_usage_percentages_are_rounded_to_whole_numbers(self):
        self.assertEqual(usage_image._whole_number(67.5, "%"), "68%")

    def test_cache_hit_keeps_one_decimal(self):
        canvas = usage_image._Canvas()
        usage_image._draw_deepseek(canvas, DEEPSEEK_USAGE)

        text_values = [operation[1] for operation in canvas._text_ops]
        self.assertIn("98.7%", text_values)

    def test_chip_background_has_small_rounded_corners(self):
        canvas = usage_image._Canvas()
        usage_image._draw_chip_background(
            canvas,
            left=10,
            top=10,
            right=50,
            bottom=20,
            fill=0,
        )

        self.assertEqual(
            canvas.image.getpixel(
                (usage_image._s(10), usage_image._s(10))
            ),
            255,
        )
        self.assertEqual(
            canvas.image.getpixel(
                (usage_image._s(30), usage_image._s(10))
            ),
            0,
        )

    def test_deepseek_has_api_chip_next_to_title(self):
        canvas = usage_image._Canvas()
        usage_image._draw_deepseek(canvas, DEEPSEEK_USAGE)

        api_operations = [
            operation
            for operation in canvas._text_ops
            if operation[1] == "API"
        ]
        self.assertEqual(len(api_operations), 1)
        self.assertEqual(api_operations[0][4], 255)

    def test_big_design_deepseek_band_has_inverted_api_chip(self):
        canvas = usage_image._Canvas()
        usage_image._draw_v3_deepseek(canvas, DEEPSEEK_USAGE)

        api_operations = [
            operation
            for operation in canvas._text_ops
            if operation[1] == "API"
        ]
        self.assertEqual(len(api_operations), 1)
        self.assertEqual(api_operations[0][4], 0)

    def test_daily_slogan_is_stable_and_rotates_by_utc_plus_eight_day(self):
        current = datetime(
            2026,
            7,
            17,
            0,
            tzinfo=timezone.utc,
        )
        later_same_day = datetime(
            2026,
            7,
            17,
            15,
            tzinfo=timezone.utc,
        )
        next_day = datetime(
            2026,
            7,
            17,
            16,
            tzinfo=timezone.utc,
        )

        self.assertTrue(usage_image.daily_slogan(current).isascii())
        self.assertEqual(
            usage_image.daily_slogan(current),
            usage_image.daily_slogan(later_same_day),
        )
        self.assertFalse(usage_image.daily_slogan(next_day).isascii())

    def test_design_scheduler_rotates_two_designs_daily(self):
        designs = (
            usage_image._FunctionDesign("alpha", "", lambda context: b""),
            usage_image._FunctionDesign("beta", "", lambda context: b""),
        )
        start = datetime(2026, 7, 18, tzinfo=timezone.utc)
        names = [
            usage_image.resolve_design_name(
                "rotate",
                start + timedelta(days=offset),
                designs=designs,
            )
            for offset in range(28)
        ]

        self.assertTrue(
            all(names[index] != names[index - 1] for index in range(1, 28))
        )

    def test_default_rotation_excludes_manual_big_design(self):
        start = datetime(2026, 7, 18, tzinfo=timezone.utc)
        names = [
            usage_image.resolve_design_name(
                "rotate",
                start + timedelta(days=offset),
            )
            for offset in range(28)
        ]

        self.assertEqual(set(names), {"daily-grid", "ring-gauge"})
        self.assertEqual(
            usage_image.resolve_design_name("big", start),
            "big",
        )

    def test_design_scheduler_cycles_registered_designs_daily(self):
        designs = tuple(
            usage_image._FunctionDesign(
                name,
                "",
                lambda context: b"",
            )
            for name in ("alpha", "beta", "gamma")
        )
        start = datetime(2026, 7, 18, tzinfo=timezone.utc)
        names = [
            usage_image.resolve_design_name(
                "rotate",
                start + timedelta(days=offset),
                designs=designs,
            )
            for offset in range(42)
        ]

        self.assertEqual(names[3:6], names[:3])
        self.assertEqual(set(names[:3]), {"alpha", "beta", "gamma"})

    def test_daily_slogans_repeat_after_28_days_and_alternate_languages(self):
        start = datetime(2026, 7, 18, tzinfo=timezone.utc)
        slogans = [
            usage_image.daily_slogan(
                start + timedelta(days=offset)
            )
            for offset in range(56)
        ]
        self.assertEqual(len(set(slogans[:28])), 28)
        self.assertEqual(slogans[:28], slogans[28:])
        languages = [
            "english" if slogan.isascii() else "chinese"
            for slogan in slogans
        ]

        self.assertTrue(
            all(
                languages[index] != languages[index - 1]
                for index in range(1, len(languages))
            )
        )

    def test_renders_400x300_1bit_png(self):
        png = usage_image.render_usage_image(
            GPT_USAGE,
            DEEPSEEK_USAGE,
            updated_at=datetime(
                2026,
                7,
                17,
                14,
                30,
                tzinfo=timezone.utc,
            ),
        )

        self.assertLess(len(png), 2 * 1024 * 1024)
        with Image.open(io.BytesIO(png)) as image:
            self.assertEqual(image.format, "PNG")
            self.assertEqual(image.size, (400, 300))
            self.assertEqual(image.mode, "1")
            self.assertTrue(
                all(value in (0, 255) for _, value in image.getcolors())
            )

    def test_progress_bar_matches_percentage(self):
        png = usage_image.render_usage_image(
            GPT_USAGE,
            DEEPSEEK_USAGE,
            updated_at=datetime(
                2026,
                7,
                17,
                tzinfo=timezone.utc,
            ),
            design="daily-grid",
        )

        with Image.open(io.BytesIO(png)) as image:
            self.assertEqual(image.getpixel((30, 132)), 0)
            self.assertGreater(image.getpixel((100, 131)), 128)

    def test_renders_partial_data(self):
        png = usage_image.render_usage_image(
            None,
            DEEPSEEK_USAGE,
            updated_at=datetime(
                2026,
                7,
                17,
                tzinfo=timezone.utc,
            ),
        )

        with Image.open(io.BytesIO(png)) as image:
            self.assertEqual(image.size, (400, 300))
            self.assertIsNotNone(image.getbbox())

    def test_collect_usage_keeps_successful_provider(self):
        with (
            patch(
                "usage_image.usage_gpt",
                side_effect=GptUsageError("GPT unavailable"),
            ),
            patch(
                "usage_image.usage_deepseek",
                return_value=DEEPSEEK_USAGE,
            ),
        ):
            result = usage_image.collect_usage(
                "both",
                gpt_api_key="gpt-key",
                deepseek_dashboard_token="dashboard-token",
            )

        self.assertIsNone(result.gpt)
        self.assertEqual(result.deepseek, DEEPSEEK_USAGE)
        self.assertEqual(result.errors, {"gpt": "GPT unavailable"})
        self.assertTrue(result.has_data)

    def test_page_one_uses_its_plus_account_for_both_layouts(self):
        for design in ("daily-grid", "ring-gauge"):
            with (
                self.subTest(design=design),
                patch.dict(os.environ, {"CPA_PLUS_QUOTA_ACCOUNT": "plus@example.com"}),
                patch("usage_image.usage_gpt", return_value=GPT_USAGE) as mock_quota,
                patch("usage_image.usage_gpt_metrics") as mock_metrics,
            ):
                _, result = usage_image.generate_usage_image(
                    "gpt", gpt_api_key="test-cpa-key", design=design
                )

            mock_quota.assert_called_once_with(
                api_key="test-cpa-key", timeout=10, live_only=True,
                account="plus@example.com", subscription="plus",
            )
            mock_metrics.assert_not_called()
            self.assertEqual(result.gpt, GPT_USAGE)

    def test_generate_big_uses_cpa_file_for_quota_and_metrics(self):
        with (
            tempfile.TemporaryDirectory() as directory,
            patch.dict(os.environ, {
                "CPA_MGMT_KEY": "",
                "CPA_BIG_QUOTA_ACCOUNT": "new@example.com",
            }),
            patch("usage_image.usage_gpt", return_value=GPT_USAGE) as mock_quota,
            patch("usage_image.usage_gpt_metrics", return_value=GPT_METRICS) as mock_metrics,
            patch("usage_image.usage_deepseek") as mock_deepseek,
        ):
            key_file = Path(directory) / "cpa_mgmt_key"
            key_file.write_text("test-cpa-key\n", encoding="utf-8")
            png, result = usage_image.generate_usage_image(
                "gpt", cpa_mgmt_key_file=key_file, design="big"
            )

        mock_quota.assert_called_once_with(
            api_key="test-cpa-key",
            timeout=10,
            live_only=True,
            account="new@example.com",
            subscription="pro",
        )
        mock_metrics.assert_called_once_with(api_key="test-cpa-key", timeout=10)
        mock_deepseek.assert_not_called()
        self.assertEqual(result.gpt_metrics, GPT_METRICS)
        with Image.open(io.BytesIO(png)) as image:
            self.assertEqual(image.size, (400, 300))

    def test_generate_big_keeps_quota_when_cpa_metrics_fail(self):
        with (
            patch("usage_image.usage_gpt", return_value=GPT_USAGE),
            patch(
                "usage_image.usage_gpt_metrics",
                side_effect=GptUsageError("CPA metrics unavailable"),
            ),
        ):
            _, result = usage_image.generate_usage_image(
                "gpt", gpt_api_key="test-cpa-key", design="big"
            )

        self.assertEqual(result.gpt, GPT_USAGE)
        self.assertEqual(result.errors, {"gpt_metrics": "CPA metrics unavailable"})

    def test_generate_rejects_when_all_providers_fail(self):
        with (
            patch(
                "usage_image.usage_gpt",
                side_effect=GptUsageError("GPT unavailable"),
            ),
            patch(
                "usage_image.usage_deepseek",
                side_effect=DeepSeekUsageError("DeepSeek unavailable"),
            ),
        ):
            with self.assertRaisesRegex(
                usage_image.UsageImageError,
                "No usage provider returned data",
            ):
                usage_image.generate_usage_image(
                    gpt_api_key="gpt-key",
                    deepseek_dashboard_token="dashboard-token",
                )

    def test_rejects_timezone_naive_updated_at(self):
        with self.assertRaisesRegex(ValueError, "timezone-aware"):
            usage_image.render_usage_image(
                GPT_USAGE,
                DEEPSEEK_USAGE,
                updated_at=datetime(2026, 7, 17),
            )

    def test_agy_design_renders_400x300_with_all_groups(self):
        png = usage_image.render_usage_image(
            None,
            None,
            agy_usage=AGY_USAGE,
            updated_at=datetime(
                2026,
                11,
                17,
                11,
                46,
                tzinfo=timezone.utc,
            ),
            design="agy",
        )

        with Image.open(io.BytesIO(png)) as image:
            self.assertEqual(image.size, (400, 300))
            self.assertEqual(image.mode, "1")
            self.assertEqual(image.getpixel((0, 100)), 255)
            self.assertEqual(image.getpixel((0, 250)), 0)

    def test_agy_design_renders_expected_model_chips(self):
        captured_texts = []
        original_finalize = usage_image._Canvas.finalize

        def spy_finalize(canvas_self):
            captured_texts.extend(op[1] for op in canvas_self._text_ops)
            return original_finalize(canvas_self)

        with patch.object(usage_image._Canvas, "finalize", spy_finalize):
            usage_image.render_usage_image(
                None,
                None,
                agy_usage=AGY_USAGE,
                updated_at=datetime(2026, 11, 24, 2, 50, tzinfo=timezone.utc),
                design="agy",
            )

        self.assertIn("CARBON · NEON · HELIUM", captured_texts)
        self.assertIn("OPUS · SONNET", captured_texts)
        self.assertNotIn("ARGON", captured_texts)
        self.assertTrue(
            all("USED" not in value and "REMAINING" not in value for value in captured_texts)
        )

    def test_agy_design_renders_full_100_percent_without_overflow(self):
        full_usage = {
            "gemini": {
                "5h": {"remaining_percent": 100.0, "reset_in": "5h"},
                "week": {"remaining_percent": 100.0, "reset_in": "7d0h"},
            },
            "claude_gpt": {
                "5h": {"remaining_percent": 100.0, "reset_in": "5h"},
                "week": {"remaining_percent": 100.0, "reset_in": "7d0h"},
            },
        }
        png = usage_image.render_usage_image(
            None,
            None,
            agy_usage=full_usage,
            updated_at=datetime(2026, 11, 24, 2, 50, tzinfo=timezone.utc),
            design="agy",
        )

        with Image.open(io.BytesIO(png)) as image:
            self.assertEqual(image.size, (400, 300))
            self.assertEqual(image.mode, "1")
            # Keep a clear white gap directly to the left of the x=237 divider.
            self.assertEqual(image.getpixel((233, 125)), 255)

    def test_generate_agy_design_auto_selects_agy_provider(self):
        with patch("usage_image.usage_agy", return_value=AGY_USAGE) as mocked_agy:
            png, collection = usage_image.generate_usage_image(design="agy")

        mocked_agy.assert_called_once()
        self.assertEqual(collection.agy, AGY_USAGE)
        with Image.open(io.BytesIO(png)) as image:
            self.assertEqual(image.size, (400, 300))
            self.assertEqual(image.mode, "1")


if __name__ == "__main__":
    unittest.main()
