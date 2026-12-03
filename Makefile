PYTHONPATH := src

.PHONY: demo replay aggressive bench test smoke

demo:
	PYTHONPATH=$(PYTHONPATH) python -m harness run

replay:
	PYTHONPATH=$(PYTHONPATH) python -m harness run --agent replay

aggressive:
	PYTHONPATH=$(PYTHONPATH) python -m harness run --agent replay --scenario aggressive

bench:
	PYTHONPATH=$(PYTHONPATH) python -m harness bench

test:
	PYTHONPATH=$(PYTHONPATH) python -m pytest

smoke:
	PYTHONPATH=$(PYTHONPATH) scripts/smoke.sh
