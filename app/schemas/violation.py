import uuid
from datetime import datetime

from pydantic import BaseModel


class ViolationOut(BaseModel):
    id: uuid.UUID
    number: int | None            # tampilkan sebagai "#<number>"
    camera_id: uuid.UUID
    camera_name: str
    location_id: uuid.UUID | None
    location_name: str | None
    label: str                    # "Catatan Pelanggaran", mis. "Tanpa Helm"
    violation_type: str           # kode, mis. "NO_HARDHAT"
    confidence: float
    detected_at: datetime
    image_url: str | None         # foto dokumentasi


class ViolationPage(BaseModel):
    items: list[ViolationOut]
    total: int
    page: int
    page_size: int
