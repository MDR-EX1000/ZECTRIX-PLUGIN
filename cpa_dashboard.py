"""Compute the CPA page 2 totals from the collector's SQLite database."""

from collections.abc import Callable
from contextlib import closing, contextmanager
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from pathlib import Path
import argparse
import sqlite3
from typing import NamedTuple


_WEEK_SECONDS = 7 * 24 * 3600
_RESET_DRIFT_SECONDS = 60


class _Cycle(NamedTuple):
    account: str
    resets_at: int
    used_percent: int | None


class _CycleWindow(NamedTuple):
    starts_at: int
    resets_at: int


def _weekly_observation(quota: dict, now: int) -> _Cycle | None:
    plan = str(quota.get("plan_type") or "").strip().casefold()
    if plan not in {"pro", "prolite", "pro_lite"} or quota.get("source") != "live (wham/usage)":
        return None
    email = str(quota.get("email") or "").strip().casefold()
    week, usage_field = (
        ("secondary", "secondary_7d_used_pct") if plan == "pro" else ("primary", "primary_5h_used_pct")
    )
    reset = quota.get(f"{week}_reset_at")
    if (
        not email or type(reset) is not int or not now < reset <= now + _WEEK_SECONDS
        or quota.get(f"{week}_window_seconds") != _WEEK_SECONDS
    ):
        return None
    used = quota.get(usage_field)
    return _Cycle(sha256(email.encode()).hexdigest(), reset, used if type(used) is int and 0 <= used <= 100 else None)


def _advance_cycle(saved: _Cycle | None, observed: _Cycle | None, now: int) -> _Cycle | None:
    if saved is None:
        return observed
    if observed is None or observed.account != saved.account:
        return saved
    if now >= saved.resets_at:
        # The old deadline passed and the observation describes a new live window.
        return observed

    delta = observed.resets_at - saved.resets_at
    if abs(delta) < _RESET_DRIFT_SECONDS:
        # Track the used percentage without moving the confirmed cycle boundaries.
        return saved._replace(used_percent=observed.used_percent) if observed.used_percent is not None else saved
    if (
        delta >= _RESET_DRIFT_SECONDS
        and observed.used_percent is not None and saved.used_percent is not None
        and observed.used_percent < saved.used_percent
    ):
        return observed
    return saved


@contextmanager
def _cycle_state(path: str | Path, *, create: bool = True):
    # A sidecar keeps the event store read-only. Serialize concurrent observations
    # so a second request cannot overwrite an accepted rollover with stale quota.
    database = path if create else f"{Path(path).resolve().as_uri()}?mode=rw"
    with closing(sqlite3.connect(database, timeout=5, uri=not create)) as state, state:
        state.execute("BEGIN IMMEDIATE")
        state.execute("""CREATE TABLE IF NOT EXISTS gpt_cycle (
            singleton INTEGER PRIMARY KEY CHECK (singleton = 1),
            account TEXT NOT NULL, resets_at INTEGER NOT NULL, used_percent INTEGER
        )""")
        state.execute("""CREATE TABLE IF NOT EXISTS gpt_global_reset (
            account TEXT PRIMARY KEY NOT NULL, happened_at INTEGER NOT NULL
        )""")
        yield state


def _saved_cycle(state: sqlite3.Connection) -> _Cycle | None:
    row = state.execute("SELECT account, resets_at, used_percent FROM gpt_cycle WHERE singleton = 1").fetchone()
    return _Cycle(*row) if row else None


def _cycle_window(state: sqlite3.Connection, cycle: _Cycle) -> _CycleWindow:
    row = state.execute("SELECT happened_at FROM gpt_global_reset WHERE account = ?", (cycle.account,)).fetchone()
    origin = cycle.resets_at - _WEEK_SECONDS
    # A later weekly window supersedes the manual reset. A delayed quota update
    # cannot move the start back before an already confirmed reset.
    if row is not None:
        origin = max(origin, row[0])
    return _CycleWindow(origin, cycle.resets_at)


def _active_cycle(path: str | Path, quota: dict, now: int) -> _CycleWindow | None:
    observed = _weekly_observation(quota, now)
    with _cycle_state(path) as state:
        saved = _saved_cycle(state)
        active = _advance_cycle(saved, observed, now)
        if active is not None and active != saved:
            state.execute("INSERT OR REPLACE INTO gpt_cycle VALUES (1, ?, ?, ?)", active)
        if active is not None and now < active.resets_at:
            return _cycle_window(state, active)
    return None


def confirm_global_reset(path: str | Path, happened_at: datetime, *, now: datetime) -> _CycleWindow:
    """Advance the statistics origin to a known reset within the current PRO week."""
    if happened_at.utcoffset() is None or now.utcoffset() is None:
        raise ValueError("Reset time and now must include a timezone")
    if happened_at.microsecond:
        raise ValueError("Enter the reset time with second precision or coarser")
    if happened_at > now:
        raise ValueError("Reset time cannot be in the future")
    timestamp = int(happened_at.timestamp())
    with _cycle_state(path, create=False) as state:
        cycle = _saved_cycle(state)
        if cycle is None or now.timestamp() >= cycle.resets_at:
            raise ValueError("There is no confirmed active PRO week")
        window = _cycle_window(state, cycle)
        if timestamp < window.starts_at:
            raise ValueError("Reset time is before the current CYCLE ORIGIN")
        if timestamp > window.starts_at:
            state.execute("INSERT OR REPLACE INTO gpt_global_reset VALUES (?, ?)", (cycle.account, timestamp))
        return window._replace(starts_at=timestamp)


def dashboard_usage(
    conn: sqlite3.Connection,
    quota: dict,
    *,
    now: datetime,
    cycle_state_path: str | Path,
    label_key: Callable[[str], str],
    mask_key: Callable[[str], str],
) -> dict:
    """Return CPA cycle usage, spend by inbound key and the weighted cache rates."""

    if now.tzinfo is None:
        raise ValueError("now must be timezone-aware")
    now = now.astimezone(timezone.utc).replace(microsecond=0)
    cycle_start = cycle_end = None
    active = _active_cycle(cycle_state_path, quota, int(now.timestamp()))
    if active is not None:
        cycle_end = datetime.fromtimestamp(active.resets_at, timezone.utc)
        cycle_start = datetime.fromtimestamp(active.starts_at, timezone.utc)

    def bound(t: datetime) -> str:
        # Collector timestamps start with UTC seconds, followed by optional fractions.
        return t.strftime("%Y-%m-%dT%H:%M:%S")

    cursor = conn.cursor()
    cursor.row_factory = sqlite3.Row
    rows = cursor.execute(
        """
        WITH events AS (
            SELECT api_key, total_cost_usd, total_tokens, input_tokens, cached_tokens,
                   ts_utc >= :cycle_start AND ts_utc < :now AS in_cycle,
                   ts_utc >= :cache_start AND ts_utc < :now AS in_last_72h
            FROM usage_events
        )
        SELECT api_key, SUM(total_cost_usd) AS total_cost,
               SUM(CASE WHEN in_cycle THEN total_cost_usd ELSE 0 END) AS cycle_cost,
               SUM(CASE WHEN in_cycle THEN total_tokens ELSE 0 END) AS cycle_tokens,
               SUM(CASE WHEN in_cycle THEN input_tokens ELSE 0 END) AS cycle_input,
               SUM(CASE WHEN in_cycle THEN cached_tokens ELSE 0 END) AS cycle_hits,
               SUM(CASE WHEN in_last_72h THEN input_tokens ELSE 0 END) AS input_72h,
               SUM(CASE WHEN in_last_72h THEN cached_tokens ELSE 0 END) AS hits_72h
        FROM events
        GROUP BY api_key
        ORDER BY total_cost DESC, SUM(total_tokens) DESC, api_key
        """,
        {
            "cycle_start": bound(cycle_start) if cycle_start is not None else None,
            "cache_start": bound(now - timedelta(hours=72)),
            "now": bound(now),
        },
    ).fetchall()

    def cache_hit_rate(hits_field: str, input_field: str) -> float | None:
        inputs = sum(row[input_field] for row in rows)
        return round(100 * sum(row[hits_field] for row in rows) / inputs, 2) if inputs else None

    return {
        "cycle": (
            {"starts_at": cycle_start.isoformat(), "resets_at": cycle_end.isoformat()}
            if cycle_start is not None and cycle_end is not None
            else None
        ),
        "totals": {
            "cycle_cost_usd": round(sum(row["cycle_cost"] for row in rows), 6) if cycle_start is not None else None,
            "total_cost_usd": round(sum(row["total_cost"] for row in rows), 6),
            "cycle_tokens": sum(row["cycle_tokens"] for row in rows) if cycle_start is not None else None,
            "cycle_cache_hit_rate_pct": cache_hit_rate("cycle_hits", "cycle_input"),
            "cache_hit_rate_72h_pct": cache_hit_rate("hits_72h", "input_72h"),
        },
        "by_key": [
            {
                "label": label_key(row["api_key"]),
                "api_key_masked": mask_key(row["api_key"]),
                "cycle_cost_usd": round(row["cycle_cost"], 6) if cycle_start is not None else None,
                "total_cost_usd": round(row["total_cost"], 6),
            }
            for row in rows
        ],
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Record a confirmed GLOBAL RESET for the active CPA PRO week.")
    parser.add_argument("--cycle-state", required=True, type=Path, help="Path to the collector's SQLite .cycle-state file")
    parser.add_argument("--confirm-global-reset", required=True, metavar="ISO8601", help="Actual reset time with UTC offset")
    args = parser.parse_args()
    value = args.confirm_global_reset
    if value.endswith("Z"):
        value = value[:-1] + "+00:00"
    try:
        window = confirm_global_reset(args.cycle_state, datetime.fromisoformat(value), now=datetime.now(timezone.utc))
    except (ValueError, sqlite3.Error) as exc:
        parser.error(str(exc))
    origin, deadline = (datetime.fromtimestamp(t, timezone.utc).isoformat() for t in window)
    print(f"CYCLE ORIGIN: {origin}; weekly RESET: {deadline}")
