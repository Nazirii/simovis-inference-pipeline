"""Manajemen User. Semua endpoint di sini hanya untuk Super Admin (diatur di main.py)."""
import uuid

from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy import func, or_
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.core.database import get_db
from app.core.security import hash_password
from app.models.user import User
from app.schemas.user import UserCreate, UserOut, UserUpdate

router = APIRouter()


def _get_user(db: Session, user_id: uuid.UUID) -> User:
    user = db.get(User, user_id)
    if user is None:
        raise HTTPException(status_code=404, detail="User tidak ditemukan")
    return user


def _ensure_username_free(db: Session, username: str, exclude_id: uuid.UUID | None = None):
    q = db.query(User).filter(func.lower(User.username) == username.lower())
    if exclude_id is not None:
        q = q.filter(User.id != exclude_id)
    if q.first() is not None:
        raise HTTPException(status_code=409, detail=f"Username '{username}' sudah dipakai")


@router.get("", response_model=list[UserOut])
def list_users(search: str | None = None, db: Session = Depends(get_db)):
    q = db.query(User)
    if search:
        pattern = f"%{search.strip()}%"
        q = q.filter(or_(User.name.ilike(pattern), User.username.ilike(pattern)))
    return q.order_by(User.name).all()


@router.post("", response_model=UserOut, status_code=status.HTTP_201_CREATED)
def create_user(payload: UserCreate, db: Session = Depends(get_db)):
    _ensure_username_free(db, payload.username)
    user = User(name=payload.name, username=payload.username, role=payload.role,
                password_hash=hash_password(payload.password))
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


@router.put("/{user_id}", response_model=UserOut)
def update_user(user_id: uuid.UUID, payload: UserUpdate, db: Session = Depends(get_db),
                current: User = Depends(get_current_user)):
    user = _get_user(db, user_id)
    if payload.username is not None and payload.username != user.username:
        _ensure_username_free(db, payload.username, exclude_id=user.id)
        user.username = payload.username
    if payload.role is not None and payload.role != user.role:
        if user.id == current.id:
            raise HTTPException(status_code=400, detail="Tidak bisa mengubah peran akun sendiri")
        user.role = payload.role
    if payload.name is not None:
        user.name = payload.name
    if payload.password is not None:
        user.password_hash = hash_password(payload.password)
    db.commit()
    db.refresh(user)
    return user


@router.delete("/{user_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_user(user_id: uuid.UUID, db: Session = Depends(get_db), current: User = Depends(get_current_user)):
    user = _get_user(db, user_id)
    if user.id == current.id:
        raise HTTPException(status_code=400, detail="Tidak bisa menghapus akun sendiri")
    db.delete(user)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
