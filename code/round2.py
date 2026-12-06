"""Round 2 robustness analyses: hint types, dimensional hints, hint timing, robustness rows, M3 base.

No frozen definition or threshold is changed: the headline M2 in metrics.json is untouched and
every number here is written under new keys in results/round2.json and new CSV files.
All bootstraps use the headline method (metrics.cluster_bootstrap: resample filers, seed and
resample count from code/config.json).

R2  hint_type_breakdown.csv: all hinted gate events by FASB arcrole set, summing to the M2 total.
W3  dimensional hints measured with segmented facts of B (data/derived/seg, build_segments.py).
R3  M2 with hints as published in or before the taxonomy release used by filing B.
R4  M2 robustness: (a) 2+ switching keys, (b) normalized labels match, (c) 10x value floor.
R5  base of unhinted deprecated elements on which the M3 rule can fire, mined count over it.
R7  per_element_agreement.csv and low_agreement_top5.csv.
"""
from __future__ import annotations

import json
import pathlib
import re

import duckdb
import numpy as np
import pandas as pd

from events import mine
from metrics import ci, cluster_bootstrap, mine_successors, norm_label, rates

ROOT = pathlib.Path(__file__).resolve().parents[1]
DER = ROOT / "data" / "derived"
RES = ROOT / "results"
CFG = json.loads((ROOT / "code" / "config.json").read_text())
SEED = CFG["seed"]
NBOOT = CFG["bootstrap_resamples"]
FLOOR = CFG["data"]["min_abs_value"]
MIN_F = CFG["gate_C8"]["filers_per_element"]
DIM_ARC = "dep-dimensionallyQualifiedConcept-deprecatedConcept"
PLAIN_ARC = "dep-concept-deprecatedConcept"

# ---------------------------------------------------------------- helpers (unit-tested)
CLASS_BY_ARCSET = {
    frozenset({PLAIN_ARC}): "plain",
    frozenset({PLAIN_ARC, "essence-alias"}): "plain_with_essence_alias",
    frozenset({DIM_ARC}): "dimensional",
    frozenset({"dep-mutuallyExclusiveConcept-deprecatedConcept"}): "mutually_exclusive",
    frozenset({"dep-partConcept-deprecatedAggregateConcept"}): "deprecated_aggregate_to_parts",
    frozenset({"dep-aggregateConcept-deprecatedPartConcept"}): "deprecated_part_to_aggregate",
}


def hint_type_class(arcroles: str) -> str:
    """Coarse hint-type class of a deprecated element from its ';'-joined arcrole set."""
    s = frozenset(a for a in (arcroles or "").split(";") if a)
    if not s:
        return "none"
    return CLASS_BY_ARCSET.get(s, "mixed")


def hint_kind(name: str) -> str:
    for s in ("Axis", "Member", "Domain"):
        if name.endswith(s):
            return s.lower()
    return "line_item"


def _strip(name: str) -> str:
    """Drop a namespace prefix kept by the FASB parser (srt_, invest_, country_) and the
    Axis/Member suffix, as FSDS does in the segments field."""
    name = re.sub(r"^[a-z]+_", "", name)
    for s in ("Axis", "Member"):
        if name.endswith(s):
            return name[: -len(s)]
    return name


def parse_segments(seg: str) -> list[tuple[str, str]]:
    """FSDS segments 'Axis=Member;Axis2=Member2;' -> [(axis, member), ...]."""
    out = []
    for part in (seg or "").split(";"):
        if "=" in part:
            a, m = part.split("=", 1)
            out.append((a.strip(), m.strip()))
    return out


def dim_match(seg: str, axes: set[str], members: set[str]) -> bool:
    """Strict: some segment names a hinted axis and, if members are hinted, a hinted member.

    Hinted names are compared both raw and with the Axis/Member suffix removed, because FSDS
    removes those suffixes in the segments field.
    """
    ax = {a for x in axes for a in (x, _strip(x))}
    mem = {m for x in members for m in (x, _strip(x))}
    pairs = parse_segments(seg)
    if not ax:
        return bool(mem) and any(m in mem for _, m in pairs)
    return any(a in ax and (not mem or m in mem) for a, m in pairs)


def first_hint_release(arcs: pd.DataFrame) -> dict[tuple[str, str], int]:
    """(deprecated D, hint) -> first FASB release in which the hint arc appears."""
    a = arcs[arcs["hint"] != arcs["deprecated"]]
    return a.groupby(["deprecated", "hint"])["release"].min().to_dict()


def agree_as_of(d: str, r: str, ver_b: int, first: dict[tuple[str, str], int]) -> bool:
    y = first.get((d, r))
    return y is not None and y <= ver_b


def has_hint_as_of(d: str, ver_b: int, dmin: dict[str, int]) -> bool:
    y = dmin.get(d)
    return y is not None and y <= ver_b


def wilson(k: int, n: int, z: float = 1.959963984540054) -> tuple[float, float]:
    if n == 0:
        return float("nan"), float("nan")
    p = k / n
    den = 1 + z * z / n
    c = (p + z * z / (2 * n)) / den
    h = z * np.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / den
    return float(c - h), float(c + h)


def m2_block(ev: pd.DataFrame, elements: list[str] | None = None) -> dict:
    """M2 event- and element-weighted agreement with the headline filer-cluster bootstrap.

    ev needs columns cik, d, agree.  elements: primary element list; default = D with 5+ filers in ev.
    """
    if ev.empty:
        return {"events": 0}
    ev = ev[["cik", "d", "agree"]].copy()
    ev["agree"] = ev["agree"].astype(bool)
    if elements is None:
        f = ev.groupby("d")["cik"].nunique()
        elements = sorted(f[f >= MIN_F].index)
    ew, elw = rates(ev, elements)
    bs = cluster_bootstrap(ev, elements if elements else None, NBOOT, SEED)
    return {"events": int(len(ev)), "filers": int(ev["cik"].nunique()),
            "elements_any": int(ev["d"].nunique()), "elements_5plus_filers": len(elements),
            "agreeing_events": int(ev["agree"].sum()),
            "event_weighted": ew, "event_weighted_ci95": ci(bs[:, 0]),
            "element_weighted_5plus": elw if elements else float("nan"),
            "element_weighted_5plus_ci95": ci(bs[:, 1]) if elements else [float("nan")] * 2}


# ---------------------------------------------------------------- analyses
def r2_breakdown(evh: pd.DataFrame, dep: pd.DataFrame) -> tuple[pd.DataFrame, dict]:
    arc = dep.set_index("element")["hint_arcroles"]
    e = evh.assign(arcroles=evh["d"].map(arc))
    e["hint_type_class"] = e["arcroles"].map(hint_type_class)
    t = e.groupby(["hint_type_class", "arcroles"]).agg(
        events=("agree", "size"), agreeing_events=("agree", "sum"), agreement=("agree", "mean"),
        elements=("d", "nunique"), filers=("cik", "nunique")).reset_index()
    t = t.sort_values(["events", "arcroles"], ascending=[False, True])
    cls = e.groupby("hint_type_class").agg(events=("agree", "size"), agreement=("agree", "mean"),
                                           elements=("d", "nunique"))
    summ = {"hinted_events_total": int(len(evh)), "rows_sum": int(t["events"].sum()),
            "by_class": cls.to_dict("index"),
            "non_dimensional": m2_block(e[e["hint_type_class"] != "dimensional"]),
            "plain_only": m2_block(e[e["hint_type_class"] == "plain"]),
            "dimensional_only": m2_block(e[e["hint_type_class"] == "dimensional"]),
            "note": ("Classes are the set of FASB arcroles over all hint arcs of D (union over releases). "
                     "'plain' = only dep-concept-deprecatedConcept; the M2 headline pools every class.")}
    assert summ["rows_sum"] == summ["hinted_events_total"]
    return t, summ


def w3_dimensional(con: duckdb.DuckDBPyConnection, evh: pd.DataFrame, arcs: pd.DataFrame,
                   dep: pd.DataFrame, return_frame: bool = False):
    """W3 dimensional-hint analysis. return_frame=True (round 3 only) also returns the
    per-opportunity frame; the default return value and every output are unchanged."""
    seg_glob = (DER / "seg" / "*.parquet").as_posix()
    da = arcs[(arcs["arcrole"] == DIM_ARC) & (arcs["hint"] != arcs["deprecated"])]
    parts: dict[str, dict[str, set]] = {}
    for d, h in zip(da["deprecated"], da["hint"]):
        parts.setdefault(d, {"line_item": set(), "axis": set(), "member": set(), "domain": set()})
        parts[d][hint_kind(h)].add(h)
    dim_d = sorted(parts)
    li = pd.DataFrame([(d, t) for d in dim_d for t in parts[d]["line_item"]], columns=["d", "tag"])
    con.register("li_df", li)
    con.register("dimd_df", pd.DataFrame({"d": dim_d}))
    opp = (DER / "opp.parquet").as_posix()
    facts = (DER / "facts.parquet").as_posix()
    con.execute(f"""CREATE OR REPLACE TABLE tgt AS
        SELECT o.cik, o.adsh_a, o.adsh_b, o.d, o.outcome, o.d_in_b FROM '{opp}' o
        WHERE o.d_deprecated_as_of_b AND o.outcome <> 'same' AND o.d IN (SELECT d FROM dimd_df)""")
    # opportunity keys of A, rebuilt with the event definition (D unique standard tag at the value
    # and key in A, |v| >= floor, B reports some non-segmented fact at the key)
    con.execute(f"""CREATE OR REPLACE TABLE fk AS
        SELECT * FROM '{facts}' WHERE adsh IN (SELECT adsh_a FROM tgt UNION SELECT adsh_b FROM tgt)""")
    con.execute(f"""CREATE OR REPLACE TABLE keys AS
        WITH a AS (
          SELECT t.cik, t.adsh_a, t.adsh_b, t.d, f.ddate, f.qtrs, f.uom, f.value
          FROM tgt t JOIN fk f ON f.adsh = t.adsh_a AND f.tag = t.d AND f.std AND f.monetary
                              AND abs(f.value) >= {FLOOR}),
        nstd AS (SELECT adsh, ddate, qtrs, uom, value, count(*) FILTER (WHERE std) AS n
                 FROM fk GROUP BY ALL),
        cov AS (SELECT DISTINCT adsh, ddate, qtrs, uom FROM fk)
        SELECT a.* FROM a
        JOIN nstd s ON s.adsh = a.adsh_a AND s.ddate = a.ddate AND s.qtrs = a.qtrs
                   AND s.uom = a.uom AND s.value = a.value AND s.n = 1
        JOIN cov c ON c.adsh = a.adsh_b AND c.ddate = a.ddate AND c.qtrs = a.qtrs AND c.uom = a.uom""")
    hits = con.execute(f"""
        SELECT DISTINCT k.adsh_a, k.adsh_b, k.d, s.tag, s.segments
        FROM keys k JOIN li_df l ON l.d = k.d
        JOIN read_parquet('{seg_glob}') s ON s.adsh = k.adsh_b AND s.tag = l.tag AND s.ddate = k.ddate
             AND s.qtrs = k.qtrs AND s.uom = k.uom AND s.value = k.value
        ORDER BY ALL""").df()
    hits["strict"] = [dim_match(sg, parts[d]["axis"], parts[d]["member"] | parts[d]["domain"])
                      for d, sg in zip(hits["d"], hits["segments"])]
    hp = hits.groupby(["adsh_a", "adsh_b", "d"]).agg(dim_strict=("strict", "max")).reset_index()
    hp["dim_loose"] = True
    t = con.execute("SELECT * FROM tgt ORDER BY adsh_a, adsh_b, d").df()
    t = t.merge(hp, on=["adsh_a", "adsh_b", "d"], how="left").fillna({"dim_strict": False, "dim_loose": False})
    t["dim_strict"] = t["dim_strict"].astype(bool)
    t["dim_loose"] = t["dim_loose"].astype(bool)
    # plain agreement per opportunity: any event of the opportunity lands on a hint
    pa = evh.groupby(["adsh_a", "adsh_b", "d"])["agree"].max().rename("switch_agree").reset_index()
    t = t.merge(pa, on=["adsh_a", "adsh_b", "d"], how="left")
    tab = t.groupby(["outcome", "dim_strict", "dim_loose"]).size().rename("opportunities").reset_index()
    # opportunity-level rates for dimensional-hint D
    t_sw = t[t["outcome"] == "switch"].assign(agree=lambda x: x["switch_agree"].fillna(False).astype(bool))
    units = t[(t["outcome"] == "switch") | t["dim_strict"]].copy()
    units["agree"] = units["dim_strict"] | units["switch_agree"].fillna(False).astype(bool)
    only_dim = t[(t["outcome"] != "switch") & t["dim_strict"]]
    # event level: the dimensional-hint switch events, also counted as followed if the pair shows a
    # strict dimensional match for D
    e = evh[evh["d"].isin(parts)].merge(hp, on=["adsh_a", "adsh_b", "d"], how="left")
    e["dim_strict"] = e["dim_strict"].fillna(False).astype(bool)
    summ = {
        "dimensional_hint_elements": len(dim_d),
        "segmented_fact_rows_extracted": int(con.execute(f"SELECT count(*) FROM read_parquet('{seg_glob}')").fetchall()[0][0]),
        "population": ("(pair, D) opportunities, D deprecated as of B with at least one dimensionally "
                       "qualified FASB hint (any release), outcome not 'same'"),
        "opportunities": int(len(t)), "opportunity_keys": int(con.execute("SELECT count(*) FROM keys").fetchall()[0][0]),
        "opportunities_dim_strict": int(t["dim_strict"].sum()),
        "opportunities_dim_loose": int(t["dim_loose"].sum()),
        "opportunities_dim_strict_without_switch": int(len(only_dim)),
        "opportunities_dim_strict_by_outcome": t[t["dim_strict"]].groupby("outcome").size().to_dict(),
        "opp_level_plain_agreement_switch_only": m2_block(t_sw),
        "opp_level_dimension_aware_agreement": m2_block(units),
        "dimensional_hint_events": int(len(e)),
        "dimensional_hint_events_also_dim_strict": int(e["dim_strict"].sum()),
        "event_level_dimension_aware_agreement": m2_block(
            e.assign(agree=e["agree"].astype(bool) | e["dim_strict"])),
        "definitions": {
            "dim_strict": ("B reports the same value at the same (ddate, qtrs, uom) under a line-item concept "
                           "named in D's dimensional hint, with a segments entry naming a hinted axis and, if the "
                           "hint names members or domains, one of them"),
            "dim_loose": "same, with any non-empty segments (axis and member not checked)",
            "opp_level_dimension_aware_agreement": ("units = opportunities with a plain switch or a strict "
                                                    "dimensional match; followed = strict match or a switch "
                                                    "event whose R is a hint"),
        },
        "note": "Headline M2 is unchanged; these are additional keys.",
    }
    if return_frame:
        t["unit"] = (t["outcome"] == "switch") | t["dim_strict"]
        t["dim_aware_agree"] = t["dim_strict"] | t["switch_agree"].fillna(False).astype(bool)
        return tab, summ, t
    return tab, summ


def r3_as_of(evh: pd.DataFrame, arcs: pd.DataFrame, prim: list[str]) -> dict:
    first = first_hint_release(arcs)
    dmin: dict[str, int] = {}
    for (d, _), y in first.items():
        dmin[d] = min(y, dmin.get(d, y))
    e = evh.copy()
    e["agree_asof"] = [agree_as_of(d, r, int(v), first) for d, r, v in zip(e["d"], e["r"], e["ver_b"])]
    e["hint_asof"] = [has_hint_as_of(d, int(v), dmin) for d, v in zip(e["d"], e["ver_b"])]
    same_pop = m2_block(e.assign(agree=e["agree_asof"]), prim)
    sub = e[e["hint_asof"]]
    restricted = m2_block(sub.assign(agree=sub["agree_asof"]))
    union_on_restricted = m2_block(sub)
    return {
        "definition": ("hint counted only if its FASB deprecation arc appears in a release whose year is at "
                       "most the us-gaap version year of filing B (headline M2: union over all releases)"),
        "events_with_any_hint_as_of_b": int(e["hint_asof"].sum()),
        "events_without_hint_as_of_b": int((~e["hint_asof"]).sum()),
        "events_agree_union_but_not_as_of": int((e["agree"] & ~e["agree_asof"]).sum()),
        "same_population_as_headline": same_pop,
        "restricted_to_events_with_hint_as_of_b": restricted,
        "union_hints_on_that_restricted_population": union_on_restricted,
    }


def r4_robustness(con: duckdb.DuckDBPyConnection, evh: pd.DataFrame) -> dict:
    out = {}
    out["a_two_or_more_switching_keys"] = m2_block(evh[evh["n_keys"] >= 2])
    # (b) labels: same statement code and identical normalized plabel (C3a primary rule)
    g = (DER / "fsds").as_posix()
    con.register("evh_df", evh[["adsh_a", "adsh_b", "d", "r"]])
    con.execute(f"""CREATE OR REPLACE TABLE pre2 AS SELECT adsh, tag, stmt, plabel
        FROM read_parquet('{g}/*/pre.parquet')
        WHERE adsh IN (SELECT adsh_a FROM evh_df UNION SELECT adsh_b FROM evh_df)""")
    lab = con.execute("""
        SELECT e.adsh_a, e.adsh_b, e.d, e.r, pa.stmt AS sa, pa.plabel AS la, pb.stmt AS sb, pb.plabel AS lb
        FROM evh_df e JOIN pre2 pa ON pa.adsh = e.adsh_a AND pa.tag = e.d
        JOIN pre2 pb ON pb.adsh = e.adsh_b AND pb.tag = e.r ORDER BY ALL""").df()
    na, nb = lab["la"].map(norm_label), lab["lb"].map(norm_label)
    lab["m"] = (lab["sa"] == lab["sb"]) & (na == nb) & (na != "")
    lm = lab.groupby(["adsh_a", "adsh_b", "d", "r"])["m"].max().reset_index()
    e = evh.merge(lm, on=["adsh_a", "adsh_b", "d", "r"], how="left")
    out["b_label_match"] = m2_block(e[e["m"].fillna(False).astype(bool)])
    out["b_events_with_pre_lines"] = int(e["m"].notna().sum())
    # (c) 10x value floor: re-mine events from the facts with the higher floor
    c2 = duckdb.connect()
    c2.execute("SET memory_limit='3000MB'; SET threads=4; SET preserve_insertion_order=false")
    c2.execute(f"SET temp_directory='{(DER / 'duckdb_tmp').as_posix()}'")
    c2.execute(f"CREATE TABLE facts AS SELECT * FROM '{(DER / 'facts.parquet').as_posix()}'")
    c2.execute(f"CREATE TABLE pairs AS SELECT cik, adsh_a, adsh_b, ver_a, ver_b FROM '{(DER / 'pairs.parquet').as_posix()}'")
    mine(c2, FLOOR * 10)
    from run_mining import annotate
    annotate(c2)
    ev10 = c2.execute("""SELECT cik, adsh_a, adsh_b, d, r, r_in_hints AS agree FROM events
        WHERE d_deprecated_as_of_b AND d_has_hint ORDER BY adsh_a, adsh_b, d, r""").df()
    c2.close()
    out["c_value_floor_10x"] = m2_block(ev10)
    out["c_value_floor"] = FLOOR * 10
    out["headline_floor"] = FLOOR
    out["note"] = ("Each subset recomputes its own primary elements (5+ filers in the subset). "
                   "A false link agrees with a FASB hint about as often as the shuffled-hint placebo "
                   "(metrics.json M2 placebo), so noise in the linker lowers agreement rather than raising it.")
    return out


def r5_base(ev: pd.DataFrame, used_nohint: set[str]) -> dict:
    evn = ev[~ev["d_has_hint"]]
    f = evn.groupby("d")["cik"].nunique()
    base = set(f[f >= MIN_F].index)
    h = CFG["M3_grid"]["headline_cell"]
    t = mine_successors(evn, h["min_filers"], h["min_agreement"])
    q = set(t.loc[t["qualifies"], "d"])
    base_used = base & used_nohint
    evh = ev[ev["d_has_hint"]]
    fh = evh.groupby("d")["cik"].nunique()
    return {
        "unhinted_deprecated_elements_with_5plus_migrating_filers": len(base),
        "of_which_in_used_no_hint_set": len(base_used),
        "hinted_deprecated_elements_with_5plus_migrating_filers": int((fh >= MIN_F).sum()),
        "mined_at_headline_cell_over_base": len(q & base_used),
        "mined_share_of_base": len(q & base_used) / len(base_used) if base_used else float("nan"),
        "mined_at_headline_cell_any": len(q),
        "used_no_hint_elements": len(used_nohint),
        "note": ("The headline M3 rule needs 5+ distinct filers moving D to one R, so it can only fire "
                 "on unhinted elements with 5+ migrating filers."),
    }


def r7_tables(evh: pd.DataFrame, dep: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame, dict]:
    arc = dep.set_index("element")["hint_arcroles"]
    hints = dep.set_index("element")["hints"]
    pe = evh.groupby("d").agg(events=("agree", "size"), filers=("cik", "nunique"),
                              agreement=("agree", "mean"), dep_year=("dep_year", "first")).reset_index()
    pe["hint_type_class"] = pe["d"].map(arc).map(hint_type_class)
    pe["primary_5plus_filers"] = pe["filers"] >= MIN_F
    pe = pe.sort_values(["filers", "d"], ascending=[False, True])
    lead = mine_successors(evh, 1, 0.0)[["d", "r", "filers_dr", "share"]].rename(
        columns={"r": "leading_successor", "filers_dr": "leading_successor_filers",
                 "share": "leading_successor_filer_share"})
    pe = pe.merge(lead, on="d", how="left")
    pe["leading_successor_is_hint"] = [r in set(hints[d].split(";")) for d, r in
                                       zip(pe["d"], pe["leading_successor"])]
    prim = pe[pe["primary_5plus_filers"]]
    low = prim[prim["agreement"] < 0.5].sort_values(["filers", "d"], ascending=[False, True]).head(5).copy()
    low["hinted_line_items"] = [";".join(h for h in hints[d].split(";") if h and hint_kind(h) == "line_item")
                                for d in low["d"]]
    low["hinted_axes_members"] = [";".join(h for h in hints[d].split(";") if h and hint_kind(h) != "line_item")
                                  for d in low["d"]]
    a = prim["agreement"].to_numpy()
    bins = np.linspace(0, 1, 11)
    hist = np.histogram(a, bins=bins)[0]
    dist = {"elements_5plus": int(len(a)), "median": float(np.median(a)),
            "share_at_or_below_0.2": float((a <= 0.2).mean()), "share_at_or_above_0.8": float((a >= 0.8).mean()),
            "share_equal_1": float((a == 1).mean()), "share_equal_0": float((a == 0).mean()),
            "histogram_bins": bins.round(1).tolist(), "histogram_counts": hist.tolist(),
            "low_agreement_rule": "elements with 5+ filers and agreement below 0.5, the 5 with most filers"}
    return pe, low, dist


def main() -> None:
    con = duckdb.connect()
    con.execute("SET memory_limit='3000MB'; SET threads=4")
    ev_all = con.execute(f"SELECT * FROM '{(DER / 'events.parquet').as_posix()}' "
                         "ORDER BY adsh_a, adsh_b, d, r").df()
    dep = pd.read_parquet(DER / "fasb_deprecations.parquet")
    arcs = pd.read_parquet(DER / "fasb_dep_arcs.parquet")
    ev = ev_all[ev_all["d_deprecated_as_of_b"]].copy()
    evh = ev[ev["d_has_hint"]].copy()
    evh["agree"] = evh["r_in_hints"].astype(bool)
    f = evh.groupby("d")["cik"].nunique()
    prim = sorted(f[f >= MIN_F].index)
    out: dict = {"seed": SEED, "bootstrap_resamples": NBOOT, "bootstrap_unit": "cik",
                 "headline_check": m2_block(evh, prim)}

    t, s = r2_breakdown(evh, dep)
    t.to_csv(RES / "hint_type_breakdown.csv", index=False)
    out["R2_hint_types"] = s
    tab, s = w3_dimensional(con, evh, arcs, dep)
    tab.to_csv(RES / "w3_dimensional_outcomes.csv", index=False)
    out["W3_dimensional"] = s
    out["R3_hints_as_of_b"] = r3_as_of(evh, arcs, prim)
    out["R4_robustness"] = r4_robustness(con, evh)
    usage = con.execute(f"""SELECT tag AS element, count(DISTINCT cik) AS users
        FROM read_parquet('{(DER / 'fsds').as_posix()}/*/num.parquet') WHERE version LIKE 'us-gaap/%'
        GROUP BY tag""").df()
    depm = dep[dep["monetary"]].merge(usage, on="element", how="left").fillna({"users": 0})
    used_nohint = set(depm.loc[(depm["users"] >= 5) & ~depm["has_hint"], "element"])
    out["R5_m3_base"] = r5_base(ev, used_nohint)
    pe, low, dist = r7_tables(evh, dep)
    pe.to_csv(RES / "per_element_agreement.csv", index=False)
    low.to_csv(RES / "low_agreement_top5.csv", index=False)
    out["R7_distribution"] = dist
    js = json.dumps(out, indent=1, default=lambda o: o.item() if hasattr(o, "item") else str(o))
    (RES / "round2.json").write_text(js)
    print(js)


if __name__ == "__main__":
    main()
