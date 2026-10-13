PY ?= python
.PHONY: demo demo-fallback demo-agcp test sample clean
demo:
	PYTHONPATH=src $(PY) -m pem.demo
demo-fallback:
	PYTHONPATH=src $(PY) -m pem.demo --engine fallback
demo-agcp:
	PYTHONPATH=src $(PY) -m pem.demo --governance agcp
test:
	$(PY) -m pytest -q
sample:
	$(PY) scripts/generate_sample.py
clean:
	rm -rf out .pytest_cache
	find . -name __pycache__ -type d -prune -exec rm -rf {} +
