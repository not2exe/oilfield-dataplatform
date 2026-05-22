# Makefile
SHELL := /bin/bash
-include .env
export

COMPOSE := docker compose

.DEFAULT_GOAL := help

.PHONY: help up down logs ps psql restart clean seed jupyter-url \
        init-superset init-airflow \
        ml-train ml-predict ml-anomalies ml-failures ml-risk ml-logistics \
        superset-build-dashboard superset-import-dashboards \
        superset-build-forecast superset-export-forecast superset-import-forecast \
        superset-build-failures superset-export-failures superset-import-failures \
        superset-build-logistics superset-export-logistics superset-import-logistics \
        superset-import-all \
        airflow-init airflow-up airflow-trigger airflow-logs \
        check-secrets smoke-test

help: ## Показать список целей
	@grep -hE '^[a-zA-Z_-]+:.*?## .*$$' $(MAKEFILE_LIST) \
		| sort | awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[36m%-28s\033[0m %s\n", $$1, $$2}'

up: ## Поднять все сервисы (сборка образов)
	@test -f .env || cp .env.example .env
	$(COMPOSE) up -d --build

down: ## Остановить все сервисы (тома сохраняются)
	$(COMPOSE) down

clean: ## Удалить все контейнеры и тома (с подтверждением)
	@read -p "Удалить все контейнеры и тома? Данные будут потеряны [y/N] " ans; \
	if [ "$$ans" = "y" ] || [ "$$ans" = "Y" ]; then \
		$(COMPOSE) down -v --remove-orphans; \
	else \
		echo "Отменено"; \
	fi

logs: ## Логи всех сервисов (follow)
	$(COMPOSE) logs -f

ps: ## Статус контейнеров
	$(COMPOSE) ps

restart: ## Перезапустить все сервисы
	$(COMPOSE) restart

psql: ## Войти в psql (БД oilfield)
	$(COMPOSE) exec postgres psql -U $(POSTGRES_USER) -d $(POSTGRES_DB)

seed: ## Загрузить схему и сид-данные в Postgres (идемпотентно)
	@count=$$($(COMPOSE) exec -T postgres psql -U $(POSTGRES_USER) -d $(POSTGRES_DB) -tAc \
		"SELECT COALESCE((SELECT count(*) FROM wells), 0)" 2>/dev/null || echo 0); \
	if [ "$$count" -gt 0 ]; then \
		echo "Данные уже загружены (auto-init при первом make up). Пропуск."; \
	else \
		for f in sql/01_ddl.sql sql/02_seed_wells.sql sql/03_seed_production.sql \
		         sql/04_seed_telemetry.sql sql/05_seed_targets.sql sql/06_seed_pumps.sql \
		         sql/07_seed_deliveries.sql sql/08_seed_stations.sql; do \
			echo "applying $$f"; \
			$(COMPOSE) exec -T postgres psql -v ON_ERROR_STOP=1 -U $(POSTGRES_USER) \
				-d $(POSTGRES_DB) < $$f; \
		done; \
	fi

jupyter-url: ## Показать URL Jupyter с токеном
	@echo "http://localhost:$(JUPYTER_PORT)/lab?token=$(JUPYTER_TOKEN)"

init-superset: ## Создать admin и инициализировать Superset
	$(COMPOSE) exec superset superset db upgrade
	$(COMPOSE) exec superset superset fab create-admin \
		--username $(SUPERSET_ADMIN) --firstname Admin --lastname User \
		--email $(SUPERSET_ADMIN_EMAIL) --password $(SUPERSET_ADMIN_PASSWORD) || true
	$(COMPOSE) exec superset superset init

init-airflow: ## Инициализация метастора и admin Airflow
	$(COMPOSE) run --rm airflow-init

ml-train: ## Обучить модели прогноза дебита (ml.train)
	$(COMPOSE) exec -T -w /home/jovyan/work jupyter python -m ml.train

ml-predict: ## Записать прогнозы дебита (ml.predict)
	$(COMPOSE) exec -T -w /home/jovyan/work jupyter python -m ml.predict

ml-anomalies: ## Поиск аномалий насосов (ml.anomaly_detection)
	$(COMPOSE) exec -T -w /home/jovyan/work jupyter python -m ml.anomaly_detection

ml-failures: ## Обучить классификатор отказов (ml.failure_classifier)
	$(COMPOSE) exec -T -w /home/jovyan/work jupyter python -m ml.failure_classifier

ml-risk: ## Рассчитать risk score насосов (ml.risk_score)
	$(COMPOSE) exec -T -w /home/jovyan/work jupyter python -m ml.risk_score

ml-logistics: ## Построить витрины логистики (ml.logistics_analysis)
	$(COMPOSE) exec -T -w /home/jovyan/work jupyter python -m ml.logistics_analysis

superset-build-dashboard: ## Собрать дашборд Production через REST API
	$(COMPOSE) exec -T superset python - < superset/init/build_dashboard.py

superset-import-dashboards: ## Импорт дашборда Production из zip
	$(COMPOSE) cp superset/dashboards/production.zip superset:/tmp/production.zip
	$(COMPOSE) exec superset superset import-dashboards -p /tmp/production.zip -u $(SUPERSET_ADMIN)

superset-build-forecast: ## Собрать дашборд Forecast
	$(COMPOSE) exec -T superset python - < superset/init/build_forecast_dashboard.py

superset-export-forecast: ## Экспортировать дашборд Forecast в zip
	$(COMPOSE) exec -T -e DASHBOARD_SLUG=forecast superset python - < superset/init/export_dashboard.py
	$(COMPOSE) cp superset:/app/superset_home/forecast.zip superset/dashboards/forecast.zip

superset-import-forecast: ## Импорт дашборда Forecast из zip
	$(COMPOSE) cp superset/dashboards/forecast.zip superset:/tmp/forecast.zip
	$(COMPOSE) exec superset superset import-dashboards -p /tmp/forecast.zip -u $(SUPERSET_ADMIN)

superset-build-failures: ## Собрать дашборд Failures
	$(COMPOSE) exec -T superset python - < superset/init/build_failures_dashboard.py

superset-export-failures: ## Экспортировать дашборд Failures в zip
	$(COMPOSE) exec -T -e DASHBOARD_SLUG=failures superset python - < superset/init/export_dashboard.py
	$(COMPOSE) cp superset:/app/superset_home/failures.zip superset/dashboards/failures.zip

superset-import-failures: ## Импорт дашборда Failures из zip
	$(COMPOSE) cp superset/dashboards/failures.zip superset:/tmp/failures.zip
	$(COMPOSE) exec superset superset import-dashboards -p /tmp/failures.zip -u $(SUPERSET_ADMIN)

superset-build-logistics: ## Собрать дашборд Logistics
	$(COMPOSE) exec -T superset python - < superset/init/build_logistics_dashboard.py

superset-export-logistics: ## Экспортировать дашборд Logistics в zip
	$(COMPOSE) exec -T -e DASHBOARD_SLUG=logistics superset python - < superset/init/export_dashboard.py
	$(COMPOSE) cp superset:/app/superset_home/logistics.zip superset/dashboards/logistics.zip

superset-import-logistics: ## Импорт дашборда Logistics из zip
	$(COMPOSE) cp superset/dashboards/logistics.zip superset:/tmp/logistics.zip
	$(COMPOSE) exec superset superset import-dashboards -p /tmp/logistics.zip -u $(SUPERSET_ADMIN)

superset-import-all: ## Импорт всех 4 дашбордов
	$(MAKE) superset-import-dashboards
	$(MAKE) superset-import-forecast
	$(MAKE) superset-import-failures
	$(MAKE) superset-import-logistics

airflow-init: ## Первичная инициализация Airflow
	$(COMPOSE) run --rm airflow-init

airflow-up: ## Поднять webserver и scheduler Airflow
	$(COMPOSE) up -d --build airflow-webserver airflow-scheduler

airflow-trigger: ## Триггер DAG (DAG=<name>)
	$(COMPOSE) exec airflow-scheduler airflow dags trigger $(DAG)

airflow-logs: ## Лог задачи (DAG=<name> TASK=<task_id>)
	$(COMPOSE) exec airflow-scheduler bash -lc 'ls -t /opt/airflow/logs/dag_id=$(DAG)/*/task_id=$(TASK)/*.log 2>/dev/null | head -1 | xargs --no-run-if-empty cat'

check-secrets: ## Проверка отсутствия секретов в репозитории
	@bash scripts/check_secrets.sh

smoke-test: ## E2E проверка воспроизводимости с нуля
	@bash scripts/smoke_test.sh
