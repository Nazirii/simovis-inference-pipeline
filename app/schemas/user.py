import uuid
from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

Role = Literal["super_admin", "admin"]
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
Username = Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=50,
                                            pattern=r"^[A-Za-z0-9_.]+$")]
Password = Annotated[str, Field(min_length=6, max_length=72)]


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    username: str
    role: str
    created_at: datetime | None = None


class UserCreate(BaseModel):
    name: Name
    username: Username
    role: Role = "admin"
    password: Password


class UserUpdate(BaseModel):
    """Semua field opsional; yang tidak dikirim tidak diubah."""
    name: Name | None = None
    username: Username | None = None
    role: Role | None = None
    password: Password | None = None


class LoginRequest(BaseModel):
    username: str
    password: str


class TokenOut(BaseModel):
    access_token: str
    token_type: str = "bearer"
    user: UserOut
