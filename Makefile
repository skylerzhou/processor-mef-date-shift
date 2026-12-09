.PHONY: help build run clean test

SERVICE_NAME ?= processor-mef-date-shift

.DEFAULT: help

help:
	@echo "Make Help for $(SERVICE_NAME)"
	@echo ""
	@echo "make test    - run the unit test suite (no Docker needed)"
	@echo "make build   - build the Docker image"
	@echo "make run     - build and run the processor via docker-compose on data/input"
	@echo "make clean   - remove output files"

test:
	python3 -m pytest tests/ -q

build:
	docker-compose build

run:
	docker-compose down --remove-orphans
	docker-compose build
	docker-compose up --exit-code-from processor

clean:
	rm -rf data/output/*
