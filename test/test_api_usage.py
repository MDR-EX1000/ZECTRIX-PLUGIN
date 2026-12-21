import json
import os
import subprocess
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlparse

import api_usage


class _FakeResponse:
    def __init__(self, payload):
        self._body = json.dumps(payload).encode("utf-8")

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, traceback):
        return False

    def read(self):
        return self._body


def _success_payload(biz_data):
    return {
        "code": 0,
        "msg": "",
        "data": {
            "biz_code": 0,
            "biz_msg": "",
            "biz_data": biz_data,
        },
    }


class CompactTokensTests(unittest.TestCase):
    def test_formats_and_promotes_units(self):
        cases = {
            0: "0.0",
            999: "999.0",
            1_000: "1.0K",
            1_250: "1.3K",
            999_999: "1.0M",
            1_234_567: "1.2M",
            999_999_999: "1.0B",
            1_099_602_059: "1.1B",
        }

        for tokens, expected in cases.items():
            with self.subTest(tokens=tokens):
                self.assertEqual(api_usage.format_token_count(tokens), expected)


class GptUsageTests(unittest.TestCase):
    def test_maps_live_cpa_quota_and_uses_key_override(self):
        payload = {
            "quota": {
                "plan_type": "plus",
                "primary_5h_left_pct": 73,
                "primary_5h_used_pct": 27,
                "primary_reset_cst": "12-15 17:29",
                "primary_countdown": "3小时4分后重置",
                "secondary_7d_left_pct": "94.5",
                "secondary_7d_used_pct": "5.5",
                "secondary_reset_cst": "12-22 00:21",
                "secondary_countdown": "6天9小时56分后重置",
            }
        }

        with (
            patch.dict(os.environ, {"CPA_MGMT_KEY": "environment-key"}),
            patch("api_usage.build_opener") as mocked_opener,
        ):
            open_request = mocked_opener.return_value.open
            open_request.return_value = _FakeResponse(payload)
            result = api_usage.usage_gpt(api_key="explicit-key", timeout=4)

        request = open_request.call_args.args[0]
        self.assertEqual(request.full_url, api_usage.CPA_QUOTA_URL)
        self.assertEqual(request.get_method(), "GET")
        self.assertEqual(request.get_header("Authorization"), "Bearer explicit-key")
        self.assertEqual(open_request.call_args.kwargs, {"timeout": 4})
        self.assertEqual(
            result,
            {
                "5h": {
                    "remaining_percent": 73.0,
                    "used_percent": 27.0,
                    "reset_time": "12-15 17:29",
                    "reset_in": "3h4m",
                },
                "week": {
                    "remaining_percent": 94.5,
                    "used_percent": 5.5,
                    "reset_time": "12-22 00:21",
                    "reset_in": "6d9h",
                },
                "user_level": "PLUS",
            },
        )

    def test_defaults_to_plus_and_handles_missing_reset_metadata(self):
        payload = {
            "quota": {
                "primary_5h_used_pct": 0,
                "primary_5h_left_pct": 100,
                "secondary_7d_used_pct": 0,
                "secondary_7d_left_pct": 100,
                "secondary_countdown": "已重置",
            }
        }
        with patch("api_usage.build_opener") as mocked_opener:
            mocked_opener.return_value.open.return_value = _FakeResponse(payload)
            result = api_usage.usage_gpt(api_key="test-key")

        self.assertEqual(result["user_level"], "PLUS")
        self.assertIsNone(result["5h"]["reset_in"])
        self.assertEqual(result["week"]["reset_in"], "now")

    def test_uses_pro_lite_single_window_as_weekly_quota(self):
        payload = {
            "quota": {
                "source": "live (wham/usage)",
                "email": "new@example.com",
                "plan_type": "prolite",
                "primary_5h_left_pct": 63,
                "primary_5h_used_pct": 37,
                "primary_reset_cst": "12-22 00:21",
                "primary_countdown": "6天9小时后重置",
                "secondary_7d_left_pct": 100,
                "secondary_7d_used_pct": 0,
            }
        }
        with patch("api_usage._cpa_payload", return_value=payload) as request:
            result = api_usage.usage_gpt(
                api_key="test-key", account="NEW@example.com", subscription="pro"
            )

        request.assert_called_once_with(api_usage.CPA_QUOTA_URL + "?plan=pro", "test-key", 10)
        self.assertEqual(
            result,
            {
                "user_level": "PROLITE",
                "week": {
                    "remaining_percent": 63.0,
                    "used_percent": 37.0,
                    "reset_time": "12-22 00:21",
                    "reset_in": "6d9h",
                },
            },
        )

    def test_plus_quota_never_displays_a_pro_response_or_cached_headers(self):
        for quota, error in (
            ({"source": "live (wham/usage)", "plan_type": "prolite"}, "different GPT subscription"),
            ({"source": "cached headers", "plan_type": "plus"}, "did not return live"),
        ):
            with (
                self.subTest(quota=quota),
                patch("api_usage._cpa_payload", return_value={"quota": quota}) as request,
                self.assertRaisesRegex(api_usage.GptUsageError, error),
            ):
                api_usage.usage_gpt(api_key="test-key", subscription="plus")
            request.assert_called_once_with(api_usage.CPA_QUOTA_URL + "?plan=plus", "test-key", 10)

    def test_rejects_accountless_cache_or_a_different_live_account(self):
        for quota, error in (
            ({"source": "headers"}, "did not return live"),
            ({"source": "live (wham/usage)", "email": "old@example.com"}, "different GPT account"),
        ):
            with (
                self.subTest(source=quota["source"]),
                patch("api_usage._cpa_payload", return_value={"quota": quota}),
                self.assertRaisesRegex(api_usage.GptUsageError, error),
            ):
                api_usage.usage_gpt(api_key="test-key", account="new@example.com")

    def test_compacts_countdowns_for_eink(self):
        for value, expected in (
            ("3小时后重置", "3h"),
            ("45分后重置", "45m"),
            ("1天2小时0分后重置", "1d2h"),
            ("0分后重置", "now"),
            ("无法获取", None),
        ):
            with self.subTest(value=value):
                self.assertEqual(api_usage._compact_countdown(value), expected)

    def test_requires_cpa_key(self):
        with patch.dict(os.environ, {"CPA_MGMT_KEY": ""}):
            with self.assertRaisesRegex(api_usage.GptUsageError, "CPA_MGMT_KEY"):
                api_usage.usage_gpt()

    def test_handles_http_error_and_uses_environment_key(self):
        with (
            patch.dict(os.environ, {"CPA_MGMT_KEY": "environment-key"}),
            patch("api_usage.build_opener") as mocked_opener,
        ):
            open_request = mocked_opener.return_value.open
            open_request.side_effect = HTTPError(
                api_usage.CPA_QUOTA_URL, 401, "Unauthorized", None, None
            )
            with self.assertRaisesRegex(api_usage.GptUsageError, "HTTP 401"):
                api_usage.usage_gpt()

        request = open_request.call_args.args[0]
        self.assertEqual(request.get_header("Authorization"), "Bearer environment-key")

    def test_fails_gracefully_on_missing_quota_fields(self):
        with patch("api_usage.build_opener") as mocked_opener:
            mocked_opener.return_value.open.return_value = _FakeResponse({"quota": {}})
            with self.assertRaisesRegex(api_usage.GptUsageError, "primary_5h_left_pct"):
                api_usage.usage_gpt(api_key="test-key")

    def test_reads_cycle_tokens_cache_rate_and_spend_separately_from_all_time_and_rolling_metrics(self):
        payload = {
            "totals": {
                "cycle_cost_usd": 2,
                "total_cost_usd": 99.003,
                "cycle_tokens": 42_000,
                "cycle_cache_hit_rate_pct": 91.7,
                "cache_hit_rate_72h_pct": 7.0,
            },
            "by_key": [
                {"label": "Workspace", "cycle_cost_usd": 2, "total_cost_usd": 99},
                {
                    "label": "sk-replaced",
                    "api_key_masked": "sk-example...AB12",
                    "cycle_cost_usd": 0,
                    "total_cost_usd": 0.003,
                },
            ],
        }
        with patch("api_usage.build_opener") as mocked_opener:
            open_request = mocked_opener.return_value.open
            open_request.return_value = _FakeResponse(payload)
            result = api_usage.usage_gpt_metrics(api_key="test-key")

        self.assertEqual(open_request.call_args.args[0].full_url, api_usage.CPA_DASHBOARD_URL)
        self.assertEqual(result, {
            "cycle_cost_usd": 2.0,
            "cost_usd": 99.003,
            "cycle_tokens": 42_000,
            "cycle_cache_hit_percent": 91.7,
            "cache_hit_percent": 7.0,
            "keys": [
                {"label": "Workspace", "cycle_cost_usd": 2.0, "cost_usd": 99.0},
                {"label": "KEY …AB12", "cycle_cost_usd": 0.0, "cost_usd": 0.003},
            ],
        })

    def test_custom_aliases_follow_key_identity_when_cost_order_changes(self):
        masked_a = "sk-example...A123"
        masked_b = "sk-example...B456"
        rows = [
            {"api_key_masked": masked_b, "label": "API label", "total_cost_usd": 5},
            {"api_key_masked": masked_a, "label": "API label", "total_cost_usd": 1},
        ]
        payload = {"totals": {"cache_hit_rate_72h_pct": 95.0}, "by_key": rows}
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "cpa_key_labels.json"
            path.write_text(
                json.dumps({masked_a: "workspace-a", masked_b: "workspace-b"}),
                encoding="utf-8",
            )
            with (
                patch.dict(os.environ, {"CPA_KEY_LABELS_FILE": str(path)}),
                patch("api_usage._cpa_payload", return_value=payload),
            ):
                result = api_usage.usage_gpt_metrics(api_key="test-key")

        self.assertEqual(result["keys"], [
            {"label": "workspace-b", "cycle_cost_usd": None, "cost_usd": 5.0},
            {"label": "workspace-a", "cycle_cost_usd": None, "cost_usd": 1.0},
        ])
        self.assertIsNone(result["cycle_tokens"])
        self.assertIsNone(result["cycle_cache_hit_percent"])


class DeepSeekUsageTests(unittest.TestCase):
    def test_aggregates_requested_metrics(self):
        jul_1 = 1_782_864_000
        jul_15 = 1_784_073_600
        jul_16 = 1_784_160_000
        jul_17 = 1_784_246_400
        jul_18 = 1_784_332_800
        amount_payload = _success_payload(
            {
                "series": [
                    {
                        "buckets": [
                            {
                                "time": jul_1,
                                "usage": {
                                    "RESPONSE_TOKEN": 100,
                                    "PROMPT_CACHE_HIT_TOKEN": 200,
                                    "PROMPT_CACHE_MISS_TOKEN": 300,
                                },
                            },
                            {
                                "time": jul_15,
                                "usage": {
                                    "RESPONSE_TOKEN": 10,
                                    "PROMPT_CACHE_HIT_TOKEN": 90,
                                    "PROMPT_CACHE_MISS_TOKEN": 10,
                                },
                            },
                            {
                                "time": jul_16,
                                "usage": {
                                    "RESPONSE_TOKEN": 20,
                                    "PROMPT_CACHE_HIT_TOKEN": 80,
                                    "PROMPT_CACHE_MISS_TOKEN": 20,
                                },
                            },
                            {
                                "time": jul_17,
                                "usage": {
                                    "RESPONSE_TOKEN": 30,
                                    "PROMPT_CACHE_HIT_TOKEN": 70,
                                    "PROMPT_CACHE_MISS_TOKEN": 30,
                                },
                            },
                        ]
                    }
                ]
            }
        )
        cost_payload = _success_payload(
            {
                "data": [
                    {
                        "currency": "CNY",
                        "series": [
                            {
                                "buckets": [
                                    {"time": jul_1, "cost": "1.235"},
                                    {"time": jul_15, "cost": "0.1"},
                                    {"time": jul_16, "cost": "0.2"},
                                    {"time": jul_17, "cost": "0.3"},
                                ]
                            }
                        ],
                    },
                    {
                        "currency": "USD",
                        "series": [
                            {
                                "buckets": [
                                    {"time": jul_17, "cost": "999"}
                                ]
                            }
                        ],
                    },
                ]
            }
        )

        with patch(
            "api_usage.urlopen",
            side_effect=[
                _FakeResponse(amount_payload),
                _FakeResponse(cost_payload),
            ],
        ) as mocked_urlopen:
            result = api_usage.usage_deepseek(
                dashboard_token="dashboard-token",
                now=datetime(
                    2026,
                    7,
                    17,
                    12,
                    tzinfo=timezone.utc,
                ),
            )

        self.assertEqual(
            result,
            {
                "month": {
                    "tokens": "960.0",
                    "cost_cny": 1.8,
                },
                "today": {
                    "tokens": "130.0",
                    "cost_cny": 0.3,
                },
                "3d": {
                    "cache_hit_percent": 80.0,
                },
            },
        )
        self.assertEqual(mocked_urlopen.call_count, 2)

        amount_request = mocked_urlopen.call_args_list[0].args[0]
        amount_query = parse_qs(urlparse(amount_request.full_url).query)
        self.assertEqual(amount_query["start"], [str(jul_1)])
        self.assertEqual(amount_query["end"], [str(jul_18)])
        self.assertEqual(amount_query["tz"], ["0"])
        self.assertEqual(
            amount_request.get_header("Authorization"),
            "Bearer dashboard-token",
        )

    def test_returns_none_when_three_day_cache_usage_is_zero(self):
        start = datetime(2026, 7, 17, tzinfo=timezone.utc)
        payload = {
            "series": [
                {
                    "buckets": [
                        {
                            "time": int(start.timestamp()),
                            "usage": {
                                "RESPONSE_TOKEN": 10,
                                "PROMPT_CACHE_HIT_TOKEN": 0,
                                "PROMPT_CACHE_MISS_TOKEN": 0,
                            },
                        }
                    ]
                }
            ]
        }

        totals = api_usage._deepseek_token_totals(
            payload,
            start,
            datetime(2026, 7, 18, tzinfo=timezone.utc),
        )

        self.assertIsNone(
            api_usage._cache_hit_percent(
                totals["cache_hit"],
                totals["cache_miss"],
            )
        )

    def test_raises_on_dashboard_business_error(self):
        error_payload = {
            "code": 40003,
            "msg": "Authorization Failed (invalid token)",
            "data": None,
        }

        with patch(
            "api_usage.urlopen",
            return_value=_FakeResponse(error_payload),
        ):
            with self.assertRaisesRegex(
                api_usage.DeepSeekUsageError,
                "40003.*Authorization Failed",
            ):
                api_usage.usage_deepseek(
                    dashboard_token="expired-token",
                    now=datetime(
                        2026,
                        7,
                        17,
                        tzinfo=timezone.utc,
                    ),
                )

    def test_rejects_timezone_naive_now(self):
        with self.assertRaisesRegex(
            ValueError,
            "timezone-aware",
        ):
            api_usage.usage_deepseek(
                dashboard_token="dashboard-token",
                now=datetime(2026, 7, 17),
            )


class AgyUsageTests(unittest.TestCase):
    def test_parses_agy_json_buckets(self):
        sample_payload = {
            "status": "SUCCESS",
            "command": {
                "name": "usage",
                "data": {
                    "groups": [
                        {
                            "name": "Gemini Models",
                            "buckets": [
                                {
                                    "id": "gemini-weekly",
                                    "window": "weekly",
                                    "remaining_fraction": 0.9671,
                                    "reset_time": "2026-11-24T10:20:57Z",
                                },
                                {
                                    "id": "gemini-5h",
                                    "window": "5h",
                                    "remaining_fraction": 0.9037,
                                    "reset_time": "2026-11-17T15:20:57Z",
                                },
                            ],
                        },
                        {
                            "name": "Claude and GPT models",
                            "buckets": [
                                {
                                    "id": "3p-weekly",
                                    "window": "weekly",
                                    "remaining_fraction": 0.921,
                                    "reset_time": "2026-11-24T11:46:43Z",
                                },
                                {
                                    "id": "3p-5h",
                                    "window": "5h",
                                    "remaining_fraction": 1,
                                    "reset_time": "2026-11-17T16:46:43Z",
                                },
                            ],
                        },
                    ]
                },
            },
        }
        completed = subprocess.CompletedProcess(
            args=["agy", "-p", "/usage", "--output-format", "json"],
            returncode=0,
            stdout=json.dumps(sample_payload),
            stderr="",
        )
        with (
            patch.dict(os.environ, {}, clear=True),
            patch("api_usage._agy_account_email", return_value=None),
            patch("api_usage.subprocess.run", return_value=completed) as run_mock,
        ):
            result = api_usage.usage_agy(
                agy_bin="/usr/local/bin/agy",
                now=datetime(2026, 11, 17, 11, 46, 0, tzinfo=timezone.utc),
            )

        run_mock.assert_called_once()
        kwargs = run_mock.call_args.kwargs
        self.assertEqual(kwargs["stdin"], subprocess.DEVNULL)
        self.assertEqual(kwargs["env"]["https_proxy"], api_usage.DEFAULT_AGY_PROXY)
        self.assertEqual(kwargs["env"]["http_proxy"], api_usage.DEFAULT_AGY_PROXY)
        self.assertEqual(set(result.keys()), {"gemini", "claude_gpt"})
        self.assertEqual(result["gemini"]["5h"]["remaining_percent"], 90.37)
        self.assertEqual(result["gemini"]["5h"]["used_percent"], 9.63)
        self.assertEqual(result["gemini"]["5h"]["reset_in"], "4h")
        self.assertEqual(result["gemini"]["week"]["remaining_percent"], 96.71)
        self.assertEqual(result["gemini"]["week"]["reset_in"], "6d23h")
        self.assertEqual(result["claude_gpt"]["5h"]["remaining_percent"], 100.0)
        self.assertEqual(result["claude_gpt"]["week"]["remaining_percent"], 92.1)

    def test_agy_plan_label_maps_account_email(self):
        with tempfile.TemporaryDirectory() as tmp:
            plan_file = Path(tmp) / "plans.json"
            plan_file.write_text('{"User@Example.com": "Ultra 5x"}', "utf-8")
            with patch.dict(os.environ, {}, clear=True):
                self.assertEqual(
                    api_usage._agy_plan_label("user@example.com", str(plan_file)),
                    "Ultra 5x",
                )
                self.assertIsNone(
                    api_usage._agy_plan_label("other@example.com", str(plan_file))
                )
                self.assertIsNone(
                    api_usage._agy_plan_label(None, str(plan_file))
                )
            with patch.dict(os.environ, {"AGY_PLAN": "Pro"}, clear=True):
                self.assertEqual(api_usage._agy_plan_label(None, str(plan_file)), "Pro")

    def test_agy_account_email_reads_latest_log(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "cli-20260101_000000.log").write_text(
                "OAuth: authenticated successfully as old@example.com\n", "utf-8"
            )
            (Path(tmp) / "cli-20260102_000000.log").write_text(
                "OAuth: authenticated successfully as new@example.com\n", "utf-8"
            )
            self.assertEqual(
                api_usage._agy_account_email(str(Path(tmp) / "cli-*.log")),
                "new@example.com",
            )

    def test_raises_when_agy_command_fails(self):
        failed = subprocess.CompletedProcess(
            args=["agy"],
            returncode=1,
            stdout="",
            stderr="auth expired",
        )
        with patch("api_usage.subprocess.run", return_value=failed):
            with self.assertRaisesRegex(
                api_usage.AgyUsageError,
                "exit code 1: auth expired",
            ):
                api_usage.usage_agy(agy_bin="/usr/local/bin/agy")


if __name__ == "__main__":
    unittest.main()
