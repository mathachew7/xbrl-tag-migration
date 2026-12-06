"""Unit tests for round-2 helpers (R2-R7, W3, R6, precision) on tiny hand-made inputs."""
from __future__ import annotations

import pathlib
import sys

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from precision import compute  # noqa: E402
from r6_linkbase_check import element_lines  # noqa: E402
from round2 import (agree_as_of, dim_match, first_hint_release, has_hint_as_of,  # noqa: E402
                    hint_kind, hint_type_class, m2_block, parse_segments, r2_breakdown, r5_base,
                    r7_tables, wilson)

PLAIN = "dep-concept-deprecatedConcept"
DIM = "dep-dimensionallyQualifiedConcept-deprecatedConcept"


def test_hint_type_class_covers_exact_sets_and_mixed():
    assert hint_type_class(PLAIN) == "plain"
    assert hint_type_class(DIM) == "dimensional"
    assert hint_type_class(f"{PLAIN};essence-alias") == "plain_with_essence_alias"
    assert hint_type_class(f"{PLAIN};{DIM}") == "mixed"
    assert hint_type_class("") == "none"


def test_r2_breakdown_sums_to_hinted_total():
    evh = pd.DataFrame({"cik": [1, 2, 3, 4], "d": ["A", "A", "B", "C"], "r": ["x", "y", "z", "w"],
                        "agree": [True, False, True, True]})
    dep = pd.DataFrame({"element": ["A", "B", "C"], "hint_arcroles": [PLAIN, DIM, f"{PLAIN};{DIM}"]})
    t, s = r2_breakdown(evh, dep)
    assert t["events"].sum() == 4 == s["hinted_events_total"]
    assert set(t["hint_type_class"]) == {"plain", "dimensional", "mixed"}
    assert s["by_class"]["plain"]["agreement"] == 0.5


def test_segments_parse_and_dim_match_strips_prefix_and_suffix():
    seg = "BusinessSegments=Marketing;ProductOrService=Product;"
    assert parse_segments(seg) == [("BusinessSegments", "Marketing"), ("ProductOrService", "Product")]
    assert dim_match(seg, {"srt_ProductOrServiceAxis"}, {"ProductMember"})
    assert not dim_match(seg, {"srt_ProductOrServiceAxis"}, {"ServiceMember"})
    assert dim_match(seg, {"ProductOrServiceAxis"}, set())          # axis only hinted
    assert not dim_match(seg, {"StatementGeographicalAxis"}, {"ProductMember"})
    assert not dim_match("", {"ProductOrServiceAxis"}, set())
    assert hint_kind("srt_ProductOrServiceAxis") == "axis" and hint_kind("Revenues") == "line_item"


def test_hints_as_of_release_excludes_later_hints():
    arcs = pd.DataFrame({"release": [2015, 2016, 2019, 2016],
                         "hint": ["R1", "R1", "R2", "D"], "deprecated": ["D", "D", "D", "D"],
                         "arcrole": [PLAIN] * 4})
    first = first_hint_release(arcs)
    assert first == {("D", "R1"): 2015, ("D", "R2"): 2019}        # self arc dropped
    assert agree_as_of("D", "R1", 2015, first)
    assert not agree_as_of("D", "R2", 2018, first)
    assert agree_as_of("D", "R2", 2019, first)
    assert has_hint_as_of("D", 2015, {"D": 2015}) and not has_hint_as_of("D", 2014, {"D": 2015})


def test_wilson_interval_known_values():
    lo, hi = wilson(199, 200)
    assert lo == pytest.approx(0.97225, abs=1e-4) and hi == pytest.approx(0.99912, abs=1e-4)
    lo, hi = wilson(0, 10)
    assert lo == pytest.approx(0.0, abs=1e-12) and hi == pytest.approx(0.27753, abs=1e-4)
    assert np.isnan(wilson(0, 0)[0])


def test_m2_block_matches_rates_and_counts():
    ev = pd.DataFrame({"cik": range(12), "d": ["A"] * 6 + ["B"] * 6,
                       "agree": [True] * 6 + [True, False] * 3})
    b = m2_block(ev)
    assert b["events"] == 12 and b["elements_5plus_filers"] == 2
    assert b["event_weighted"] == 0.75 and b["element_weighted_5plus"] == 0.75
    assert b["event_weighted_ci95"][0] <= 0.75 <= b["event_weighted_ci95"][1]


def test_r5_base_counts_only_unhinted_with_5plus_filers():
    rows = [(c, "U1", "R", False) for c in range(6)] + [(c, "U2", "R", False) for c in range(3)] \
        + [(c, "H1", "R", True) for c in range(5)]
    ev = pd.DataFrame(rows, columns=["cik", "d", "r", "d_has_hint"])
    s = r5_base(ev, {"U1", "U2", "U3"})
    assert s["unhinted_deprecated_elements_with_5plus_migrating_filers"] == 1
    assert s["hinted_deprecated_elements_with_5plus_migrating_filers"] == 1
    assert s["mined_at_headline_cell_over_base"] == 1 and s["mined_share_of_base"] == 1.0


def test_r7_low_agreement_rule_and_leading_successor():
    rows = [(c, "LOW", "X" if c < 4 else "H", c >= 4, 2018) for c in range(6)] \
        + [(c, "HIGH", "H2", True, 2018) for c in range(8)] \
        + [(c, "SMALL", "Z", False, 2018) for c in range(2)]
    evh = pd.DataFrame(rows, columns=["cik", "d", "r", "agree", "dep_year"])
    dep = pd.DataFrame({"element": ["LOW", "HIGH", "SMALL"], "hint_arcroles": [PLAIN, PLAIN, DIM],
                        "hints": ["H;FooAxis", "H2", "Q"]})
    pe, low, dist = r7_tables(evh, dep)
    assert list(low["d"]) == ["LOW"]
    r = low.iloc[0]
    assert r["leading_successor"] == "X" and r["leading_successor_filer_share"] == pytest.approx(4 / 6)
    assert r["hinted_line_items"] == "H" and r["hinted_axes_members"] == "FooAxis"
    assert not r["leading_successor_is_hint"]
    assert dist["elements_5plus"] == 2 and sum(dist["histogram_counts"]) == 2


def test_r6_element_lines_exact_name_both_quote_styles(tmp_path):
    f = tmp_path / "us-gaap-depcon-def-2018.xml"
    f.write_text(
        "<link:loc xlink:label='loc_SalesRevenueNet' xlink:href='x.xsd#us-gaap_SalesRevenueNet'/>\n"
        '<link:loc xlink:label="loc_OtherSalesRevenueNet" xlink:href="x.xsd#us-gaap_OtherSalesRevenueNet"/>\n'
        "<link:definitionArc xlink:from='loc_A' xlink:to='loc_OtherSalesRevenueNet'/>\n"
        "<link:definitionArc xlink:from='loc_SalesRevenueNet' xlink:to='loc_B'/>\n")
    out = element_lines(f, "SalesRevenueNet")
    assert [(o["line"], o["kind"]) for o in out] == [(1, "locator"), (4, "arc")]
    assert out[1]["element_side"] == "from"


def test_precision_compute_strict_and_u_as_n():
    hc = pd.DataFrame({"d": ["A", "B", "C", "D"], "r": ["x"] * 4, "r_in_hints": ["True", "False", "True", "False"]})
    mc = pd.DataFrame({"row": [1, 2, 3, 4], "verdict": ["Y", "y", "N", "U"]})
    out = compute(hc, mc, pd.Series({"A": True, "B": True, "C": True, "D": False}))
    assert (out["Y"], out["N"], out["U"]) == (2, 1, 1)
    assert out["precision_strict"] == pytest.approx(2 / 3) and out["precision_u_as_n"] == 0.5
    assert out["confirmed_events_with_hinted_d"] == 2 and out["agreement_on_confirmed_hinted_events"] == 0.5
    with pytest.raises(ValueError):
        compute(hc, mc.iloc[:3], pd.Series(dtype=bool))
