"""Download SEC Financial Statement Data Sets (quarterly zips) and FASB US-GAAP taxonomy zips.

SEC fair access: declared User-Agent read from the project .sec_contact file,
at most one large download at a time. Files are cached and never re-downloaded.

Usage: python code/fetch_fsds.py --first 2012q1 --last 2026q3
"""
from __future__ import annotations

import argparse
import json
import pathlib
import time
import urllib.error
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parents[1]
RAW = ROOT / "data" / "raw"
CONTACT_FILE = ROOT.parent / ".sec_contact"
FSDS_URL = "https://www.sec.gov/files/dera/data/financial-statement-data-sets/{q}.zip"


def user_agent() -> str:
    key, _, value = CONTACT_FILE.read_text().strip().partition("=")
    if key != "SEC_USER_AGENT" or "@" not in value:
        raise SystemExit("Missing or malformed .sec_contact")
    return value.strip()


def quarters(first: str, last: str) -> list[str]:
    y, q = int(first[:4]), int(first[5])
    ly, lq = int(last[:4]), int(last[5])
    out = []
    while (y, q) <= (ly, lq):
        out.append(f"{y}q{q}")
        q += 1
        if q == 5:
            y, q = y + 1, 1
    return out


def download(url: str, dest: pathlib.Path, ua: str) -> str:
    if dest.exists() and dest.stat().st_size > 0:
        return "cached"
    tmp = dest.with_suffix(dest.suffix + ".part")
    req = urllib.request.Request(url, headers={"User-Agent": ua})
    for attempt in range(4):
        try:
            with urllib.request.urlopen(req, timeout=300) as r, open(tmp, "wb") as f:
                while chunk := r.read(1 << 20):
                    f.write(chunk)
            tmp.rename(dest)
            time.sleep(0.5)
            return "ok"
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return "404"
            time.sleep(2 ** attempt)
        except urllib.error.URLError:
            time.sleep(2 ** attempt)
    return "failed"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--first", default="2012q1")
    ap.add_argument("--last", default="2026q3")
    args = ap.parse_args()
    ua = user_agent()
    (RAW / "fsds").mkdir(parents=True, exist_ok=True)
    log = {}
    for q in quarters(args.first, args.last):
        status = download(FSDS_URL.format(q=q), RAW / "fsds" / f"{q}.zip", ua)
        log[q] = status
        print(q, status, flush=True)
    (RAW / "fsds_manifest.json").write_text(json.dumps(
        {"source": FSDS_URL, "status": log,
         "fetched_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}, indent=1))


if __name__ == "__main__":
    main()
