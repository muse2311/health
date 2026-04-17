from datetime import date
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.models.health import MetricType
from app.schemas.health import AlertOut, DashboardTodayResponse, SyncRequest, SyncResponse, TrendResponse
from app.services.ingestion import resolve_provider, run_sync
from app.services.queries import get_alerts, get_metric_trend, get_today_dashboard

router = APIRouter()


@router.get("/dashboard/today", response_model=DashboardTodayResponse)
def dashboard_today(user_id: UUID = Query(...), db: Session = Depends(get_db)) -> DashboardTodayResponse:
    score, metrics, alerts, insight = get_today_dashboard(db, user_id, date.today())
    return DashboardTodayResponse(
        user_id=user_id,
        today=date.today(),
        score=score,
        metrics=metrics,
        alerts=alerts,
        insight=insight,
    )


@router.get("/metrics/trend", response_model=TrendResponse)
def metrics_trend(
    user_id: UUID = Query(...),
    metric_type: MetricType = Query(...),
    days: int = Query(30, ge=1, le=365),
    db: Session = Depends(get_db),
) -> TrendResponse:
    points = get_metric_trend(db, user_id, metric_type, days)
    return TrendResponse(user_id=user_id, metric_type=metric_type, days=days, points=points)


@router.get("/alerts", response_model=list[AlertOut])
def list_alerts(
    user_id: UUID = Query(...),
    active_only: bool = Query(True),
    limit: int = Query(50, ge=1, le=200),
    db: Session = Depends(get_db),
) -> list[AlertOut]:
    return get_alerts(db, user_id, active_only, limit)


@router.post("/sync/{provider}", response_model=SyncResponse, status_code=status.HTTP_202_ACCEPTED)
def sync_provider(provider: str, request: SyncRequest, db: Session = Depends(get_db)) -> SyncResponse:
    try:
        provider_enum = resolve_provider(provider)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc

    raw_events, normalized, score, alerts = run_sync(db, provider_enum, request)
    return SyncResponse(
        ingested_events=len(raw_events),
        normalized_metrics=len(normalized),
        daily_score=score.recovery_score if score else None,
        alerts_generated=len(alerts),
        message="Sync completed. Insights are wellness-oriented only and are not medical diagnoses.",
    )
