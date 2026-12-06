"""P0: extract a slim 10-K Parquet from each SEC FSDS quarterly zip, one quarter at a time.

For each quarter zip in data/raw/fsds/ this writes four Parquet files into data/derived/fsds/{q}/:
  sub.parquet  10-K submissions only (form = '10-K'; 10-K/A excluded)
  num.parquet  NUM rows of those submissions with segments NULL and coreg NULL
               (standard and custom tags; value not NULL)
  pre.parquet  PRE rows of those submissions (statement, tag, version, plabel)
  tag.parquet  TAG rows for standard tags (custom = 0) with their datatype and documentation
Each txt file is extracted to a temporary directory, read with DuckDB, and deleted.
A per-quarter log (rows read, rows kept, seconds) goes to results/p0_extract_log.csv.

Usage: python code/build_slim.py [--only 2012q1]
"""
from __future__ import annotations

import argparse
import csv
import pathlib
import shutil
import tempfile
import time
import zipfile

import duckdb

ROOT = pathlib.Path(__file__).resolve().parents[1]
RAW = ROOT / "data" / "raw" / "fsds"
OUT = ROOT / "data" / "derived" / "fsds"
LOG = ROOT / "results" / "p0_extract_log.csv"

READ = ("read_csv('{f}', delim='\t', header=true, quote='', escape='', all_varchar=true, "
        "strict_mode=false, null_padding=true, parallel=false)")


def extract_quarter(q: str, con: duckdb.DuckDBPyConnection) -> dict:
    t0 = time.time()
    dest = OUT / q
    dest.mkdir(parents=True, exist_ok=True)
    stats: dict = {"quarter": q}
    with tempfile.TemporaryDirectory(dir=ROOT / "data" / "derived") as tmp:
        tmpd = pathlib.Path(tmp)
        with zipfile.ZipFile(RAW / f"{q}.zip") as z:
            for n in ("sub.txt", "num.txt", "pre.txt", "tag.txt"):
                z.extract(n, tmpd)
        f = {n: (tmpd / f"{n}.txt").as_posix() for n in ("sub", "num", "pre", "tag")}
        con.execute(f"""
            CREATE OR REPLACE TEMP TABLE s AS
            SELECT adsh, CAST(cik AS BIGINT) AS cik, name, sic, form, period, fy, fp, fye,
                   filed, accepted, prevrpt, afs
            FROM {READ.format(f=f['sub'])} WHERE form = '10-K'""")
        stats["sub_rows_all"] = con.execute(
            f"SELECT count(*) FROM {READ.format(f=f['sub'])}").fetchone()[0]
        stats["sub_10k"] = con.execute("SELECT count(*) FROM s").fetchone()[0]
        con.execute(f"""
            COPY (
              SELECT n.adsh, s.cik, n.tag, n.version,
                     (n.version = n.adsh) AS custom,
                     n.ddate, CAST(n.qtrs AS INTEGER) AS qtrs, n.uom,
                     CAST(n.value AS DOUBLE) AS value
              FROM {READ.format(f=f['num'])} n JOIN s USING (adsh)
              WHERE coalesce(n.segments, '') = '' AND coalesce(n.coreg, '') = ''
                AND n.value IS NOT NULL AND n.value <> ''
            ) TO '{(dest / 'num.parquet').as_posix()}' (FORMAT parquet)""")
        stats["num_rows_all"] = con.execute(
            f"SELECT count(*) FROM {READ.format(f=f['num'])}").fetchone()[0]
        stats["num_kept"] = con.execute(
            f"SELECT count(*) FROM '{(dest / 'num.parquet').as_posix()}'").fetchone()[0]
        con.execute(f"""
            COPY (
              SELECT p.adsh, CAST(p.report AS INTEGER) AS report, CAST(p.line AS INTEGER) AS line,
                     p.stmt, p.inpth, p.tag, p.version, p.plabel
              FROM {READ.format(f=f['pre'])} p JOIN s USING (adsh)
            ) TO '{(dest / 'pre.parquet').as_posix()}' (FORMAT parquet)""")
        con.execute(f"""
            COPY (
              SELECT tag, version, datatype, iord, crdr, tlabel, doc
              FROM {READ.format(f=f['tag'])} WHERE custom = '0'
            ) TO '{(dest / 'tag.parquet').as_posix()}' (FORMAT parquet)""")
        con.execute(f"COPY s TO '{(dest / 'sub.parquet').as_posix()}' (FORMAT parquet)")
    stats["seconds"] = round(time.time() - t0, 1)
    return stats


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", default=None)
    a = ap.parse_args()
    qs = sorted(p.stem for p in RAW.glob("*.zip"))
    if a.only:
        qs = [a.only]
    con = duckdb.connect()
    con.execute("SET memory_limit='2500MB'; SET threads=4; SET preserve_insertion_order=false")
    LOG.parent.mkdir(parents=True, exist_ok=True)
    # one row per quarter: keep rows of cached quarters, replace rows of re-extracted ones,
    # and rewrite the whole file (never append, so reruns cannot duplicate rows)
    rows: dict[str, dict] = {}
    if LOG.exists():
        with open(LOG, newline="") as fh:
            for r in csv.DictReader(fh):
                rows[r["quarter"]] = r
    for q in qs:
        if (OUT / q / "sub.parquet").exists():
            print(q, "cached", flush=True)
            continue
        st = extract_quarter(q, con)
        rows[q] = st
        print(st, flush=True)
    if rows:
        fields = ["quarter", "sub_rows_all", "sub_10k", "num_rows_all", "num_kept", "seconds"]
        with open(LOG, "w", newline="") as fh:
            w = csv.DictWriter(fh, fieldnames=fields)
            w.writeheader()
            for q in sorted(rows):
                w.writerow({k: rows[q][k] for k in fields})

if __name__ == "__main__":
    main()
