import uuid
from sqlalchemy import Boolean, Column, String, Float, ForeignKey, DateTime, Integer, Sequence
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import relationship
from sqlalchemy.sql import func

from app.core.database import Base


class DetectionLog(Base):
    __tablename__ = "detection_logs"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    # nomor urut untuk tampilan, mis. #903 (sequence Postgres; kosong di SQLite untuk test)
    number = Column(Integer, Sequence("detection_logs_number_seq"), unique=True, nullable=True)
    camera_id = Column(UUID(as_uuid=True), ForeignKey("cameras.id"), nullable=False)
    model_id = Column(UUID(as_uuid=True), ForeignKey("ai_models.id"), nullable=False)
    apd_class_id = Column(UUID(as_uuid=True), ForeignKey("apd_classes.id"), nullable=False)

    violation_type = Column(String, nullable=False)   # kode jenis event, misal: "NO_HARDHAT"
    label = Column(String, nullable=True)             # teks tampilan, misal: "Tanpa Helm"
    is_violation = Column(Boolean, nullable=False, default=True)   # false = event patuh
    confidence = Column(Float, nullable=False)
    image_url = Column(String, nullable=True)          # path snapshot (lokal)
    detected_at = Column(DateTime(timezone=True), server_default=func.now())

    camera = relationship("Camera", back_populates="detection_logs")
    model = relationship("AIModel")
    apd_class = relationship("ApdClass")
