"""P4-P7: headline metrics M1, M2, M3, M4, placebos, automated label check, hand-check packet.

All definitions and thresholds come from code/config.json (frozen before results).
Inputs: data/derived/{events,opp,fasb_deprecations,fasb_elements,std_tags}.parquet,
        data/derived/fsds/*/{num,pre,sub}.parquet
Outputs: results/*.csv, results/*.json (see results/README.md).
"""
from __future__ import annotations

import json
import pathlib
import re

import duckdb
import numpy as np
import pandas as pd

ROOT = pathlib.Path(__file__).resolve().parents[1]
DER = ROOT / "data" / "derived"
RES = ROOT / "results"
CFG = json.loads((ROOT / "code" / "config.json").read_text())
SEED = CFG["seed"]
B = CFG["bootstrap_resamples"]


# ---------------------------------------------------------------- helpers (unit-tested)
def norm_label(s: str | None) -> str:
    return re.sub(r"[^a-z0-9]", "", s.lower()) if isinstance(s, str) else ""


def tokens(s: str | None) -> set[str]:
    return set(re.findall(r"[a-z0-9]+", s.lower())) if isinstance(s, str) else set()


def jaccard(a: str | None, b: str | None) -> float:
    ta, tb = tokens(a), tokens(b)
    return len(ta & tb) / len(ta | tb) if ta | tb else 0.0


def in_hints(r: str, hints: str) -> bool:
    return r in set(h for h in hints.split(";") if h)


def rates(ev: pd.DataFrame, elements: list[str] | None = None) -> tuple[float, float]:
    """Event-weighted and element-weighted agreement of ev[agree] (bool) over ev[d]."""
    if ev.empty:
        return float("nan"), float("nan")
    ew = float(ev["agree"].mean())
    per = ev.groupby("d")["agree"].mean()
    if elements is not None:
        per = per[per.index.isin(elements)]
    return ew, float(per.mean()) if len(per) else float("nan")


def cluster_bootstrap(ev: pd.DataFrame, elements: list[str] | None, n: int, seed: int) -> np.ndarray:
    """Resample filers (cik) with replacement; return n x 2 array of (event-, element-weighted)."""
    rng = np.random.default_rng(seed)
    ciks = ev["cik"].unique()
    cidx = pd.Series(np.arange(len(ciks)), index=ciks)
    dlist = ev["d"].unique()
    didx = pd.Series(np.arange(len(dlist)), index=dlist)
    ci = cidx[ev["cik"]].to_numpy()
    di = didx[ev["d"]].to_numpy()
    ag = ev["agree"].to_numpy().astype(float)
    keep = np.ones(len(dlist), bool) if elements is None else np.isin(dlist, elements)
    out = np.empty((n, 2))
    for b in range(n):
        w = np.bincount(rng.integers(0, len(ciks), len(ciks)), minlength=len(ciks))[ci]
        out[b, 0] = (w * ag).sum() / w.sum()
        num = np.bincount(di, weights=w * ag, minlength=len(dlist))
        den = np.bincount(di, weights=w, minlength=len(dlist))
        m = keep & (den > 0)
        out[b, 1] = (num[m] / den[m]).mean()
    return out


def ci(x: np.ndarray) -> tuple[float, float]:
    return float(np.nanpercentile(x, 2.5)), float(np.nanpercentile(x, 97.5))


def mine_successors(ev: pd.DataFrame, min_filers: int, min_agree: float) -> pd.DataFrame:
    """Dominant successor per D: R with most distinct filers; share = filers(D,R) / filers(D)."""
    fd = ev.groupby("d")["cik"].nunique().rename("filers_d")
    fdr = ev.groupby(["d", "r"])["cik"].nunique().rename("filers_dr").reset_index()
    fdr = fdr.sort_values(["d", "filers_dr", "r"], ascending=[True, False, True])
    top = fdr.groupby("d").head(1).merge(fd, on="d")
    top["share"] = top["filers_dr"] / top["filers_d"]
    top["qualifies"] = (top["filers_dr"] >= min_filers) & (top["share"] >= min_agree)
    return top


def conditional_placebo(con: duckdb.DuckDBPyConnection, opp_path: str, n: int, seed: int) -> dict:
    """Switch rate conditioned on D absent from B, never-deprecated vs deprecated-as-of-B D.

    Filer-cluster bootstrap (resample cik) for both rates and their ratio.
    The ratio never/deprecated is the share of deprecated-D switch events that the
    never-deprecated rate would produce if it applied to deprecated D under the same condition.
    """
    per = con.execute(f"""
        SELECT cik,
               CASE WHEN d_deprecated_as_of_b THEN 'deprecated_as_of_b'
                    WHEN dep_year IS NULL THEN 'never_deprecated' END AS d_class,
               count(*) AS opportunities,
               count(*) FILTER (WHERE outcome = 'switch') AS switch
        FROM '{opp_path}'
        WHERE NOT d_in_b AND (d_deprecated_as_of_b OR dep_year IS NULL)
        GROUP BY ALL ORDER BY ALL""").df()
    classes = ["never_deprecated", "deprecated_as_of_b"]
    ciks = np.array(sorted(per["cik"].unique()))
    opp_m = per.pivot_table(index="cik", columns="d_class", values="opportunities",
                            aggfunc="sum").reindex(index=ciks, columns=classes).fillna(0).to_numpy()
    sw_m = per.pivot_table(index="cik", columns="d_class", values="switch",
                           aggfunc="sum").reindex(index=ciks, columns=classes).fillna(0).to_numpy()
    rate = sw_m.sum(0) / opp_m.sum(0)
    rng = np.random.default_rng(seed)
    bs = np.empty((n, 3))
    for b in range(n):
        w = np.bincount(rng.integers(0, len(ciks), len(ciks)), minlength=len(ciks)).astype(float)
        r = (sw_m * w[:, None]).sum(0) / (opp_m * w[:, None]).sum(0)
        bs[b] = [r[0], r[1], r[0] / r[1]]
    table = pd.DataFrame({
        "d_class": classes,
        "opportunities_d_absent_from_b": opp_m.sum(0).astype(int),
        "switch": sw_m.sum(0).astype(int),
        "filers": (opp_m > 0).sum(0),
        "switch_rate": rate,
        "ci95_lo": [ci(bs[:, i])[0] for i in range(2)],
        "ci95_hi": [ci(bs[:, i])[1] for i in range(2)],
    })
    ratio = float(rate[0] / rate[1])
    summary = {
        "condition": "(pair, D) opportunities where D is absent from the later filing B",
        "switch_rate_never_deprecated": float(rate[0]),
        "switch_rate_never_deprecated_ci95": ci(bs[:, 0]),
        "switch_rate_deprecated_as_of_b": float(rate[1]),
        "switch_rate_deprecated_as_of_b_ci95": ci(bs[:, 1]),
        "ratio_never_to_deprecated_switch_rate": ratio,
        "ratio_never_to_deprecated_switch_rate_ci95": ci(bs[:, 2]),
        "bootstrap_unit": "cik",
        "note": ("Given that D left B, a never-deprecated D switches to one unique standard tag at a rate "
                 "close to a deprecated D. Value carry-over alone is therefore a weak signature of a "
                 "deprecation replacement; M2 agreement with FASB hints is the evidence."),
    }
    return {"table": table, "summary": summary}


# ---------------------------------------------------------------- main
def main() -> None:
    RES.mkdir(exist_ok=True)
    (RES / "figures").mkdir(exist_ok=True)
    con = duckdb.connect()
    con.execute("SET memory_limit='3000MB'; SET threads=4")
    g = (DER / "fsds").as_posix()
    # deterministic row order: every seeded step (bootstrap, permutation, sample) depends on it
    ev_all = con.execute(f"SELECT * FROM '{(DER / 'events.parquet').as_posix()}' "
                         "ORDER BY adsh_a, adsh_b, d, r").df()
    dep = pd.read_parquet(DER / "fasb_deprecations.parquet")
    els = pd.read_parquet(DER / "fasb_elements.parquet")
    succ = CFG["success_C8"]
    fail = CFG["failure_C8"]
    out: dict = {"seed": SEED, "bootstrap_resamples": B, "bootstrap_unit": "cik"}

    # usage: distinct filers per standard tag in consolidated 10-K data
    usage = con.execute(f"""
        SELECT tag AS element, count(DISTINCT cik) AS users
        FROM read_parquet('{g}/*/num.parquet') WHERE version LIKE 'us-gaap/%' GROUP BY tag""").df()
    depm = dep[dep["monetary"]].merge(usage, on="element", how="left").fillna({"users": 0})
    depm["used"] = depm["users"] >= 5

    # ---------------- M1 hint coverage
    used = depm[depm["used"]]
    m1 = {"used_deprecated_monetary_elements": int(len(used)),
          "with_hint": int(used["has_hint"].sum()),
          "hint_coverage": float(used["has_hint"].mean())}
    m1_year = used.groupby("dep_year").agg(used_elements=("element", "size"),
                                           with_hint=("has_hint", "sum")).reset_index()
    m1_year["hint_coverage"] = m1_year["with_hint"] / m1_year["used_elements"]
    m1_year.to_csv(RES / "m1_hint_coverage_by_year.csv", index=False)
    allm = depm.groupby("dep_year").agg(deprecated_monetary=("element", "size"),
                                        with_hint=("has_hint", "sum"),
                                        used_5plus=("used", "sum")).reset_index()
    allm.to_csv(RES / "m1_deprecated_monetary_by_year.csv", index=False)
    out["M1"] = m1

    # ---------------- M2 filer agreement
    ev = ev_all[ev_all["d_deprecated_as_of_b"]].copy()
    evh = ev[ev["d_has_hint"]].copy()
    evh["agree"] = evh["r_in_hints"].astype(bool)
    f_by_d = evh.groupby("d")["cik"].nunique()
    prim = sorted(f_by_d[f_by_d >= 5].index)
    ew, elw = rates(evh, prim)
    _, elw_all = rates(evh, None)
    bs = cluster_bootstrap(evh, prim, B, SEED)
    bs_all = cluster_bootstrap(evh, None, B, SEED)
    m2 = {"events": int(len(evh)), "filers": int(evh["cik"].nunique()),
          "elements_any": int(evh["d"].nunique()), "elements_5plus_filers": len(prim),
          "event_weighted": ew, "event_weighted_ci95": ci(bs[:, 0]),
          "element_weighted_5plus": elw, "element_weighted_5plus_ci95": ci(bs[:, 1]),
          "element_weighted_all": elw_all, "element_weighted_all_ci95": ci(bs_all[:, 1])}
    # permutation placebo: shuffle hint lists across with-hint deprecated elements
    rng = np.random.default_rng(SEED)
    hint_map = dep.set_index("element")["hints"]
    ds = np.array(sorted(evh["d"].unique()))
    perm = []
    for _ in range(200):
        sh = dict(zip(ds, rng.permutation(ds)))
        a = [in_hints(r, hint_map[sh[d]]) for d, r in zip(evh["d"], evh["r"])]
        perm.append(np.mean(a))
    m2["placebo_shuffled_hints_event_weighted_mean"] = float(np.mean(perm))
    m2["placebo_shuffled_hints_event_weighted_p95"] = float(np.percentile(perm, 95))
    out["M2"] = m2
    rows = []
    for y, t in evh.groupby("dep_year"):
        fy = t.groupby("d")["cik"].nunique()
        py = sorted(fy[fy >= 5].index)
        e1, e2 = rates(t, py)
        b = cluster_bootstrap(t, py if py else None, B, SEED)
        rows.append({"dep_year": y, "events": len(t), "filers": t["cik"].nunique(),
                     "elements": t["d"].nunique(), "elements_5plus": len(py),
                     "event_weighted": e1, "ew_lo": ci(b[:, 0])[0], "ew_hi": ci(b[:, 0])[1],
                     "element_weighted_5plus": e2 if py else np.nan,
                     "elw_lo": ci(b[:, 1])[0] if py else np.nan,
                     "elw_hi": ci(b[:, 1])[1] if py else np.nan})
    pd.DataFrame(rows).to_csv(RES / "m2_agreement_by_dep_year.csv", index=False)
    # agreement by hint arcrole type
    arc = dep.set_index("element")["hint_arcroles"]
    evh["arcroles"] = evh["d"].map(arc)
    evh.groupby("arcroles").agg(events=("agree", "size"), agreement=("agree", "mean"),
                                elements=("d", "nunique")).reset_index().to_csv(
        RES / "m2_agreement_by_hint_arcrole.csv", index=False)
    # per-element table
    pe = evh.groupby("d").agg(events=("agree", "size"), filers=("cik", "nunique"),
                              agreement=("agree", "mean"), dep_year=("dep_year", "first"),
                              hints=("d_hints", "first")).reset_index()
    pe.sort_values("filers", ascending=False).to_csv(RES / "m2_agreement_by_element.csv", index=False)

    # ---------------- outcome classes and switch-rate placebo (opportunities)
    opp_path = (DER / "opp.parquet").as_posix()
    oc = con.execute(f"""
        SELECT CASE WHEN d_deprecated_as_of_b AND d_has_hint THEN 'deprecated_with_hint'
                    WHEN d_deprecated_as_of_b THEN 'deprecated_without_hint'
                    WHEN dep_year IS NULL THEN 'never_deprecated'
                    ELSE 'deprecated_later' END AS d_class,
               d_in_b, outcome, count(*) AS n
        FROM '{opp_path}' GROUP BY ALL ORDER BY ALL""").df()
    oc.to_csv(RES / "outcomes_by_class.csv", index=False)
    dropped = oc[~oc["d_in_b"]]
    piv = dropped.pivot_table(index="d_class", columns="outcome", values="n", aggfunc="sum").fillna(0)
    piv["total"] = piv.sum(axis=1)
    for c in [c for c in piv.columns if c != "total"]:
        piv[f"share_{c}"] = piv[c] / piv["total"]
    piv.reset_index().to_csv(RES / "outcomes_d_dropped_shares.csv", index=False)
    sw = oc.groupby("d_class").apply(lambda t: pd.Series({
        "opportunities": t["n"].sum(),
        "switch": t.loc[t["outcome"] == "switch", "n"].sum()})).reset_index()
    sw["switch_rate"] = sw["switch"] / sw["opportunities"]
    sw.to_csv(RES / "placebo_switch_rate.csv", index=False)
    # split switch outcome of dropped deprecated-with-hint D by agreement
    oh = evh.drop_duplicates(["adsh_a", "adsh_b", "d"]).copy()
    out["outcomes_note"] = ("outcomes_d_dropped_shares.csv: opportunities (pair, D) where D carries a "
                            "unique value in A that B reports at the same key and D is absent from B")
    out["placebo_switch_rate"] = sw.set_index("d_class")["switch_rate"].to_dict()
    swr = out["placebo_switch_rate"]
    dep_rate = (sw.loc[sw["d_class"].isin(["deprecated_with_hint", "deprecated_without_hint"]), "switch"].sum()
                / sw.loc[sw["d_class"].isin(["deprecated_with_hint", "deprecated_without_hint"]), "opportunities"].sum())
    # opportunity-based rates (denominator: all (pair, D) opportunities, including D kept in B)
    out["placebo_background"] = {
        "switch_rate_deprecated_as_of_b_all_opportunities": float(dep_rate),
        "switch_rate_never_deprecated_all_opportunities": float(swr["never_deprecated"]),
        "note": ("Denominators are not comparable: most never-deprecated opportunities keep D in B "
                 "('same'), deprecated D mostly cannot. See placebo_conditional for the comparable rates. "
                 "The ratio of these two rates is not a bound on background events."),
    }
    # conditional rates (denominator: (pair, D) opportunities where D is absent from B)
    pc = conditional_placebo(con, opp_path, B, SEED)
    pc["table"].to_csv(RES / "placebo_switch_rate_conditional.csv", index=False)
    out["placebo_conditional"] = pc["summary"]

    # ---------------- M3 mined successors + miner validation
    evn = ev[~ev["d_has_hint"]]
    used_nohint = set(used.loc[~used["has_hint"], "element"])
    used_hint = set(used.loc[used["has_hint"], "element"])
    grid = []
    for mf in CFG["M3_grid"]["min_filers"]:
        for ma in CFG["M3_grid"]["min_agreement"]:
            t = mine_successors(evn, mf, ma)
            q = t[t["qualifies"] & t["d"].isin(used_nohint)]
            v = mine_successors(evh, mf, ma)
            v = v[v["qualifies"]].copy()
            v["match"] = [in_hints(r, hint_map[d]) for d, r in zip(v["d"], v["r"])]
            grid.append({"min_filers": mf, "min_agreement": ma,
                         "used_no_hint_elements": len(used_nohint),
                         "mined": len(q), "mined_share": len(q) / len(used_nohint),
                         "validation_elements": len(v),
                         "validation_match_rate": float(v["match"].mean()) if len(v) else np.nan})
    pd.DataFrame(grid).to_csv(RES / "m3_sensitivity_grid.csv", index=False)
    h = CFG["M3_grid"]["headline_cell"]
    head = [r for r in grid if r["min_filers"] == h["min_filers"] and r["min_agreement"] == h["min_agreement"]][0]
    out["M3_headline"] = head
    # released successor table (loosest cell, with flags)
    tab = mine_successors(evn, 3, 0.5)
    tab = tab[tab["filers_dr"] >= 3].copy()
    tab["used_5plus"] = tab["d"].isin(used_nohint)
    for mf in CFG["M3_grid"]["min_filers"]:
        for ma in CFG["M3_grid"]["min_agreement"]:
            tab[f"q_f{mf}_a{int(ma * 100)}"] = (tab["filers_dr"] >= mf) & (tab["share"] >= ma)
    tab = tab.merge(dep[["element", "dep_year"]], left_on="d", right_on="element").drop(columns="element")
    st = con.execute(f"""SELECT tag, arg_max(tlabel, version) AS tlabel, arg_max(doc, version) AS doc
                        FROM '{(DER / 'std_tags.parquet').as_posix()}' GROUP BY tag""").df().set_index("tag")
    for col in ("d", "r"):
        tab[f"{col}_label"] = tab[col].map(st["tlabel"])
    tab.sort_values("filers_dr", ascending=False).to_csv(RES / "m3_successor_table.csv", index=False)
    # disagreements on with-hint elements at the headline cell (for human adjudication)
    v = mine_successors(evh, h["min_filers"], h["min_agreement"])
    v = v[v["qualifies"]].copy()
    v["match"] = [in_hints(r, hint_map[d]) for d, r in zip(v["d"], v["r"])]
    dis = v[~v["match"]].copy()
    dis["fasb_hints"] = dis["d"].map(hint_map)
    for col in ("d", "r"):
        dis[f"{col}_label"] = dis[col].map(st["tlabel"])
        dis[f"{col}_doc"] = dis[col].map(st["doc"])
    dis["human_adjudication"] = ""
    dis.to_csv(RES / "m3_miner_disagreements.csv", index=False)

    # ---------------- M4 three-class attribution (all standard-tag switch events)
    e4 = ev_all.copy()
    # nullable ints -> float with NaN so comparisons with missing years are False
    for c in ("dep_year", "r_first_year", "ver_a", "ver_b"):
        e4[c] = e4[c].astype("float64")
    e4["d_deprecated_as_of_b"] = e4["d_deprecated_as_of_b"].astype(bool)
    e4["cls"] = np.where(e4["d_deprecated_as_of_b"], "D_deprecated",
                np.where((e4["r_first_year"] > e4["ver_a"]) & (e4["r_first_year"] <= e4["ver_b"]),
                         "R_new_D_not_deprecated", "neither"))
    e4["dep_timing"] = np.where(~e4["d_deprecated_as_of_b"], "",
                       np.where(e4["dep_year"] > e4["ver_a"], "deprecated_between_A_and_B",
                                "deprecated_before_A"))
    m4 = e4.groupby("cls").agg(events=("d", "size"), filers=("cik", "nunique")).reset_index()
    m4["share"] = m4["events"] / m4["events"].sum()
    bsm = {c: [] for c in m4["cls"]}
    rng = np.random.default_rng(SEED)
    ciks = e4["cik"].unique()
    cnt = e4.groupby(["cik", "cls"]).size().unstack(fill_value=0).reindex(ciks)
    for _ in range(B):
        w = np.bincount(rng.integers(0, len(ciks), len(ciks)), minlength=len(ciks))
        tot = (cnt.to_numpy() * w[:, None]).sum(axis=0)
        for i, c in enumerate(cnt.columns):
            bsm[c].append(tot[i] / tot.sum())
    m4["ci_lo"] = [ci(np.array(bsm[c]))[0] for c in m4["cls"]]
    m4["ci_hi"] = [ci(np.array(bsm[c]))[1] for c in m4["cls"]]
    m4.to_csv(RES / "m4_attribution.csv", index=False)
    e4.groupby(["cls", "dep_timing"]).size().rename("events").reset_index().to_csv(
        RES / "m4_deprecation_timing.csv", index=False)
    e4.groupby(["ver_b", "cls"]).size().unstack(fill_value=0).reset_index().to_csv(
        RES / "m4_attribution_by_version_b.csv", index=False)
    out["M4"] = m4.set_index("cls")[["events", "share", "ci_lo", "ci_hi"]].to_dict("index")

    # ---------------- C3(a) automated label agreement, C3(b) hand-check packet
    con.register("evg", ev[["cik", "adsh_a", "adsh_b", "d", "r"]])
    con.register("evp", ev_all.loc[ev_all["dep_year"].isna(), ["cik", "adsh_a", "adsh_b", "d", "r"]])
    con.execute(f"CREATE TABLE pre AS SELECT adsh, tag, stmt, plabel FROM read_parquet('{g}/*/pre.parquet') "
                "WHERE adsh IN (SELECT adsh_a FROM evg UNION SELECT adsh_b FROM evg "
                "UNION SELECT adsh_a FROM evp UNION SELECT adsh_b FROM evp)")

    def label_check(view: str) -> pd.DataFrame:
        lab = con.execute(f"""
            SELECT e.adsh_a, e.adsh_b, e.d, e.r, pa.stmt AS stmt_a, pa.plabel AS label_a,
                   pb.stmt AS stmt_b, pb.plabel AS label_b
            FROM {view} e
            JOIN pre pa ON pa.adsh = e.adsh_a AND pa.tag = e.d
            JOIN pre pb ON pb.adsh = e.adsh_b AND pb.tag = e.r
            ORDER BY ALL""").df()
        lab["same_stmt"] = lab["stmt_a"] == lab["stmt_b"]
        na, nb = lab["label_a"].map(norm_label), lab["label_b"].map(norm_label)
        lab["label_match"] = lab["same_stmt"] & (na == nb) & (na != "")
        lab["jacc"] = [jaccard(a, b) for a, b in zip(lab["label_a"], lab["label_b"])]
        lab["jacc_match"] = lab["same_stmt"] & (lab["jacc"] >= 0.5)
        return lab.groupby(["adsh_a", "adsh_b", "d", "r"]).agg(
            same_stmt=("same_stmt", "max"), label_match=("label_match", "max"),
            jacc_match=("jacc_match", "max"), label_a=("label_a", "first"),
            label_b=("label_b", "first"), stmt_a=("stmt_a", "first")).reset_index()

    la = label_check("evg")
    lp = label_check("evp")
    c3 = {"name": CFG["label_check_C3a"]["name"],
          "population": "gate population (C2 events, D deprecated as of B)",
          "events": int(len(ev)), "events_with_pre_lines": int(len(la)),
          "same_statement_rate": float(la["same_stmt"].mean()),
          "label_agreement_rate_automated": float(la["label_match"].mean()),
          "label_jaccard50_rate_automated": float(la["jacc_match"].mean()),
          "placebo_population": "C2 switch events where D was never deprecated",
          "placebo_events_with_pre_lines": int(len(lp)),
          "placebo_label_agreement_rate_automated": float(lp["label_match"].mean()),
          "placebo_label_jaccard50_rate_automated": float(lp["jacc_match"].mean()),
          "note": "Not precision. Human hand-check of 200 events pending (results/handcheck_200.csv)."}
    out["C3a"] = c3

    hc = ev.sample(n=CFG["handcheck_C3b"]["n"], random_state=CFG["handcheck_C3b"]["seed"]).copy()
    hc = hc.merge(la[["adsh_a", "adsh_b", "d", "r", "label_a", "label_b", "stmt_a"]],
                  on=["adsh_a", "adsh_b", "d", "r"], how="left")
    sub = con.execute(f"SELECT adsh, name, filed FROM read_parquet('{g}/*/sub.parquet')").df().set_index("adsh")
    hc["company"] = hc["adsh_a"].map(sub["name"])
    hc["filed_a"] = hc["adsh_a"].map(sub["filed"])
    hc["filed_b"] = hc["adsh_b"].map(sub["filed"])
    for s in ("a", "b"):
        hc[f"url_{s}"] = [f"https://www.sec.gov/Archives/edgar/data/{c}/{a.replace('-', '')}/{a}-index.htm"
                          for c, a in zip(hc["cik"], hc[f"adsh_{s}"])]
    hc["verdict_same_line_item"] = ""
    hc["checker_notes"] = ""
    cols = ["cik", "company", "adsh_a", "filed_a", "url_a", "adsh_b", "filed_b", "url_b", "d", "r",
            "value", "ddate", "qtrs", "uom", "stmt_a", "label_a", "label_b", "r_in_hints",
            "verdict_same_line_item", "checker_notes"]
    hc[cols].to_csv(RES / "handcheck_200.csv", index=False)

    # ---------------- C8 decision (frozen thresholds)
    gate = json.loads((RES / "p3_gate_counts.json").read_text())
    lo, hi = m2["element_weighted_5plus_ci95"]
    s_a = m2["element_weighted_5plus"] < succ["element_weighted_agreement_below"] and hi < succ["agreement_ci_upper_below"]
    s_b = head["mined_share"] >= succ["mined_share_min"] and head["mined"] >= succ["mined_count_min"]
    f_b = m2["element_weighted_5plus"] >= fail["agreement_at_least"] and m1["hint_coverage"] >= fail["hint_coverage_at_least"]
    out["C8"] = {
        "gate_counts_pass": gate["automated_counts_pass"],
        "gate_human_precision": "PENDING",
        "gate_status": "PROVISIONAL (human precision pending)" if gate["automated_counts_pass"] else "FAIL",
        "success_a_agreement": bool(s_a), "success_b_mined": bool(s_b),
        "failure_rule_agreement_and_coverage": bool(f_b),
        "verdict": ("PROVISIONAL SUCCESS" if gate["automated_counts_pass"] and (s_a or s_b) and not f_b
                    else "FAILURE" if (not gate["automated_counts_pass"] or f_b) else "NO SUCCESS CRITERION MET"),
    }
    (RES / "metrics.json").write_text(json.dumps(out, indent=1, default=lambda o: o.item() if hasattr(o, "item") else str(o)))
    print(json.dumps(out, indent=1, default=lambda o: o.item() if hasattr(o, "item") else str(o)))


if __name__ == "__main__":
    main()
