import json
import subprocess
import sys
import unittest
from dataclasses import replace
from datetime import datetime
from pathlib import Path

from app.services.scheduler_preview import Account, QueueEntry, preview_queue


SNAPSHOT = Path(__file__).parent / "fixtures" / "scheduler_preview.json"


class SchedulerPreviewTest(unittest.TestCase):
    def setUp(self):
        raw = json.loads(SNAPSHOT.read_text(encoding="utf-8"))
        self.entries = [QueueEntry(**row) for row in raw["entries"]]
        self.accounts = [Account(**row) for row in raw["accounts"]]

    def preview(self, clock, entries=None, accounts=None):
        return preview_queue(
            self.entries if entries is None else entries,
            self.accounts if accounts is None else accounts,
            as_of=datetime.fromisoformat(clock),
        )

    def test_monday_keeps_both_posts_upcoming_and_pins_exact_targets(self):
        result = self.preview("2026-12-14T08:00:00Z")
        self.assertEqual([x.status for x in result], ["upcoming", "upcoming"])
        self.assertEqual([x.account_id for x in result], [11, 22])
        self.assertEqual([x.account_type for x in result], ["organization", "profile"])
        self.assertEqual(result[0].local_time, "2026-12-17T09:00:00+01:00")
        self.assertEqual(result[0].utc_time, "2026-12-17T08:00:00+00:00")

    def test_due_at_exact_time_and_missed_after_window(self):
        for clock, expected in [
            ("2026-12-17T07:59:59Z", ["upcoming", "upcoming"]),
            ("2026-12-17T08:00:00Z", ["due", "upcoming"]),
            ("2026-12-17T08:15:00Z", ["missed", "upcoming"]),
            ("2026-12-18T08:00:00Z", ["missed", "due"]),
        ]:
            with self.subTest(clock=clock):
                self.assertEqual([x.status for x in self.preview(clock)], expected)

    def test_no_fallback_to_alternative_page(self):
        for change in [
            {"account_id": None}, {"account_id": 22}, {"company_id": 99},
            {"status": "cancelled"}, {"scheduled_time": None}, {"timezone": None},
        ]:
            with self.subTest(change=change):
                [row] = self.preview("2026-12-14T08:00:00Z", [replace(self.entries[0], **change)])
                self.assertNotIn(row.status, {"due", "upcoming"})

    def test_disconnected_mock_and_expiring_accounts_are_blocked(self):
        for change in [
            {"status": "inactive"}, {"is_mock": True},
            {"token_expires_at": "2026-12-16T08:00:00Z"},
            {"token_expires_at": "2026-12-17T08:00:00"},
        ]:
            with self.subTest(change=change):
                [row] = self.preview(
                    "2026-12-14T08:00:00Z",
                    [self.entries[0]],
                    [replace(self.accounts[0], **change), self.accounts[2]],
                )
                self.assertEqual(row.status, "blocked")
                self.assertEqual(row.account_id, 11)

    def test_copenhagen_summer_offset(self):
        [row] = self.preview(
            "2026-06-01T00:00:00Z",
            [replace(self.entries[0], scheduled_date="2026-06-18")],
        )
        self.assertEqual(row.utc_time, "2026-06-18T07:00:00+00:00")

    def test_copenhagen_dst_gap_and_overlap_fail_closed(self):
        for day, expected in [("2026-03-29", "does not exist"), ("2026-10-25", "ambiguous")]:
            with self.subTest(day=day):
                [row] = self.preview(
                    "2026-03-01T00:00:00Z",
                    [replace(self.entries[0], scheduled_date=day, scheduled_time="02:30")],
                )
                self.assertEqual(row.status, "blocked")
                self.assertIn(expected, row.reason)

    def test_cli_reads_fixture_without_modifying_it(self):
        original = SNAPSHOT.read_bytes()
        run = subprocess.run(
            [sys.executable, "-m", "app.services.scheduler_preview", str(SNAPSHOT),
             "--as-of", "2026-12-17T08:00:00Z"],
            cwd=Path(__file__).resolve().parents[1],
            check=True, capture_output=True, text=True,
        )
        self.assertEqual([x["status"] for x in json.loads(run.stdout)], ["due", "upcoming"])
        self.assertEqual(SNAPSHOT.read_bytes(), original)
