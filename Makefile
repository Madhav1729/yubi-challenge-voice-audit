IMAGE ?= voice-audit:1.0.0
PY    ?= .venv/bin/python
N     ?= 100000

.PHONY: run build local venv test bench holdout

## One command: build the image (runs the full test suite) and run the end-to-end demo on 100k calls.
run: build
	mkdir -p out
	docker run --rm --user $$(id -u):$$(id -g) -v "$$(pwd)/out:/app/out" $(IMAGE)
	@echo "Open out/report.html for the reviewer report."

build:
	docker build -t $(IMAGE) .

## Same pipeline without Docker (uses a local virtualenv with the pinned lockfile).
venv:
	python3 -m venv .venv && .venv/bin/pip install -q --no-deps -r requirements.lock

local:
	PYTHONPATH=src $(PY) -m voice_audit demo --n $(N) --out out

test:
	PYTHONPATH=src $(PY) -m pytest -q tests

bench:
	PYTHONPATH=src $(PY) -m voice_audit bench --n $(N) --out out --workers-list 1,2,4,8

holdout:
	$(PY) scripts/build_holdout.py
