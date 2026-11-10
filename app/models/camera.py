import uuid
from sqlalchemy import Column, String, Integer, ForeignKey, DateTime
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import relationship
from sqlalchemy.sql import func

from app.core.database import Base


class Camera(Base):
    __tablename__ = "cameras"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    location_id = Column(UUID(as_uuid=True), ForeignKey("locations.id"), nullable=True)
    # opsional: model dipilih dari lokasi kamera (configs/profiles/*.yaml), bukan dari environment
    environment_id = Column(UUID(as_uuid=True), ForeignKey("environments.id"), nullable=True)

    name = Column(String, nullable=False)              # misal: "CAM-01"
    source_type = Column(String, default="cctv")        # cctv | upload
    stream_url = Column(String, nullable=False)         # rtsp://, http://, "0" (webcam), atau path file upload
    status = Column(String, default="inactive")         # active | inactive | done (upload selesai dianalisis)
    target_fps = Column(Integer, default=5)
    created_at = Column(DateTime(timezone=True), server_default=func.now())

    location = relationship("Location", back_populates="cameras")
    environment = relationship("Environment", back_populates="cameras")
    detection_logs = relationship("DetectionLog", back_populates="camera")
