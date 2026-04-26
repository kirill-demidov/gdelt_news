#!/usr/bin/env python3
"""
Полная выгрузка упоминаний через GDELT DOC 2.0 API (почасовые окна,
при maxrecords результатов — дробление на 15 минут, дедуп по URL).
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
import time
import urllib.error
from concurrent.futures import ThreadPoolExecutor, as_completed
import urllib.parse
import urllib.request
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path

BASE = "https://api.gdeltproject.org/api/v2/doc/doc"
# Все OR — внутри одной скобки (требование GDELT DOC API).
DEFAULT_QUERY = (
    '("Netanyahu" OR "Benjamin Netanyahu" OR "Bibi Netanyahu" OR "נתניהו" '
    'OR "Putin" OR "Vladimir Putin" OR "Путин")'
)


@dataclass(frozen=True)
class Window:
    start: str  # YYYYMMDDHHMMSS
    end: str


def daterange_windows(day: date) -> list[Window]:
    out: list[Window] = []
    for h in range(24):
        start = datetime(day.year, day.month, day.day, h, 0, 0)
        end = datetime(day.year, day.month, day.day, h, 59, 59)
        out.append(
            Window(
                start.strftime("%Y%m%d%H%M%S"),
                end.strftime("%Y%m%d%H%M%S"),
            )
        )
    return out


def subdivide_hour(day: date, hour: int) -> list[Window]:
    """Четыре 15-минутных интервала внутри часа."""
    out: list[Window] = []
    base = datetime(day.year, day.month, day.day, hour, 0, 0)
    for q in range(4):
        s = base + timedelta(minutes=15 * q)
        e = s + timedelta(minutes=14, seconds=59)
        out.append(
            Window(s.strftime("%Y%m%d%H%M%S"), e.strftime("%Y%m%d%H%M%S"))
        )
    return out


def fetch_window(
    query: str,
    w: Window,
    maxrecords: int,
    ua: str,
    retries: int = 4,
) -> list[dict]:
    params = {
        "query": query,
        "mode": "ArtList",
        "format": "json",
        "maxrecords": str(maxrecords),
        "sort": "DateAsc",
        "STARTDATETIME": w.start,
        "ENDDATETIME": w.end,
    }
    url = BASE + "?" + urllib.parse.urlencode(params)
    req = urllib.request.Request(url, headers={"User-Agent": ua})
    last_err: Exception | None = None
    for attempt in range(retries):
        try:
            with urllib.request.urlopen(req, timeout=120) as r:
                raw = r.read().decode()
            data = json.loads(raw)
            if not isinstance(data, dict):
                return []
            arts = data.get("articles")
            if arts is None:
                return []
            return arts if isinstance(arts, list) else []
        except (urllib.error.HTTPError, urllib.error.URLError, TimeoutError, json.JSONDecodeError) as e:
            last_err = e
            time.sleep(1.5 * (attempt + 1))
    print(f"  [warn] окно {w.start}-{w.end}: {last_err}", file=sys.stderr)
    return []


def _fetch_one(
    query: str,
    w: Window,
    maxrecords: int,
    ua: str,
) -> tuple[Window, list[dict], bool]:
    """Возвращает (окно, статьи, нужно_дробить_час)."""
    arts = fetch_window(query, w, maxrecords, ua)
    need_split = False
    if len(arts) >= maxrecords and w.start[10:12] == "00" and w.end[10:12] == "59":
        need_split = True
    elif len(arts) >= maxrecords:
        print(
            f"  [warn] {w.start}-{w.end}: ровно {maxrecords} записей, "
            "возможны потери (уже 15-мин окно).",
            file=sys.stderr,
        )
    return w, arts, need_split


def export_day(
    day: date,
    out_dir: Path,
    query: str,
    maxrecords: int,
    sleep_s: float,
    workers: int = 4,
) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    tag = day.strftime("%Y%m%d")
    jsonl_path = out_dir / f"netanyahu_putin_doc_{tag}.jsonl"
    csv_path = out_dir / f"netanyahu_putin_doc_{tag}.csv"

    seen: set[str] = set()
    rows_flat: list[dict] = []

    windows: list[Window] = daterange_windows(day)
    extra: list[Window] = []

    ua = "Mozilla/5.0 (compatible; gdelt-export/1.1; +local script)"

    def merge_articles(arts: list[dict]) -> None:
        nonlocal rows_flat, seen
        for a in arts:
            if not isinstance(a, dict):
                continue
            u = a.get("url") or ""
            if not u or u in seen:
                continue
            seen.add(u)
            rows_flat.append(a)

    def run_windows(batch: list[Window], label: str) -> list[Window]:
        """Параллельный fetch; возвращает список часов для дробления."""
        to_split: list[Window] = []
        print(f"  {label}: {len(batch)} окон, workers={workers}", flush=True)
        with ThreadPoolExecutor(max_workers=workers) as ex:
            futs = {
                ex.submit(_fetch_one, query, w, maxrecords, ua): w for w in batch
            }
            for fut in as_completed(futs):
                w, arts, need_split = fut.result()
                if sleep_s > 0:
                    time.sleep(sleep_s / max(workers, 1))
                merge_articles(arts)
                if need_split:
                    to_split.append(w)
                print(f"    готово {w.start}…{w.end} ({len(arts)} статей)", flush=True)
        return to_split

    print(f"День {day.isoformat()}, окон: {len(windows)}")
    split_hours = run_windows(windows, "часы")

    for w in split_hours:
        h = int(w.start[8:10])
        extra.extend(subdivide_hour(day, h))

    while extra:
        n = min(workers * 2, len(extra))
        batch = [extra.pop(0) for _ in range(n)]
        run_windows(batch, "дробление")

    # JSONL
    with jsonl_path.open("w", encoding="utf-8") as f:
        for a in rows_flat:
            f.write(json.dumps(a, ensure_ascii=False) + "\n")

    # CSV
    fieldnames = [
        "url",
        "url_mobile",
        "title",
        "seendate",
        "domain",
        "language",
        "sourcecountry",
        "socialimage",
    ]
    with csv_path.open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fieldnames, extrasaction="ignore")
        w.writeheader()
        for a in rows_flat:
            w.writerow({k: a.get(k, "") for k in fieldnames})

    meta = {
        "day": day.isoformat(),
        "query": query,
        "api": BASE,
        "unique_articles": len(rows_flat),
        "jsonl": str(jsonl_path),
        "csv": str(csv_path),
    }
    meta_path = out_dir / f"netanyahu_putin_doc_{tag}_meta.json"
    meta_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(meta, ensure_ascii=False, indent=2))
    return jsonl_path


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument(
        "--date",
        default="2026-04-23",
        help="Дата суток YYYY-MM-DD (UTC по окнам API)",
    )
    p.add_argument(
        "--out",
        type=Path,
        default=Path(__file__).resolve().parent / "exports",
    )
    p.add_argument("--maxrecords", type=int, default=250)
    p.add_argument("--sleep", type=float, default=0.35, help="Пауза между запросами, сек")
    p.add_argument(
        "--workers",
        type=int,
        default=4,
        help="Параллельных HTTP-запросов (осторожно с лимитами GDELT)",
    )
    p.add_argument("--query", default=DEFAULT_QUERY)
    args = p.parse_args()
    day = date.fromisoformat(args.date)
    export_day(day, args.out, args.query, args.maxrecords, args.sleep, args.workers)


if __name__ == "__main__":
    main()
