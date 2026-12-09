.PHONY: help setup setup-cli setup-web install-cli test test-cli test-web lint build-web dev-web clean

PYTHON ?= python3
VENV := cli/.venv

help:
	@echo "Pittari — Open-Source AI Coding Trace Collector & RL Task Marketplace"
	@echo ""
	@echo "Targets:"
	@echo "  make setup        Install CLI virtualenv and web dependencies"
	@echo "  make install-cli  Install pittari CLI from source into local Python environment"
	@echo "  make dev-web      Start the Pittari web app locally (http://localhost:5173)"
	@echo "  make test         Run both CLI (pytest) and Web (vitest + typecheck) test suites"
	@echo "  make test-cli     Run CLI unit and integration tests"
	@echo "  make test-web     Run Web unit tests and TypeScript typecheck"
	@echo "  make build-web    Build production web assets"
	@echo "  make clean        Remove local build artifacts"

setup: setup-cli setup-web

setup-cli:
	$(PYTHON) -m venv $(VENV)
	$(VENV)/bin/pip install --upgrade pip
	$(VENV)/bin/pip install -e "./cli[dev]"

setup-web:
	cd web && npm install

install-cli:
	$(PYTHON) -m pip install --upgrade ./cli

dev-web:
	cd web && npm run dev

test: test-cli test-web

test-cli:
	$(VENV)/bin/pytest cli/tests -v

test-web:
	cd web && npm run typecheck && npm test

build-web:
	cd web && npm run build

clean:
	rm -rf cli/build cli/dist cli/src/*.egg-info web/dist
