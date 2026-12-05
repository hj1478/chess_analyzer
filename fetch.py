#!/usr/bin/env python3
"""Download a chess.com player's games and collect them into one PGN file.

    python fetch.py <username> --since 2025-01 --contact you@example.com

Monthly archives are cached as JSON under data/raw/<username>/YYYY-MM.json.
A cached month is reused only if it was downloaded after that month ended, so
the current month (and any month first cached while still in progress) is
downloaded again. data/games.pgn is rebuilt on every run from the selected
months, deduplicated by game URL.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests
from rich.console import Console
from rich.progress import track

VERSION = "0.1"
ARCHIVES_URL = "https://api.chess.com/pub/player/{user}/games/archives"
ARCHIVE_RE = re.compile(r"/games/(\d{4})/(\d{2})$")
USERNAME_RE = re.compile(r"[A-Za-z0-9_-]+")
CONTACT_ENV = "CHESS_ANALYZER_CONTACT"
TIMEOUT = 30
MAX_ATTEMPTS = 4
# chess.com does not document which timezone its month boundaries use, so a
# month only counts as finished a day after it ends in UTC.
MONTH_END_GRACE = timedelta(days=1)

console = Console(stderr=True)


class FetchError(Exception):
    pass


def user_agent(username: str, contact: str | None) -> str:
    details = f"username: {username}"
    if contact:
        details += f"; contact: {contact}"
    return f"chess-analyzer/{VERSION} ({details})"


def get_json(session: requests.Session, url: str) -> dict:
    """GET a JSON document, retrying on rate limits and transient failures."""
    for attempt in range(1, MAX_ATTEMPTS + 1):
        last = attempt == MAX_ATTEMPTS
        try:
            resp = session.get(url, timeout=TIMEOUT)
        except requests.RequestException as exc:
            if last:
                raise FetchError(f"{url}: {exc}") from exc
            time.sleep(2**attempt)
            continue

        if resp.status_code == 200:
            try:
                return resp.json()
            except ValueError as exc:
                raise FetchError(f"{url}: response is not JSON") from exc
        if resp.status_code == 404:
            raise FetchError(f"{url}: not found (does this player exist?)")
        if resp.status_code == 429 or resp.status_code >= 500:
            if last:
                raise FetchError(f"{url}: HTTP {resp.status_code} after {attempt} attempts")
            retry_after = resp.headers.get("Retry-After", "")
            time.sleep(int(retry_after) if retry_after.isdigit() else 2**attempt)
            continue
        raise FetchError(f"{url}: HTTP {resp.status_code}")
    raise AssertionError("unreachable")


def month_is_final(fetched_at: str | None, year: int, month: int) -> bool:
    """True if a cache written at `fetched_at` can no longer gain games."""
    if not fetched_at:
        return False
    try:
        fetched = datetime.fromisoformat(fetched_at)
    except ValueError:
        return False
    next_month = datetime(year + month // 12, month % 12 + 1, 1, tzinfo=timezone.utc)
    return fetched >= next_month + MONTH_END_GRACE


def read_cache(path: Path) -> dict | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) and isinstance(data.get("games"), list) else None


def write_atomic(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8", newline="\n")
    tmp.replace(path)


def fetch_months(
    session: requests.Session, username: str, since: tuple[int, int] | None, raw_dir: Path
) -> tuple[list[dict], int, int]:
    """Return (monthly archives oldest first, months downloaded, months from cache)."""
    listing = get_json(session, ARCHIVES_URL.format(user=username))
    months = []
    for url in listing.get("archives", []):
        m = ARCHIVE_RE.search(url)
        if not m:
            console.print(f"[yellow]Skipping unrecognised archive URL: {url}")
            continue
        ym = (int(m[1]), int(m[2]))
        if since is None or ym >= since:
            months.append((ym, url))
    months.sort()

    archives, downloaded, cached = [], 0, 0
    for (year, month), url in track(months, description="Fetching months", console=console):
        path = raw_dir / f"{year:04d}-{month:02d}.json"
        data = read_cache(path)
        if data is not None and month_is_final(data.get("_fetched_at"), year, month):
            cached += 1
        else:
            data = get_json(session, url)
            if not isinstance(data.get("games"), list):
                raise FetchError(f"{url}: response has no games list")
            data["_fetched_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
            write_atomic(path, json.dumps(data))
            downloaded += 1
        archives.append(data)
    return archives, downloaded, cached


def collect_pgns(archives: list[dict]) -> tuple[list[str], int, int]:
    """Return (unique PGNs in order, duplicates dropped, games without a PGN)."""
    seen: set[str] = set()
    pgns, duplicates, missing = [], 0, 0
    for archive in archives:
        for game in archive["games"]:
            pgn = (game.get("pgn") or "").strip()
            if not pgn:
                missing += 1
                continue
            url = game.get("url")
            if url:
                if url in seen:
                    duplicates += 1
                    continue
                seen.add(url)
            pgns.append(pgn)
    return pgns, duplicates, missing


def parse_since(value: str) -> tuple[int, int]:
    m = re.fullmatch(r"(\d{4})-(\d{2})", value)
    if not m or not 1 <= int(m[2]) <= 12:
        raise argparse.ArgumentTypeError(f"expected YYYY-MM, got {value!r}")
    return int(m[1]), int(m[2])


def parse_username(value: str) -> str:
    if not USERNAME_RE.fullmatch(value):
        raise argparse.ArgumentTypeError(f"not a valid chess.com username: {value!r}")
    return value.lower()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Download a chess.com player's games into data/games.pgn.")
    parser.add_argument("username", type=parse_username, help="chess.com username")
    parser.add_argument("--since", type=parse_since, metavar="YYYY-MM", help="only fetch months from this one onwards")
    parser.add_argument(
        "--contact",
        default=os.environ.get(CONTACT_ENV),
        help=f"contact email sent in the User-Agent header (default: ${CONTACT_ENV})",
    )
    parser.add_argument("--data-dir", type=Path, default=Path("data"), help="output directory (default: data)")
    args = parser.parse_args(argv)

    if not args.contact:
        console.print(
            f"[yellow]No contact given (--contact or ${CONTACT_ENV}); chess.com asks API clients to include one."
        )

    session = requests.Session()
    session.headers["User-Agent"] = user_agent(args.username, args.contact)

    try:
        archives, downloaded, cached = fetch_months(
            session, args.username, args.since, args.data_dir / "raw" / args.username
        )
    except FetchError as exc:
        console.print(f"[red]Error:[/red] {exc}")
        return 1

    pgns, duplicates, missing = collect_pgns(archives)
    out = args.data_dir / "games.pgn"
    write_atomic(out, "".join(pgn + "\n\n" for pgn in pgns))

    console.print(f"Months: {downloaded} downloaded, {cached} from cache")
    console.print(f"Games:  {len(pgns)} written to {out}")
    if duplicates:
        console.print(f"        {duplicates} duplicates dropped")
    if missing:
        console.print(f"        {missing} skipped (no PGN in the archive)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
