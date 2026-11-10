"""Manajemen Lokasi. Model inference dipilih dari nama lokasi kamera (configs/profiles/*.yaml)."""
import uuid

from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.models.camera import Camera
from app.models.environment import Location
from app.schemas.location import LocationIn, LocationOut

router = APIRouter()


def _get_location(db: Session, location_id: uuid.UUID) -> Location:
    location = db.get(Location, location_id)
    if location is None:
        raise HTTPException(status_code=404, detail="Lokasi tidak ditemukan")
    return location


def _ensure_name_free(db: Session, name: str, exclude_id: uuid.UUID | None = None):
    q = db.query(Location).filter(func.lower(Location.name) == name.lower())
    if exclude_id is not None:
        q = q.filter(Location.id != exclude_id)
    if q.first() is not None:
        raise HTTPException(status_code=409, detail=f"Lokasi '{name}' sudah ada")


def _camera_count(db: Session, location_id: uuid.UUID) -> int:
    return db.query(func.count(Camera.id)).filter(Camera.location_id == location_id).scalar() or 0


@router.get("", response_model=list[LocationOut])
def list_locations(search: str | None = None, db: Session = Depends(get_db)):
    q = (db.query(Location, func.count(Camera.id))
         .outerjoin(Camera, Camera.location_id == Location.id)
         .group_by(Location.id))
    if search:
        q = q.filter(Location.name.ilike(f"%{search.strip()}%"))
    return [LocationOut(id=loc.id, name=loc.name, camera_count=count)
            for loc, count in q.order_by(Location.name).all()]


@router.post("", response_model=LocationOut, status_code=status.HTTP_201_CREATED)
def create_location(payload: LocationIn, db: Session = Depends(get_db)):
    _ensure_name_free(db, payload.name)
    location = Location(name=payload.name)
    db.add(location)
    db.commit()
    db.refresh(location)
    return LocationOut(id=location.id, name=location.name, camera_count=0)


@router.put("/{location_id}", response_model=LocationOut)
def update_location(location_id: uuid.UUID, payload: LocationIn, db: Session = Depends(get_db)):
    location = _get_location(db, location_id)
    _ensure_name_free(db, payload.name, exclude_id=location.id)
    location.name = payload.name
    db.commit()
    return LocationOut(id=location.id, name=location.name, camera_count=_camera_count(db, location.id))


@router.delete("/{location_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_location(location_id: uuid.UUID, db: Session = Depends(get_db)):
    location = _get_location(db, location_id)
    count = _camera_count(db, location.id)
    if count:
        raise HTTPException(status_code=409, detail=f"Lokasi masih dipakai {count} kamera. Hapus kameranya dulu.")
    db.delete(location)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
