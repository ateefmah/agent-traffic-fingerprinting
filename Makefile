# Common workflows. `make help` lists them.
# CONFIG adds an override file to every command, e.g.
#   make CONFIG=config/gateway.local.yaml pilot
PY ?= python3
CONFIG ?=
ATF = $(PY) -m atf $(if $(CONFIG),--config $(CONFIG))
DEMO = $(ATF) --config config/demo.yaml

.PHONY: help install test prepare freeze image pilot plan collect status extract analyze defend report paper all demo clean-demo

help:
	@echo "Real experiment (Linux, root, Docker; see docs/RUNBOOK.md):"
	@echo "  make install    install Python dependencies"
	@echo "  make prepare    clone pinned repos, build and verify the 40 starting copies"
	@echo "  make freeze     hash config + prompts (commit config/FROZEN.json)"
	@echo "  make image      build the agent container image"
	@echo "  make pilot      8 sessions on 2 repos; confirms capture and server names"
	@echo "  make plan       write the randomized run plan"
	@echo "  make collect    run/resume all sessions (days; survives usage limits)"
	@echo "  make status     show collection progress"
	@echo "  make all        extract + analyze + defend + report + paper"
	@echo "Pipeline test on synthetic data (any machine, ~20-40 min on 2 CPUs):"
	@echo "  make demo"
	@echo "  make test       unit tests"

install:
	$(PY) -m pip install -e ".[dev]"

test:
	$(PY) -m pytest -q

prepare:
	$(ATF) prepare

freeze:
	$(ATF) freeze

image:
	$(ATF) build-image

pilot:
	$(ATF) pilot

plan:
	$(ATF) plan

collect:
	$(ATF) collect

status:
	$(ATF) status

extract:
	$(ATF) extract

analyze:
	$(ATF) analyze --dataset real

defend:
	$(ATF) defend --dataset real

report:
	$(ATF) report --dataset real

paper:
	$(ATF) paper

all: extract analyze defend report paper

demo:
	$(DEMO) synth
	$(DEMO) analyze --dataset synthetic
	$(DEMO) defend --dataset synthetic
	$(DEMO) report --dataset synthetic
	$(ATF) paper

clean-demo:
	rm -rf data/traces/synthetic results/synthetic paper/generated paper/figures
