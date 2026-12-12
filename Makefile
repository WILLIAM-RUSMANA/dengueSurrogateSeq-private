PYTHON ?= python3
DOCKER ?= docker
COMPOSE ?= $(DOCKER) compose

.PHONY: test test-v2 verify-v2 bench-v2 bench-all docker-build docker-up-local docker-down-local docker-submit docker-test docker-logs

test:
	$(PYTHON) -m pytest tests/test_dsaudit.py tests/test_http.py tests/test_models.py -v

test-v2:
	$(PYTHON) -m pytest tests/ -v

verify-v2:
	$(PYTHON) -m dsaudit verify --config C --workers 4 --max-seqs 20 --out runs/verify_v2

bench-v2:
	$(PYTHON) -m dsaudit bench --repeats 3 --out bench_results/v2

bench-all:
	$(PYTHON) -m dsaudit bench --all --repeats 3 --out bench_results/all

docker-build:
	$(DOCKER) build -f deploy/Dockerfile -t dsaudit:v2 .

docker-up-local:
	$(COMPOSE) -f deploy/compose.local-3node.yml up -d --build

docker-down-local:
	$(COMPOSE) -f deploy/compose.local-3node.yml down -v

docker-submit:
	$(COMPOSE) -f deploy/compose.local-3node.yml run --rm client submit --max-seqs 20

docker-test:
	$(COMPOSE) -f deploy/compose.local-3node.yml run --rm --no-deps client python -m pytest tests/ -q

docker-logs:
	$(COMPOSE) -f deploy/compose.local-3node.yml logs -f --tail 50
