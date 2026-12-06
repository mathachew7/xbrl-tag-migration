"""Round 2 (W3): extract dimensional (segmented) NUM facts needed to test dimensional FASB hints.

The headline extract (build_slim.py) keeps only facts with an empty `segments` field, so a filer
that followed a dimensionally qualified hint (general element plus axis and member) is invisible
to the headline metric.  This script keeps exactly the facts needed to see such filers:

  rows of num.txt with a non-empty `segments` field and an empty `coreg` field,
  whose adsh is a later filing B of some consecutive 10-K pair (data/derived/pairs.parquet),
  and whose tag is a line-item concept named on the 'from' side of any FASB
  dep-dimensionallyQualifiedConcept-deprecatedConcept arc (data/derived/fasb_dep_arcs.parquet).

FSDS writes segments as "Axis=Member;" pairs with the "Axis" and "Member" suffixes removed
(for example "ProductOrService=NaturalGasUsRegulated;").

Output: data/derived/seg/{quarter}.parquet (cached; delete the folder to rebuild),
        results/w3_segments_extract_log.csv (one row per quarter).
"""
from __future__ import annotations

import csv
import pathlib
import tempfile
import time
import zipfile

import duckdb
import pandas as pd

ROOT = pathlib.Path(__file__).resolve().parents[1]
RAW = ROOT / "data" / "raw" / "fsds"
DER = ROOT / "data" / "derived"
OUT = DER / "seg"
LOG = ROOT / "results" / "w3_segments_extract_log.csv"
READ = ("read_csv('{f}', delim='\t', header=true, quote='', escape='', all_varchar=true, "
        "strict_mode=false, null_padding=true, parallel=false)")
DIM_ARC = "dep-dimensionallyQualifiedConcept-deprecatedConcept"
PART_SUFFIXES = ("Axis", "Member", "Domain")


def hint_kind(name: str) -> str:
    """Kind of a concept named in a dimensional hint: axis, member, domain or line item."""
    for s in PART_SUFFIXES:
        if name.endswith(s):
            return s.lower()
    return "line_item"


def dim_line_items(arcs: pd.DataFrame) -> list[str]:
    a = arcs[arcs["arcrole"] == DIM_ARC]
    return sorted({h for h in a["hint"] if hint_kind(h) == "line_item"})


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    arcs = pd.read_parquet(DER / "fasb_dep_arcs.parquet")
    tags = pd.DataFrame({"tag": dim_line_items(arcs)})
    bs = pd.read_parquet(DER / "pairs.parquet", columns=["adsh_b"]).drop_duplicates()
    con = duckdb.connect()
    con.execute("SET memory_limit='2500MB'; SET threads=4; SET preserve_insertion_order=false")
    con.register("tags_df", tags)
    con.register("bs_df", bs)
    con.execute("CREATE TABLE tags AS SELECT * FROM tags_df")
    con.execute("CREATE TABLE bs AS SELECT adsh_b AS adsh FROM bs_df")
    rows = {}
    if LOG.exists():
        with open(LOG, newline="") as fh:
            rows = {r["quarter"]: r for r in csv.DictReader(fh)}
    for z in sorted(RAW.glob("*.zip")):
        q = z.stem
        dest = OUT / f"{q}.parquet"
        if dest.exists() and q in rows:
            continue
        t0 = time.time()
        with tempfile.TemporaryDirectory(dir=DER) as tmp:
            with zipfile.ZipFile(z) as zf:
                zf.extract("num.txt", tmp)
            f = (pathlib.Path(tmp) / "num.txt").as_posix()
            con.execute(f"""
                COPY (
                  SELECT n.adsh, n.tag, n.ddate, CAST(n.qtrs AS INTEGER) AS qtrs, n.uom,
                         n.segments, CAST(n.value AS DOUBLE) AS value
                  FROM {READ.format(f=f)} n
                  WHERE coalesce(n.segments, '') <> '' AND coalesce(n.coreg, '') = ''
                    AND n.value IS NOT NULL AND n.value <> ''
                    AND n.version LIKE 'us-gaap/%'
                    AND n.adsh IN (SELECT adsh FROM bs) AND n.tag IN (SELECT tag FROM tags)
                  ORDER BY ALL
                ) TO '{dest.as_posix()}' (FORMAT parquet)""")
        n = con.execute(f"SELECT count(*) FROM '{dest.as_posix()}'").fetchone()[0]
        rows[q] = {"quarter": q, "rows_kept": n, "seconds": round(time.time() - t0, 1)}
        print(rows[q], flush=True)
    LOG.parent.mkdir(exist_ok=True)
    with open(LOG, "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=["quarter", "rows_kept", "seconds"])
        w.writeheader()
        for q in sorted(rows):
            w.writerow({k: rows[q][k] for k in ("quarter", "rows_kept", "seconds")})


if __name__ == "__main__":
    main()
