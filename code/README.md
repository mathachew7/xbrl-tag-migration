# Code: audit of US-GAAP deprecation replacement hints against filer behavior

One command reproduces everything (downloads are cached):

```
bash code/run_all.sh
```

Runtime on an 8 GB laptop with cached downloads: about 4 minutes.
Python 3.11 in `.venv`; exact packages in `code/requirements.txt`.
All definitions, thresholds and seeds are in `code/config.json` (frozen before any result).

## Pipeline
| Step | Script | Output |
|---|---|---|
| downloads | `fetch_fsds.py`, `fetch_fasb.py` | `data/raw/` |
| P0 extract | `build_slim.py` | per-quarter Parquet, `results/p0_extract_log.csv` |
| P0 pairs + G1 | `build_pairs.py` | pairs and facts, `results/p0_counts.json`, `results/p0_g1_*` |
| P1 FASB table | `parse_fasb.py`, `check_dep_year.py` | deprecation table, `results/p1_*` |
| P2-P3 mining + gate | `events.py`, `run_mining.py` | events, `results/p2_mining_counts.json`, `results/p3_gate_counts.json` |
| P4-P7 metrics | `metrics.py` | `results/metrics.json` and CSVs, `results/handcheck_200.csv` |
| round 2 W3 extract | `build_segments.py` | segmented facts of later filings for dimensional-hint line items, `data/derived/seg/` (cached) |
| round 2 analyses | `round2.py` | `results/round2.json`, `hint_type_breakdown.csv`, `w3_dimensional_outcomes.csv`, `per_element_agreement.csv`, `low_agreement_top5.csv` |
| round 2 R6 | `r6_linkbase_check.py` | `results/r6_linkbase_check.json` |
| precision | `precision.py` | `results/precision.json` (only if `results/modelcheck_200.csv` exists) |
| figures | `figures.py` | `results/figures/*.pdf`, copied to `latex/figures/` |

## Event definition (C2), in short
For each company, consecutive 10-Ks A and B (period gap 300 to 430 days) are paired.
A standard monetary tag D in A whose value v (absolute value at least 1,000) is carried by no other standard tag at the same (period end, duration, unit) is an opportunity if B reports any fact at that key.
If exactly one other standard tag R carries v at that key in B, and D carries v at no shared key in B, the pair yields an event (D to R).
Other outcomes: same tag, custom tag, ambiguous (two or more standard tags), not observed.
The linking signal (values carried over between filings) is prior work (Martin, arXiv 2609.38754); this code adds no linking method.

## Tests
`.venv/bin/python -m pytest -q code/tests` (50 tests: 32 unit tests for event mining, collision filter, outcome classes, FASB linkbase reader, agreement rates, cluster bootstrap, successor miner, label check, placebos, hint-type classes, segments matching, hints as of release, Wilson interval, linkbase line finder, precision join; 18 result tests that read the fresh `results/`).
`run_all.sh` runs the unit tests before the pipeline and the result tests after it.

## Privacy
`fetch_fsds.py` and `fetch_sec.py` read the SEC User-Agent from `../../.sec_contact`; it is never printed or stored elsewhere.
