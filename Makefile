.DEFAULT_GOAL := help

REPO := $(CURDIR)
GUI_VENV := $(REPO)/.venv-gui
SCI_VENV := $(REPO)/.venv-sci
PY_GUI := $(GUI_VENV)/bin/python
PYTEST_GUI := $(GUI_VENV)/bin/pytest
PIP_GUI := $(GUI_VENV)/bin/pip
TOOLS_VENV ?= /home/user/workspace/verizon-router/.venv
PYTHONPATH_FC := $(REPO)/packages/fan-control:$(REPO)/packages/fanviz:$(REPO)/packages/data-collect

.PHONY: help dev-setup test test-headless test-gui test-fanlab lint typecheck check check-quick fmt run-gui run-tui fanctl clean

help: ## Show common dev tasks
	@grep -E '^[a-zA-Z_-]+:.*?## ' $(MAKEFILE_LIST) | sed 's/:.*## /|/' | awk -F'|' '{printf "  \033[36m%-16s\033[0m %s\n", $$1, $$2}'

dev-setup: ## Create GUI/sci dev venvs and install editable packages
	bash scripts/dev-setup.sh

test: test-headless ## Run headless tests in .venv-gui

test-headless: ## Run non-GUI tests (fan-control, fanviz, data-collect, repo tests)
	env -u DISPLAY PYTHONPATH="$(PYTHONPATH_FC)" $(PY_GUI) -m pytest \
	  packages/fan-control/tests packages/fanviz/tests packages/data-collect/tests tests \
	  -q -m "not gui"

test-gui: ## Run GUI tests under private Xvfb via .venv-gui
	env -u DISPLAY PYTHONPATH="$(PYTHONPATH_FC)" $(PY_GUI) -m pytest \
	  packages/fan-control/tests packages/fanviz/tests packages/data-collect/tests tests \
	  -q -m gui

test-fanlab: ## Run analysis-stack tests in .venv-sci
	$(SCI_VENV)/bin/python -m pytest packages/fanlab/tests -q

lint: ## Run flake8 on workspace + tests (uses TOOLS_VENV if available)
	@if [ -x "$(TOOLS_VENV)/bin/flake8" ]; then \
	  "$(TOOLS_VENV)/bin/flake8" packages tests scripts --max-line-length=110 --extend-exclude=.git,__pycache__,.venv,.venv-gui,.venv-sci,build,dist; \
	elif command -v flake8 >/dev/null 2>&1; then \
	  flake8 packages tests scripts --max-line-length=110 --extend-exclude=.git,__pycache__,.venv,.venv-gui,.venv-sci,build,dist; \
	else \
	  echo "flake8 not found (set TOOLS_VENV or install flake8)"; exit 1; \
	fi

typecheck: ## Run mypy on fan_control package (best-effort dev check)
	@if [ -x "$(TOOLS_VENV)/bin/mypy" ]; then \
	  PYTHONPATH="$(PYTHONPATH_FC)" "$(TOOLS_VENV)/bin/mypy" packages/fan-control/fan_control; \
	elif command -v mypy >/dev/null 2>&1; then \
	  PYTHONPATH="$(PYTHONPATH_FC)" mypy packages/fan-control/fan_control; \
	else \
	  echo "mypy not found (set TOOLS_VENV or install mypy)"; exit 1; \
	fi

fmt: ## Format Python with black (dev convenience)
	@if [ -x "$(GUI_VENV)/bin/black" ]; then \
	  "$(GUI_VENV)/bin/black" packages tests scripts; \
	elif command -v black >/dev/null 2>&1; then \
	  black packages tests scripts; \
	else \
	  echo "black not found"; exit 1; \
	fi

check: ## Run full project gate
	./scripts/check.sh

check-quick: ## Run quick project gate
	./scripts/check.sh --quick

run-gui: ## Run GUI surface from source (.venv-gui preferred)
	PYTHONPATH="$(REPO)/packages/fan-control" bash scripts/fan-control

run-tui: ## Run TUI from source
	PYTHONPATH="$(REPO)/packages/fan-control" $(PY_GUI) -m fan_control.app

fanctl: ## Run fanctl from source (usage: make fanctl ARGS='status --json')
	PYTHONPATH="$(REPO)/packages/fan-control" $(PY_GUI) -m fan_control.ctl $(ARGS)

clean: ## Remove Python caches/build artifacts
	find . -type d -name '__pycache__' -prune -exec rm -rf {} +
	find . -type d -name '.pytest_cache' -prune -exec rm -rf {} +
	find . -type d -name '.mypy_cache' -prune -exec rm -rf {} +
	rm -rf build dist .ruff_cache
