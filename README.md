# Personal Health Aggregator

Wellness-oriented backend service that aggregates device data from Apple Health / HealthKit, Android Health Connect, Google Health connectors, and Withings into a single FastAPI API backed by PostgreSQL.

This project is intentionally **not** a diagnostic system. It only produces wellness insights, recovery trends, and threshold/baseline alerts from consumer-device data.

## What is included

- FastAPI backend in `app/`
- PostgreSQL persistence
- Required tables:
  - `users`
  - `device_connections`
  - `raw_events`
  - `normalized_metrics`
  - `daily_scores`
  - `alerts`
- ETL pipeline:
  - ingest raw JSON events
  - normalize metrics into a shared schema
  - compute a daily recovery score
  - generate alerts using fixed thresholds and rolling 7-day baselines
- REST API:
  - `GET /dashboard/today`
  - `GET /metrics/trend`
  - `GET /alerts`
  - `POST /sync/{provider}`
- Docker Compose for local development

## Supported provider sync paths

The backend accepts sync requests for:

- `apple_health`
- `healthkit`
- `android_health_connect`
- `google_health`
- `withings`

Companion apps are expected to collect data on-device and send raw JSON payloads to `POST /sync/{provider}`. For Apple Health / HealthKit and Android Health Connect, the mobile apps act as secure collectors that forward user-authorized metrics to this backend.

## Normalized metrics

- `steps`
- `calories`
- `resting_heart_rate`
- `heart_rate`
- `sleep_duration`
- `hrv`
- `spo2`
- `weight`

## Local run with Docker Compose

```bash
docker compose up --build
```

After startup:

- API docs: [http://localhost:8000/docs](http://localhost:8000/docs)
- Health check: [http://localhost:8000/healthz](http://localhost:8000/healthz)

## Local run without Docker

1. Create and activate a Python 3.12 virtual environment.
2. Install dependencies:

```bash
pip install -r requirements.txt
```

3. Copy `.env.example` to `.env` and adjust `DATABASE_URL` if needed.
4. Start PostgreSQL locally.
5. Run the API:

```bash
uvicorn app.main:app --reload
```

Tables are created automatically on application startup.

## Example sync request

```bash
curl -X POST "http://localhost:8000/sync/withings" \
  -H "Content-Type: application/json" \
  -d '{
    "user_id": "11111111-1111-1111-1111-111111111111",
    "user_timezone": "Europe/Berlin",
    "external_user_id": "withings-user-42",
    "scopes": ["activity", "sleep", "heartrate"],
    "metadata": {
      "connector": "withings_oauth"
    },
    "events": [
      {
        "source_event_id": "evt-001",
        "event_type": "daily_summary",
        "timestamp": "2026-04-17T07:30:00+00:00",
        "payload": {
          "steps": 8420,
          "calories": 2130,
          "resting_heart_rate": 57,
          "heart_rate": 68,
          "sleep_duration": 7.6,
          "hrv": 54,
          "spo2": 97,
          "weight": 74.1
        }
      }
    ]
  }'
```

## API overview

### `POST /sync/{provider}`

Ingests raw JSON events, stores them in `raw_events`, normalizes supported metrics into `normalized_metrics`, recomputes the daily recovery score, and generates alerts.

### `GET /dashboard/today?user_id=<uuid>`

Returns today's score, today's normalized metrics, today's alerts, and a wellness insight summary.

### `GET /metrics/trend?user_id=<uuid>&metric_type=steps&days=30`

Returns time-series points for a specific normalized metric.

### `GET /alerts?user_id=<uuid>&active_only=true`

Returns the user's recent unresolved alerts by default.

## Recovery score model

The daily recovery score is a weighted wellness heuristic using:

- sleep duration
- steps
- HRV vs rolling baseline
- resting heart rate vs rolling baseline
- SpO2

It is intended for consumer wellness dashboards, not medical interpretation.

## Alerting behavior

Alerts are generated from:

- threshold checks such as very short sleep, low activity, or low SpO2
- rolling 7-day baseline deviations for HRV, resting heart rate, and weight

Alert messages are phrased as coaching-style wellness observations. The service does **not** provide medical diagnoses or treatment guidance.
