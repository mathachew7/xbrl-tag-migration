"""Unit tests for metric helpers: agreement rates, cluster bootstrap, miner, label check, placebo."""
from __future__ import annotations

import pathlib
import sys

import numpy as np
import pandas as pd

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from metrics import (cluster_bootstrap, in_hints, jaccard, mine_successors,  # noqa: E402
                     norm_label, rates)


def ev(rows):
    return pd.DataFrame(rows, columns=["cik", "d", "r", "agree"])


def test_in_hints_exact_member_only():
    assert in_hints("Revenues", "Revenues;Other")
    assert not in_hints("Revenue", "Revenues;Other")
    assert not in_hints("X", "")


def test_rates_event_vs_element_weighting():
    e = ev([(1, "A", "x", True), (2, "A", "x", True), (3, "A", "x", True), (4, "B", "y", False)])
    ew, elw = rates(e)
    assert ew == 0.75 and elw == 0.5
    _, elw_a = rates(e, ["A"])
    assert elw_a == 1.0


def test_bootstrap_constant_agreement_has_zero_width():
    e = ev([(c, "A", "x", True) for c in range(20)])
    b = cluster_bootstrap(e, None, 50, 1)
    assert np.allclose(b, 1.0)


def test_bootstrap_resamples_filers_not_events():
    # one filer with 100 agreeing events, one with 1 disagreeing event:
    # filer resampling gives event-weighted values only in {0, 100/101, 1}
    rows = [(1, "A", "x", True)] * 100 + [(2, "A", "y", False)]
    b = cluster_bootstrap(ev(rows), None, 200, 3)
    vals = set(np.round(b[:, 0], 6))
    assert vals <= {0.0, round(100 / 101, 6), 1.0}


def test_bootstrap_is_seeded():
    e = ev([(c, "A" if c % 2 else "B", "x", c % 3 == 0) for c in range(30)])
    assert np.array_equal(cluster_bootstrap(e, None, 20, 7), cluster_bootstrap(e, None, 20, 7))


def test_miner_dominant_successor_by_filers():
    e = ev([(1, "D", "R1", False), (2, "D", "R1", False), (3, "D", "R1", False),
            (4, "D", "R2", False), (1, "D", "R1", False)])
    t = mine_successors(e, 3, 0.7).set_index("d")
    assert t.loc["D", "r"] == "R1" and t.loc["D", "filers_dr"] == 3
    assert t.loc["D", "filers_d"] == 4 and t.loc["D", "share"] == 0.75
    assert bool(t.loc["D", "qualifies"])
    assert not bool(mine_successors(e, 3, 0.8).set_index("d").loc["D", "qualifies"])
    assert not bool(mine_successors(e, 4, 0.5).set_index("d").loc["D", "qualifies"])


def test_label_normalization_and_jaccard():
    assert norm_label("Cost of goods sold:") == norm_label("COST OF GOODS SOLD")
    assert norm_label(None) == "" and norm_label(float("nan")) == ""
    assert jaccard("Net sales", "Net sales revenue") == 2 / 3
    assert jaccard(None, None) == 0.0


def test_shuffled_hint_placebo_is_low_when_hints_are_specific():
    rng = np.random.default_rng(0)
    hints = {f"D{i}": f"R{i}" for i in range(50)}
    ds = np.array(sorted(hints))
    sh = dict(zip(ds, rng.permutation(ds)))
    agree = np.mean([in_hints(f"R{d[1:]}", hints[sh[d]]) for d in ds])
    assert agree < 0.2
