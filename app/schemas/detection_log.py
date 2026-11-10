import uuid
from datetime import datetime
from pydantic import BaseModel, ConfigDict


class DetectionLogOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    number: int | None = None
    camera_id: uuid.UUID
    model_id: uuid.UUID
    apd_class_id: uuid.UUID
    violation_type: str
    label: str | None = None
    is_violation: bool = True
    confidence: float
    image_url: str | None
    detected_at: datetime
