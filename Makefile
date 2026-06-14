SHELL := /bin/bash
PYTHON := python3

.PHONY: install
install:  ## Install package in editable mode with dev deps
	$(PYTHON) -m pip install -e ".[dev]"

.PHONY: test
test:  ## Run tests with pytest
	$(PYTHON) -m pytest --tb=short -v

.PHONY: test-coverage
test-coverage:  ## Run tests with coverage report
	$(PYTHON) -m pytest --tb=short -v --cov=src

.PHONY: benchmark
benchmark:  ## Run benchmarks
	$(PYTHON) -m pytest test/ --benchmark-only

.PHONY: lint
lint:  ## Lint with ruff
	ruff check .

.PHONY: lint-fix
lint-fix:  ## Auto-fix lint issues
	ruff check --fix .

.PHONY: typecheck
typecheck:  ## Static type check with mypy
	mypy src/

.PHONY: clean
clean:  ## Remove cache, build artifacts, and egg-info
	find . -type d -name __pycache__ -exec rm -rf {} + 2>/dev/null || true
	find . -type f -name '*.pyc' -delete
	rm -rf build/ dist/ *.egg-info .pytest_cache .ruff_cache .mypy_cache
	rm -rf .coverage coverage.xml htmlcov/

.PHONY: all
all: lint test  ## Run lint + test (default CI gate)

.PHONY: help
help:  ## Print available targets
	@grep -E '^[a-zA-Z_-]+:.*?## .*$$' $(MAKEFILE_LIST) | sort | \
		awk 'BEGIN {FS = ":.*?## "}; {printf "\033[36m%-20s\033[0m %s\n", $$1, $$2}'
