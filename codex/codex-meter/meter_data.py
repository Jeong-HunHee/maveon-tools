"""Local, read-only usage meter. Standard API-equivalent USD, pricing 2026-11-25."""
import base64
import json
import os
import sqlite3
import sys
import time
from collections import deque
from datetime import datetime, timedelta, timezone
from pathlib import Path


HOME = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")
KST = timezone(timedelta(hours=9))
# Per million tokens: uncached input, cached read, 30-minute write, output.
# https://developers.openai.com/api/docs/pricing
PRICES = {
    "gpt-6.2-astra": (8, .4, 10, 40), "gpt-6.2-sol": (2, .1, 2.5, 10),
    "gpt-6-astra": (10, 1, 12.5, 50), "gpt-6.1-sol": (2, .1, 2.5, 10),
    "gpt-6.1-terra": (1, .05, 1.25, 5), "gpt-6-luna": (.1, .01, .125, .5),
    "gpt-6-sol": (2, .2, 2.5, 10), "gpt-5.6-sol": (4, .4, 5, 20),
    "gpt-5.6-terra": (2, .2, 2.5, 12),
}
KEYS = ("input_tokens", "cached_input_tokens", "cache_write_input_tokens", "output_tokens")
ZERO = (0, 0, 0, 0)


def counts(record):
    return tuple(int(record.get(key) or 0) for key in KEYS)


def estimate(model, usage):
    if model not in PRICES:
        return None
    inp, cached, written, out = usage
    if min(usage) < 0 or cached + written > inp:
        return None
    base, read, write, output = PRICES[model]
    input_cost = (inp - cached - written) * base + cached * read + written * write
    if inp > 272000:
        input_cost *= 2
        output *= 1.5
    return (input_cost + out * output) / 1_000_000


def add_cost(previous, increment):
    return previous + increment if previous is not None and increment is not None else None


class Ledger:
    def __init__(self, path):
        self.path = Path(path)
        self.pos = 0
        self.model = None
        self.turn_id = None
        self.total = self.baseline = ZERO
        self.turn_cost = self.total_cost = 0.0
        self.observed = False
        self.limit_event = None

    def accept(self, event):
        payload = event["payload"]
        kind = payload.get("type")
        if event["type"] == "turn_context":
            self.model = payload.get("model")
        if event["type"] != "event_msg":
            return
        if kind == "task_started" and payload.get("turn_id") != self.turn_id:
            self.turn_id = payload.get("turn_id")
            self.baseline, self.turn_cost = self.total, 0.0
        if kind != "token_count":
            return
        limits = payload.get("rate_limits") or {}
        if limits.get("limit_id") in (None, "codex") and (limits.get("primary") or limits.get("secondary")):
            self.limit_event = event["timestamp"], limits
        info = payload.get("info") or {}
        if not info.get("total_token_usage"):
            return
        total = counts(info["total_token_usage"])
        diff = tuple(a-b for a, b in zip(total, self.total))
        self.observed = True
        if diff == ZERO:
            return
        last = counts(info.get("last_token_usage") or {})
        cost = estimate(self.model, diff) if last == diff else None
        if min(diff) < 0:
            self.baseline = ZERO
        self.turn_cost = add_cost(self.turn_cost, cost)
        self.total_cost = add_cost(self.total_cost, cost)
        self.total = total

    def update(self):
        if self.path.stat().st_size < self.pos:
            self.__init__(self.path)
        with self.path.open("rb") as stream:
            stream.seek(self.pos)
            while line := stream.readline():
                if not line.endswith(b"\n"):
                    break
                self.pos = stream.tell()
                if b'"token_count"' in line or b'"task_started"' in line or b'"turn_context"' in line:
                    self.accept(json.loads(line))


def last_limits(path):
    # Scan backwards in small blocks; skip unrelated tool output without decoding it.
    with open(path, "rb") as stream:
        pos = stream.seek(0, 2)
        carry = b""
        while pos:
            size = min(65536, pos)
            pos -= size
            stream.seek(pos)
            lines = (stream.read(size) + carry).split(b"\n")
            carry = lines.pop(0) if pos else b""
            for line in reversed(lines):
                if b'"token_count"' not in line or b'"rate_limits"' not in line:
                    continue
                try:
                    event = json.loads(line)
                except ValueError:
                    continue
                payload = event.get("payload", {})
                limits = payload.get("rate_limits") or {}
                if payload.get("type") == "token_count" and limits.get("limit_id") in (None, "codex") and (limits.get("primary") or limits.get("secondary")):
                    return event["timestamp"], limits


def quantity(n):
    for scale, suffix in ((1e9, "B"), (1e6, "M"), (1e3, "K")):
        if n >= scale:
            return f"{n/scale:.1f}".rstrip("0").rstrip(".") + suffix
    return str(n)


def money(value):
    if value is None:
        return "—"
    if 0 < value < .01:
        return "<$0.01"
    return f"${value:,.2f}"


def window_rows(event):
    rows = []
    if event:
        for key in ("primary", "secondary"):
            w = event[1].get(key) or {}
            minutes, pct, reset = w.get("window_minutes"), w.get("used_percent"), w.get("resets_at")
            if not minutes or pct is None or not reset:
                continue
            label = {300:"5시간", 10080:"주간", 1440:"일간"}.get(minutes, f"{minutes}분")
            date = datetime.fromtimestamp(reset, KST)
            rows.append(dict(label=label+" 한도", percent=pct, expired=reset<=time.time(),
                             reset=f"{date.month}월 {date.day}일 {date:%H:%M}"))
    return rows


class Reader:
    def __init__(self):
        self.db = None
        self.ledger = None
        self.account = None
        self.last_check = 0.0
        self.account_limits = None

    def snapshot(self, title):
        if self.db is None:
            paths = sorted(HOME.glob("state_*.sqlite"), key=lambda p: int(p.stem.split("_")[-1]), reverse=True)
            self.db = sqlite3.connect(paths[0].as_uri()+"?mode=ro", uri=True, timeout=.3)
        if title == "\0new-chat":
            accounts = self.db.execute("""SELECT DISTINCT creator_account_id FROM threads
                WHERE creator_account_id IS NOT NULL LIMIT 2""").fetchall()
            account = accounts[0][0] if len(accounts)==1 else None
            return dict(state="ok", turnIn="0", turnOut="0", turnCost="$0.00",
                        totalIn="0", totalOut="0", totalCost="$0.00", observed=True,
                        windows=self.account_windows(account, None))
        rows = self.db.execute("""SELECT rollout_path,creator_account_id FROM threads
            WHERE (name=? OR title=?) AND archived=0 LIMIT 2""", (title,title)).fetchall()
        if len(rows) != 1:
            return dict(state="대화 연결 대기" if not rows else "같은 제목의 대화가 여러 개예요")
        path, account = rows[0]
        if self.ledger is None or self.ledger.path != Path(path):
            self.ledger = Ledger(path)
        book = self.ledger
        book.update()
        turn = tuple(a-b for a,b in zip(book.total,book.baseline))
        return dict(state="ok", turnIn=quantity(turn[0]), turnOut=quantity(turn[3]), turnCost=money(book.turn_cost),
                    totalIn=quantity(book.total[0]), totalOut=quantity(book.total[3]), totalCost=money(book.total_cost),
                    observed=book.observed, windows=self.account_windows(account, book))

    def account_windows(self, account, book):
        if account != self.account:
            self.account, self.last_check, self.account_limits = account, 0, None
        if account and time.monotonic()-self.last_check > 20:
            self.last_check = time.monotonic()
            paths = self.db.execute("""SELECT rollout_path FROM threads WHERE creator_account_id=?
                ORDER BY updated_at DESC LIMIT 6""",(account,)).fetchall()
            for (recent,) in paths:
                try:
                    sample = book.limit_event if book and Path(recent)==book.path else last_limits(recent)
                except OSError:
                    continue
                if sample and (not self.account_limits or sample[0] > self.account_limits[0]):
                    self.account_limits = sample
        sample = max((s for s in (self.account_limits,book.limit_event if book else None) if s),
                     key=lambda s:s[0], default=None)
        return window_rows(sample)


if __name__ == "__main__":
    reader = Reader()
    for line in sys.stdin:
        try:
            result = reader.snapshot(base64.b64decode(line).decode("utf-8"))
        except (ValueError, OSError, KeyError, IndexError, sqlite3.Error):
            result = dict(state="사용 기록 갱신 대기")
        print(json.dumps(result, ensure_ascii=True), flush=True)
