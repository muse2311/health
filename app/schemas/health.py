from datetime import date, datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from app.models.health import AlertSeverity, MetricType


class SyncEventPayload(BaseModel):
    source_event_id: str | None = None
    event_type: str | None = None
    timestamp: datetime | None = None
    payload: dict = Field(default_factory=dict)


class SyncRequest(BaseModel):
    user_id: UUID
    user_timezone: str = "UTC"
    external_user_id: str | None = None
    scopes: list[str] = Field(default_factory=list)
    metadata: dict = Field(default_factory=dict)
    events: list[SyncEventPayload]


class SyncResponse(BaseModel):
    ingested_events: int
    normalized_metrics: int
    daily_score: float | None
    alerts_generated: int
    message: str


class MetricPoint(BaseModel):
    metric_type: MetricType
    metric_date: date
    value: float
    unit: str

    model_config = ConfigDict(from_attributes=True)


class DailyScoreOut(BaseModel):
    score_date: date
    recovery_score: float
    status: str
    summary: str
    inputs_json: dict

    model_config = ConfigDict(from_attributes=True)


class AlertOut(BaseModel):
    id: UUID
    alert_date: date
    metric_type: MetricType | None
    severity: AlertSeverity
    title: str
    message: str
    alert_kind: str
    payload: dict
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)


class DashboardTodayResponse(BaseModel):
    user_id: UUID
    today: date
    score: DailyScoreOut | None
    metrics: list[MetricPoint]
    alerts: list[AlertOut]
    insight: str


class TrendResponse(BaseModel):
    user_id: UUID
    metric_type: MetricType
    days: int
    points: list[MetricPoint]
