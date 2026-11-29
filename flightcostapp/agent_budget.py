"""Shared UTC accounting for paid agent calls and the owner status snapshot."""

from __future__ import annotations

import argparse
import fcntl
import json
import math
import os
import stat
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from secrets import token_hex

MONTH_USD = 80.0
_LEDGER = "ledger.jsonl"
# Preserve history, with a bounded read for the memory-limited snapshot service.
_MAX_LEDGER_BYTES = 8 * 1024 * 1024
_MAX_LEDGER_ROWS = 32_768
_READ_ERRORS = (OSError, ValueError, OverflowError, RecursionError)
_WRITE_ERRORS = (*_READ_ERRORS, TypeError)
_RECONCILIATION = "reconciliation"
_ZERO = Decimal(0)


class BudgetError(RuntimeError):
    """The accounting state could not be read or updated safely."""


def _amount(value) -> Decimal:
    if isinstance(value, bool) or not isinstance(value, (int, float, str, Decimal)):
        raise ValueError("invalid USD amount")
    try:
        amount = Decimal(str(value))
    except InvalidOperation as exc:
        raise ValueError("invalid USD amount") from exc
    if not amount.is_finite() or amount < 0:
        raise ValueError("invalid USD amount")
    value_float = float(amount)
    if not math.isfinite(value_float) or (amount > 0 and value_float == 0):
        raise ValueError("invalid USD amount")
    return amount


def _utc(moment: datetime | None = None) -> datetime:
    if moment is None:
        return datetime.now(timezone.utc)
    return moment.replace(tzinfo=moment.tzinfo or timezone.utc).astimezone(timezone.utc)


def _timestamp(value) -> datetime:
    if not isinstance(value, str) or len(value) > 40:
        raise ValueError("invalid ledger timestamp")
    return _utc(datetime.fromisoformat(value))


def _month(at: datetime) -> str:
    return at.strftime("%Y-%m")


@dataclass(frozen=True)
class _Reconciliation:
    at: datetime
    accounted_usd: Decimal
    platform_usd: Decimal

    def as_dict(self) -> dict:
        return {"at": self.at.isoformat(), "accounted_usd": float(self.accounted_usd),
                "platform_usd": float(self.platform_usd)}


@dataclass(frozen=True)
class BudgetState:
    month: str
    _limit: Decimal
    _spent: Decimal | None = None
    _reserved: Decimal | None = None
    _reconciliation: _Reconciliation | None = None

    @property
    def limit(self) -> float:
        return float(self._limit)

    @property
    def spent(self) -> float | None:
        return None if self._spent is None else float(self._spent)

    @property
    def reserved(self) -> float | None:
        return None if self._reserved is None else float(self._reserved)

    @property
    def _available(self) -> Decimal | None:
        if self._spent is None or self._reserved is None:
            return None
        return max(_ZERO, self._limit - self._spent - self._reserved)

    @property
    def available(self) -> float | None:
        available = self._available
        return None if available is None else float(available)

    def can_reserve(self, cost_usd: float) -> bool:
        available = self._available
        return available is not None and 0 < _amount(cost_usd) <= available

    def as_dict(self) -> dict:
        return {"spent": self.spent, "reserved": self.reserved,
                "available": self.available, "limit": self.limit,
                "reconciliation": self._reconciliation.as_dict() if self._reconciliation else None}


class Budget:
    def __init__(self, home: Path, limit: float = MONTH_USD):
        self.home = Path(home)
        self._limit = _amount(limit)
        if self._limit <= 0:
            raise ValueError("monthly agent budget must be positive")

    @contextmanager
    def _directory(self):
        fd = os.open(self.home, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            yield fd
        finally:
            os.close(fd)

    @contextmanager
    def _locked(self):
        with self._directory() as directory:
            # The directory inode stays stable when ledger.jsonl is replaced.
            fcntl.flock(directory, fcntl.LOCK_EX)
            yield directory

    @staticmethod
    def _read_rows(directory: int) -> list[dict]:
        try:
            fd = os.open(_LEDGER, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
        except FileNotFoundError:
            return []
        with os.fdopen(fd, "rb") as stream:
            info = os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_size > _MAX_LEDGER_BYTES:
                raise ValueError("budget ledger must be a small regular file")
            rows = []
            remaining = _MAX_LEDGER_BYTES
            while line := stream.readline(remaining + 1):
                remaining -= len(line)
                if remaining < 0:
                    raise ValueError("budget ledger exceeds size limit")
                if not line.strip():
                    continue
                row = json.loads(line)
                if not isinstance(row, dict):
                    raise ValueError("budget ledger row must be an object")
                rows.append(row)
                if len(rows) > _MAX_LEDGER_ROWS:
                    raise ValueError("budget ledger exceeds row limit")
            return rows

    @staticmethod
    def _write_rows(directory: int, rows: list[dict]) -> None:
        if len(rows) > _MAX_LEDGER_ROWS:
            raise ValueError("budget ledger exceeds row limit")
        name = f".ledger-{token_hex(12)}.tmp"
        fd = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600, dir_fd=directory)
        try:
            with os.fdopen(fd, "wb") as stream:
                remaining = _MAX_LEDGER_BYTES
                for row in rows:
                    line = (json.dumps(row, ensure_ascii=False) + "\n").encode("utf-8")
                    remaining -= len(line)
                    if remaining < 0:
                        raise ValueError("budget ledger exceeds size limit")
                    stream.write(line)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(name, _LEDGER, src_dir_fd=directory, dst_dir_fd=directory)
            os.fsync(directory)
        finally:
            try:
                os.unlink(name, dir_fd=directory)
            except FileNotFoundError:
                pass

    @staticmethod
    def _reconciliation(rows: list[dict], month: str) -> _Reconciliation | None:
        latest = None
        for row in rows:
            if row.get("kind") != _RECONCILIATION:
                continue
            candidate = _timestamp(row.get("ts"))
            if _month(candidate) != month:
                continue
            accounted = _amount(row.get("accounted_usd"))
            platform = _amount(row.get("platform_usd"))
            if latest is None or candidate >= latest.at:
                latest = _Reconciliation(candidate, accounted, platform)
        return latest

    def _state(self, rows: list[dict], month: str) -> BudgetState:
        reconciliation = self._reconciliation(rows, month)
        spent = reconciliation.accounted_usd if reconciliation else _ZERO
        reserved = _ZERO
        runs = set()
        for row in rows:
            if row.get("kind") == _RECONCILIATION:
                continue
            started = _timestamp(row.get("started_at", row.get("ts")))
            if _month(started) != month:
                continue
            finished = _timestamp(row.get("ts"))
            if finished < started:
                raise ValueError("budget run ends before it starts")
            run = row.get("run")
            if run is not None:
                if not isinstance(run, str) or not run or run in runs:
                    raise ValueError("missing or duplicate budget run ID")
                runs.add(run)
            status = row.get("status")
            if status is not None and not isinstance(status, str):
                raise ValueError("invalid budget run status")
            amount = _amount(row.get("cost_usd"))
            if status == "running":
                if run is None or amount <= 0:
                    raise ValueError("invalid budget reservation")
                reserved += amount
            elif reconciliation is None or finished > reconciliation.at:
                spent += amount
        return BudgetState(month, self._limit, _amount(spent), _amount(reserved), reconciliation)

    def snapshot(self, now: datetime | None = None) -> tuple[BudgetState, list[dict]]:
        """Read accounting and history from the same atomic ledger version."""
        month = _month(_utc(now))
        try:
            with self._directory() as directory:
                rows = self._read_rows(directory)
        except _READ_ERRORS:
            return BudgetState(month, self._limit), []
        try:
            state = self._state(rows, month)
        except _READ_ERRORS:
            state = BudgetState(month, self._limit)
        return state, [row for row in rows if row.get("kind") != _RECONCILIATION]

    def read(self, now: datetime | None = None) -> BudgetState:
        state, _ = self.snapshot(now)
        return state

    def read_rows(self) -> list[dict]:
        """Return run history for the snapshot without opening the write lock."""
        try:
            with self._directory() as directory:
                return [row for row in self._read_rows(directory) if row.get("kind") != _RECONCILIATION]
        except _READ_ERRORS as exc:
            raise BudgetError("could not read agent run history") from exc

    def reserve(self, row: dict, now: datetime | None = None) -> bool:
        """Check and record one paid attempt before the subprocess is started."""
        if not isinstance(row, dict):
            raise BudgetError("invalid budget reservation row")
        try:
            run = row.get("run")
            cost = _amount(row.get("cost_usd"))
            if not isinstance(run, str) or not run or cost <= 0 or row.get("kind") == _RECONCILIATION:
                raise ValueError("invalid budget reservation")
            with self._locked() as directory:
                started = _utc(now)
                rows = self._read_rows(directory)
                if any(existing.get("run") == run for existing in rows):
                    raise ValueError("duplicate budget run ID")
                state = self._state(rows, _month(started))
                if not state.can_reserve(cost):
                    return False
                ts = started.isoformat()
                rows.append({**row, "ts": ts, "started_at": ts, "status": "running", "estimated": True,
                             "cost_usd": str(cost) if isinstance(row["cost_usd"], Decimal) else row["cost_usd"]})
                self._write_rows(directory, rows)
        except _WRITE_ERRORS as exc:
            raise BudgetError("could not reserve agent budget") from exc
        return True

    def settle(self, row: dict) -> None:
        """Replace the matching hold and preserve its original UTC month."""
        if not isinstance(row, dict):
            raise BudgetError("invalid finalized budget row")
        try:
            run = row.get("run")
            finished = _timestamp(row.get("ts"))
            cost = _amount(row.get("cost_usd"))
            status = row.get("status")
            if (not isinstance(run, str) or not run or status == "running" or row.get("kind") == _RECONCILIATION
                    or (status is not None and not isinstance(status, str))):
                raise ValueError("invalid finalized budget row")
            with self._locked() as directory:
                rows = self._read_rows(directory)
                matches = [i for i, existing in enumerate(rows) if existing.get("run") == run]
                if len(matches) != 1 or rows[matches[0]].get("status") != "running":
                    raise ValueError("budget reservation does not exist")
                index = matches[0]
                hold = rows[index]
                started_at = hold.get("started_at", hold.get("ts"))
                started = _timestamp(started_at)
                self._state(rows, _month(started))
                end = row["ts"] if finished >= started else started_at
                rows[index] = {**hold, **row, "ts": end, "started_at": started_at,
                               "status": status, "estimated": row.get("estimated", False),
                               "cost_usd": str(cost) if isinstance(row["cost_usd"], Decimal) else row["cost_usd"]}
                self._write_rows(directory, rows)
        except _WRITE_ERRORS as exc:
            raise BudgetError("could not finalize agent budget reservation") from exc

    def reconcile(self, accounted_usd: float, platform_usd: float, *, at: datetime) -> None:
        """Set accounted spend at a UTC cutoff and record the platform total for comparison."""
        try:
            accounted, platform = _amount(accounted_usd), _amount(platform_usd)
            cutoff = _utc(at)
            if cutoff > _utc():
                raise ValueError("budget reconciliation cutoff cannot be in the future")
            month = _month(cutoff)
            with self._locked() as directory:
                rows = self._read_rows(directory)
                previous = self._state(rows, month)._reconciliation
                if previous is not None and cutoff < previous.at:
                    raise ValueError("budget reconciliation cutoff predates the existing cutoff")
                if previous == _Reconciliation(cutoff, accounted, platform):
                    return
                rows.append({"kind": _RECONCILIATION, "ts": cutoff.isoformat(),
                             "accounted_usd": str(accounted), "platform_usd": str(platform)})
                self._write_rows(directory, rows)
        except _WRITE_ERRORS as exc:
            raise BudgetError("could not reconcile agent budget") from exc


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    status = commands.add_parser("status")
    reconcile = commands.add_parser("reconcile")
    for command in (status, reconcile):
        command.add_argument("--home", required=True, type=Path)
    reconcile.add_argument("--accounted", required=True, type=_amount)
    reconcile.add_argument("--platform", required=True, type=_amount)
    reconcile.add_argument("--at", type=_timestamp, help="ISO timestamp of the platform cutoff (UTC by default)")
    options = parser.parse_args()
    budget = Budget(options.home)
    if options.command == "reconcile":
        try:
            budget.reconcile(options.accounted, options.platform, at=_utc(options.at))
        except BudgetError as exc:
            parser.exit(1, f"{exc}. {exc.__cause__}\n")
        return 0
    state = budget.read()
    print(json.dumps(state.as_dict()))
    return 0 if state.available is not None else 1


if __name__ == "__main__":
    raise SystemExit(main())
