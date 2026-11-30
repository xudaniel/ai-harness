PYTHONPATH := src

.PHONY: demo replay test

demo:
	PYTHONPATH=$(PYTHONPATH) python -m harness run

replay:
	PYTHONPATH=$(PYTHONPATH) python -m harness run --agent replay

test:
	PYTHONPATH=$(PYTHONPATH) python -m pytest
