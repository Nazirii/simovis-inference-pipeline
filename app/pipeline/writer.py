"""EventWriter: 1 thread yang menyimpan snapshot dan menulis detection_logs.

Dipisah dari thread inference supaya I/O (tulis file, DB lambat/mati) tidak
menahan inference. Antrean dibatasi; kalau penuh event dibuang dan dihitung.
"""
from __future__ import annotations

import logging
import queue
import re
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

import cv2
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.core.config import BASE_DIR
from app.models.ai_model import AIModel, ApdClass
from app.models.detection_log import DetectionLog
from app.pipeline.engine import annotate
from app.pipeline.types import FrameResult, MappingOutput, ModelRef, ViolationEvent

log = logging.getLogger(__name__)

_STOP = object()


class EventWriter(threading.Thread):
    def __init__(self, snapshot_dir: Path, session_factory: Callable[[], Session] | None = None,
                 max_queue: int = 64):
        super().__init__(daemon=True, name="pipeline-event-writer")
        if session_factory is None:
            from app.core.database import SessionLocal
            session_factory = SessionLocal
        self.snapshot_dir = Path(snapshot_dir)
        self.session_factory = session_factory
        self._queue: queue.Queue = queue.Queue(maxsize=max_queue)
        self._model_ids: dict[tuple[str, str], uuid.UUID] = {}
        self._apd_class_ids: dict[str, uuid.UUID] = {}
        self.written = 0
        self.dropped = 0
        self.errors = 0
        self.last_error: str | None = None

    # ------------------------------------------------------------------ #
    def submit(self, event: ViolationEvent) -> bool:
        try:
            self._queue.put_nowait(event)
            return True
        except queue.Full:
            self.dropped += 1
            log.warning("antrean event penuh, event %s kamera %s dibuang", event.violation_type, event.camera_id)
            return False

    def stop(self, timeout: float = 10.0) -> None:
        """Proses sisa antrean dulu, lalu berhenti."""
        if not self.is_alive():
            return
        try:
            self._queue.put(_STOP, timeout=timeout)
        except queue.Full:
            pass
        self.join(timeout)

    def run(self) -> None:
        while True:
            item = self._queue.get()
            if item is _STOP:
                break
            try:
                self.handle(item)
                self.written += 1
            except Exception as exc:  # jangan sampai thread mati karena satu event
                self.errors += 1
                self.last_error = f"{type(exc).__name__}: {exc}"
                self._model_ids.clear()
                self._apd_class_ids.clear()
                log.exception("gagal mencatat event %s kamera %s", item.violation_type, item.camera_id)

    # ------------------------------------------------------------------ #
    def handle(self, event: ViolationEvent) -> None:
        image_url = self.save_snapshot(event) if event.save_snapshot and event.is_violation else None
        if not event.log_to_db:
            return
        with self.session_factory() as db:
            db.add(DetectionLog(
                camera_id=uuid.UUID(str(event.camera_id)),
                model_id=self._model_id(db, event.model),
                apd_class_id=self._apd_class_id(db, event.apd_class),
                violation_type=event.violation_type,
                label=event.label,
                is_violation=bool(event.is_violation),
                confidence=float(event.confidence),
                image_url=image_url,
                detected_at=datetime.fromtimestamp(event.timestamp, tz=timezone.utc),
            ))
            db.commit()

    def save_snapshot(self, event: ViolationEvent) -> str:
        status = next((s.condition for s in event.subjects if s.is_violation), event.violation_type)
        result = FrameResult(
            source_id=event.camera_id,
            timestamp=event.timestamp,
            frame=event.frame,
            mapping=MappingOutput(subjects=event.subjects, unmapped=[], status=status),
            inference_ms=0.0,
        )
        folder = self.snapshot_dir / str(event.camera_id)
        folder.mkdir(parents=True, exist_ok=True)
        stamp = datetime.fromtimestamp(event.timestamp).strftime("%Y%m%d_%H%M%S_%f")
        kind = re.sub(r"[^A-Za-z0-9_-]+", "_", event.violation_type).strip("_") or "event"  # "NO-Safety Vest" -> "NO-Safety_Vest"
        path = folder / f"{stamp}_{kind}.jpg"
        if not cv2.imwrite(str(path), annotate(result)):
            raise OSError(f"gagal menulis snapshot {path}")
        try:
            return path.relative_to(BASE_DIR).as_posix()
        except ValueError:
            return path.as_posix()

    def status(self) -> dict:
        return {
            "alive": self.is_alive(),
            "queued": self._queue.qsize(),
            "written": self.written,
            "dropped": self.dropped,
            "errors": self.errors,
            "last_error": self.last_error,
        }

    # ------------------------------------------------------------------ #
    def _model_id(self, db: Session, ref: ModelRef) -> uuid.UUID:
        """Baris ai_models untuk model yang sedang dipakai (dibuat kalau belum ada)."""
        key = (ref.name, ref.version)
        if key in self._model_ids:
            return self._model_ids[key]
        row = db.query(AIModel).filter(AIModel.name == ref.name, AIModel.version == ref.version).first()
        if row is None:
            row = AIModel(name=ref.name, version=ref.version, weights_path=ref.weights_path, is_active=True)
            db.add(row)
            db.flush()
            log.info("ai_models: mendaftarkan model %s %s", ref.name, ref.version)
        elif row.weights_path != ref.weights_path:
            row.weights_path = ref.weights_path
        self._model_ids[key] = row.id
        return row.id

    def _apd_class_id(self, db: Session, name: str) -> uuid.UUID:
        """Baris apd_classes sesuai nama di mapping (dibuat kalau belum ada)."""
        key = name.strip().lower()
        if key in self._apd_class_ids:
            return self._apd_class_ids[key]
        row = db.query(ApdClass).filter(func.lower(ApdClass.name) == key).first()
        if row is None:
            row = ApdClass(name=name.strip(), description="dibuat otomatis oleh pipeline inference")
            db.add(row)
            db.flush()
            log.info("apd_classes: menambahkan '%s'", name)
        self._apd_class_ids[key] = row.id
        return row.id
