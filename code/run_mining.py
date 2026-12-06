"""P2 + P3: mine C2 events on all pairs, annotate with FASB deprecations, write gate counts.

Outputs:
  data/derived/events.parquet  one row per (pair, D, R) event with FASB annotations
  data/derived/opp.parquet     one row per (pair, D) opportunity with its outcome
  results/p2_mining_counts.json
  results/p3_gate_counts.json  C8 validity-gate counts (human precision stays PENDING)
"""
from __future__ import annotations

import json
import pathlib
import time

import duckdb

from events import mine

ROOT = pathlib.Path(__file__).resolve().parents[1]
DER = ROOT / "data" / "derived"
RES = ROOT / "results"
CFG = json.loads((ROOT / "code" / "config.json").read_text())


def annotate(con: duckdb.DuckDBPyConnection) -> None:
    dep = (DER / "fasb_deprecations.parquet").as_posix()
    el = (DER / "fasb_elements.parquet").as_posix()
    con.execute(f"CREATE OR REPLACE TABLE dep AS SELECT * FROM '{dep}'")
    con.execute(f"CREATE OR REPLACE TABLE el AS SELECT * FROM '{el}'")
    for t in ("events", "opp"):
        con.execute(f"""
            CREATE OR REPLACE TABLE {t} AS
            SELECT x.*, dep.dep_year,
                   coalesce(dep.dep_year <= x.ver_b, false) AS d_deprecated_as_of_b,
                   coalesce(dep.has_hint, false) AS d_has_hint,
                   coalesce(dep.hints, '') AS d_hints
            FROM {t} x LEFT JOIN dep ON dep.element = x.d""")
    con.execute("""
        CREATE OR REPLACE TABLE events AS
        SELECT e.*, elr.first_year AS r_first_year,
               coalesce(dep.dep_year <= e.ver_b, false) AS r_deprecated_as_of_b,
               list_contains(string_split(e.d_hints, ';'), e.r) AS r_in_hints
        FROM events e
        LEFT JOIN el elr ON elr.element = e.r
        LEFT JOIN dep ON dep.element = e.r""")


def main() -> None:
    t0 = time.time()
    con = duckdb.connect()
    con.execute("SET memory_limit='3000MB'; SET threads=4; SET preserve_insertion_order=false")
    con.execute(f"SET temp_directory='{(DER / 'duckdb_tmp').as_posix()}'")
    con.execute(f"CREATE TABLE facts AS SELECT * FROM '{(DER / 'facts.parquet').as_posix()}'")
    con.execute(f"CREATE TABLE pairs AS SELECT cik, adsh_a, adsh_b, ver_a, ver_b FROM '{(DER / 'pairs.parquet').as_posix()}'")
    mine(con, CFG["data"]["min_abs_value"])
    annotate(con)
    con.execute(f"COPY (SELECT * FROM events ORDER BY adsh_a, adsh_b, d, r) TO '{(DER / 'events.parquet').as_posix()}' (FORMAT parquet)")
    con.execute(f"COPY (SELECT * FROM opp ORDER BY adsh_a, adsh_b, d) TO '{(DER / 'opp.parquet').as_posix()}' (FORMAT parquet)")

    q = lambda s: con.execute(s).fetchone()[0]  # noqa: E731
    counts = {
        "key_rows": q("SELECT count(*) FROM keyout"),
        "opportunities_pair_d": q("SELECT count(*) FROM opp"),
        "events_all": q("SELECT count(*) FROM events"),
        "events_all_filers": q("SELECT count(DISTINCT cik) FROM events"),
    }
    print("mining seconds:", round(time.time() - t0, 1))
    for o in ("same", "switch", "custom", "ambiguous", "not_observed"):
        counts[f"opp_{o}"] = q(f"SELECT count(*) FROM opp WHERE outcome = '{o}'")
    (RES / "p2_mining_counts.json").write_text(json.dumps(counts, indent=1))

    g = CFG["gate_C8"]
    pop = "d_deprecated_as_of_b AND dep_year IS NOT NULL"
    n_events = q(f"SELECT count(*) FROM events WHERE {pop}")
    n_elem5 = q(f"""SELECT count(*) FROM (SELECT d FROM events WHERE {pop}
                   GROUP BY d HAVING count(DISTINCT cik) >= {g['filers_per_element']})""")
    gate = {
        "population": g["clean_event_population"],
        "clean_events": n_events,
        "clean_events_filers": q(f"SELECT count(DISTINCT cik) FROM events WHERE {pop}"),
        "distinct_deprecated_elements_with_events": q(f"SELECT count(DISTINCT d) FROM events WHERE {pop}"),
        "distinct_d_r_pairs": q(f"SELECT count(*) FROM (SELECT DISTINCT d, r FROM events WHERE {pop})"),
        "elements_with_5plus_migrating_filers": n_elem5,
        "threshold_min_clean_events": g["min_clean_events"],
        "threshold_min_elements_5plus": g["min_elements_with_5_filers"],
        "events_check_pass": n_events >= g["min_clean_events"],
        "elements_check_pass": n_elem5 >= g["min_elements_with_5_filers"],
        "human_precision": "PENDING (results/handcheck_200.csv, verdict column empty)",
    }
    gate["automated_counts_pass"] = gate["events_check_pass"] and gate["elements_check_pass"]
    gate["gate_status"] = ("PROVISIONAL PASS (counts pass; human precision pending)"
                           if gate["automated_counts_pass"] else "FAIL (counts)")
    (RES / "p3_gate_counts.json").write_text(json.dumps(gate, indent=1, default=int))
    print(json.dumps(counts, indent=1), json.dumps(gate, indent=1, default=int))


if __name__ == "__main__":
    main()
