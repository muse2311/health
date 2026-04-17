import uuid
from datetime import date, datetime
from enum import Enum

from sqlalchemy import Date, DateTime, Enum as SqlEnum, Float, ForeignKey, Index, String, Text, UniqueConstraint, func
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base


class Provider(str, Enum):
    apple_health = "apple_health"
    healthkit = "healthkit"
    android_health_connect = "android_health_connect"
    google_health = "google_health"
    withings = "withings"


class ConnectionStatus(str, Enum):
    active = "active"
    inactive = "inactive"
    error = "error"


class MetricType(str, Enum):
    steps = "steps"
    calories = "calories"
    resting_heart_rate = "resting_heart_rate"
    heart_rate = "heart_rate"
    sleep_duration = "sleep_duration"
    hrv = "hrv"
    spo2 = "spo2"
    weight = "weight"


class AlertSeverity(str, Enum):
    info = "info"
    warning = "warning"
    high = "high"


provider_enum = SqlEnum(Provider, name="provider_enum")
connection_status_enum = SqlEnum(ConnectionStatus, name="connection_status_enum")
metric_type_enum = SqlEnum(MetricType, name="metric_type_enum")
alert_severity_enum = SqlEnum(AlertSeverity, name="alert_severity_enum")


class User(Base):
    __tablename__ = "users"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    email: Mapped[str | None] = mapped_column(String(255), unique=True, nullable=True)
    display_name: Mapped[str] = mapped_column(String(255), default="Wellness User")
    timezone: Mapped[str] = mapped_column(String(64), default="UTC")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )

    device_connections: Mapped[list["DeviceConnection"]] = relationship(back_populates="user", cascade="all, delete-orphan")
    raw_events: Mapped[list["RawEvent"]] = relationship(back_populates="user", cascade="all, delete-orphan")
    normalized_metrics: Mapped[list["NormalizedMetric"]] = relationship(
        back_populates="user", cascade="all, delete-orphan"
    )
    daily_scores: Mapped[list["DailyScore"]] = relationship(back_populates="user", cascade="all, delete-orphan")
    alerts: Mapped[list["Alert"]] = relationship(back_populates="user", cascade="all, delete-orphan")


class DeviceConnection(Base):
    __tablename__ = "device_connections"
    __table_args__ = (UniqueConstraint("user_id", "provider", name="uq_user_provider_connection"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    provider: Mapped[Provider] = mapped_column(provider_enum, nullable=False)
    status: Mapped[ConnectionStatus] = mapped_column(connection_status_enum, default=ConnectionStatus.active, nullable=False)
    external_user_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    access_token_hint: Mapped[str | None] = mapped_column(String(255), nullable=True)
    refresh_token_hint: Mapped[str | None] = mapped_column(String(255), nullable=True)
    scopes: Mapped[dict] = mapped_column(JSONB, default=dict, nullable=False)
    metadata_json: Mapped[dict] = mapped_column(JSONB, default=dict, nullable=False)
    last_synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )

    user: Mapped["User"] = relationship(back_populates="device_connections")


class RawEvent(Base):
    __tablename__ = "raw_events"
    __table_args__ = (
        UniqueConstraint("user_id", "provider", "source_event_id", name="uq_raw_user_provider_source_event"),
        Index("ix_raw_events_user_provider_timestamp", "user_id", "provider", "event_timestamp"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    provider: Mapped[Provider] = mapped_column(provider_enum, nullable=False)
    source_event_id: Mapped[str] = mapped_column(String(255), nullable=False)
    event_type: Mapped[str] = mapped_column(String(128), default="raw_measurement")
    event_timestamp: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    payload: Mapped[dict] = mapped_column(JSONB, nullable=False)
    ingested_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)

    user: Mapped["User"] = relationship(back_populates="raw_events")


class NormalizedMetric(Base):
    __tablename__ = "normalized_metrics"
    __table_args__ = (
        Index("ix_normalized_metrics_user_metric_date", "user_id", "metric_type", "metric_date"),
        UniqueConstraint(
            "user_id",
            "provider",
            "metric_type",
            "metric_date",
            "source_event_id",
            name="uq_normalized_metric_source",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    provider: Mapped[Provider] = mapped_column(provider_enum, nullable=False)
    metric_type: Mapped[MetricType] = mapped_column(metric_type_enum, nullable=False)
    metric_date: Mapped[date] = mapped_column(Date, nullable=False)
    recorded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    value: Mapped[float] = mapped_column(Float, nullable=False)
    unit: Mapped[str] = mapped_column(String(64), nullable=False)
    source_event_id: Mapped[str] = mapped_column(String(255), nullable=False)
    extra_json: Mapped[dict] = mapped_column(JSONB, default=dict, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)

    user: Mapped["User"] = relationship(back_populates="normalized_metrics")


class DailyScore(Base):
    __tablename__ = "daily_scores"
    __table_args__ = (UniqueConstraint("user_id", "score_date", name="uq_daily_score_user_date"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    score_date: Mapped[date] = mapped_column(Date, nullable=False)
    recovery_score: Mapped[float] = mapped_column(Float, nullable=False)
    status: Mapped[str] = mapped_column(String(64), nullable=False)
    inputs_json: Mapped[dict] = mapped_column(JSONB, default=dict, nullable=False)
    summary: Mapped[str] = mapped_column(Text, nullable=False)
    computed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)

    user: Mapped["User"] = relationship(back_populates="daily_scores")


class Alert(Base):
    __tablename__ = "alerts"
    __table_args__ = (Index("ix_alerts_user_alert_date", "user_id", "alert_date"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    alert_date: Mapped[date] = mapped_column(Date, nullable=False)
    metric_type: Mapped[MetricType | None] = mapped_column(metric_type_enum, nullable=True)
    severity: Mapped[AlertSeverity] = mapped_column(alert_severity_enum, nullable=False)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    message: Mapped[str] = mapped_column(Text, nullable=False)
    alert_kind: Mapped[str] = mapped_column(String(128), nullable=False)
    payload: Mapped[dict] = mapped_column(JSONB, default=dict, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    user: Mapped["User"] = relationship(back_populates="alerts")
