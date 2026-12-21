from datetime import datetime, timedelta, timezone
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest

from cpa_dashboard import confirm_global_reset, dashboard_usage


def pro_quota(deadline, used):
    return {
        "plan_type": "pro", "source": "live (wham/usage)", "email": "pro@example.test",
        "secondary_reset_at": int(deadline.timestamp()), "secondary_window_seconds": 604800,
        "secondary_7d_used_pct": used,
    }


class CpaDashboardTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.state_path = Path(directory.name) / "cycle-state.db"
        self.conn = sqlite3.connect(":memory:")
        self.addCleanup(self.conn.close)
        self.conn.execute("""CREATE TABLE usage_events (
            api_key TEXT, ts_utc TEXT, total_cost_usd REAL,
            input_tokens INT, cached_tokens INT, total_tokens INT
        )""")

    def summarize(self, conn, quota, now):
        return dashboard_usage(
            conn, quota, now=now, cycle_state_path=self.state_path, label_key=str, mask_key=str,
        )

    def test_cycle_and_rolling_cache_window_have_independent_boundaries(self):
        now = datetime(2026, 12, 21, 3, 29, tzinfo=timezone.utc)
        reset = now + timedelta(days=6)
        cycle = reset - timedelta(days=7)
        cache = now - timedelta(hours=72)

        def event(key, t, cost, input_tokens, cached_tokens, output_tokens=0):
            return (
                key, t.strftime("%Y-%m-%dT%H:%M:%S.000000001Z"), cost,
                input_tokens, cached_tokens, input_tokens + output_tokens,
            )

        with self.conn as conn:
            conn.executemany("INSERT INTO usage_events VALUES (?, ?, ?, ?, ?, ?)", [
                event("MYH", cache - timedelta(seconds=1), 8.0, 100, 100),
                event("MYH", cache, 4.0, 10, 1),
                event("WDY", cycle - timedelta(seconds=1), 3.0, 20, 20),
                event("WDY", cycle, 2.0, 70, 60, 20),
                event("MYH", now - timedelta(seconds=1), 1.0, 10, 9, 5),
            ])
            missing_cycle = self.summarize(conn, {}, now)
            result = self.summarize(conn, {
                "plan_type": "prolite", "source": "live (wham/usage)", "email": "pro@example.test",
                "primary_reset_at": int(reset.timestamp()),
                "primary_window_seconds": 604800,
            }, now)
            temporary_outage = self.summarize(conn, {}, now)

        self.assertEqual(result["cycle"], {"starts_at": cycle.isoformat(), "resets_at": reset.isoformat()})
        self.assertEqual(result["totals"], {
            "cycle_cost_usd": 3.0, "total_cost_usd": 18.0, "cycle_tokens": 105,
            "cycle_cache_hit_rate_pct": 86.25, "cache_hit_rate_72h_pct": 81.82,
        })
        self.assertEqual(
            [(row["label"], row["cycle_cost_usd"], row["total_cost_usd"]) for row in result["by_key"]],
            [("MYH", 1.0, 13.0), ("WDY", 2.0, 5.0)],
        )
        self.assertIsNone(missing_cycle["totals"]["cycle_cost_usd"])
        self.assertIsNone(missing_cycle["totals"]["cycle_tokens"])
        self.assertIsNone(missing_cycle["totals"]["cycle_cache_hit_rate_pct"])
        self.assertEqual(missing_cycle["totals"]["total_cost_usd"], 18.0)
        self.assertEqual(missing_cycle["totals"]["cache_hit_rate_72h_pct"], 81.82)
        self.assertEqual(temporary_outage, result)

    def test_confirmed_early_and_scheduled_resets_move_only_the_cycle_totals(self):
        origin = datetime(2026, 12, 20, tzinfo=timezone.utc)
        week = timedelta(days=7)
        early = origin + timedelta(days=3)
        scheduled = early + week

        with self.conn as conn:
            conn.executemany("INSERT INTO usage_events VALUES (?, ?, ?, ?, ?, ?)", [
                ("MYH", origin.isoformat(), 12.0, 20, 5, 31),
                ("WDY", early.isoformat(), 5.0, 40, 30, 54),
                ("MYH", scheduled.isoformat(), 3.0, 10, 0, 12),
            ])
            initial = self.summarize(conn, pro_quota(origin + week, 50), early - timedelta(minutes=1))
            drift = self.summarize(conn, pro_quota(origin + week + timedelta(seconds=10), 50), early)
            other_account = self.summarize(conn, {**pro_quota(scheduled, 0), "email": "other@example.test"}, early)
            no_drop = self.summarize(conn, pro_quota(scheduled, 50), early)
            empty = self.summarize(conn, pro_quota(scheduled, 0), early)
            reset = self.summarize(conn, pro_quota(scheduled, 0), early + timedelta(seconds=1))
            stale = self.summarize(conn, pro_quota(origin + week, 50), early + timedelta(seconds=1))
            unconfirmed = self.summarize(conn, {}, scheduled)
            next_cycle = self.summarize(conn, pro_quota(scheduled + week, 0), scheduled + timedelta(seconds=1))

        for held in (drift, other_account, no_drop):
            self.assertEqual(held["cycle"], initial["cycle"])
            self.assertEqual(held["totals"]["cycle_cost_usd"], 12.0)
            self.assertEqual(held["totals"]["cycle_tokens"], 31)
            self.assertEqual(held["totals"]["cycle_cache_hit_rate_pct"], 25.0)
        self.assertEqual(empty["totals"]["cycle_tokens"], 0)
        self.assertIsNone(empty["totals"]["cycle_cache_hit_rate_pct"])
        self.assertEqual(reset["cycle"]["starts_at"], early.isoformat())
        self.assertEqual(reset["totals"]["cycle_cost_usd"], 5.0)
        self.assertEqual(reset["totals"]["cycle_tokens"], 54)
        self.assertEqual(reset["totals"]["cycle_cache_hit_rate_pct"], 75.0)
        self.assertEqual(stale, reset)
        self.assertIsNone(unconfirmed["cycle"])
        self.assertIsNone(unconfirmed["totals"]["cycle_tokens"])
        self.assertIsNone(unconfirmed["totals"]["cycle_cache_hit_rate_pct"])
        self.assertEqual(next_cycle["cycle"]["starts_at"], scheduled.isoformat())
        self.assertEqual(next_cycle["totals"]["cycle_cost_usd"], 3.0)
        self.assertEqual(next_cycle["totals"]["cycle_tokens"], 12)
        self.assertEqual(next_cycle["totals"]["cycle_cache_hit_rate_pct"], 0.0)
        for snapshot in (initial, reset, unconfirmed, next_cycle):
            self.assertEqual(snapshot["totals"]["total_cost_usd"], 20.0)

    def test_global_reset_cuts_over_at_actual_time_and_yields_to_the_next_week(self):
        origin = datetime(2026, 12, 20, tzinfo=timezone.utc)
        week = timedelta(days=7)
        deadline = origin + week
        reset = origin + timedelta(days=3, hours=2)
        now = reset + timedelta(minutes=1)
        later_deadline = deadline + timedelta(days=1)
        self.conn.executemany("INSERT INTO usage_events VALUES (?, ?, ?, ?, ?, ?)", [
            ("MYH", (reset - timedelta(seconds=1)).isoformat(), 10.0, 20, 0, 22),
            ("WDY", reset.isoformat(), 4.0, 40, 30, 55),
            ("MYH", later_deadline.isoformat(), 2.0, 10, 1, 12),
        ])
        self.summarize(self.conn, pro_quota(deadline, 50), reset - timedelta(seconds=1))
        unchanged = self.summarize(self.conn, pro_quota(deadline, 5), now)
        self.assertEqual(unchanged["cycle"]["starts_at"], origin.isoformat())
        self.assertEqual(unchanged["totals"]["cycle_tokens"], 77)

        local_time = reset.astimezone(timezone(timedelta(hours=8)))
        confirm_global_reset(self.state_path, local_time, now=now)
        confirm_global_reset(self.state_path, local_time, now=now)
        global_cycle = self.summarize(self.conn, {}, now)
        self.assertEqual(global_cycle["cycle"], {"starts_at": reset.isoformat(), "resets_at": deadline.isoformat()})
        self.assertEqual(global_cycle["totals"]["cycle_cost_usd"], 4.0)
        self.assertEqual(global_cycle["totals"]["cycle_tokens"], 55)
        self.assertEqual(global_cycle["totals"]["cycle_cache_hit_rate_pct"], 75.0)
        self.assertEqual({row["label"]: row["cycle_cost_usd"] for row in global_cycle["by_key"]}, {"MYH": 0.0, "WDY": 4.0})
        self.assertEqual(global_cycle["totals"]["total_cost_usd"], unchanged["totals"]["total_cost_usd"])

        delayed = self.summarize(self.conn, pro_quota(later_deadline, 0), now + timedelta(seconds=1))
        self.assertEqual(delayed["cycle"], {"starts_at": reset.isoformat(), "resets_at": later_deadline.isoformat()})
        next_week = self.summarize(self.conn, pro_quota(later_deadline + week, 1), later_deadline + timedelta(seconds=1))
        self.assertEqual(next_week["cycle"]["starts_at"], later_deadline.isoformat())
        self.assertEqual(next_week["totals"]["cycle_tokens"], 12)

    def test_global_reset_rejects_invalid_time_or_no_active_cycle(self):
        origin = datetime(2026, 12, 20, tzinfo=timezone.utc)
        now = origin + timedelta(days=1)
        deadline = origin + timedelta(days=7)
        self.summarize(self.conn, {}, now)
        with self.assertRaisesRegex(ValueError, "no confirmed active PRO week"):
            confirm_global_reset(self.state_path, now, now=now)

        self.summarize(self.conn, pro_quota(deadline, 10), now)
        for reset, check_at, error in (
            (now.replace(tzinfo=None), now, "timezone"),
            (now + timedelta(seconds=1), now, "future"),
            (origin - timedelta(seconds=1), now, "before the current CYCLE ORIGIN"),
            (now, deadline, "no confirmed active PRO week"),
        ):
            with self.subTest(error=error), self.assertRaisesRegex(ValueError, error):
                confirm_global_reset(self.state_path, reset, now=check_at)
        self.assertEqual(self.summarize(self.conn, {}, now)["cycle"]["starts_at"], origin.isoformat())
