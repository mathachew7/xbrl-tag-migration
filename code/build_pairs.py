"""P0 (continued): filing table, G1 version check, consecutive 10-K pairs, and the fact table.

Inputs: data/derived/fsds/*/{sub,num,tag}.parquet (code/build_slim.py).
Outputs:
  data/derived/filings.parquet   one row per kept 10-K with its us-gaap version year
  data/derived/pairs.parquet     consecutive 10-K pairs (A earlier, B later) per cik
  data/derived/facts.parquet     consecutive-pair facts: adsh, cik, tag, std, monetary, ddate, qtrs, uom, value
  data/derived/std_tags.parquet  standard (tag, version) dictionary with datatype, tlabel, doc
  results/p0_counts.json, results/p0_g1_version_check.json, results/p0_g1_lag_distribution.csv
"""
from __future__ import annotations

import json
import pathlib

import duckdb

ROOT = pathlib.Path(__file__).resolve().parents[1]
DER = ROOT / "data" / "derived"
RES = ROOT / "results"
CFG = json.loads((ROOT / "code" / "config.json").read_text())


def main() -> None:
    con = duckdb.connect()
    con.execute("SET memory_limit='2500MB'; SET threads=4; SET preserve_insertion_order=false")
    con.execute(f"SET temp_directory='{(DER / 'duckdb_tmp').as_posix()}'")
    g = (DER / "fsds").as_posix()
    d = CFG["data"]
    con.execute(f"CREATE VIEW sub AS SELECT * FROM read_parquet('{g}/*/sub.parquet')")
    con.execute(f"CREATE VIEW num AS SELECT * FROM read_parquet('{g}/*/num.parquet')")
    con.execute(f"""
        CREATE TABLE std_tags AS
        SELECT tag, version, any_value(datatype) AS datatype, any_value(tlabel) AS tlabel,
               any_value(doc) AS doc
        FROM read_parquet('{g}/*/tag.parquet')
        WHERE version LIKE '{d['standard_tag_version_prefix']}%'
        GROUP BY tag, version""")
    con.execute(f"COPY std_tags TO '{(DER / 'std_tags.parquet').as_posix()}' (FORMAT parquet)")

    # us-gaap versions used per filing (G1)
    con.execute(f"""
        CREATE TABLE fver AS
        SELECT adsh, count(DISTINCT version) AS n_versions,
               max(CAST(split_part(version, '/', 2) AS INTEGER)) AS ver_max,
               min(CAST(split_part(version, '/', 2) AS INTEGER)) AS ver_min,
               mode(CAST(split_part(version, '/', 2) AS INTEGER)) AS ver_mode
        FROM num WHERE version LIKE '{d['standard_tag_version_prefix']}%' GROUP BY adsh""")
    con.execute("""
        CREATE TABLE filings_all AS
        SELECT s.adsh, s.cik, s.name, s.form, strptime(s.period, '%Y%m%d')::DATE AS period,
               strptime(s.filed, '%Y%m%d')::DATE AS filed, CAST(s.fy AS INTEGER) AS fy,
               v.n_versions, v.ver_mode AS ver, v.ver_min, v.ver_max
        FROM sub s LEFT JOIN fver v USING (adsh)""")
    g1 = con.execute("""
        SELECT count(*) AS filings,
               count(*) FILTER (WHERE ver IS NULL) AS no_usgaap_version,
               count(*) FILTER (WHERE n_versions = 1) AS one_version,
               count(*) FILTER (WHERE n_versions > 1) AS multi_version,
               count(*) FILTER (WHERE year(filed) - ver BETWEEN 0 AND 1) AS lag_0_or_1,
               count(*) FILTER (WHERE ver IS NOT NULL) AS with_version
        FROM filings_all""").df().iloc[0].to_dict()
    lag = con.execute("""
        SELECT year(filed) - ver AS filed_year_minus_version, count(*) AS filings
        FROM filings_all WHERE ver IS NOT NULL GROUP BY 1 ORDER BY 1""").df()
    lag.to_csv(RES / "p0_g1_lag_distribution.csv", index=False)
    corr = con.execute("""SELECT corr(year(filed), ver) FROM filings_all WHERE ver IS NOT NULL""").fetchone()[0]
    g1 = {k: int(v) for k, v in g1.items()}
    g1["share_one_version"] = g1["one_version"] / g1["with_version"]
    g1["share_lag_0_or_1"] = g1["lag_0_or_1"] / g1["with_version"]
    g1["corr_filed_year_version_year"] = round(corr, 6)
    g1["rule"] = ("G1 passes if at least 99% of 10-Ks use one us-gaap version and at least 95% "
                  "have filed year minus version year in {0, 1}")
    g1["pass"] = bool(g1["share_one_version"] >= 0.99 and g1["share_lag_0_or_1"] >= 0.95)
    g1["version_used_for_dating"] = "mode us-gaap version year of the filing (NUM.version)"
    (RES / "p0_g1_version_check.json").write_text(json.dumps(g1, indent=1))

    # keep earliest filed 10-K per (cik, period); pair consecutive periods
    con.execute("""
        CREATE TABLE filings AS
        SELECT * FROM filings_all WHERE ver IS NOT NULL
        QUALIFY row_number() OVER (PARTITION BY cik, period ORDER BY filed, adsh) = 1""")
    con.execute(f"COPY filings TO '{(DER / 'filings.parquet').as_posix()}' (FORMAT parquet)")
    con.execute(f"""
        CREATE TABLE pairs_all AS
        SELECT cik, adsh AS adsh_a, period AS period_a, filed AS filed_a, ver AS ver_a,
               lead(adsh) OVER w AS adsh_b, lead(period) OVER w AS period_b,
               lead(filed) OVER w AS filed_b, lead(ver) OVER w AS ver_b
        FROM filings WINDOW w AS (PARTITION BY cik ORDER BY period)""")
    con.execute(f"""
        CREATE TABLE pairs AS SELECT * FROM pairs_all
        WHERE adsh_b IS NOT NULL
          AND date_diff('day', period_a, period_b) BETWEEN {d['pair_gap_days_min']} AND {d['pair_gap_days_max']}""")
    con.execute(f"COPY pairs TO '{(DER / 'pairs.parquet').as_posix()}' (FORMAT parquet)")

    con.execute(f"""
        COPY (
          SELECT n.adsh, n.cik, n.tag, NOT n.custom AS std,
                 coalesce(t.datatype = 'monetary', false) AS monetary,
                 n.ddate, n.qtrs, n.uom, n.value
          FROM num n
          LEFT JOIN std_tags t ON t.tag = n.tag AND t.version = n.version
          WHERE n.adsh IN (SELECT adsh_a FROM pairs UNION SELECT adsh_b FROM pairs)
            AND (n.custom OR n.version LIKE '{d['standard_tag_version_prefix']}%')
        ) TO '{(DER / 'facts.parquet').as_posix()}' (FORMAT parquet)""")

    counts = {
        "tenk_filings_in_fsds": con.execute("SELECT count(*) FROM filings_all").fetchone()[0],
        "tenk_filings_kept": con.execute("SELECT count(*) FROM filings").fetchone()[0],
        "ciks": con.execute("SELECT count(DISTINCT cik) FROM filings").fetchone()[0],
        "consecutive_candidates": con.execute("SELECT count(*) FROM pairs_all WHERE adsh_b IS NOT NULL").fetchone()[0],
        "pairs_kept_gap_300_430_days": con.execute("SELECT count(*) FROM pairs").fetchone()[0],
        "fact_rows": con.execute(f"SELECT count(*) FROM '{(DER / 'facts.parquet').as_posix()}'").fetchone()[0],
        "num_rows_kept_all_quarters": con.execute("SELECT count(*) FROM num").fetchone()[0],
    }
    (RES / "p0_counts.json").write_text(json.dumps({k: int(v) for k, v in counts.items()}, indent=1))
    print(json.dumps(g1, indent=1, default=str))
    print(counts)


if __name__ == "__main__":
    main()
