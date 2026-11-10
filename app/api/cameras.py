import shutil
import uuid
from datetime import date
from pathlib import Path

import cv2
from fastapi import APIRouter, Depends, File, Form, HTTPException, Response, UploadFile, status
from fastapi.responses import FileResponse
from sqlalchemy import func, or_
from sqlalchemy.orm import Session

from app.core.config import BASE_DIR, resolve_path, settings
from app.core.dates import day_end_utc, day_start_utc, today
from app.core.database import get_db
from app.models.camera import Camera
from app.models.detection_log import DetectionLog
from app.models.environment import Location
from app.schemas.camera import CameraCreate, CameraOut, CameraSummary
from app.services.camera_manager import camera_manager

router = APIRouter()

VIDEO_EXTENSIONS = {".mp4", ".avi", ".mkv"}


def to_out(camera: Camera) -> CameraOut:
    live = camera_manager.status().get(str(camera.id), {})
    return CameraOut(
        id=camera.id,
        name=camera.name,
        location_id=camera.location_id,
        location_name=camera.location.name if camera.location is not None else None,
        source_type=camera.source_type or "cctv",
        stream_url=camera.stream_url,
        status=camera.status,
        is_live=bool(live.get("connected") and live.get("running")),
        target_fps=camera.target_fps,
        created_at=camera.created_at,
        preview_url=f"/pipeline/cameras/{camera.id}/preview.jpg",
        video_url=f"/cameras/{camera.id}/video" if camera.source_type == "upload" else None,
    )


def _get_camera(db: Session, camera_id: uuid.UUID) -> Camera:
    camera = db.get(Camera, camera_id)
    if camera is None:
        raise HTTPException(status_code=404, detail="Kamera tidak ditemukan")
    return camera


def _ensure_location(db: Session, location_id: uuid.UUID) -> None:
    if db.get(Location, location_id) is None:
        raise HTTPException(status_code=404, detail="Lokasi tidak ditemukan")


@router.get("", response_model=list[CameraOut])
def list_cameras(search: str | None = None, location_id: uuid.UUID | None = None,
                 db: Session = Depends(get_db)):
    """Daftar kamera. `search` mencocokkan nama kamera atau nama lokasi."""
    q = db.query(Camera).outerjoin(Location, Location.id == Camera.location_id)
    if location_id:
        q = q.filter(Camera.location_id == location_id)
    if search:
        pattern = f"%{search.strip()}%"
        q = q.filter(or_(Camera.name.ilike(pattern), Location.name.ilike(pattern)))
    return [to_out(c) for c in q.order_by(Camera.name).all()]


@router.post("", response_model=CameraOut, status_code=status.HTTP_201_CREATED)
def create_camera(payload: CameraCreate, db: Session = Depends(get_db)):
    """Tambah CCTV / IP camera (rtsp://, http://) atau webcam ("0"). Langsung mulai dianalisis."""
    _ensure_location(db, payload.location_id)
    camera = Camera(name=payload.name, location_id=payload.location_id, stream_url=payload.stream_url,
                    source_type="cctv", status="active")
    db.add(camera)
    db.commit()
    db.refresh(camera)
    camera_manager.start_from_record(camera)
    return to_out(camera)


@router.post("/upload", response_model=CameraOut, status_code=status.HTTP_201_CREATED)
def upload_video(name: str = Form(..., min_length=1, max_length=50), location_id: uuid.UUID = Form(...),
                 file: UploadFile = File(...), db: Session = Depends(get_db)):
    """Upload video rekaman (MP4/AVI/MKV). Video dianalisis sekali dari awal sampai akhir
    dengan kecepatan aslinya; setelah selesai status kamera menjadi "done"."""
    _ensure_location(db, location_id)
    ext = Path(file.filename or "").suffix.lower()
    if ext not in VIDEO_EXTENSIONS:
        raise HTTPException(status_code=400, detail="Format video harus MP4, AVI, atau MKV")

    camera_id = uuid.uuid4()
    dest = resolve_path(settings.upload_dir) / f"{camera_id}{ext}"
    dest.parent.mkdir(parents=True, exist_ok=True)
    with dest.open("wb") as out:
        shutil.copyfileobj(file.file, out, length=1024 * 1024)

    cap = cv2.VideoCapture(str(dest))
    readable = cap.isOpened() and cap.read()[0]
    cap.release()
    if not readable:
        dest.unlink(missing_ok=True)
        raise HTTPException(status_code=400, detail="File video tidak bisa dibaca")

    try:
        stored = dest.relative_to(BASE_DIR).as_posix()
    except ValueError:
        stored = dest.as_posix()
    camera = Camera(id=camera_id, name=name.strip(), location_id=location_id, stream_url=stored,
                    source_type="upload", status="active")
    db.add(camera)
    db.commit()
    db.refresh(camera)
    camera_manager.start_from_record(camera)
    return to_out(camera)


@router.get("/status/live")
def live_status():
    """Kamera mana saja yang sedang jalan & terhubung (real-time, bukan dari DB)."""
    return camera_manager.status()


@router.get("/{camera_id}", response_model=CameraOut)
def get_camera(camera_id: uuid.UUID, db: Session = Depends(get_db)):
    return to_out(_get_camera(db, camera_id))


@router.delete("/{camera_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_camera(camera_id: uuid.UUID, db: Session = Depends(get_db)):
    """Hapus kamera beserta log, foto pelanggaran, dan file video upload-nya."""
    camera = _get_camera(db, camera_id)
    camera_manager.stop_camera(str(camera.id), timeout=3)
    upload_path = resolve_path(camera.stream_url) if camera.source_type == "upload" else None
    db.query(DetectionLog).filter(DetectionLog.camera_id == camera.id).delete(synchronize_session=False)
    db.delete(camera)
    db.commit()
    shutil.rmtree(resolve_path(settings.pipeline_snapshot_dir) / str(camera_id), ignore_errors=True)
    if upload_path is not None:
        try:
            upload_path.unlink(missing_ok=True)
        except OSError:   # mis. di Windows file masih dibuka thread kamera; data DB sudah terhapus
            pass
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/{camera_id}/video")
def get_video(camera_id: uuid.UUID, db: Session = Depends(get_db)):
    """File video asli (khusus kamera upload). Mendukung seek di <video>."""
    camera = _get_camera(db, camera_id)
    if camera.source_type != "upload":
        raise HTTPException(status_code=404, detail="Kamera ini bukan video upload")
    path = resolve_path(camera.stream_url)
    if not path.is_file():
        raise HTTPException(status_code=404, detail="File video tidak ditemukan")
    media = {".mp4": "video/mp4", ".mkv": "video/x-matroska", ".avi": "video/x-msvideo"}.get(path.suffix.lower())
    return FileResponse(path, media_type=media or "application/octet-stream")


@router.get("/{camera_id}/summary", response_model=CameraSummary)
def get_summary(camera_id: uuid.UUID, date: date | None = None, db: Session = Depends(get_db)):
    """Rangkuman Analisis satu kamera untuk satu hari (default: hari ini, waktu lokal)."""
    _get_camera(db, camera_id)
    day = date or today()
    rows = (db.query(DetectionLog.is_violation, func.count(DetectionLog.id))
            .filter(DetectionLog.camera_id == camera_id,
                    DetectionLog.detected_at >= day_start_utc(day),
                    DetectionLog.detected_at < day_end_utc(day))
            .group_by(DetectionLog.is_violation).all())
    counts = {bool(is_violation): n for is_violation, n in rows}
    violations, compliant = counts.get(True, 0), counts.get(False, 0)
    total = violations + compliant
    return CameraSummary(camera_id=camera_id, date=day, total=total, compliant=compliant,
                         violations=violations, violation_rate=round(violations / total, 4) if total else 0.0)


@router.post("/{camera_id}/start")
def start_camera(camera_id: uuid.UUID, db: Session = Depends(get_db)):
    """Jalankan lagi kamera (untuk video upload: analisis diulang dari awal)."""
    camera = _get_camera(db, camera_id)
    camera.status = "active"
    db.commit()
    camera_manager.start_from_record(camera)
    return {"message": f"Camera {camera_id} started"}


@router.post("/{camera_id}/stop")
def stop_camera(camera_id: uuid.UUID, db: Session = Depends(get_db)):
    camera = _get_camera(db, camera_id)
    camera.status = "inactive"
    db.commit()
    camera_manager.stop_camera(str(camera_id))
    return {"message": f"Camera {camera_id} stopped"}
