PROM_IMG := prom/prometheus:v2.55.1
AM_IMG   := prom/alertmanager:v0.27.0
PY       ?= python3

.PHONY: help up down clean logs ps static unit validate test-rules test smoke smoke-quick loadtest gen kustomize chaos-fraud-down chaos-fraud-slow chaos-db-down chaos-ledger-stall chaos-reset

help:        ## list targets
	@grep -E '^[a-z-]+:.*##' $(MAKEFILE_LIST) | awk -F':.*## ' '{printf "  %-20s %s\n", $$1, $$2}'

up:          ## build and start everything
	docker compose up -d --build
	@echo "Grafana http://localhost:3000 (admin/admin) | Prometheus :9090 | Alertmanager :9093 | API http://localhost:8080 | Alert sink :5001/alerts"

down:        ## stop (keep data)
	docker compose down

clean:       ## stop and delete all data
	docker compose down -v

logs:        ## tail all logs
	docker compose logs -f --tail=50

ps:          ## container status
	docker compose ps

static:      ## docker-free config + cross-reference checks
	$(PY) scripts/static_check.py

unit:        ## service unit tests (in-memory fakes)
	$(PY) -m unittest discover -s services/tests -v

validate:    ## promtool + amtool syntax checks (docker)
	docker run --rm --entrypoint promtool -v "$(CURDIR)/prometheus:/etc/prometheus:ro" $(PROM_IMG) check config /etc/prometheus/prometheus.yml
	docker run --rm --entrypoint amtool -v "$(CURDIR)/alertmanager:/cfg:ro" $(AM_IMG) check-config /cfg/alertmanager.yml

test-rules:  ## promtool unit tests for alert/SLO rules (docker)
	docker run --rm --entrypoint promtool -v "$(CURDIR)/prometheus:/etc/prometheus:ro" $(PROM_IMG) test rules /etc/prometheus/tests/rules_test.yml

test: static unit validate test-rules  ## everything that does not need the stack running

smoke:       ## full end-to-end test on the running stack (~6 min)
	$(PY) scripts/smoke_test.py

smoke-quick: ## end-to-end without the chaos/alert phase (~2 min)
	$(PY) scripts/smoke_test.py --quick

loadtest:    ## k6 load test with SLO thresholds
	docker compose --profile loadtest run --rm k6

gen:         ## regenerate dashboards and k8s derived manifests
	$(PY) scripts/gen_dashboards.py
	$(PY) scripts/gen_k8s.py

kustomize:   ## render the prod overlay (needs kubectl)
	kubectl kustomize k8s/overlays/prod

chaos-fraud-down:   ## game day: fraud service fails
	$(PY) scripts/chaos.py fraud-down
chaos-fraud-slow:   ## game day: fraud service slow
	$(PY) scripts/chaos.py fraud-slow
chaos-db-down:      ## game day: PostgreSQL paused
	$(PY) scripts/chaos.py db-down
chaos-ledger-stall: ## game day: ledger worker stopped
	$(PY) scripts/chaos.py ledger-stall
chaos-reset:        ## undo all chaos
	$(PY) scripts/chaos.py reset
