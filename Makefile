PYTHONPATH := src

.PHONY: demo replay aggressive test

demo:
	PYTHONPATH=$(PYTHONPATH) python -m harness run

replay:
	PYTHONPATH=$(PYTHONPATH) python -m harness run --agent replay

aggressive:
	PYTHONPATH=$(PYTHONPATH) python -m harness run --agent replay --scenario aggressive

test:
	PYTHONPATH=$(PYTHONPATH) python -m pytest
