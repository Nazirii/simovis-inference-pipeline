"""Dependency auth yang dipakai router.

Token dikirim lewat header `Authorization: Bearer <token>`. Untuk URL gambar/video
yang dipasang langsung di <img>/<video> (tidak bisa kirim header), token boleh
lewat query `?access_token=<token>`.
"""
import uuid

from fastapi import Depends, HTTPException, Query, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.security import decode_access_token
from app.models.user import User

_bearer = HTTPBearer(auto_error=False)


def _unauthorized(detail: str) -> HTTPException:
    return HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=detail,
                         headers={"WWW-Authenticate": "Bearer"})


def get_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer),
    access_token: str | None = Query(default=None, include_in_schema=False),
    db: Session = Depends(get_db),
) -> User:
    token = credentials.credentials if credentials else access_token
    if not token:
        raise _unauthorized("Belum login")
    user_id = decode_access_token(token)
    if user_id is None:
        raise _unauthorized("Token tidak valid atau sudah kedaluwarsa")
    try:
        user = db.get(User, uuid.UUID(user_id))
    except ValueError:
        user = None
    if user is None or user.status != "active":
        raise _unauthorized("Akun tidak ditemukan atau tidak aktif")
    return user


def require_super_admin(user: User = Depends(get_current_user)) -> User:
    if user.role != "super_admin":
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Hanya Super Admin yang boleh")
    return user
