PYTHON ?= python3
export PYTHONPATH := src

.PHONY: run test demo bench serve docker

run: test demo bench        ## one command: tests, sample pricing, benchmark

test:
	$(PYTHON) -m unittest discover -s tests -t .

demo:
	$(PYTHON) -m bondengine demo

bench:
	$(PYTHON) bench/benchmark.py

serve:
	$(PYTHON) -m bondengine serve --port 8080

docker:
	docker build -t bond-engine . && docker run --rm bond-engine
