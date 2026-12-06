"""P2: C2 event mining on consecutive 10-K pairs (DuckDB SQL, testable on tiny tables).

Required tables on the connection:
  facts(adsh, cik, tag, std BOOLEAN, monetary BOOLEAN, ddate, qtrs, uom, value DOUBLE)
  pairs(cik, adsh_a, adsh_b, ver_a INTEGER, ver_b INTEGER)

Creates:
  keyout  one row per (pair, D, key) with the per-key outcome
  opp     one row per (pair, D) with the pair-level outcome:
          same | switch | custom | ambiguous | not_observed
  events  one row per (pair, D, R) for pair-level outcome 'switch'

Per-key outcome for a value v carried in A by standard monetary tag D (|v| >= min_abs) where D is
the only standard tag carrying v at key k=(ddate, qtrs, uom) in A, and B reports at least one fact at k:
  same         D carries v at k in B
  switch       exactly one standard tag R != D carries v at k in B (C2 uniqueness in B)
  ambiguous    two or more standard tags (not D) carry v at k in B
  custom       no standard tag but at least one custom tag carries v at k in B
  not_observed v is not reported at k in B
Pair-level outcome per (pair, D): same if any key is same (so D never carries v in B, C2);
else switch if any key switches (one event per distinct R); else custom; else ambiguous;
else not_observed.
"""
from __future__ import annotations

import duckdb


def mine(con: duckdb.DuckDBPyConnection, min_abs: float = 1000.0) -> None:
    con.execute("""
        CREATE OR REPLACE TEMP TABLE fv AS
        SELECT adsh, ddate, qtrs, uom, value,
               list(tag ORDER BY tag) FILTER (WHERE std) AS std_tags,
               count(*) FILTER (WHERE std) AS n_std,
               count(*) FILTER (WHERE NOT std) AS n_cust
        FROM facts GROUP BY ALL""")
    con.execute("""
        CREATE OR REPLACE TEMP TABLE cov AS
        SELECT DISTINCT adsh, ddate, qtrs, uom FROM facts""")
    con.execute(f"""
        CREATE OR REPLACE TABLE keyout AS
        SELECT p.cik, p.adsh_a, p.adsh_b, p.ver_a, p.ver_b,
               a.tag AS d, a.ddate, a.qtrs, a.uom, a.value,
               CASE WHEN fb.adsh IS NULL THEN 'not_observed'
                    WHEN list_contains(fb.std_tags, a.tag) THEN 'same'
                    WHEN fb.n_std = 1 THEN 'switch'
                    WHEN fb.n_std >= 2 THEN 'ambiguous'
                    ELSE 'custom' END AS outcome,
               CASE WHEN fb.n_std = 1 AND NOT list_contains(fb.std_tags, a.tag)
                    THEN fb.std_tags[1] END AS r
        FROM pairs p
        JOIN facts a ON a.adsh = p.adsh_a AND a.std AND a.monetary AND abs(a.value) >= {min_abs}
        JOIN fv fa ON fa.adsh = a.adsh AND fa.ddate = a.ddate AND fa.qtrs = a.qtrs
                  AND fa.uom = a.uom AND fa.value = a.value AND fa.n_std = 1
        JOIN cov c ON c.adsh = p.adsh_b AND c.ddate = a.ddate AND c.qtrs = a.qtrs AND c.uom = a.uom
        LEFT JOIN fv fb ON fb.adsh = p.adsh_b AND fb.ddate = a.ddate AND fb.qtrs = a.qtrs
                  AND fb.uom = a.uom AND fb.value = a.value""")
    con.execute("""
        CREATE OR REPLACE TABLE opp AS
        SELECT cik, adsh_a, adsh_b, ver_a, ver_b, d,
               CASE WHEN bool_or(outcome = 'same') THEN 'same'
                    WHEN bool_or(outcome = 'switch') THEN 'switch'
                    WHEN bool_or(outcome = 'custom') THEN 'custom'
                    WHEN bool_or(outcome = 'ambiguous') THEN 'ambiguous'
                    ELSE 'not_observed' END AS outcome,
               count(*) AS n_keys
        FROM keyout GROUP BY ALL""")
    con.execute("""
        CREATE OR REPLACE TABLE events AS
        SELECT k.cik, k.adsh_a, k.adsh_b, k.ver_a, k.ver_b, k.d, k.r,
               count(*) AS n_keys, min(k.ddate) AS ddate,
               -- representative key: earliest ddate; ties broken by qtrs, uom, value (deterministic)
               list(struct_pack(qtrs := k.qtrs, uom := k.uom, value := k.value)
                    ORDER BY k.ddate, k.qtrs, k.uom, k.value)[1] AS rep
        FROM keyout k JOIN opp o USING (adsh_a, adsh_b, d)
        WHERE o.outcome = 'switch' AND k.outcome = 'switch'
        GROUP BY k.cik, k.adsh_a, k.adsh_b, k.ver_a, k.ver_b, k.d, k.r""")
    con.execute("""
        CREATE OR REPLACE TABLE events AS
        SELECT cik, adsh_a, adsh_b, ver_a, ver_b, d, r, n_keys, ddate,
               rep.qtrs AS qtrs, rep.uom AS uom, rep.value AS value
        FROM events""")
    # flags: does D appear anywhere in B; does R appear anywhere in A (any value, any key)
    con.execute("""
        CREATE OR REPLACE TEMP TABLE used AS
        SELECT DISTINCT adsh, tag FROM facts WHERE std""")
    con.execute("""
        CREATE OR REPLACE TABLE events AS
        SELECT e.*, ub.tag IS NOT NULL AS d_in_b, ua.tag IS NOT NULL AS r_in_a
        FROM events e
        LEFT JOIN used ub ON ub.adsh = e.adsh_b AND ub.tag = e.d
        LEFT JOIN used ua ON ua.adsh = e.adsh_a AND ua.tag = e.r""")
    con.execute("""
        CREATE OR REPLACE TABLE opp AS
        SELECT o.*, ub.tag IS NOT NULL AS d_in_b
        FROM opp o LEFT JOIN used ub ON ub.adsh = o.adsh_b AND ub.tag = o.d""")
