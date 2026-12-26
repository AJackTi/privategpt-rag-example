PYTHON ?= .venv/bin/python
PYTEST ?= .venv/bin/pytest

.PHONY: setup lock test demo-offline health list

setup:
	python3 -m venv .venv
	.venv/bin/pip install --upgrade pip
	.venv/bin/pip install --require-hashes -r requirements.lock
	.venv/bin/pip install --no-deps -e .

# Refresh requirements.lock after changing dependencies in pyproject.toml (needs uv)
lock:
	uv pip compile pyproject.toml --extra dev --universal --generate-hashes --upgrade -o requirements.lock

test:
	$(PYTEST) -v

demo-offline:
	$(PYTHON) -m privategpt_rag demo-offline

health:
	$(PYTHON) -m privategpt_rag health

list:
	$(PYTHON) -m privategpt_rag list
