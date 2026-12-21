"""Helpers for querying API usage information."""

from __future__ import annotations

import json
import math
import os
import re
import shutil
import subprocess
from collections.abc import Mapping
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import ProxyHandler, Request, build_opener, urlopen


CPA_QUOTA_URL = "https://38.207.166.116.sslip.io:9443/usage/quota"
CPA_BY_KEY_URL = "https://38.207.166.116.sslip.io:9443/usage/by-key"
CPA_DASHBOARD_URL = "https://38.207.166.116.sslip.io:9443/usage/dashboard"
CPA_KEY_LABELS_FILE = "~/.config/zectrix/cpa_key_labels.json"
DEEPSEEK_USAGE_AMOUNT_URL = (
    "https://platform.deepseek.com/api/v0/usage/by_api_key/amount"
)
DEEPSEEK_USAGE_COST_URL = (
    "https://platform.deepseek.com/api/v0/usage/by_api_key/cost"
)
DEEPSEEK_DASHBOARD_TOKEN_FILE = "~/.config/zectrix/deepseek_dashboard_token"
_DEEPSEEK_DISPLAY_PLACES = Decimal("0.1")
DEFAULT_AGY_BIN_CANDIDATES = (
    "~/.local/bin/agy",
    "~/.gemini/antigravity-cli/bin/agy",
)
DEFAULT_AGY_PROXY = "http://127.0.0.1:7890"
AGY_LOG_GLOB = "~/.gemini/antigravity-cli/log/cli-*.log"
AGY_PLAN_MAP_FILE = "~/.config/zectrix/agy_plans.json"
_AGY_AUTH_LOG_RE = re.compile(r"authenticated successfully as (\S+@\S+)")
_CPA_COUNTDOWN_RE = re.compile(
    r"(?:(\d+)天\s*)?(?:(\d+)小时\s*)?(?:(\d+)分钟?\s*)?后重置"
)
_CPA_KEY_LABEL_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_. -]{0,23}")
_CPA_MASKED_KEY_SUFFIX_RE = re.compile(r"(?:\.{3}|…)([A-Za-z0-9_-]{4})$")


class GptUsageError(RuntimeError):
    """Raised when GPT subscription quota cannot be retrieved or parsed."""


class DeepSeekUsageError(RuntimeError):
    """Raised when DeepSeek usage information cannot be retrieved or parsed."""


class AgyUsageError(RuntimeError):
    """Raised when Antigravity CLI usage information cannot be retrieved or parsed."""


def _as_number(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        try:
            return float(value)
        except ValueError:
            return None
    return None


def _reset_time(quota: Any) -> str | None:
    if not isinstance(quota, dict):
        return None
    for key in ("resetTime", "reset_time", "resetAt", "reset_at"):
        value = quota.get(key)
        if isinstance(value, str) and value:
            return value
    return None


def _reset_in(reset_time: str | None, now: datetime) -> str | None:
    if reset_time is None:
        return None

    normalized = reset_time.strip()
    if normalized.endswith("Z"):
        normalized = f"{normalized[:-1]}+00:00"

    try:
        reset_at = datetime.fromisoformat(normalized)
    except ValueError:
        return None

    if reset_at.tzinfo is None:
        reset_at = reset_at.replace(tzinfo=timezone.utc)

    remaining_seconds = max(
        0.0,
        (reset_at.astimezone(timezone.utc) - now).total_seconds(),
    )
    if remaining_seconds == 0:
        return "0min"

    if remaining_seconds < 60 * 60:
        minutes = max(1, int(remaining_seconds / 60 + 0.5))
        return f"{minutes}min"

    rounded_hours = int(remaining_seconds / (60 * 60) + 0.5)
    if remaining_seconds > 24 * 60 * 60:
        days, hours = divmod(rounded_hours, 24)
        return f"{days}d{hours}h"

    return f"{rounded_hours}h"


def _compact_countdown(countdown: Any) -> str | None:
    """Convert a CPA countdown to at most two ASCII time units."""

    if not isinstance(countdown, str):
        return None
    text = countdown.strip()
    if text == "已重置":
        return "now"
    match = _CPA_COUNTDOWN_RE.fullmatch(text)
    if match is None or not any(match.groups()):
        return None

    days, hours, minutes = (int(value or 0) for value in match.groups())
    if days:
        return f"{days}d{hours}h" if hours else f"{days}d"
    if hours:
        return f"{hours}h{minutes}m" if minutes else f"{hours}h"
    return f"{minutes}m" if minutes else "now"


def _gpt_quota_window(quota: dict[str, Any], period: str, window: str) -> dict[str, Any]:
    def percent(suffix: str) -> float:
        field = f"{period}_{window}_{suffix}_pct"
        value = _cpa_number(quota.get(field))
        if value is None:
            raise GptUsageError(f"GPT quota response has an invalid or missing {field}")
        return value

    return {
        "remaining_percent": percent("left"),
        "used_percent": percent("used"),
        "reset_time": quota.get(f"{period}_reset_cst"),
        "reset_in": _compact_countdown(quota.get(f"{period}_countdown")),
    }


def _cpa_number(value: Any) -> float | None:
    try:
        number = _as_number(value)
    except OverflowError:
        return None
    return number if number is not None and math.isfinite(number) else None


def _cpa_payload(url: str, api_key: str | None, timeout: float) -> dict[str, Any]:
    key = (api_key or os.getenv("CPA_MGMT_KEY", "")).strip()
    if not key:
        raise GptUsageError(
            "CPA management key is missing; pass api_key or set CPA_MGMT_KEY"
        )
    if timeout <= 0:
        raise ValueError("timeout must be greater than zero")

    request = Request(
        url,
        headers={
            "Authorization": f"Bearer {key}",
            "Accept": "application/json",
            "User-Agent": "zectrix-api-usage/1.0",
        },
        method="GET",
    )

    try:
        # Only CPA bypasses the host proxy, which rejects this HTTPS endpoint.
        with build_opener(ProxyHandler({})).open(request, timeout=timeout) as response:
            raw_body = response.read()
    except HTTPError as exc:
        raise GptUsageError(f"CPA usage request failed with HTTP {exc.code}") from exc
    except URLError as exc:
        raise GptUsageError(f"CPA usage request failed: {exc.reason}") from exc
    except TimeoutError as exc:
        raise GptUsageError("CPA usage request timed out") from exc
    except OSError as exc:
        raise GptUsageError(f"CPA usage request failed: {exc}") from exc

    try:
        payload = json.loads(raw_body)
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise GptUsageError("CPA usage response is not valid JSON") from exc
    if not isinstance(payload, dict):
        raise GptUsageError("CPA usage response must be a JSON object")
    return payload


def usage_gpt(
    api_key: str | None = None,
    *,
    timeout: float = 10.0,
    live_only: bool = False,
    account: str | None = None,
    subscription: str | None = None,
) -> dict[str, Any]:
    """Read the GPT quota windows available in the CPA response.

    An explicit ``api_key`` overrides the environment. Reset times are passed
    through in the server's UTC+8 format; countdowns are shortened for display.
    A requested subscription or account must match the live response;
    cached headers lack an account identity.
    """

    plans = {"plus": {"PLUS"}, "pro": {"PRO", "PROLITE", "PRO_LITE"}}
    if subscription is not None and subscription not in plans:
        raise ValueError("GPT subscription must be plus or pro")
    url = CPA_QUOTA_URL
    if subscription is not None:
        url += "?" + urlencode({"plan": subscription})
    quota = _cpa_payload(url, api_key, timeout).get("quota")
    if not isinstance(quota, dict):
        if subscription is not None and quota is None:
            raise GptUsageError(f"CPA has no live GPT {subscription.upper()} quota")
        raise GptUsageError("GPT quota response must contain a quota object")

    live = quota.get("source") == "live (wham/usage)"
    if (live_only or account or subscription is not None) and not live:
        raise GptUsageError("CPA did not return live GPT quota")
    if account:
        email = quota.get("email")
        if not isinstance(email, str) or email.strip().casefold() != account.strip().casefold():
            raise GptUsageError("CPA returned quota for a different GPT account")

    plan = str(quota.get("plan_type") or "").strip().upper()
    if subscription is not None and plan not in plans[subscription]:
        raise GptUsageError("CPA returned quota for a different GPT subscription")
    plan = plan or "PLUS"
    if plan in {"PROLITE", "PRO_LITE"}:
        # The deployed CPA collector flattens the first window into its 5h
        # fields. Pro Lite returns a single 7-day window in that position.
        return {"week": _gpt_quota_window(quota, "primary", "5h"), "user_level": plan}

    return {
        "5h": _gpt_quota_window(quota, "primary", "5h"),
        "week": _gpt_quota_window(quota, "secondary", "7d"),
        "user_level": plan,
    }


def _cpa_key_labels() -> dict[str, Any]:
    path = Path(os.getenv("CPA_KEY_LABELS_FILE") or CPA_KEY_LABELS_FILE).expanduser()
    try:
        labels = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return labels if isinstance(labels, dict) else {}


def usage_gpt_metrics(
    api_key: str | None = None,
    *,
    timeout: float = 10.0,
) -> dict[str, Any]:
    """Read CPA token usage, cache rates and spend for the dashboard."""

    payload = _cpa_payload(CPA_DASHBOARD_URL, api_key, timeout)
    totals = payload.get("totals")
    rows = payload.get("by_key")
    if not isinstance(totals, dict) or not isinstance(rows, list):
        raise GptUsageError("CPA dashboard response is missing totals or key data")

    labels = _cpa_key_labels()
    keys = []
    for index, row in enumerate(rows, 1):
        if not isinstance(row, dict):
            continue
        masked = row.get("api_key_masked")
        alias = labels.get(masked) if isinstance(masked, str) else None
        for candidate in (alias, row.get("label")):
            label = candidate.strip() if isinstance(candidate, str) else ""
            if (
                _CPA_KEY_LABEL_RE.fullmatch(label)
                and not label.lower().startswith(("sk-", "cpa-mgmt-"))
                and label != api_key
            ):
                break
        else:
            suffix = (
                _CPA_MASKED_KEY_SUFFIX_RE.search(masked)
                if isinstance(masked, str)
                else None
            )
            label = f"KEY …{suffix[1]}" if suffix else f"KEY {index:02d}"
        keys.append({
            "label": label,
            "cycle_cost_usd": _cpa_number(row.get("cycle_cost_usd")),
            "cost_usd": _cpa_number(row.get("total_cost_usd")),
        })

    cycle_tokens = totals.get("cycle_tokens")
    return {
        "cycle_cost_usd": _cpa_number(totals.get("cycle_cost_usd")),
        "cost_usd": _cpa_number(totals.get("total_cost_usd")),
        "cycle_tokens": cycle_tokens if type(cycle_tokens) is int and cycle_tokens >= 0 else None,
        "cycle_cache_hit_percent": _cpa_number(totals.get("cycle_cache_hit_rate_pct")),
        "cache_hit_percent": _cpa_number(totals.get("cache_hit_rate_72h_pct")),
        "keys": keys,
    }


def _deepseek_dashboard_token(dashboard_token: str | None) -> str:
    if dashboard_token is not None:
        token = dashboard_token.strip()
        if token:
            return token
        raise DeepSeekUsageError("DeepSeek Dashboard token is empty")

    token = os.getenv("DEEPSEEK_DASHBOARD_TOKEN", "").strip()
    if token:
        return token

    token_file = Path(
        os.getenv(
            "DEEPSEEK_DASHBOARD_TOKEN_FILE",
            DEEPSEEK_DASHBOARD_TOKEN_FILE,
        )
    ).expanduser()
    try:
        token = token_file.read_text(encoding="utf-8").strip()
    except FileNotFoundError as exc:
        raise DeepSeekUsageError(
            "DeepSeek Dashboard token is missing; pass dashboard_token, "
            "set DEEPSEEK_DASHBOARD_TOKEN, or create "
            f"{token_file}"
        ) from exc
    except OSError as exc:
        raise DeepSeekUsageError(
            f"Cannot read DeepSeek Dashboard token from {token_file}: {exc}"
        ) from exc

    if not token:
        raise DeepSeekUsageError(
            f"DeepSeek Dashboard token file is empty: {token_file}"
        )
    return token


def _deepseek_error_message(body: str, status: int) -> str:
    try:
        payload = json.loads(body)
    except json.JSONDecodeError:
        return f"DeepSeek usage request failed with HTTP {status}"

    if isinstance(payload, dict):
        message = payload.get("msg", payload.get("message"))
        if isinstance(message, str) and message:
            return (
                f"DeepSeek usage request failed with HTTP {status}: "
                f"{message}"
            )
    return f"DeepSeek usage request failed with HTTP {status}"


def _deepseek_biz_data(
    url: str,
    dashboard_token: str,
    timeout: float,
) -> dict[str, Any]:
    request = Request(
        url,
        headers={
            "Authorization": f"Bearer {dashboard_token}",
            "Accept": "application/json",
            "User-Agent": "zectrix-api-usage/1.0",
        },
        method="GET",
    )

    try:
        with urlopen(request, timeout=timeout) as response:
            raw_body = response.read().decode("utf-8")
    except HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        raise DeepSeekUsageError(
            _deepseek_error_message(body, exc.code)
        ) from exc
    except URLError as exc:
        reason = getattr(exc, "reason", exc)
        raise DeepSeekUsageError(
            f"DeepSeek usage request failed: {reason}"
        ) from exc
    except TimeoutError as exc:
        raise DeepSeekUsageError("DeepSeek usage request timed out") from exc

    try:
        payload = json.loads(raw_body)
    except json.JSONDecodeError as exc:
        raise DeepSeekUsageError(
            "DeepSeek usage response is not valid JSON"
        ) from exc
    if not isinstance(payload, dict):
        raise DeepSeekUsageError(
            "DeepSeek usage response must be a JSON object"
        )

    code = payload.get("code")
    if code != 0:
        message = payload.get("msg")
        detail = (
            f": {message}"
            if isinstance(message, str) and message
            else ""
        )
        raise DeepSeekUsageError(
            f"DeepSeek usage request failed with code {code}{detail}"
        )

    data = payload.get("data")
    if not isinstance(data, dict):
        raise DeepSeekUsageError(
            "DeepSeek usage response is missing data"
        )

    biz_code = data.get("biz_code")
    if biz_code != 0:
        message = data.get("biz_msg")
        detail = (
            f": {message}"
            if isinstance(message, str) and message
            else ""
        )
        raise DeepSeekUsageError(
            f"DeepSeek usage request failed with business code "
            f"{biz_code}{detail}"
        )

    biz_data = data.get("biz_data")
    if not isinstance(biz_data, dict):
        raise DeepSeekUsageError(
            "DeepSeek usage response is missing business data"
        )
    return biz_data


def _deepseek_usage_url(
    base_url: str,
    start: datetime,
    end: datetime,
) -> str:
    query = urlencode(
        {
            "start": int(start.timestamp()),
            "end": int(end.timestamp()),
            "tz": 0,
        }
    )
    return f"{base_url}?{query}"


def _deepseek_int(value: Any, field: str) -> int:
    if isinstance(value, bool):
        raise DeepSeekUsageError(
            f"DeepSeek usage field {field} must be an integer"
        )

    try:
        parsed = int(value)
    except (TypeError, ValueError) as exc:
        raise DeepSeekUsageError(
            f"DeepSeek usage field {field} must be an integer"
        ) from exc

    if isinstance(value, float) and not value.is_integer():
        raise DeepSeekUsageError(
            f"DeepSeek usage field {field} must be an integer"
        )
    if parsed < 0:
        raise DeepSeekUsageError(
            f"DeepSeek usage field {field} cannot be negative"
        )
    return parsed


def _deepseek_decimal(value: Any, field: str) -> Decimal:
    if isinstance(value, bool):
        raise DeepSeekUsageError(
            f"DeepSeek usage field {field} must be numeric"
        )
    try:
        parsed = Decimal(str(value))
    except (InvalidOperation, ValueError) as exc:
        raise DeepSeekUsageError(
            f"DeepSeek usage field {field} must be numeric"
        ) from exc
    if parsed < 0:
        raise DeepSeekUsageError(
            f"DeepSeek usage field {field} cannot be negative"
        )
    return parsed


def _deepseek_token_totals(
    payload: dict[str, Any],
    start: datetime,
    end: datetime,
) -> dict[str, int]:
    series = payload.get("series")
    if not isinstance(series, list):
        raise DeepSeekUsageError(
            "DeepSeek amount response is missing series"
        )

    start_epoch = int(start.timestamp())
    end_epoch = int(end.timestamp())
    response_tokens = 0
    cache_hit_tokens = 0
    cache_miss_tokens = 0

    for item in series:
        if not isinstance(item, dict):
            raise DeepSeekUsageError(
                "DeepSeek amount series item must be an object"
            )
        buckets = item.get("buckets")
        if not isinstance(buckets, list):
            raise DeepSeekUsageError(
                "DeepSeek amount series is missing buckets"
            )

        for bucket in buckets:
            if not isinstance(bucket, dict):
                raise DeepSeekUsageError(
                    "DeepSeek amount bucket must be an object"
                )
            bucket_time = _deepseek_int(bucket.get("time"), "time")
            if not start_epoch <= bucket_time < end_epoch:
                continue

            usage = bucket.get("usage")
            if not isinstance(usage, dict):
                raise DeepSeekUsageError(
                    "DeepSeek amount bucket is missing usage"
                )
            response_tokens += _deepseek_int(
                usage.get("RESPONSE_TOKEN"),
                "RESPONSE_TOKEN",
            )
            cache_hit_tokens += _deepseek_int(
                usage.get("PROMPT_CACHE_HIT_TOKEN"),
                "PROMPT_CACHE_HIT_TOKEN",
            )
            cache_miss_tokens += _deepseek_int(
                usage.get("PROMPT_CACHE_MISS_TOKEN"),
                "PROMPT_CACHE_MISS_TOKEN",
            )

    return {
        "response": response_tokens,
        "cache_hit": cache_hit_tokens,
        "cache_miss": cache_miss_tokens,
        "total": (
            response_tokens
            + cache_hit_tokens
            + cache_miss_tokens
        ),
    }


def _deepseek_cost_cny(
    payload: dict[str, Any],
    start: datetime,
    end: datetime,
) -> Decimal:
    currency_groups = payload.get("data")
    if not isinstance(currency_groups, list):
        raise DeepSeekUsageError(
            "DeepSeek cost response is missing data"
        )

    start_epoch = int(start.timestamp())
    end_epoch = int(end.timestamp())
    total = Decimal("0")

    for currency_group in currency_groups:
        if not isinstance(currency_group, dict):
            raise DeepSeekUsageError(
                "DeepSeek cost currency group must be an object"
            )
        if currency_group.get("currency") != "CNY":
            continue
        series = currency_group.get("series")
        if not isinstance(series, list):
            raise DeepSeekUsageError(
                "DeepSeek cost currency group is missing series"
            )

        for item in series:
            if not isinstance(item, dict):
                raise DeepSeekUsageError(
                    "DeepSeek cost series item must be an object"
                )
            buckets = item.get("buckets")
            if not isinstance(buckets, list):
                raise DeepSeekUsageError(
                    "DeepSeek cost series is missing buckets"
                )

            for bucket in buckets:
                if not isinstance(bucket, dict):
                    raise DeepSeekUsageError(
                        "DeepSeek cost bucket must be an object"
                    )
                bucket_time = _deepseek_int(bucket.get("time"), "time")
                if start_epoch <= bucket_time < end_epoch:
                    total += _deepseek_decimal(
                        bucket.get("cost"),
                        "cost",
                    )

    return total


def _rounded_decimal(value: Decimal) -> float:
    return float(
        value.quantize(
            _DEEPSEEK_DISPLAY_PLACES,
            rounding=ROUND_HALF_UP,
        )
    )


def format_token_count(tokens: int) -> str:
    """Format a token count in compact units for display."""
    units = (
        (1, ""),
        (1_000, "K"),
        (1_000_000, "M"),
        (1_000_000_000, "B"),
    )
    unit_index = 0
    for index, (divisor, _) in enumerate(units):
        if tokens >= divisor:
            unit_index = index

    while True:
        divisor, suffix = units[unit_index]
        compact = (
            Decimal(tokens)
            / Decimal(divisor)
        ).quantize(
            _DEEPSEEK_DISPLAY_PLACES,
            rounding=ROUND_HALF_UP,
        )
        if compact < 1000 or unit_index == len(units) - 1:
            text = format(compact, ".1f")
            return f"{text}{suffix}"
        unit_index += 1


def _cache_hit_percent(hit_tokens: int, miss_tokens: int) -> float | None:
    prompt_tokens = hit_tokens + miss_tokens
    if prompt_tokens == 0:
        return None
    percentage = (
        Decimal(hit_tokens)
        / Decimal(prompt_tokens)
        * Decimal("100")
    )
    return _rounded_decimal(percentage)


def usage_deepseek(
    dashboard_token: str | None = None,
    *,
    timeout: float = 10.0,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Return the current DeepSeek Dashboard usage summary.

    DeepSeek's internal usage API requires the Dashboard Bearer token from
    a logged-in platform session; ``DEEPSEEK_API_KEY`` cannot access it.
    The token is resolved from ``dashboard_token``, then
    ``DEEPSEEK_DASHBOARD_TOKEN``, then
    ``~/.config/zectrix/deepseek_dashboard_token``.

    UTC calendar-day boundaries are used because the Dashboard API requires
    day-aligned timestamps. Total Token usage is the sum of response,
    prompt-cache-hit, and prompt-cache-miss Tokens. The three-day Cache hit
    rate is:

        cache-hit / (cache-hit + cache-miss) * 100

    Returns:
        {
            "month": {
                "tokens": "419.8M",
                "cost_cny": 43.9,
            },
            "today": {
                "tokens": "143.1M",
                "cost_cny": 12.4,
            },
            "3d": {
                "cache_hit_percent": 98.7,
            },
        }

    Raises:
        DeepSeekUsageError: If the Dashboard token is missing, a request
            fails, or a response has an unexpected shape.
        ValueError: If timeout is not positive or now is timezone-naive.
    """

    if timeout <= 0:
        raise ValueError("timeout must be greater than zero")

    current = now or datetime.now(timezone.utc)
    if current.tzinfo is None:
        raise ValueError("now must be timezone-aware")
    current = current.astimezone(timezone.utc)

    today_start = current.replace(
        hour=0,
        minute=0,
        second=0,
        microsecond=0,
    )
    day_end = today_start + timedelta(days=1)
    month_start = today_start.replace(day=1)
    three_day_start = today_start - timedelta(days=2)
    amount_start = min(month_start, three_day_start)
    token = _deepseek_dashboard_token(dashboard_token)

    amount_payload = _deepseek_biz_data(
        _deepseek_usage_url(
            DEEPSEEK_USAGE_AMOUNT_URL,
            amount_start,
            day_end,
        ),
        token,
        timeout,
    )
    cost_payload = _deepseek_biz_data(
        _deepseek_usage_url(
            DEEPSEEK_USAGE_COST_URL,
            month_start,
            day_end,
        ),
        token,
        timeout,
    )

    month_tokens = _deepseek_token_totals(
        amount_payload,
        month_start,
        day_end,
    )
    today_tokens = _deepseek_token_totals(
        amount_payload,
        today_start,
        day_end,
    )
    three_day_tokens = _deepseek_token_totals(
        amount_payload,
        three_day_start,
        day_end,
    )

    return {
        "month": {
            "tokens": format_token_count(month_tokens["total"]),
            "cost_cny": _rounded_decimal(
                _deepseek_cost_cny(
                    cost_payload,
                    month_start,
                    day_end,
                )
            ),
        },
        "today": {
            "tokens": format_token_count(today_tokens["total"]),
            "cost_cny": _rounded_decimal(
                _deepseek_cost_cny(
                    cost_payload,
                    today_start,
                    day_end,
                )
            ),
        },
        "3d": {
            "cache_hit_percent": _cache_hit_percent(
                three_day_tokens["cache_hit"],
                three_day_tokens["cache_miss"],
            ),
        },
    }


def _resolve_agy_bin(agy_bin: str | None = None) -> str:
    """Resolve the path to the Antigravity CLI executable."""

    if agy_bin is not None:
        candidate = agy_bin.strip()
        if not candidate:
            raise AgyUsageError("agy binary path is empty")
        return str(Path(candidate).expanduser())

    env_bin = os.getenv("AGY_BIN", "").strip()
    if env_bin:
        return str(Path(env_bin).expanduser())

    found = shutil.which("agy")
    if found:
        return found

    for raw_path in DEFAULT_AGY_BIN_CANDIDATES:
        candidate_path = Path(raw_path).expanduser()
        if candidate_path.is_file() and os.access(candidate_path, os.X_OK):
            return str(candidate_path)

    raise AgyUsageError("agy CLI binary not found")


def _parse_agy_bucket(
    bucket: Mapping[str, Any] | None,
    now: datetime,
) -> dict[str, Any]:
    if not isinstance(bucket, Mapping):
        return {
            "remaining_percent": None,
            "used_percent": None,
            "reset_time": None,
            "reset_in": None,
        }

    fraction = _as_number(bucket.get("remaining_fraction"))
    if fraction is None:
        remaining_percent = None
        used_percent = None
    else:
        bounded = max(0.0, min(1.0, fraction))
        remaining_percent = round(bounded * 100.0, 2)
        used_percent = round((1.0 - bounded) * 100.0, 2)

    reset_time = _reset_time(bucket)
    return {
        "remaining_percent": remaining_percent,
        "used_percent": used_percent,
        "reset_time": reset_time,
        "reset_in": _reset_in(reset_time, now),
    }


def _agy_account_email(log_glob: str = AGY_LOG_GLOB) -> str | None:
    """Return the account email agy last authenticated as, from its CLI logs."""

    log_files = sorted(
        Path(log_glob).expanduser().parent.glob(Path(log_glob).name),
        reverse=True,
    )
    for log_file in log_files[:5]:
        email = None
        try:
            with log_file.open(encoding="utf-8", errors="ignore") as handle:
                for line in handle:
                    match = _AGY_AUTH_LOG_RE.search(line)
                    if match:
                        email = match.group(1).rstrip(",.")
        except OSError:
            continue
        if email:
            return email
    return None


def _agy_plan_label(
    email: str | None = None,
    plan_map_file: str = AGY_PLAN_MAP_FILE,
) -> str | None:
    """Map the agy account to a manually configured plan label.

    ``AGY_PLAN`` overrides everything; otherwise the account email is looked up
    (case-insensitively) in the JSON object at ``plan_map_file``.
    """

    override = os.getenv("AGY_PLAN", "").strip()
    if override:
        return override
    if not email:
        return None
    try:
        raw = json.loads(Path(plan_map_file).expanduser().read_text("utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if not isinstance(raw, Mapping):
        return None
    wanted = email.strip().lower()
    for key, value in raw.items():
        if str(key).strip().lower() == wanted and isinstance(value, str):
            return value.strip() or None
    return None


def usage_agy(
    agy_bin: str | None = None,
    *,
    timeout: float = 25.0,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Return the current Antigravity CLI ``/usage`` quota summary."""

    if timeout <= 0:
        raise ValueError("timeout must be greater than zero")

    current = now or datetime.now(timezone.utc)
    if current.tzinfo is None:
        raise ValueError("now must be timezone-aware")
    current = current.astimezone(timezone.utc)

    resolved_bin = _resolve_agy_bin(agy_bin)
    env = os.environ.copy()
    if not (env.get("https_proxy") or env.get("HTTPS_PROXY")):
        proxy = env.get("AGY_PROXY", DEFAULT_AGY_PROXY).strip()
        if proxy:
            env.setdefault("http_proxy", proxy)
            env["https_proxy"] = proxy

    try:
        completed = subprocess.run(
            [resolved_bin, "-p", "/usage", "--output-format", "json"],
            capture_output=True,
            stdin=subprocess.DEVNULL,
            env=env,
            text=True,
            timeout=timeout,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise AgyUsageError("agy /usage command timed out") from exc
    except OSError as exc:
        raise AgyUsageError(f"Failed to run agy CLI: {exc}") from exc

    if completed.returncode != 0:
        detail = (completed.stderr or completed.stdout or "").strip()
        suffix = f": {detail}" if detail else ""
        raise AgyUsageError(
            f"agy /usage command failed with exit code {completed.returncode}{suffix}"
        )

    try:
        payload = json.loads(completed.stdout)
    except json.JSONDecodeError as exc:
        raise AgyUsageError("agy /usage output is not valid JSON") from exc
    if not isinstance(payload, Mapping):
        raise AgyUsageError("agy /usage output must be a JSON object")

    command = payload.get("command")
    data = command.get("data") if isinstance(command, Mapping) else None
    groups = data.get("groups") if isinstance(data, Mapping) else None
    if not isinstance(groups, list):
        raise AgyUsageError("agy /usage JSON is missing command.data.groups")

    buckets_by_id: dict[str, Mapping[str, Any]] = {}
    buckets_by_group_window: dict[tuple[str, str], Mapping[str, Any]] = {}
    for group in groups:
        if not isinstance(group, Mapping):
            continue
        group_name = str(group.get("name", "")).strip().lower()
        buckets = group.get("buckets")
        if not isinstance(buckets, list):
            continue
        for bucket in buckets:
            if not isinstance(bucket, Mapping):
                continue
            bucket_id = bucket.get("id")
            if isinstance(bucket_id, str) and bucket_id:
                buckets_by_id[bucket_id] = bucket
            window = str(bucket.get("window", "")).strip().lower()
            if group_name and window:
                buckets_by_group_window[(group_name, window)] = bucket

    gemini_5h = buckets_by_id.get("gemini-5h") or buckets_by_group_window.get(
        ("gemini models", "5h")
    )
    gemini_week = buckets_by_id.get(
        "gemini-weekly"
    ) or buckets_by_group_window.get(("gemini models", "weekly"))
    claude_5h = buckets_by_id.get("3p-5h") or buckets_by_group_window.get(
        ("claude and gpt models", "5h")
    )
    claude_week = buckets_by_id.get(
        "3p-weekly"
    ) or buckets_by_group_window.get(("claude and gpt models", "weekly"))

    result = {
        "gemini": {
            "5h": _parse_agy_bucket(gemini_5h, current),
            "week": _parse_agy_bucket(gemini_week, current),
        },
        "claude_gpt": {
            "5h": _parse_agy_bucket(claude_5h, current),
            "week": _parse_agy_bucket(claude_week, current),
        },
    }
    plan = _agy_plan_label(_agy_account_email())
    if plan:
        result["plan"] = plan
    return result
