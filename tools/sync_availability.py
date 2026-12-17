#!/usr/bin/env python3
"""Refresh data/rates.json availability from each home's Airbnb calendar (iCal export).

Reads the private Airbnb calendar links from environment variables (GitHub Actions secrets):
  AIRBNB_ICAL_BENTONVILLE, AIRBNB_ICAL_SPRINGDALE
Only availability changes (a / ci / co per night). Prices, minimum nights and totals stay as they are.
A home whose calendar can't be read is left untouched and marked ical="error".
Exit code 0 always; prints what changed. Writes the file only when something changed,
or when the last successful sync is older than MAX_AGE_HOURS (keeps the "synced" stamp fresh).
"""
import datetime as dt
import json
import os
import re
import sys
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RATES = os.path.join(ROOT, "data", "rates.json")
ENV = {"bentonville": "AIRBNB_ICAL_BENTONVILLE", "springdale": "AIRBNB_ICAL_SPRINGDALE"}
MAX_AGE_HOURS = 24
CENTRAL = dt.timezone(dt.timedelta(hours=-6))  # CST; stamps are display-only


def fetch(url):
    req = urllib.request.Request(url, headers={"User-Agent": "calendar-sync/1.0"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.read().decode("utf-8", "replace")


def parse_date(value):
    m = re.match(r"(\d{4})(\d{2})(\d{2})", value.strip())
    return dt.date(int(m.group(1)), int(m.group(2)), int(m.group(3))) if m else None


def blocked_nights(ics):
    """Set of ISO dates whose night is taken (DTSTART <= night < DTEND)."""
    if "BEGIN:VCALENDAR" not in ics:
        raise ValueError("not a calendar")
    text = re.sub(r"\r?\n[ \t]", "", ics)  # unfold long lines
    nights = set()
    for ev in re.findall(r"BEGIN:VEVENT(.*?)END:VEVENT", text, re.S):
        s = re.search(r"^DTSTART[^:\n]*:(\S+)", ev, re.M)
        e = re.search(r"^DTEND[^:\n]*:(\S+)", ev, re.M)
        if not s:
            continue
        start = parse_date(s.group(1))
        end = parse_date(e.group(1)) if e else start + dt.timedelta(days=1)
        if not start or not end:
            continue
        d = start
        while d < end:
            nights.add(d.isoformat())
            d += dt.timedelta(days=1)
    return nights


def apply(days, blocked, today):
    """Update a/ci/co in place for today onward. Returns number of nights whose flags changed."""
    changed = 0
    keys = sorted(days)
    for i, k in enumerate(keys):
        if k < today:
            continue
        v = days[k]
        a = k not in blocked
        new = {"a": a, "ci": a, "co": v["co"] if i == 0 else (keys[i - 1] not in blocked)}
        if any(v.get(f) != new[f] for f in new):
            changed += 1
            v.update(new)
    return changed


def main():
    with open(RATES, encoding="utf-8") as f:
        data = json.load(f)
    now = dt.datetime.now(CENTRAL).replace(microsecond=0)
    total_changed, ok_any = 0, False
    for slug, var in ENV.items():
        home = data["homes"].get(slug)
        url = os.environ.get(var, "").strip()
        if home is None:
            continue
        if not url:
            print(f"{slug}: {var} is not set, skipped")
            continue
        try:
            blocked = blocked_nights(fetch(url))
        except Exception as exc:  # keep old data if Airbnb can't be read
            print(f"{slug}: could not read calendar ({type(exc).__name__}), kept old data")
            home["ical"] = "error"
            continue
        n = apply(home["days"], blocked, now.date().isoformat())
        home["ical"] = "ok"
        home["availability_at"] = now.isoformat()
        ok_any = True
        total_changed += n
        print(f"{slug}: {len(blocked)} blocked nights in calendar, {n} nights changed")

    if not ok_any:
        print("no calendar read; nothing written")
        return
    last = dt.datetime.fromisoformat(data.get("generated_at"))
    stale = (now - last) > dt.timedelta(hours=MAX_AGE_HOURS)
    if total_changed == 0 and not stale:
        print("no availability change; nothing written")
        return
    data["generated_at"] = now.isoformat()
    with open(RATES, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, separators=(",", ":"))
    print(f"wrote {RATES} ({total_changed} nights changed)")


if __name__ == "__main__":
    sys.exit(main())
