"""EventWriter: snapshot + baris detection_logs (pakai SQLite file, tanpa Postgres)."""
from pathlib import Path

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.core.database import Base
from app.models import ai_model, camera, detection_log, environment, user  # noqa: F401
from app.models.ai_model import AIModel, ApdClass
from app.models.detection_log import DetectionLog
from app.pipeline.mapping import build_mapper
from app.pipeline.types import Detection, ModelRef, ViolationEvent
from app.pipeline.writer import EventWriter

from tests.helpers import TWO_CONDITION_MAPPING as BASE, make_frame


@pytest.fixture
def db_factory(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'test.db'}")
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine)
    with factory() as db:
        loc = environment.Location(name="Lab")
        db.add(loc)
        db.flush()
        cam = camera.Camera(name="Gerbang", stream_url="x", location_id=loc.id)
        db.add(cam)
        db.commit()
        cam_id = str(cam.id)
    return factory, cam_id


def make_event(cam_id, t=1_700_000_000.0):
    subjects = build_mapper(BASE).map([Detection(1, "tidak_lengkap", 0.88, (5, 5, 30, 40))]).subjects
    return ViolationEvent(
        camera_id=cam_id, profile="lab", model=ModelRef("apd-lab", "v1", "models/apd_lab.pt"),
        violation_type="APD_TIDAK_LENGKAP", apd_class="Kelengkapan APD", confidence=0.88,
        timestamp=t, frame=make_frame(violation=True, size=(60, 80)), subjects=subjects,
    )


def test_writes_log_snapshot_and_reference_rows(db_factory, tmp_path):
    factory, cam_id = db_factory
    writer = EventWriter(tmp_path / "snap", session_factory=factory)
    writer.start()
    writer.submit(make_event(cam_id, 1_700_000_000.0))
    writer.submit(make_event(cam_id, 1_700_000_010.0))
    writer.stop()                                   # menunggu antrean habis

    assert writer.written == 2 and writer.errors == 0
    with factory() as db:
        logs = db.query(DetectionLog).order_by(DetectionLog.detected_at).all()
        assert len(logs) == 2
        assert logs[0].violation_type == "APD_TIDAK_LENGKAP" and abs(logs[0].confidence - 0.88) < 1e-6
        assert db.query(AIModel).count() == 1      # model & kelas APD dibuat sekali, dipakai ulang
        assert db.query(ApdClass).filter(ApdClass.name == "Kelengkapan APD").count() == 1
        snap = Path(logs[0].image_url)
        assert snap.is_file() and snap.suffix == ".jpg"


def test_db_error_is_counted_not_fatal(tmp_path):
    def broken_factory():
        raise RuntimeError("db mati")

    writer = EventWriter(tmp_path / "snap", session_factory=broken_factory)
    writer.start()
    writer.submit(make_event("00000000-0000-0000-0000-000000000001"))
    writer.stop()
    assert writer.errors == 1 and "db mati" in writer.last_error
    assert not writer.is_alive()


def test_full_queue_drops_event(tmp_path):
    writer = EventWriter(tmp_path / "snap", session_factory=lambda: None, max_queue=1)
    assert writer.submit(make_event("x")) is True   # thread belum start -> antrean penuh di event kedua
    assert writer.submit(make_event("x")) is False
    assert writer.dropped == 1


def test_compliant_event_is_logged_without_snapshot(db_factory, tmp_path):
    factory, cam_id = db_factory
    ev = make_event(cam_id)
    ev.is_violation, ev.label, ev.violation_type = False, "Pekerja", "PERSON"
    writer = EventWriter(tmp_path / "snap", session_factory=factory)
    writer.handle(ev)
    with factory() as db:
        row = db.query(DetectionLog).one()
        assert row.is_violation is False and row.label == "Pekerja" and row.image_url is None
    assert not (tmp_path / "snap").exists()
