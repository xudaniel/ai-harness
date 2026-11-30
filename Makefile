PYTHONPATH := src

.PHONY: demo test

demo:
	PYTHONPATH=$(PYTHONPATH) python -m harness run

test:
	PYTHONPATH=$(PYTHONPATH) python -m pytest
