from __future__ import annotations

from datetime import date, timedelta
from uuid import UUID

from sqlalchemy import desc, func, select
from sqlalchemy.orm import Session

from app.models.health import Alert, DailyScore, MetricType, NormalizedMetric


def _aggregate_metric_rows(rows: list[tuple[MetricType, date, float, str]]) -> list[dict]:
    return [
        {
            "metric_type": metric_type,
            "metric_date": metric_date,
            "value": float(value),
            "unit": unit,
        }
        for metric_type, metric_date, value, unit in rows
    ]


def get_today_dashboard(db: Session, user_id: UUID, target_date: date) -> tuple[DailyScore | None, list[dict], list[Alert], str]:
    score = db.scalar(select(DailyScore).where(DailyScore.user_id == user_id, DailyScore.score_date == target_date))
    metric_rows = []
    for metric_type in MetricType:
        aggregate = func.avg(NormalizedMetric.value)
        if metric_type in {MetricType.steps, MetricType.calories, MetricType.sleep_duration}:
            aggregate = func.sum(NormalizedMetric.value)
        row = db.execute(
            select(
                NormalizedMetric.metric_type,
                NormalizedMetric.metric_date,
                aggregate,
                func.min(NormalizedMetric.unit),
            )
            .where(
                NormalizedMetric.user_id == user_id,
                NormalizedMetric.metric_type == metric_type,
                NormalizedMetric.metric_date == target_date,
            )
            .group_by(NormalizedMetric.metric_type, NormalizedMetric.metric_date)
        ).first()
        if row is not None:
            metric_rows.append(row)
    metrics = _aggregate_metric_rows(metric_rows)
    alerts = db.scalars(
        select(Alert).where(Alert.user_id == user_id, Alert.alert_date == target_date).order_by(desc(Alert.created_at))
    ).all()
    insight = (
        "No data synced for today yet. Once providers send events, the dashboard will surface wellness trends and recovery signals."
        if score is None
        else score.summary
    )
    return score, metrics, alerts, insight


def get_metric_trend(db: Session, user_id: UUID, metric_type: MetricType, days: int) -> list[dict]:
    start_date = date.today() - timedelta(days=days - 1)
    aggregate = func.avg(NormalizedMetric.value)
    if metric_type in {MetricType.steps, MetricType.calories, MetricType.sleep_duration}:
        aggregate = func.sum(NormalizedMetric.value)
    rows = db.execute(
        select(
            NormalizedMetric.metric_type,
            NormalizedMetric.metric_date,
            aggregate,
            func.min(NormalizedMetric.unit),
        )
        .where(
            NormalizedMetric.user_id == user_id,
            NormalizedMetric.metric_type == metric_type,
            NormalizedMetric.metric_date >= start_date,
        )
        .group_by(NormalizedMetric.metric_type, NormalizedMetric.metric_date)
        .order_by(NormalizedMetric.metric_date.asc())
    ).all()
    return _aggregate_metric_rows(rows)


def get_alerts(db: Session, user_id: UUID, active_only: bool, limit: int) -> list[Alert]:
    stmt = select(Alert).where(Alert.user_id == user_id)
    if active_only:
        stmt = stmt.where(Alert.resolved_at.is_(None))
    stmt = stmt.order_by(Alert.alert_date.desc(), Alert.created_at.desc()).limit(limit)
    return db.scalars(stmt).all()
