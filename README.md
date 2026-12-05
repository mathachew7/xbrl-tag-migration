# xbrl-tag-migration

How do companies move between XBRL tags when the US-GAAP taxonomy deprecates an element?

Each annual release of the US-GAAP financial reporting taxonomy deprecates elements, and for some of them the official metadata names a possible replacement.
This project measures, from the SEC Financial Statement Data Sets, which tag filers actually use after a deprecation, how often that matches the official replacement hint, and what happens when no hint is given.

## Status

Research in progress.
Code, derived tables and the paper will be added here as the work is finalized.

## Layout

| Folder | Contents |
|---|---|
| `paper/` | Paper source (LaTeX) and figures |
| `code/` | Data download, event extraction, metrics and tests |
| `data/` | Raw public data is downloaded here and is not committed |
| `results/` | Derived tables and metrics |
| `reports/` | Analysis notes and reviews |
| `review-pack/` | Summary page of results |

## Data sources

- SEC Financial Statement Data Sets: https://www.sec.gov/data-research/sec-markets-data/financial-statement-data-sets
- FASB US-GAAP Financial Reporting Taxonomy releases: https://www.fasb.org/projects/FASB-taxonomies

SEC requests must follow the SEC fair-access policy and declare a contact in the User-Agent.

## License

To be decided.
