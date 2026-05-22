# Big Data и ML: аналитический pipeline нефтедобычи

## Краткое описание

Проект — полный аналитический конвейер для данных нефтедобычи: от исходной OLTP-базы
PostgreSQL до интерактивных дашбордов и ML-моделей, с оркестрацией в Apache Airflow.
Данные извлекаются из Postgres в озеро данных MinIO (parquet с партиционированием
`year/month/day`), обрабатываются в витрины схемы `marts`, визуализируются в Apache Superset
и используются для обучения моделей машинного обучения.

Конвейер закрывает четыре базовые задачи курса — **инфраструктура**, **ETL**,
**обработка данных**, **ML** — и три advanced-блока: **оркестрация Airflow**,
**Data Quality проверки** и **инкрементальная загрузка** по таблице состояния `etl_state`.

Реализованы пять ML-сценариев (прогноз суточного дебита, поиск аномалий насосов,
предсказание отказа в ближайшие 24 часа, risk score оборудования, объясняющий анализ
факторов задержек в логистике) и четыре дашборда Superset (Production, Forecast, Failures,
Logistics). Весь стек поднимается одной командой и воспроизводим с нуля; ML-артефакты
закоммичены в репозиторий, поэтому дашборды работают без обязательного прогона обучения.

## Архитектура

```mermaid
flowchart LR
    PG[("PostgreSQL<br/>исходные таблицы")] -->|extract_to_minio.py<br/>incremental| MINIO[("MinIO<br/>raw/ parquet")]
    MINIO -->|process_to_marts.py| PROC[("MinIO<br/>processed/ parquet")]
    PROC --> MARTS[("PostgreSQL<br/>схема marts")]
    PG -->|well_targets, drivers| MARTS
    MARTS --> SUPERSET["Apache Superset<br/>Production / Forecast<br/>Failures / Logistics"]
    MARTS --> ML["ML-модели<br/>train / predict / anomaly<br/>failure / risk / logistics"]
    ML --> MARTS
    AIRFLOW["Apache Airflow<br/>etl_daily · ml_retrain<br/>+ Data Quality"] -.оркестрирует.-> PG
    AIRFLOW -.-> MINIO
    AIRFLOW -.-> MARTS
    AIRFLOW -.-> ML
```

| Сервис | Порт | URL | Назначение |
|--------|------|-----|-----------|
| PostgreSQL | 5432 | `localhost:5432` | Источник данных, витрины `marts`, метаданные Airflow/Superset |
| MinIO (S3 API) | 9000 | http://localhost:9000 | Озеро данных (raw/processed parquet) |
| MinIO Console | 9001 | http://localhost:9001 | Веб-консоль объектного хранилища |
| Jupyter Lab | 8888 | http://localhost:8888 | Ноутбуки: EDA, обработка, ML |
| Apache Superset | 8088 | http://localhost:8088 | Дашборды и визуализация |
| Apache Airflow | 8080 | http://localhost:8080 | Оркестрация ETL и ML, Data Quality |

## Стек

| Технология | Версия |
|-----------|--------|
| Docker Compose | v2 (`docker compose`) |
| PostgreSQL | 16 |
| MinIO + mc | latest |
| Jupyter (scipy-notebook) | Python 3.11, scikit-learn 1.3.1, pandas 2.1.1 |
| Apache Superset | 4.1.1 |
| Apache Airflow | 2.9.3 (Python 3.11, LocalExecutor) |
| Python-библиотеки | pandas, sqlalchemy, psycopg2-binary, boto3, s3fs, pyarrow, scikit-learn, scipy, joblib, matplotlib, seaborn |

Все образы multi-arch и работают на Apple Silicon (arm64) и x86_64.

## Быстрый старт

```bash
git clone <repo-url> oilfield-dataplatform
cd oilfield-dataplatform

cp .env.example .env                  # при необходимости поменяйте пароли и ключи
make up                               # сборка образов и запуск всех сервисов
make seed                             # данные грузятся авто при первом make up; команда идемпотентна
make airflow-init                     # инициализация метастора и admin Airflow (одноразово)
make airflow-trigger DAG=etl_daily    # первый прогон ETL (extract -> DQ -> marts -> DQ)
make superset-import-all              # импорт всех 4 дашбордов
```

> `make up` создаёт `.env` из примера, если его нет, и сидирует Postgres автоматически
> (init-скрипты `sql/` выполняются при первом старте на пустом томе). `make seed` нужен,
> только если требуется загрузить данные в уже поднятый Postgres без пересоздания тома.

После старта (дождитесь `healthy` у postgres/minio через `make ps`):

| Сервис | URL | Логин / пароль |
|--------|-----|----------------|
| Jupyter Lab | `make jupyter-url` | токен `jupyter` |
| MinIO Console | http://localhost:9001 | `minioadmin` / `minioadmin123` |
| Superset | http://localhost:8088 | `admin` / `admin` |
| Airflow | http://localhost:8080 | `admin` / `admin` |

Сгенерировать новый Fernet-ключ для Airflow (перед публичным развёртыванием):

```bash
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

## Структура репозитория

```
.
├── docker-compose.yml          # все сервисы (postgres, minio, jupyter, superset, airflow)
├── .env.example                # шаблон переменных окружения с комментариями
├── Makefile                    # `make help` — список всех команд
├── sql/                        # DDL и сид-данные (auto-init Postgres)
├── etl/                        # extract_to_minio.py (incremental), process_to_marts.py, utils.py
├── ml/                         # модели и анализ
│   ├── dataset.py, train.py, predict.py            # прогноз дебита
│   ├── anomaly_detection.py                         # аномалии насосов (IsolationForest)
│   ├── failure_classifier_features.py, failure_classifier.py  # отказ в 24ч
│   ├── risk_score.py                                # risk score оборудования
│   ├── logistics_analysis.py                        # факторы задержек, KPI, рекомендации
│   └── models/                                      # обученные артефакты (закоммичены)
├── notebooks/                  # 01_etl_check … 05_logistics (исполнены, с выводами)
├── airflow/
│   ├── dags/                   # etl_daily_dag.py, ml_retrain_dag.py, common/
│   └── requirements.txt        # зависимости тасков
├── superset/
│   ├── init/                   # build_*_dashboard.py, export_dashboard.py (REST API)
│   └── dashboards/             # production/forecast/failures/logistics.zip
├── scripts/                    # check_secrets.sh, smoke_test.sh
├── docs/screenshots/           # скриншоты дашбордов и DAG-ов
└── .github/workflows/lint.yml  # CI: ruff
```

## Этапы pipeline

### 1. Инфраструктура

`docker-compose.yml` поднимает Postgres, MinIO (+ инициализацию bucket `datalake`), Jupyter,
Superset и Airflow (LocalExecutor: одноразовый `airflow-init`, затем webserver + scheduler).
Один Postgres обслуживает три БД: `oilfield` (данные и витрины), `airflow`, `superset`.

```bash
make up        # поднять всё
make ps        # статус
make down      # остановить (тома сохраняются)
make clean     # удалить тома (с подтверждением)
```

### 2. ETL: Postgres → MinIO

`etl/extract_to_minio.py` выгружает таблицы в `datalake/raw/<table>` (parquet, партиции
`year/month/day`). Reference-таблицы — full refresh со `snapshot_date`, транзакционные —
инкрементально по `etl_state`. Проверка — ноутбук `notebooks/01_etl_check.ipynb`.

```bash
docker compose exec -w /home/jovyan/work jupyter python etl/extract_to_minio.py --table all
```

### 3. Обработка: raw → витрины

`etl/process_to_marts.py` строит пять витрин в схему `marts`: `mart_production`,
`mart_wells_kpi`, `mart_telemetry_daily` (с синтетическим расширением телеметрии),
`mart_pump_health` (z-scores, аномалии, `hours_to_failure`), `mart_logistics`.
Аналитика — `notebooks/02_analytics_production.ipynb`.

```bash
docker compose exec -w /home/jovyan/work jupyter python etl/process_to_marts.py --mart all
```

### 4. ML

Пять сценариев (см. раздел «ML-модели»). Запуск по отдельности:

```bash
make ml-train      # прогноз дебита: обучение
make ml-predict    # прогноз дебита: запись marts.mart_predictions
make ml-anomalies  # аномалии насосов
make ml-failures   # классификатор отказов
make ml-risk       # risk score
make ml-logistics  # витрины логистики
```

Разбор — ноутбуки `03_ml_oil_forecast.ipynb`, `04_anomalies_failures.ipynb`, `05_logistics.ipynb`.

### 5. Оркестрация (Airflow)

Два DAG-а оборачивают весь конвейер. UI: http://localhost:8080.

| DAG | Расписание | Назначение |
|-----|-----------|-----------|
| `etl_daily` | `0 2 * * *` | extract → DQ raw → marts → DQ marts |
| `ml_retrain` | `0 4 * * 0` | ждёт `etl_daily` (ExternalTaskSensor), train → score → validate |

```bash
make airflow-trigger DAG=etl_daily
make airflow-logs DAG=etl_daily TASK=extract.extract_production
```

## Дашборды

Импорт всех четырёх: `make superset-import-all`. Каждый воспроизводим из кода скриптами
`superset/init/build_*_dashboard.py` (REST API).

### Production — добыча нефти

Суточная добыча по скважинам, KPI и ранги, тепловая карта «скважина × день», влияние
температуры на дебит, карта станций, 3 Big Number. Источник: `mart_production`, `mart_wells_kpi`.

<!-- screenshot: production_overview.png -->
<!-- screenshot: production_kpi.png -->

### Forecast — прогноз дебита

Факт vs прогноз (линия и scatter), MAE по дням, важность признаков, KPI MAE/RMSE/точность.
Лучшая модель — Random Forest. Источник: `mart_predictions`, `mart_feature_importance`.

<!-- screenshot: forecast_overview.png -->
<!-- screenshot: forecast_actual_vs_predicted.png -->

### Failures — аномалии и отказы насосов

Scatter аномалий по вибрации, рост вибрации/температуры перед отказом, heatmap z-score,
текущий risk по насосам, распределение уровней риска, журнал отказов, 3 Big Number.
Источник: `mart_pump_anomalies`, `mart_pump_risk`, `mart_pump_risk_latest`.

<!-- screenshot: failures_overview.png -->
<!-- screenshot: failures_risk_by_pump.png -->

### Logistics — логистика и поставки

Задержки по погоде (box plot), стоимость vs расстояние, KPI водителей, cost/km, топ-маршруты
по задержке, факторы задержки, таблица рекомендаций, 4 Big Number. Источник: `mart_logistics`
и витрины `mart_driver_kpi` / `mart_route_kpi` / `mart_delay_factors` / `mart_route_recommendations`.

<!-- screenshot: logistics_overview.png -->
<!-- screenshot: logistics_recommendations.png -->

### Графы Airflow

<!-- screenshot: airflow_dag_etl.png -->
<!-- screenshot: airflow_dag_ml.png -->

### Как сделать скриншоты вручную

1. Откройте дашборд в Superset (http://localhost:8088, `admin`/`admin`) и дождитесь загрузки графиков.
2. Снимок всей страницы: macOS `Cmd+Shift+4` + пробел (окно) либо расширение браузера full-page.
3. Графы DAG-ов: Airflow UI → DAG → вкладка **Graph**.
4. Сохраните файлы в `docs/screenshots/` под именами из placeholder-комментариев выше.

## ML-модели

| Задача | Модель | Метрика (test) | Артефакт |
|--------|--------|----------------|----------|
| Прогноз суточного дебита | RandomForestRegressor (победитель) | RMSE 8.51, MAE 6.78, R² −0.13 | `ml/models/best_model.joblib` |
| Прогноз дебита (сравнение) | LinearRegression | RMSE 8.68 | `ml/models/linear_regression.joblib` |
| Поиск аномалий насосов | IsolationForest (по насосу) | 84 / 648 точек помечены аномалией | `ml/models/iso_forest/*.joblib` |
| Отказ в ближайшие 24 ч | LogisticRegression (победитель) | PR-AUC 0.99, recall 1.0 \* | `ml/models/failure_classifier/best_model.joblib` |
| Отказ (сравнение) | RandomForestClassifier | PR-AUC 0.95 | `ml/models/failure_classifier/random_forest.joblib` |
| Risk score оборудования | вероятность победившей модели отказов | уровни low/medium/high | использует `failure_classifier/best_model.joblib` |
| Факторы задержки (логистика) | LinearRegression (объясняющая) | коэффициенты по `abs` | витрина `marts.mart_delay_factors` |

Метрики и метаданные — в `ml/models/metrics.json` и `ml/models/failure_classifier/metrics.json`.
Все модели обучаются с `random_state=42` (идемпотентно). `\*` — см. «Известные ограничения».

## Data Quality

Лёгкие проверки реализованы прямо в `etl_daily` (без great_expectations). При нарушении порога
задача падает с `AirflowException` и пишет структурированный JSON-лог.

| Проверка | Группа | Условие фейла |
|----------|--------|---------------|
| `dq_null_check` | raw | > 20% NULL по критичным колонкам (production без suspended well_id=4, well_telemetry, deliveries) |
| `dq_row_count_check` | raw | пустая incremental-таблица (пропуск для дат до 2025-10-01) |
| `dq_freshness_check` | raw | `etl_state` обновлялся > 24 ч назад |
| `dq_marts_not_empty` | marts | любая витрина пустая |
| `dq_marts_pk_integrity` | marts | дубликаты по первичному ключу витрины |

## Инкрементальная загрузка

Стратегия задаётся в `etl/extract_to_minio.py` и таблице `etl_state` (`table_name`,
`last_loaded_ts`, `updated_at`):

- **Full refresh** (справочники, перезаписываются целиком): `wells`, `drivers`, `vehicles`,
  `pumps`, `oil_stations`.
- **Incremental** (по колонке времени, грузятся только новые строки): `production`,
  `well_targets`, `deliveries`, `well_telemetry`, `pump_sensors`, `pump_failures`.

После загрузки `last_loaded_ts` обновляется на максимум времени в данных. Повторный прогон
за ту же дату не дублирует строки (`no new rows since=...`), витрины строятся стратегией
replace — поэтому весь конвейер идемпотентен.

## Известные ограничения

- **Малый объём данных**: 5 скважин × 30 дней, 3 насоса, 30 поставок. Метрики ML носят
  демонстрационный характер; доверительные интервалы широки.
- **Синтетическое расширение телеметрии**: реальная `well_telemetry` есть только за 01.10.2025
  (wells 1, 2). Для активных скважин телеметрия достраивается на октябрь шумом вокруг
  production (`np.random.default_rng(seed=42)`) — чтобы было что агрегировать в `mart_telemetry_daily`.
- **Аугментация pump_sensors**: к реальным точкам 01–03.10 добавляются «нормальные» точки до
  01.10 для класса «без отказа».
- **Прогноз дебита**: таргет `well_targets` — независимый ряд, поэтому test R² слегка
  отрицательный. Это зафиксировано честно, без подгонки (фича-утечка `sum_oil_flow_rate`
  намеренно исключена).
- **Классификатор отказов**: hold-out после `2025-10-03 12:00` почти целиком положительный
  (31 из 33 — последние часы перед отказами), поэтому recall/PR-AUC на тесте оптимистичны.
  Репрезентативный дисбаланс виден на train-фолде (10 из 615).
- **Логистика**: все 30 поставок имеют задержку, поэтому `on_time_pct = 0` у всех водителей
  (ранги вырождены) — информативнее средняя задержка.

## Чек-лист самопроверки (соответствие заданию)

- Инфраструктура — `docker-compose.yml`, `Makefile` ✓
- ETL — `etl/extract_to_minio.py`, `etl_state`, incremental ✓
- Data Processing — `etl/process_to_marts.py`, `notebooks/02_analytics_production.ipynb` ✓
- ML — `ml/train.py`, `ml/predict.py`, `ml/anomaly_detection.py`, `ml/failure_classifier.py`,
  `ml/risk_score.py`, `ml/logistics_analysis.py` ✓
- BI — `superset/dashboards/{production,forecast,failures,logistics}.zip` ✓
- Advanced: Airflow (`airflow/dags/etl_daily_dag.py`, `ml_retrain_dag.py`) ✓
- Advanced: Data Quality (5 проверок в `etl_daily`) ✓
- Advanced: инкрементальная загрузка (`etl_state`) ✓

## Воспроизводимость и безопасность

```bash
make check-secrets   # проверка отсутствия секретов (пароли, ключи, AWS-токены)
make smoke-test      # E2E с нуля: down -v -> up -> seed -> ETL -> ML -> проверка витрин и MinIO
```

`scripts/check_secrets.sh` запускайте перед каждым push. `scripts/smoke_test.sh` пересоздаёт
стек на чистых томах и прогоняет весь конвейер, возвращая код 0 при успехе.
