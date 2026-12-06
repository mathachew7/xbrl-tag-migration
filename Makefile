# Local, command-driven pipeline. Nothing runs automatically; each stage is a make target.
# SEC downloads need ../.sec_contact (one line: SEC_USER_AGENT=Name email), never committed.
PY := .venv/bin/python

.PHONY: help setup data events metrics figures test paper check review all

help:
	@echo "make setup    create .venv and install requirements"
	@echo "make data     download SEC FSDS 2012q1-2026q3 and FASB linkbases (cached)"
	@echo "make events   slim extract, filing pairs, FASB deprecation table, migration events"
	@echo "make metrics  M1-M4, nulls, segments, round 2 and round 3 analyses, precision"
	@echo "make figures  paper figures"
	@echo "make test     unit tests and result tests"
	@echo "make paper    build paper/main.pdf and check every printed number against results/"
	@echo "make review   rebuild the review pack page"
	@echo "make all      full rebuild through code/run_all.sh, then paper and review"

setup:
	python3 -m venv .venv
	$(PY) -m pip install -r code/requirements.txt

data:
	$(PY) code/fetch_fsds.py --first 2012q1 --last 2026q3
	$(PY) code/fetch_fasb.py --first 2011 --last 2026

events:
	$(PY) code/build_slim.py
	$(PY) code/build_pairs.py
	$(PY) code/parse_fasb.py
	$(PY) code/check_dep_year.py
	$(PY) code/run_mining.py

metrics:
	$(PY) code/metrics.py > results/metrics_stdout.log
	$(PY) code/build_segments.py
	$(PY) code/round2.py > results/round2_stdout.log
	$(PY) code/r6_linkbase_check.py
	$(PY) code/precision.py
	$(PY) code/round3.py > results/round3_stdout.log

figures:
	$(PY) code/figures.py

test:
	$(PY) -m pytest -q code/tests

paper:
	cd paper && tectonic main.tex
	$(PY) code/check_numbers.py

review:
	$(PY) review-pack/build_report.py

all:
	bash code/run_all.sh
	$(MAKE) paper review
