# FieldBrief: everything runs locally. Mock mode needs no model and no keys.
PY ?= $(shell test -x .venv/bin/python && echo .venv/bin/python || echo python3)
VENV ?= .venv
PROVIDER ?= mock

.PHONY: help install demo test eval eval-ollama baseline lint fmt dashboard clean

help:
	@echo "make install    create .venv and install (dev extras)"
	@echo "make demo       end-to-end run in mock mode (generate -> ingest -> detect -> RAG -> agent -> eval)"
	@echo "make test       pytest"
	@echo "make eval       golden-set eval + before/after + regression gate (exits 1 on regression)"
	@echo "make eval-ollama  same, against local Ollama (llama3.2:3b)"
	@echo "make lint       ruff"
	@echo "make dashboard  optional Streamlit status/map page"

install:
	python3 -m venv $(VENV)
	$(VENV)/bin/python -m pip install -q --upgrade pip
	$(VENV)/bin/python -m pip install -q -e ".[dev]"

demo:
	$(PY) -m fieldbrief demo --provider $(PROVIDER)

test:
	$(PY) -m pytest

eval:
	@test -f data/fieldbrief.db || ($(PY) -m fieldbrief generate && $(PY) -m fieldbrief ingest && $(PY) -m fieldbrief detect)
	$(PY) -m fieldbrief eval --provider $(PROVIDER) --compare --gate

eval-ollama:
	$(MAKE) eval PROVIDER=ollama

baseline:
	$(PY) -m fieldbrief eval --provider $(PROVIDER) --update-baseline

lint:
	$(PY) -m ruff check src tests app

fmt:
	$(PY) -m ruff check --fix src tests app

dashboard:
	$(PY) -m streamlit run app/dashboard.py

clean:
	rm -rf data reports runs .pytest_cache .ruff_cache
