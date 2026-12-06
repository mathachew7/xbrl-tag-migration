# Data sources

All data are public.
No private, licensed or personal data are used.
Raw files live in `data/raw/` (not for redistribution in this folder; re-download with `code/run_all.sh`).

## 1. SEC Financial Statement Data Sets (FSDS)
- What: quarterly zips 2012q1 to 2026q3 (59 files, 5.6 GB), each with `sub.txt`, `num.txt`, `pre.txt`, `tag.txt` and `readme.htm`.
- URL pattern: https://www.sec.gov/files/dera/data/financial-statement-data-sets/{YYYY}q{Q}.zip
- Documentation: `readme.htm` inside each zip (read 2026-12-05) and https://www.sec.gov/files/financial-statement-data-sets.pdf.
- Fetched: 2026-12-05 by `code/fetch_fsds.py` (file times on disk; `data/raw/fsds_manifest.json` records the last cache check, not the first download).
- Access rules: requests carry a declared User-Agent read from the project file `.sec_contact` (never written into code, logs or outputs), one download at a time with a pause between files, under the SEC limit of 8 requests per second set by the project brief.
- Terms: SEC EDGAR data are US government works; the SEC fair-access page (https://www.sec.gov/os/accessing-edgar-data) was not re-opened in this session, so its exact wording is UNVERIFIED here.
- The readme states that the data are as filed by registrants and that the SEC cannot guarantee their accuracy (paraphrase of the DISCLAIMER paragraph in section 1 of `readme.htm`).

## 2. FASB US-GAAP Financial Reporting Taxonomy, releases 2011 to 2026
- What: per release, the element schema `elts/us-gaap-{date}.xsd` and the deprecation linkbases (`us-gaap-dep-def`/`dep-pre` up to 2017, `us-gaap-depcon-def`/`depcon-pre` from 2018); 88 MB in `data/raw/fasb/{year}/`.
- URL pattern: https://xbrl.fasb.org/us-gaap/{year}/elts/ (public directory listing).
- Fetched: 2026-12-05 by `code/fetch_fasb.py` (manifest: `data/raw/fasb/manifest.json`).
- Terms: each file header carries the notice "Notice: Authorized Uses are Set Forth at https://xbrl.fasb.org/terms/TaxonomiesTermsConditions.html" (copied from `us-gaap-depcon-def-2025.xml`).
- Round 3 (2026-12-05): the 2025 label linkbase `us-gaap-lab-2025.xml` (14 MB) from https://xbrl.fasb.org/us-gaap/2025/elts/ is cached in `data/raw/fasb_lab/2025/` by `code/round3.py`; it is used only to check the 2025 deprecation count (standard labels ending "(Deprecated 2025)").
  Same terms notice as the other FASB files.
  The terms page itself was not opened in this session; whether redistribution of derived tables is allowed is UNVERIFIED and must be checked before the successor table is released.

## 3. SEC company facts (not used in any result)
- `data/raw/companyfacts/` (944 filers, from https://data.sec.gov/api/xbrl/companyfacts/) and `data/raw/company_tickers.json` were downloaded earlier by `code/fetch_sec.py`.
- Per GATE.md they are the same filed data as FSDS, so they are not used as an independent check and no reported number depends on them.

## Derived files (`data/derived/`, rebuilt by `code/run_all.sh`)
| File | Built by | Content |
|---|---|---|
| `fsds/{q}/sub,num,pre,tag.parquet` | build_slim.py | 10-K only; NUM with segments and coreg NULL |
| `std_tags.parquet` | build_pairs.py | standard (tag, version) with datatype, label, definition |
| `filings.parquet`, `pairs.parquet`, `facts.parquet` | build_pairs.py | kept 10-Ks, consecutive pairs, pair facts |
| `fasb_elements.parquet`, `fasb_deprecations.parquet`, `fasb_dep_arcs.parquet` | parse_fasb.py | element years and types; deprecation year and replacement hints |
| `events.parquet`, `opp.parquet` | run_mining.py | C2 events and (pair, D) opportunities with outcomes |
