.PHONY: help setup setup-cli setup-web setup-server install-cli test test-cli test-web test-server lint build-web dev-web github-app dev-server dev-github deploy-server clean

PYTHON ?= python3
VENV := cli/.venv

help:
	@echo "surrender.AI: CLI and web app"
	@echo ""
	@echo "Targets:"
	@echo "  make setup        Install CLI virtualenv and web dependencies"
	@echo "  make install-cli  Install surrender CLI from source into local Python environment"
	@echo "  make dev-web      Start the surrender.AI web app locally (http://localhost:5173)"
	@echo "  make github-app   Register a GitHub App for local development (once)"
	@echo "  make dev-github   Start the web app with GitHub repo selection"
	@echo "  make test         Run the CLI, web and server test suites"
	@echo "  make test-cli     Run CLI unit and integration tests"
	@echo "  make test-web     Run Web unit tests and TypeScript typecheck"
	@echo "  make test-server  Run server tests and TypeScript typecheck"
	@echo "  make build-web    Build production web assets"
	@echo "  make deploy-server  Put the upload server on AWS, or update it"
	@echo "  make clean        Remove local build artifacts"

setup: setup-cli setup-web setup-server

setup-cli:
	$(PYTHON) -m venv $(VENV)
	$(VENV)/bin/pip install --upgrade pip
	$(VENV)/bin/pip install -e "./cli[dev]"

setup-web:
	cd web && npm install

setup-server:
	cd server && npm install

install-cli:
	$(PYTHON) -m pip install --upgrade ./cli

dev-web:
	cd web && npm run dev

# Opens GitHub with the app's settings filled in. ARGS="--org my-org" registers it under an organization.
github-app:
	cd server && npm run --silent github-app -- $(ARGS)

dev-server:
	cd server && npm start --silent

# The web app with demo data, and github.com for choosing repos. Needs `make github-app` once.
dev-github:
	@trap 'kill 0' EXIT; \
	(cd server && npm start --silent) & \
	(cd web && VITE_GITHUB_API_URL=http://localhost:8787 npm run dev)

test: test-cli test-web test-server

test-cli:
	$(VENV)/bin/pytest cli/tests -v

test-web:
	cd web && npm run typecheck && npm test

test-server:
	cd server && npm run typecheck && npm test

build-web:
	cd web && npm run build

# Asks before it changes anything. ARGS="ApiDomain=api.example.com CertificateArn=..." sets a domain.
deploy-server:
	cd server && npm run --silent deploy -- $(ARGS)

clean:
	rm -rf cli/build cli/dist cli/src/*.egg-info web/dist server/dist
