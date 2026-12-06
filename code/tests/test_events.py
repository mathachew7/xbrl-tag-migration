"""Unit tests for C2 event mining, collision filter and outcome classes."""
from __future__ import annotations

import pathlib
import sys

import duckdb
import pandas as pd

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from events import mine  # noqa: E402

K = ("20201231", 0, "USD")


def run(rows, pairs=None):
    con = duckdb.connect()
    f = pd.DataFrame(rows, columns=["adsh", "cik", "tag", "std", "monetary",
                                    "ddate", "qtrs", "uom", "value"])
    p = pd.DataFrame(pairs or [(1, "A", "B", 2020, 2021)],
                     columns=["cik", "adsh_a", "adsh_b", "ver_a", "ver_b"])
    con.register("f_df", f)
    con.register("p_df", p)
    con.execute("CREATE TABLE facts AS SELECT * FROM f_df")
    con.execute("CREATE TABLE pairs AS SELECT * FROM p_df")
    mine(con)
    ev = con.execute("SELECT * FROM events").df()
    opp = con.execute("SELECT d, outcome FROM opp").df()
    return ev, dict(zip(opp.d, opp.outcome))


def fact(adsh, tag, value, std=True, key=K):
    return (adsh, 1, tag, std, True, key[0], key[1], key[2], value)


def test_simple_switch_is_event():
    ev, opp = run([fact("A", "Old", 5000.0), fact("B", "New", 5000.0)])
    assert len(ev) == 1 and ev.d[0] == "Old" and ev.r[0] == "New"
    assert opp["Old"] == "switch"
    assert not ev.d_in_b[0] and not ev.r_in_a[0]


def test_same_tag_is_not_event():
    ev, opp = run([fact("A", "Old", 5000.0), fact("B", "Old", 5000.0)])
    assert ev.empty and opp["Old"] == "same"


def test_collision_in_a_filtered():
    # another standard tag carries the same value in A -> D is not unique -> no opportunity
    ev, opp = run([fact("A", "Old", 5000.0), fact("A", "Total", 5000.0),
                   fact("B", "New", 5000.0)])
    assert ev.empty and "Old" not in opp


def test_collision_in_b_is_ambiguous():
    ev, opp = run([fact("A", "Old", 5000.0), fact("B", "New", 5000.0),
                   fact("B", "Total", 5000.0)])
    assert ev.empty and opp["Old"] == "ambiguous"


def test_custom_successor():
    ev, opp = run([fact("A", "Old", 5000.0), fact("B", "ext_New", 5000.0, std=False)])
    assert ev.empty and opp["Old"] == "custom"


def test_not_observed_when_value_changes():
    ev, opp = run([fact("A", "Old", 5000.0), fact("B", "Other", 7000.0)])
    assert ev.empty and opp["Old"] == "not_observed"


def test_no_opportunity_when_b_does_not_cover_period():
    other = ("20211231", 0, "USD")
    ev, opp = run([fact("A", "Old", 5000.0), fact("B", "New", 5000.0, key=other)])
    assert ev.empty and opp == {}


def test_small_values_ignored():
    ev, opp = run([fact("A", "Old", 999.0), fact("B", "New", 999.0)])
    assert ev.empty and opp == {}


def test_d_still_carries_value_at_other_key_blocks_event():
    k2 = ("20191231", 0, "USD")
    ev, opp = run([fact("A", "Old", 5000.0), fact("B", "New", 5000.0),
                   fact("A", "Old", 6000.0, key=k2), fact("B", "Old", 6000.0, key=k2)])
    assert ev.empty and opp["Old"] == "same"


def test_two_keys_same_successor_one_event():
    k2 = ("20191231", 4, "USD")
    ev, _ = run([fact("A", "Old", 5000.0), fact("B", "New", 5000.0),
                 fact("A", "Old", 6000.0, key=k2), fact("B", "New", 6000.0, key=k2)])
    assert len(ev) == 1 and ev.n_keys[0] == 2


def test_non_monetary_d_ignored():
    rows = [("A", 1, "Shares", True, False, *K, 5000.0), fact("B", "New", 5000.0)]
    ev, opp = run(rows)
    assert ev.empty and opp == {}


def test_representative_key_tie_break_is_deterministic():
    # two switch keys share the earliest ddate; the representative key must be the smallest
    # (qtrs, uom, value), whatever the row order of the input
    k4, k0 = ("20201231", 4, "USD"), ("20201231", 0, "USD")
    rows = [fact("A", "D", 5000.0, key=k4), fact("B", "R", 5000.0, key=k4),
            fact("A", "D", 7000.0, key=k0), fact("B", "R", 7000.0, key=k0)]
    for order in (rows, rows[::-1]):
        ev, _ = run(order)
        assert len(ev) == 1
        assert (ev.loc[0, "qtrs"], ev.loc[0, "value"], ev.loc[0, "n_keys"]) == (0, 7000.0, 2)
