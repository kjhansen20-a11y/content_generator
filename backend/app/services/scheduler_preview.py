"""Read-only projection of an explicitly selected publishing schedule.

This module accepts snapshots, does not import provider clients or the database,
and cannot publish, claim jobs, or update the calendar.
"""
from __future__ import annotations

import argparse
import json
from dataclasses import asdict, dataclass
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


@dataclass(frozen=True)
class QueueEntry:
    id: int
    company_id: int
    platform: str
    post_type: str
    status: str
    scheduled_date: str | None
    scheduled_time: str | None
    timezone: str | None
    account_id: int | None


@dataclass(frozen=True)
class Account:
    id: int
    company_id: int
    platform: str
    account_type: str
    account_name: str
    status: str
    is_mock: bool
    token_expires_at: str | None = None


@dataclass(frozen=True)
class Preview:
    item_id: int
    status: str
    reason: str | None = None
    local_time: str | None = None
    utc_time: str | None = None
    account_id: int | None = None
    account_name: str | None = None
    account_type: str | None = None


def _utc(value: datetime) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("An explicit UTC offset is required.")
    return value.astimezone(UTC)


def _scheduled_at(entry: QueueEntry) -> datetime:
    if not (entry.scheduled_date and entry.scheduled_time and entry.timezone):
        raise ValueError("Date, HH:MM and an IANA timezone are required.")
    try:
        day = date.fromisoformat(entry.scheduled_date)
        wall = time.fromisoformat(entry.scheduled_time)
        if day.isoformat() != entry.scheduled_date or wall.strftime("%H:%M") != entry.scheduled_time:
            raise ValueError
        zone = ZoneInfo(entry.timezone)
    except (ValueError, ZoneInfoNotFoundError) as exc:
        raise ValueError("Invalid date, time or IANA timezone.") from exc

    naive = datetime.combine(day, wall)
    candidates = set()
    for fold in (0, 1):
        instant = naive.replace(tzinfo=zone, fold=fold).astimezone(UTC)
        if instant.astimezone(zone).replace(tzinfo=None) == naive:
            candidates.add(instant)
    if not candidates:
        raise ValueError("Local time does not exist due to a daylight-saving change.")
    if len(candidates) != 1:
        raise ValueError("Local time is ambiguous due to a daylight-saving change.")
    return candidates.pop().astimezone(zone)


def preview_queue(
    entries: list[QueueEntry],
    accounts: list[Account],
    *,
    as_of: datetime,
) -> list[Preview]:
    """Project what would be eligible at a given instant, not a delivery guarantee."""
    now = _utc(as_of)
    index: dict[tuple[int, int], list[Account]] = {}
    for account in accounts:
        index.setdefault((account.company_id, account.id), []).append(account)

    results = []
    for entry in entries:
        base = {"item_id": entry.id}
        if entry.status != "queued":
            results.append(Preview(**base, status="excluded", reason="Post is not queued."))
            continue
        try:
            local = _scheduled_at(entry)
        except ValueError as exc:
            results.append(Preview(**base, status="blocked", reason=str(exc)))
            continue
        scheduled = local.astimezone(UTC)
        base.update(local_time=local.isoformat(), utc_time=scheduled.isoformat())
        matches = index.get((entry.company_id, entry.account_id), [])
        if len(matches) != 1:
            results.append(Preview(**base, status="blocked", reason="Select one account for this company."))
            continue

        account = matches[0]
        base.update(account_id=account.id, account_name=account.account_name, account_type=account.account_type)
        required_type = {
            ("linkedin", "personal"): "profile",
            ("linkedin", "professional"): "organization",
            ("facebook", "personal"): "page",
            ("facebook", "professional"): "page",
        }.get((entry.platform, entry.post_type))
        expiry_problem = None
        if account.token_expires_at is not None:
            try:
                if _utc(datetime.fromisoformat(account.token_expires_at)) <= max(now, scheduled):
                    expiry_problem = "Account authorization expires by the planned send."
            except ValueError:
                expiry_problem = "Account authorization expiry has no valid offset."
        if required_type is None or account.platform != entry.platform or account.account_type != required_type:
            result = ("blocked", "Selected account does not match the platform and post type.")
        elif account.status != "active" or account.is_mock:
            result = ("blocked", "Selected account is disconnected or a test account.")
        elif expiry_problem:
            result = ("blocked", expiry_problem)
        elif now < scheduled:
            result = ("upcoming", None)
        elif now >= scheduled + timedelta(minutes=15):
            result = ("missed", "Outside the 15-minute preview window; review instead of catching up.")
        else:
            result = ("due", None)
        results.append(Preview(**base, status=result[0], reason=result[1]))
    return results


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshot", type=Path, help="Local JSON file with entries and account metadata")
    parser.add_argument("--as-of", required=True, help="ISO timestamp with UTC offset")
    args = parser.parse_args()
    try:
        snapshot = json.loads(args.snapshot.read_text(encoding="utf-8"))
        entries = [QueueEntry(**row) for row in snapshot["entries"]]
        accounts = [Account(**row) for row in snapshot["accounts"]]
        results = preview_queue(entries, accounts, as_of=datetime.fromisoformat(args.as_of))
    except (OSError, KeyError, TypeError, ValueError) as exc:
        parser.error(str(exc))
    print(json.dumps([asdict(row) for row in results], indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
