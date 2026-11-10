"""Riwayat Pelanggaran: hanya log dengan is_violation = true."""
import uuid
from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import FileResponse
from sqlalchemy import or_
from sqlalchemy.orm import Session

from app.core.config import resolve_path
from app.core.dates import day_end_utc, day_start_utc
from app.core.database import get_db
from app.models.camera import Camera
from app.models.detection_log import DetectionLog
from app.models.environment import Location
from app.schemas.violation import ViolationOut, ViolationPage

router = APIRouter()


@router.get("", response_model=ViolationPage)
def list_violations(
    search: str | None = Query(default=None, description="cari di nama lokasi, nama kamera, atau jenis pelanggaran"),
    location_id: uuid.UUID | None = None,
    camera_id: uuid.UUID | None = None,
    start_date: date | None = Query(default=None, description="YYYY-MM-DD, termasuk"),
    end_date: date | None = Query(default=None, description="YYYY-MM-DD, termasuk"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    db: Session = Depends(get_db),
):
    q = (db.query(DetectionLog, Camera.name, Location.id, Location.name)
         .join(Camera, Camera.id == DetectionLog.camera_id)
         .outerjoin(Location, Location.id == Camera.location_id)
         .filter(DetectionLog.is_violation.is_(True)))
    if camera_id:
        q = q.filter(DetectionLog.camera_id == camera_id)
    if location_id:
        q = q.filter(Camera.location_id == location_id)
    if start_date:
        q = q.filter(DetectionLog.detected_at >= day_start_utc(start_date))
    if end_date:
        q = q.filter(DetectionLog.detected_at < day_end_utc(end_date))
    if search:
        pattern = f"%{search.strip()}%"
        q = q.filter(or_(Camera.name.ilike(pattern), Location.name.ilike(pattern),
                         DetectionLog.label.ilike(pattern), DetectionLog.violation_type.ilike(pattern)))

    total = q.count()
    rows = (q.order_by(DetectionLog.detected_at.desc())
            .offset((page - 1) * page_size).limit(page_size).all())
    items = [
        ViolationOut(
            id=log.id,
            number=log.number,
            camera_id=log.camera_id,
            camera_name=camera_name,
            location_id=loc_id,
            location_name=loc_name,
            label=log.label or log.violation_type,
            violation_type=log.violation_type,
            confidence=log.confidence,
            detected_at=log.detected_at,
            image_url=f"/violations/{log.id}/image" if log.image_url else None,
        )
        for log, camera_name, loc_id, loc_name in rows
    ]
    return ViolationPage(items=items, total=total, page=page, page_size=page_size)


@router.get("/{log_id}/image")
def get_violation_image(log_id: uuid.UUID, db: Session = Depends(get_db)):
    """Foto dokumentasi pelanggaran (sudah ada kotak deteksinya)."""
    log = db.get(DetectionLog, log_id)
    if log is None or not log.image_url:
        raise HTTPException(status_code=404, detail="Foto tidak ditemukan")
    path = resolve_path(log.image_url)
    if not path.is_file():
        raise HTTPException(status_code=404, detail="File foto tidak ditemukan")
    return FileResponse(path, media_type="image/jpeg")
