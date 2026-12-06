"""Business configuration, operating hours, and service catalog endpoints."""

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.config import Settings, get_settings
from app.database import get_db
from app.models.business import Business, BusinessHour, Service
from app.schemas.business import BusinessHourOut, BusinessHourUpdate, BusinessOut, ServiceCreate, ServiceOut
from app.security import require_admin_access
from app.services.booking import DAY_NAMES

router = APIRouter(prefix="/api/v1/businesses", tags=["Businesses"])


def _load_business(db: Session, slug: str) -> Business:
    business = db.scalar(
        select(Business)
        .options(selectinload(Business.hours), selectinload(Business.services))
        .where(Business.slug == slug.strip().lower())
    )
    if business is None:
        raise HTTPException(status_code=404, detail=f"Business '{slug}' not found.")
    return business


@router.get("", response_model=list[BusinessOut])
def list_businesses(db: Session = Depends(get_db)) -> list[BusinessOut]:
    """List configured businesses and their services."""
    businesses = list(
        db.scalars(select(Business).options(selectinload(Business.services)).order_by(Business.id))
    )
    return [BusinessOut.model_validate(b) for b in businesses]


@router.get("/{slug}", response_model=BusinessOut)
def get_business(slug: str, db: Session = Depends(get_db)) -> BusinessOut:
    """Get a business profile and active service catalog."""
    return BusinessOut.model_validate(_load_business(db, slug))


@router.get("/{slug}/hours", response_model=list[BusinessHourOut])
def get_business_hours(slug: str, db: Session = Depends(get_db)) -> list[BusinessHourOut]:
    """Get weekly operating hours for a business."""
    business = _load_business(db, slug)
    return [
        BusinessHourOut(
            day_of_week=h.day_of_week,
            day_name=DAY_NAMES[h.day_of_week],
            is_closed=h.is_closed,
            open_time=h.open_time,
            close_time=h.close_time,
            break_start=h.break_start,
            break_end=h.break_end,
        )
        for h in sorted(business.hours, key=lambda x: x.day_of_week)
    ]


@router.put("/{slug}/hours", response_model=list[BusinessHourOut], dependencies=[Depends(require_admin_access)])
def update_business_hours(
    slug: str,
    updates: list[BusinessHourUpdate],
    db: Session = Depends(get_db),
) -> list[BusinessHourOut]:
    """Update operating hours for one or more days of the week."""
    business = _load_business(db, slug)
    existing_by_day = {h.day_of_week: h for h in business.hours}
    for upd in updates:
        if not upd.is_closed and (upd.open_time is None or upd.close_time is None or upd.open_time >= upd.close_time):
            raise HTTPException(
                status_code=422,
                detail=f"Invalid hours for day {DAY_NAMES[upd.day_of_week]}: open_time must precede close_time.",
            )
        row = existing_by_day.get(upd.day_of_week)
        if row is None:
            row = BusinessHour(business_id=business.id, day_of_week=upd.day_of_week)
            db.add(row)
        row.is_closed = upd.is_closed
        row.open_time = None if upd.is_closed else upd.open_time
        row.close_time = None if upd.is_closed else upd.close_time
        row.break_start = None if upd.is_closed else upd.break_start
        row.break_end = None if upd.is_closed else upd.break_end
    db.commit()
    return get_business_hours(slug, db)


@router.post("/{slug}/services", response_model=ServiceOut, dependencies=[Depends(require_admin_access)])
def upsert_service(
    slug: str,
    payload: ServiceCreate,
    db: Session = Depends(get_db),
    _settings: Settings = Depends(get_settings),
) -> ServiceOut:
    """Create or update a bookable service for a business."""
    business = _load_business(db, slug)
    code = payload.code.strip().lower()
    service = db.scalar(
        select(Service).where(Service.business_id == business.id, Service.code == code)
    )
    if service is None:
        service = Service(
            business_id=business.id,
            code=code,
            name=payload.name.strip(),
            description=payload.description.strip(),
            duration_minutes=payload.duration_minutes,
            buffer_minutes=payload.buffer_minutes,
            price_display=payload.price_display,
            is_active=payload.is_active,
        )
        db.add(service)
    else:
        service.name = payload.name.strip()
        service.description = payload.description.strip()
        service.duration_minutes = payload.duration_minutes
        service.buffer_minutes = payload.buffer_minutes
        service.price_display = payload.price_display
        service.is_active = payload.is_active
    db.commit()
    db.refresh(service)
    return ServiceOut.model_validate(service)
