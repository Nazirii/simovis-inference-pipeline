import uuid
from datetime import date, datetime
from typing import Annotated

from pydantic import BaseModel, StringConstraints


class CameraCreate(BaseModel):
    """Tambah kamera CCTV / IP camera / webcam."""
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=50)]
    location_id: uuid.UUID
    stream_url: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]


class CameraOut(BaseModel):
    id: uuid.UUID
    name: str
    location_id: uuid.UUID | None
    location_name: str | None
    source_type: str              # "cctv" | "upload"
    stream_url: str
    status: str                   # "active" | "inactive" | "done"
    is_live: bool                 # sedang terhubung & berjalan (real-time)
    target_fps: int
    created_at: datetime | None
    preview_url: str              # gambar terbaru + kotak deteksi
    video_url: str | None         # file asli, hanya untuk source_type "upload"


class CameraSummary(BaseModel):
    camera_id: uuid.UUID
    date: date
    total: int                    # semua event tercatat hari itu
    compliant: int                # event patuh
    violations: int               # event pelanggaran
    violation_rate: float         # violations / total (0..1)
