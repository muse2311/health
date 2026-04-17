from __future__ import annotations

import math
from collections.abc import Iterable
from datetime import UTC, date, datetime, timedelta
from statistics import mean
from uuid import UUID

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.models.health import (
    Alert,
    AlertSeverity,
    ConnectionStatus,
    DailyScore,
    DeviceConnection,
    MetricType,
    NormalizedMetric,
    Provider,
    RawEvent,
    User,
)
from app.schemas.health import SyncRequest

SUPPORTED_PROVIDER_ALIASES = {
    "apple_health": Provider.apple_health,
    "healthkit": Provider.healthkit,
    "ios_healthkit": Provider.healthkit,
    "android_health_connect": Provider.android_health_connect,
    "health_connect": Provider.android_health_connect,
    "google_health": Provider.google_health,
    "google_fit": Provider.google_health,
    "withings": Provider.withings,
}

METRIC_ALIASES: dict[MetricType, list[str]] = {
    MetricType.steps: ["steps", "step_count", "stepcount"],
    MetricType.calories: ["calories", "active_calories", "energy_burned", "kcal"],
    MetricType.resting_heart_rate: ["resting_heart_rate", "restinghr", "rhr"],
    MetricType.heart_rate: ["heart_rate", "heartrate", "hr", "bpm"],
    MetricType.sleep_duration: ["sleep_duration", "sleep_hours", "sleep_minutes", "sleep"],
    MetricType.hrv: ["hrv", "heart_rate_variability", "rmssd"],
    MetricType.spo2: ["spo2", "oxygen_saturation", "blood_oxygen"],
    MetricType.weight: ["weight", "body_weight"],
}

METRIC_UNITS: dict[MetricType, str] = {
    MetricType.steps: "count",
    MetricType.calories: "kcal",
    MetricType.resting_heart_rate: "bpm",
    MetricType.heart_rate: "bpm",
    MetricType.sleep_duration: "hours",
    MetricType.hrv: "ms",
    MetricType.spo2: "percent",
    MetricType.weight: "kg",
}


def resolve_provider(provider_slug: str) -> Provider:
    normalized = provider_slug.strip().lower()
    if normalized not in SUPPORTED_PROVIDER_ALIASES:
        raise ValueError(f"Unsupported provider '{provider_slug}'.")
    return SUPPORTED_PROVIDER_ALIASES[normalized]


def ensure_user(db: Session, user_id: UUID, timezone_name: str) -> User:
    user = db.get(User, user_id)
    if user is None:
        user = User(id=user_id, timezone=timezone_name)
        db.add(user)
        db.flush()
    else:
        user.timezone = timezone_name
    return user


def upsert_connection(
    db: Session,
    *,
    user_id: UUID,
    provider: Provider,
    external_user_id: str | None,
    scopes: list[str],
    metadata: dict,
) -> DeviceConnection:
    connection = db.scalar(
        select(DeviceConnection).where(
            DeviceConnection.user_id == user_id,
            DeviceConnection.provider == provider,
        )
    )
    if connection is None:
        connection = DeviceConnection(
            user_id=user_id,
            provider=provider,
            external_user_id=external_user_id,
            scopes={"requested_scopes": scopes},
            metadata_json=metadata,
            status=ConnectionStatus.active,
        )
        db.add(connection)
        db.flush()
    else:
        connection.external_user_id = external_user_id or connection.external_user_id
        connection.scopes = {"requested_scopes": scopes}
        connection.metadata_json = metadata
        connection.status = ConnectionStatus.active
    return connection


def _flatten_payload(payload: dict | list | object, prefix: str = "") -> dict[str, object]:
    flattened: dict[str, object] = {}
    if isinstance(payload, dict):
        for key, value in payload.items():
            clean_key = f"{prefix}_{key}" if prefix else str(key)
            flattened.update(_flatten_payload(value, clean_key))
        return flattened
    if isinstance(payload, list):
        for index, item in enumerate(payload):
            flattened.update(_flatten_payload(item, f"{prefix}_{index}" if prefix else str(index)))
        return flattened
    if prefix:
        flattened[prefix.lower()] = payload
    return flattened


def _coerce_datetime(value: object) -> datetime | None:
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=UTC)
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        if text.endswith("Z"):
            text = text.replace("Z", "+00:00")
        try:
            parsed = datetime.fromisoformat(text)
            return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)
        except ValueError:
            return None
    return None


def _extract_timestamp(event_payload: dict, supplied_timestamp: datetime | None) -> datetime:
    if supplied_timestamp is not None:
        return supplied_timestamp if supplied_timestamp.tzinfo else supplied_timestamp.replace(tzinfo=UTC)

    flattened = _flatten_payload(event_payload)
    candidates = [
        "timestamp",
        "date",
        "recorded_at",
        "start_time",
        "end_time",
        "measurement_time",
        "metadata_timestamp",
        "payload_timestamp",
    ]
    for candidate in candidates:
        if candidate in flattened:
            parsed = _coerce_datetime(flattened[candidate])
            if parsed is not None:
                return parsed
    return datetime.now(tz=UTC)


def _find_metric_value(flattened_payload: dict[str, object], metric_type: MetricType) -> float | None:
    aliases = METRIC_ALIASES[metric_type]
    for key, value in flattened_payload.items():
        normalized_key = key.lower()
        if any(alias in normalized_key for alias in aliases):
            try:
                return float(value)
            except (TypeError, ValueError):
                continue
    return None


def _normalize_value(metric_type: MetricType, raw_value: float) -> float:
    if metric_type == MetricType.sleep_duration:
        return raw_value / 60.0 if raw_value > 24 else raw_value
    if metric_type == MetricType.spo2 and raw_value <= 1:
        return raw_value * 100.0
    return raw_value


def ingest_raw_events(db: Session, provider: Provider, request: SyncRequest) -> list[RawEvent]:
    ingested: list[RawEvent] = []
    for index, event in enumerate(request.events):
        payload = event.payload or {}
        timestamp = _extract_timestamp(payload, event.timestamp)
        source_event_id = event.source_event_id or f"{provider.value}-{timestamp.isoformat()}-{index}"

        existing = db.scalar(
            select(RawEvent).where(
                RawEvent.user_id == request.user_id,
                RawEvent.provider == provider,
                RawEvent.source_event_id == source_event_id,
            )
        )
        if existing is not None:
            ingested.append(existing)
            continue

        raw_event = RawEvent(
            user_id=request.user_id,
            provider=provider,
            source_event_id=source_event_id,
            event_type=event.event_type or "raw_measurement",
            event_timestamp=timestamp,
            payload=payload,
        )
        db.add(raw_event)
        ingested.append(raw_event)
    db.flush()
    return ingested


def normalize_events(db: Session, raw_events: Iterable[RawEvent]) -> list[NormalizedMetric]:
    normalized_rows: list[NormalizedMetric] = []
    for raw_event in raw_events:
        flattened = _flatten_payload(raw_event.payload)
        for metric_type in MetricType:
            metric_value = _find_metric_value(flattened, metric_type)
            if metric_value is None or math.isnan(metric_value):
                continue

            normalized_value = _normalize_value(metric_type, metric_value)
            existing = db.scalar(
                select(NormalizedMetric).where(
                    NormalizedMetric.user_id == raw_event.user_id,
                    NormalizedMetric.provider == raw_event.provider,
                    NormalizedMetric.source_event_id == raw_event.source_event_id,
                    NormalizedMetric.metric_type == metric_type,
                    NormalizedMetric.metric_date == raw_event.event_timestamp.date(),
                )
            )
            if existing is not None:
                normalized_rows.append(existing)
                continue

            metric = NormalizedMetric(
                user_id=raw_event.user_id,
                provider=raw_event.provider,
                metric_type=metric_type,
                metric_date=raw_event.event_timestamp.date(),
                recorded_at=raw_event.event_timestamp,
                value=normalized_value,
                unit=METRIC_UNITS[metric_type],
                source_event_id=raw_event.source_event_id,
                extra_json={"event_type": raw_event.event_type},
            )
            db.add(metric)
            normalized_rows.append(metric)
    db.flush()
    return normalized_rows


def _daily_metric_value(db: Session, user_id: UUID, metric_type: MetricType, target_date: date) -> float | None:
    aggregate = func.avg(NormalizedMetric.value)
    if metric_type in {MetricType.steps, MetricType.calories, MetricType.sleep_duration}:
        aggregate = func.sum(NormalizedMetric.value)
    value = db.scalar(
        select(aggregate).where(
            NormalizedMetric.user_id == user_id,
            NormalizedMetric.metric_type == metric_type,
            NormalizedMetric.metric_date == target_date,
        )
    )
    return float(value) if value is not None else None


def _baseline_value(db: Session, user_id: UUID, metric_type: MetricType, target_date: date, days: int = 7) -> float | None:
    start_date = target_date - timedelta(days=days)
    rows = db.scalars(
        select(NormalizedMetric.value).where(
            NormalizedMetric.user_id == user_id,
            NormalizedMetric.metric_type == metric_type,
            NormalizedMetric.metric_date >= start_date,
            NormalizedMetric.metric_date < target_date,
        )
    ).all()
    if not rows:
        return None
    return float(mean(rows))


def _clamp(value: float, lower: float = 0.0, upper: float = 100.0) -> float:
    return max(lower, min(upper, value))


def _score_status(score: float) -> tuple[str, str]:
    if score >= 80:
        return "green", "Strong recovery signals today. Keep the routine steady and avoid overreacting to single-device noise."
    if score >= 60:
        return "yellow", "Mixed readiness today. A lighter workload, hydration, and consistent sleep may help your wellness trend."
    return "red", "Recovery signals look softer than usual today. Consider a lower-intensity day and watch for repeated patterns rather than one-off readings."


def compute_daily_recovery_score(db: Session, user_id: UUID, target_date: date) -> DailyScore:
    metric_inputs = {
        metric_type.value: _daily_metric_value(db, user_id, metric_type, target_date) for metric_type in MetricType
    }
    baselines = {
        metric_type.value: _baseline_value(db, user_id, metric_type, target_date) for metric_type in MetricType
    }

    sleep_hours = metric_inputs[MetricType.sleep_duration.value] or 0.0
    steps = metric_inputs[MetricType.steps.value] or 0.0
    hrv = metric_inputs[MetricType.hrv.value]
    hrv_baseline = baselines[MetricType.hrv.value]
    rhr = metric_inputs[MetricType.resting_heart_rate.value]
    rhr_baseline = baselines[MetricType.resting_heart_rate.value]
    spo2 = metric_inputs[MetricType.spo2.value]

    sleep_score = _clamp((sleep_hours / 8.0) * 100.0 if sleep_hours else 35.0)
    steps_score = _clamp((steps / 10000.0) * 100.0 if steps else 30.0)
    hrv_score = 70.0
    if hrv is not None and hrv_baseline:
        hrv_score = _clamp(50.0 + ((hrv - hrv_baseline) / hrv_baseline) * 100.0)
    elif hrv is not None:
        hrv_score = _clamp((hrv / 60.0) * 100.0)

    rhr_score = 70.0
    if rhr is not None and rhr_baseline:
        rhr_score = _clamp(100.0 - ((rhr - rhr_baseline) / rhr_baseline) * 200.0)
    elif rhr is not None:
        rhr_score = _clamp(100.0 - max(0.0, rhr - 55.0) * 2.0)

    spo2_score = 75.0
    if spo2 is not None:
        spo2_score = _clamp((spo2 - 90.0) * 10.0)

    weighted_score = round(
        (sleep_score * 0.35)
        + (hrv_score * 0.20)
        + (rhr_score * 0.20)
        + (steps_score * 0.15)
        + (spo2_score * 0.10),
        2,
    )
    status, summary = _score_status(weighted_score)

    existing = db.scalar(
        select(DailyScore).where(DailyScore.user_id == user_id, DailyScore.score_date == target_date)
    )
    payload = {
        "metrics": metric_inputs,
        "baselines": baselines,
        "components": {
            "sleep_score": round(sleep_score, 2),
            "steps_score": round(steps_score, 2),
            "hrv_score": round(hrv_score, 2),
            "rhr_score": round(rhr_score, 2),
            "spo2_score": round(spo2_score, 2),
        },
    }
    if existing is None:
        existing = DailyScore(
            user_id=user_id,
            score_date=target_date,
            recovery_score=weighted_score,
            status=status,
            summary=summary,
            inputs_json=payload,
        )
        db.add(existing)
    else:
        existing.recovery_score = weighted_score
        existing.status = status
        existing.summary = summary
        existing.inputs_json = payload
    db.flush()
    return existing


def generate_alerts(db: Session, user_id: UUID, target_date: date) -> list[Alert]:
    metrics = {metric.value: _daily_metric_value(db, user_id, metric, target_date) for metric in MetricType}
    baselines = {metric.value: _baseline_value(db, user_id, metric, target_date) for metric in MetricType}

    db.execute(delete(Alert).where(Alert.user_id == user_id, Alert.alert_date == target_date))
    db.flush()

    alerts: list[Alert] = []

    def add_alert(
        *,
        metric_type: MetricType | None,
        severity: AlertSeverity,
        title: str,
        message: str,
        alert_kind: str,
        payload: dict,
    ) -> None:
        alert = Alert(
            user_id=user_id,
            alert_date=target_date,
            metric_type=metric_type,
            severity=severity,
            title=title,
            message=message,
            alert_kind=alert_kind,
            payload=payload,
        )
        db.add(alert)
        alerts.append(alert)

    rhr = metrics[MetricType.resting_heart_rate.value]
    rhr_baseline = baselines[MetricType.resting_heart_rate.value]
    if rhr is not None and rhr_baseline and (rhr > rhr_baseline * 1.12 or rhr - rhr_baseline >= 8):
        add_alert(
            metric_type=MetricType.resting_heart_rate,
            severity=AlertSeverity.warning,
            title="Resting heart rate is above your recent baseline",
            message="Today's resting heart rate looks elevated versus your recent trend. Treat this as a wellness signal and consider extra recovery, hydration, and lighter training.",
            alert_kind="baseline_deviation",
            payload={"today": rhr, "baseline": rhr_baseline},
        )

    hrv = metrics[MetricType.hrv.value]
    hrv_baseline = baselines[MetricType.hrv.value]
    if hrv is not None and hrv_baseline and hrv < hrv_baseline * 0.8:
        add_alert(
            metric_type=MetricType.hrv,
            severity=AlertSeverity.warning,
            title="HRV is below your usual range",
            message="HRV came in below your rolling baseline. That can be a useful wellness cue to lower intensity and prioritize sleep and stress management today.",
            alert_kind="baseline_deviation",
            payload={"today": hrv, "baseline": hrv_baseline},
        )

    sleep = metrics[MetricType.sleep_duration.value]
    if sleep is not None and sleep < 5.0:
        add_alert(
            metric_type=MetricType.sleep_duration,
            severity=AlertSeverity.warning,
            title="Short sleep duration detected",
            message="Sleep duration was below 5 hours. Consider a lighter day and watch whether the pattern repeats before drawing conclusions.",
            alert_kind="threshold",
            payload={"today": sleep, "threshold": 5.0},
        )

    spo2 = metrics[MetricType.spo2.value]
    if spo2 is not None and spo2 < 92.0:
        add_alert(
            metric_type=MetricType.spo2,
            severity=AlertSeverity.high,
            title="SpO2 reading is lower than your target range",
            message="A lower SpO2 reading can reflect sensor fit or conditions around measurement. Recheck with a well-fitted device and rely on trends for wellness insights rather than a single reading.",
            alert_kind="threshold",
            payload={"today": spo2, "threshold": 92.0},
        )

    weight = metrics[MetricType.weight.value]
    weight_baseline = baselines[MetricType.weight.value]
    if weight is not None and weight_baseline and abs(weight - weight_baseline) / weight_baseline > 0.02:
        add_alert(
            metric_type=MetricType.weight,
            severity=AlertSeverity.info,
            title="Weight moved noticeably versus recent trend",
            message="Weight changed by more than 2% versus your recent baseline. This is a general wellness trend signal and may reflect hydration, routine, or measurement timing.",
            alert_kind="baseline_deviation",
            payload={"today": weight, "baseline": weight_baseline},
        )

    steps = metrics[MetricType.steps.value]
    if steps is not None and steps < 3000:
        add_alert(
            metric_type=MetricType.steps,
            severity=AlertSeverity.info,
            title="Activity volume is on the lower side",
            message="Step count is below 3,000 today. If that matches how you feel, a short walk or light movement break may help energy and routine consistency.",
            alert_kind="threshold",
            payload={"today": steps, "threshold": 3000},
        )

    db.flush()
    return alerts


def run_sync(db: Session, provider: Provider, request: SyncRequest) -> tuple[list[RawEvent], list[NormalizedMetric], DailyScore, list[Alert]]:
    ensure_user(db, request.user_id, request.user_timezone)
    connection = upsert_connection(
        db,
        user_id=request.user_id,
        provider=provider,
        external_user_id=request.external_user_id,
        scopes=request.scopes,
        metadata=request.metadata,
    )
    raw_events = ingest_raw_events(db, provider, request)
    normalized = normalize_events(db, raw_events)
    today = max((event.event_timestamp.date() for event in raw_events), default=date.today())
    score = compute_daily_recovery_score(db, request.user_id, today)
    alerts = generate_alerts(db, request.user_id, today)
    connection.last_synced_at = datetime.now(tz=UTC)
    db.commit()
    db.refresh(score)
    return raw_events, normalized, score, alerts
