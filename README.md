# xbrl-tag-migration

How do companies move between XBRL tags when the US-GAAP taxonomy deprecates an element?

Each annual release of the US-GAAP financial reporting taxonomy deprecates elements, and for some of them the official metadata names a possible replacement.
This project measures, from the SEC Financial Statement Data Sets, which tag filers actually use after a deprecation, how often that matches the official replacement hint, and what happens when no hint is given.

## Status

The analysis is complete and the paper is in internal review before submission.

## How to run

Everything runs locally from the command line; nothing runs automatically.
Each stage is a `make` target, so every step can be run and checked on its own.

```
make setup     # create .venv and install code/requirements.txt
make data      # download SEC FSDS 2012q1-2026q3 and FASB linkbases (cached)
make events    # filing pairs, FASB deprecation table, migration events
make metrics   # hint coverage, filer agreement, nulls, robustness, precision
make figures   # paper figures
make test      # unit tests and result tests
make paper     # build paper/main.pdf and check every printed number against results/
make all       # full rebuild in one go (code/run_all.sh, then paper)
```

SEC downloads read a declared contact from `../.sec_contact` (one line, `SEC_USER_AGENT=Name email`), which is never committed.
The raw data is about 6 GB; the full rebuild takes a few minutes on a laptop once downloads are cached.
Definitions, thresholds and seeds are fixed in `code/config.json`, and each run records its SHA-256.

## Layout

| Folder | Contents |
|---|---|
| `paper/` | Paper source (LaTeX) and figures |
| `code/` | Data download, event extraction, metrics and tests |
| `data/` | Raw public data is downloaded here and is not committed |
| `results/` | Derived tables and metrics |
| `reports/` | Analysis notes, test report and reviews |
| `review-pack/` | Summary page of results |

## Data sources

- SEC Financial Statement Data Sets: https://www.sec.gov/data-research/sec-markets-data/financial-statement-data-sets
- FASB US-GAAP Financial Reporting Taxonomy releases: https://xbrl.fasb.org/us-gaap/

SEC requests must follow the SEC fair-access policy and declare a contact in the User-Agent.

## License

To be decided.
