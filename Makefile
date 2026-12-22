.PHONY: test demo lint bench

test:
	python3 -m unittest discover -s tests -v

demo:
	python3 demo.py

lint:
	ruff check . || python3 -m compileall -q .
