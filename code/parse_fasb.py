"""P1: parse the FASB US-GAAP releases 2011-2026 into an element table and a deprecation table.

Inputs (from code/fetch_fasb.py): data/raw/fasb/{year}/us-gaap-*.xsd and the deprecation linkbases
(dep-def/dep-pre up to 2017, depcon-def/depcon-pre from 2018).

Definitions (fixed before any FSDS result was computed):
- An element is listed as deprecated in release Y if it is a locator in that release's deprecation
  presentation linkbase (dep-pre / depcon-pre, role .../role/deprecated/deprecated).
- dep_year(D) = the first release year in which D is listed.  D first listed in 2011 is coded 2011
  and means "deprecated in 2011 or earlier".
- FASB replacement hints for D = every concept on the 'from' side of a deprecation definition arc
  whose 'to' side is D, in any release (union), with the arcrole kept.  hints_first = hints from the
  release dep_year(D) only.
- has_hint = at least one hint.  monetary = xsd type xbrli:monetaryItemType in the latest release
  that declares the element.
- Element first_year / last_year = first and last release whose us-gaap xsd declares the element.

Outputs: data/derived/fasb_elements.parquet, data/derived/fasb_deprecations.parquet,
results/p1_fasb_summary.csv (per-year counts).
"""
from __future__ import annotations

import glob
import pathlib
import re
import xml.etree.ElementTree as ET

import pandas as pd

ROOT = pathlib.Path(__file__).resolve().parents[1]
FASB = ROOT / "data" / "raw" / "fasb"
DER = ROOT / "data" / "derived"
RES = ROOT / "results"
XL = "{http://www.w3.org/1999/xlink}"
YEARS = range(2011, 2027)
ELEM_RE = re.compile(r"<xs:element\s([^>]*)>")
ATTR_RE = re.compile(r"(\w+(?::\w+)?)=['\"]([^'\"]*)['\"]")


def concept(href: str) -> str:
    return href.split("#", 1)[1].replace("us-gaap_", "", 1)


def read_xsd(path: str) -> pd.DataFrame:
    rows = []
    for m in ELEM_RE.finditer(open(path, encoding="utf-8").read()):
        a = dict(ATTR_RE.findall(m.group(1)))
        if "name" in a:
            rows.append({"element": a["name"], "type": a.get("type", ""),
                         "period_type": a.get("xbrli:periodType", ""),
                         "abstract": a.get("abstract", "false") == "true"})
    return pd.DataFrame(rows)


def read_pre_locs(path: str) -> set[str]:
    return {concept(el.get(XL + "href")) for el in ET.parse(path).getroot().iter()
            if el.tag.endswith("}loc")}


def read_def_arcs(path: str) -> list[tuple[str, str, str]]:
    root = ET.parse(path).getroot()
    lab = {el.get(XL + "label"): concept(el.get(XL + "href"))
           for el in root.iter() if el.tag.endswith("}loc")}
    out = []
    for el in root.iter():
        if el.tag.endswith("}definitionArc"):
            out.append((lab[el.get(XL + "from")], lab[el.get(XL + "to")],
                        el.get(XL + "arcrole").rsplit("/", 1)[1]))
    return out


def find(year: int, pat: str) -> list[str]:
    return sorted(glob.glob(str(FASB / str(year) / pat)))


def main() -> None:
    elem_years: dict[str, list[int]] = {}
    elem_info: dict[str, dict] = {}
    listed: dict[int, set[str]] = {}
    arcs: list[tuple[int, str, str, str]] = []
    summary = []
    for y in YEARS:
        xsd = [p for p in find(y, "us-gaap-*.xsd") if re.search(r"us-gaap-\d{4}", p)][0]
        x = read_xsd(xsd)
        for r in x.itertuples(index=False):
            elem_years.setdefault(r.element, []).append(y)
            elem_info[r.element] = {"type": r.type, "period_type": r.period_type,
                                    "abstract": r.abstract}
        pre = find(y, "us-gaap-dep*-pre-*.xml")
        defs = find(y, "us-gaap-dep*-def-*.xml")
        listed[y] = set().union(*(read_pre_locs(p) for p in pre))
        for p in defs:
            for f, t, ar in read_def_arcs(p):
                arcs.append((y, f, t, ar))
        summary.append({"release": y, "xsd_elements": len(x), "listed_deprecated": len(listed[y]),
                        "pre_files": ";".join(pathlib.Path(p).name for p in pre),
                        "def_files": ";".join(pathlib.Path(p).name for p in defs)})

    elements = pd.DataFrame([{"element": e, "first_year": min(ys), "last_year": max(ys),
                              **elem_info[e]} for e, ys in elem_years.items()])
    elements["monetary"] = elements["type"].eq("xbrli:monetaryItemType")

    arc_df = pd.DataFrame(arcs, columns=["release", "hint", "deprecated", "arcrole"])
    dep_year: dict[str, int] = {}
    for y in YEARS:
        for e in listed[y]:
            dep_year.setdefault(e, y)
    rows = []
    for d, y in dep_year.items():
        a = arc_df[arc_df["deprecated"] == d]
        a = a[a["hint"] != d]
        a_first = a[a["release"] == y]
        rows.append({
            "element": d, "dep_year": y,
            "listed_years": ";".join(str(k) for k in YEARS if d in listed[k]),
            "hints": ";".join(sorted(set(a["hint"]))),
            "hint_arcroles": ";".join(sorted(set(a["arcrole"]))),
            "hints_first": ";".join(sorted(set(a_first["hint"]))),
        })
    dep = pd.DataFrame(rows).merge(elements, on="element", how="left")
    dep["has_hint"] = dep["hints"].ne("")
    dep["monetary"] = dep["monetary"].fillna(False).astype(bool)

    DER.mkdir(parents=True, exist_ok=True)
    RES.mkdir(parents=True, exist_ok=True)
    elements.to_parquet(DER / "fasb_elements.parquet", index=False)
    dep.to_parquet(DER / "fasb_deprecations.parquet", index=False)
    arc_df.to_parquet(DER / "fasb_dep_arcs.parquet", index=False)

    s = pd.DataFrame(summary)
    g = dep.groupby("dep_year")
    s = s.merge(pd.DataFrame({
        "newly_listed": g.size(),
        "newly_listed_with_hint": g["has_hint"].sum(),
        "newly_listed_without_hint": g.apply(lambda t: int((~t["has_hint"]).sum())),
        "monetary_with_hint": g.apply(lambda t: int((t["monetary"] & t["has_hint"]).sum())),
        "monetary_without_hint": g.apply(lambda t: int((t["monetary"] & ~t["has_hint"]).sum())),
    }).reset_index().rename(columns={"dep_year": "release"}), on="release", how="left")
    s.to_csv(RES / "p1_fasb_summary.csv", index=False)
    print(s.drop(columns=["pre_files", "def_files"]).to_string(index=False))


if __name__ == "__main__":
    main()
