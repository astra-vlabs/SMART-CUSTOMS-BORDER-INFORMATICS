# Smart Customs and Border Informatics (Customs Command)

An integrated, explainable machine-learning framework for the Beitbridge Border Post. It covers three linked pillars: **clearance-time prediction**, **revenue-anomaly detection** and **cross-border traffic forecasting**. All three share one data foundation and one decision-support dashboard, *Customs Command*.

The conceptual blueprint is [SMART-CUSTOMS-BORDER-INFORMATICS.md](SMART-CUSTOMS-BORDER-INFORMATICS.md). An overview is in [System Overview.pdf](System%20Overview.pdf).

> The system runs on **synthetic data** (`customs/data/synthetic.py`) that stands in for ZIMRA/ASYCUDA feeds until real data access exists.

## Pillars

| Pillar | Module | Method |
|---|---|---|
| 1. Clearance time | `customs/pillars/clearance.py` | LightGBM on log clearance hours (point estimate), plus a Cox proportional-hazards model (lifelines) for P(clear within SLA), conditional on time already elapsed |
| 2. Revenue anomalies | `customs/pillars/anomaly.py` | weighted sum of three signals: Isolation Forest outliers within HS code; declared unit value vs price benchmark and history, with weight vs weighbridge reading; and an agent/supplier/importer network (networkx) for collusion rings. Each score breaks down into its exact contributions |
| 3. Traffic forecasting | `customs/pillars/traffic.py` | hourly truck arrivals 72 h ahead; seasonal-naive, Holt-Winters and LightGBM benchmarked on a rolling-origin backtest, serving the winning model per horizon band |

Supporting modules:

- `customs/data/synthetic.py`: declarations, hourly arrivals, weighbridge weights, price benchmarks and SA/ZW holidays. The generating process couples the pillars (congestion → queue → clearance time; fraud → inspection delays).
- `customs/quality.py`: data-quality checks (completeness, consistency, timeliness, accuracy).
- `customs/features.py`: feature engineering.
- `customs/pipeline.py`: ingest → quality check → features → models → explanations (SHAP) → `artifacts/snapshot.json`.
- `customs/api.py`: FastAPI app serving the snapshot and the dashboard (`web/`).

There is no database. `artifacts/snapshot.json` is the store the dashboard reads.

## API

| Endpoint | Content |
|---|---|
| `GET /` | dashboard |
| `GET /api/overview` | headline figures |
| `GET /api/queue` | open declarations with predictions and risk |
| `GET /api/declarations/{decl_id}` | one declaration with explanations |
| `GET /api/traffic` | traffic forecast |
| `GET /api/models` | model evaluation metrics |

## Running (Windows)

```bat
start.bat
```

On the first run the launcher finds 64-bit Python 3.10+ (installing Python 3.13 with winget if none is found), creates `.venv`, installs [requirements.txt](requirements.txt), builds the data snapshot, starts the server and opens the browser. Later runs launch straight away. The default port is 8765.

| Option | Effect |
|---|---|
| `--port N` | serve on port N (or set `CUSTOMS_PORT`) |
| `--no-browser` | do not open the browser |
| `--rebuild-data` | retrain the models and rebuild the snapshot |
| `--reinstall` | force-reinstall the Python packages |
| `--setup-only` | run setup and checks, then exit |
| `--reset` | delete `.venv` and the built data, then start over |

Environment variables: `CUSTOMS_NO_PAUSE=1` (never wait for a key after an error) and `CUSTOMS_NO_PYTHON_INSTALL=1` (never install Python automatically). Logs are written to `logs/`.

Manual:

```bash
python -m venv .venv && .venv\Scripts\activate
pip install -r requirements.txt
python -m customs.pipeline                 # build artifacts/snapshot.json
uvicorn customs.api:app --port 8765
```

## Tests

```bash
python -m pytest tests
```

The tests cover the API, the synthetic data and quality checks, and the three pillars.
