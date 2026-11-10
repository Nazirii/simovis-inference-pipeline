"""Test endpoint API dengan SQLite (tanpa Postgres) dan tanpa thread kamera sungguhan."""
import uuid
from datetime import datetime, timezone
from types import SimpleNamespace

import cv2
import numpy as np
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.core.config import settings
from app.core.database import Base, get_db
from app.core.security import hash_password
from app.main import app
from app.models.ai_model import AIModel, ApdClass
from app.models.camera import Camera
from app.models.detection_log import DetectionLog
from app.models.environment import Location
from app.models.user import User
from app.services.camera_manager import camera_manager


@pytest.fixture
def api(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{tmp_path / 'api.db'}", connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)

    def override_db():
        db = Session()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_db
    started, stopped = [], []
    monkeypatch.setattr(camera_manager, "start_from_record", lambda cam: started.append(str(cam.id)))
    monkeypatch.setattr(camera_manager, "stop_camera", lambda cid, timeout=None: stopped.append(cid))
    monkeypatch.setattr(settings, "upload_dir", str(tmp_path / "uploads"))
    monkeypatch.setattr(settings, "pipeline_snapshot_dir", str(tmp_path / "snap"))
    with Session() as db:
        db.add(User(name="Super", username="admin", role="super_admin", password_hash=hash_password("rahasia1")))
        db.commit()
    yield SimpleNamespace(client=TestClient(app), Session=Session, started=started, stopped=stopped, tmp=tmp_path)
    app.dependency_overrides.clear()


def auth(client, username="admin", password="rahasia1"):
    r = client.post("/auth/login", json={"username": username, "password": password})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def make_video(path, frames=10):
    w = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"MJPG"), 10, (64, 48))
    for _ in range(frames):
        w.write(np.full((48, 64, 3), 120, np.uint8))
    w.release()
    return path


# ------------------------------------------------------------------ auth
def test_login_me_and_protection(api):
    c = api.client
    assert c.post("/auth/login", json={"username": "admin", "password": "salah"}).status_code == 401
    h = auth(c, "ADMIN")                                  # username tidak peka huruf besar/kecil
    me = c.get("/auth/me", headers=h).json()
    assert me["username"] == "admin" and me["role"] == "super_admin"
    assert c.get("/cameras").status_code == 401
    assert c.get("/cameras", headers={"Authorization": "Bearer ngawur"}).status_code == 401


# ------------------------------------------------------------------ users
def test_user_management(api):
    c, h = api.client, auth(api.client)
    r = c.post("/users", headers=h, json={"name": "Salwa", "username": "naflaaa2", "role": "admin", "password": "123456"})
    assert r.status_code == 201
    salwa = r.json()
    assert c.post("/users", headers=h, json={"name": "X", "username": "NAFLAAA2", "password": "123456"}).status_code == 409
    assert c.post("/users", headers=h, json={"name": "X", "username": "xx", "password": "1"}).status_code == 422

    h_admin = auth(c, "naflaaa2", "123456")
    assert c.get("/users", headers=h_admin).status_code == 403   # Admin biasa tidak boleh
    assert c.get("/cameras", headers=h_admin).status_code == 200

    assert [u["username"] for u in c.get("/users?search=salwa", headers=h).json()] == ["naflaaa2"]
    r = c.put(f"/users/{salwa['id']}", headers=h, json={"name": "Salwa D.", "role": "super_admin"})
    assert r.json()["name"] == "Salwa D." and r.json()["role"] == "super_admin"
    me = c.get("/auth/me", headers=h).json()
    assert c.put(f"/users/{me['id']}", headers=h, json={"role": "admin"}).status_code == 400
    assert c.delete(f"/users/{me['id']}", headers=h).status_code == 400
    assert c.delete(f"/users/{salwa['id']}", headers=h).status_code == 204
    assert c.get("/users", headers=h).json()[0]["username"] == "admin"


# ------------------------------------------------------------------ locations
def test_locations(api):
    c, h = api.client, auth(api.client)
    loc = c.post("/locations", headers=h, json={"name": " Ruang OSCE "}).json()
    assert loc == {"id": loc["id"], "name": "Ruang OSCE", "camera_count": 0}
    assert c.post("/locations", headers=h, json={"name": "ruang osce"}).status_code == 409
    assert c.post("/locations", headers=h, json={"name": "x" * 31}).status_code == 422
    c.post("/cameras", headers=h, json={"name": "CAM-01", "location_id": loc["id"], "stream_url": "rtsp://x"})
    assert c.get("/locations?search=osce", headers=h).json()[0]["camera_count"] == 1
    assert c.put(f"/locations/{loc['id']}", headers=h, json={"name": "Ruang Ujian OSCE"}).json()["name"] == "Ruang Ujian OSCE"
    assert c.delete(f"/locations/{loc['id']}", headers=h).status_code == 409   # masih ada kamera
    empty = c.post("/locations", headers=h, json={"name": "Gudang"}).json()
    assert c.delete(f"/locations/{empty['id']}", headers=h).status_code == 204


# ------------------------------------------------------------------ cameras
def test_cameras_cctv_upload_video_and_delete(api):
    c, h = api.client, auth(api.client)
    fk = c.post("/locations", headers=h, json={"name": "Fakultas Kedokteran"}).json()
    ft = c.post("/locations", headers=h, json={"name": "Fakultas Teknik"}).json()
    assert c.post("/cameras", headers=h, json={"name": "CAM-01", "location_id": str(uuid.uuid4()),
                                                "stream_url": "0"}).status_code == 404

    cam = c.post("/cameras", headers=h, json={"name": "CAM-01", "location_id": fk["id"], "stream_url": "0"}).json()
    assert cam["source_type"] == "cctv" and cam["location_name"] == "Fakultas Kedokteran" and cam["video_url"] is None
    assert cam["preview_url"] == f"/pipeline/cameras/{cam['id']}/preview.jpg"
    assert api.started == [cam["id"]]

    video = make_video(api.tmp / "rekaman.avi")
    with video.open("rb") as f:
        r = c.post("/cameras/upload", headers=h, data={"name": "CAM-02", "location_id": ft["id"]},
                   files={"file": ("rekaman.avi", f, "video/x-msvideo")})
    assert r.status_code == 201, r.text
    up = r.json()
    assert up["source_type"] == "upload" and up["video_url"] == f"/cameras/{up['id']}/video"
    stored = api.tmp / "uploads" / f"{up['id']}.avi"
    assert stored.is_file()
    v = c.get(up["video_url"], headers=h)
    assert v.status_code == 200 and v.content == video.read_bytes()
    assert c.get(f"/cameras/{cam['id']}/video", headers=h).status_code == 404   # bukan upload

    bad = c.post("/cameras/upload", headers=h, data={"name": "X", "location_id": ft["id"]},
                 files={"file": ("catatan.txt", b"halo", "text/plain")})
    assert bad.status_code == 400
    broken = c.post("/cameras/upload", headers=h, data={"name": "X", "location_id": ft["id"]},
                    files={"file": ("rusak.mp4", b"bukan video", "video/mp4")})
    assert broken.status_code == 400 and len(list((api.tmp / "uploads").iterdir())) == 1

    names = lambda q: [x["name"] for x in c.get(f"/cameras{q}", headers=h).json()]  # noqa: E731
    assert names("") == ["CAM-01", "CAM-02"]
    assert names(f"?location_id={ft['id']}") == ["CAM-02"]
    assert names("?search=kedokteran") == ["CAM-01"]               # cari lewat nama lokasi
    assert c.get(f"/cameras/{up['id']}", headers=h).json()["name"] == "CAM-02"

    assert c.delete(f"/cameras/{up['id']}", headers=h).status_code == 204
    assert not stored.exists() and up["id"] in api.stopped
    assert c.get(f"/cameras/{up['id']}", headers=h).status_code == 404


# ------------------------------------------------------------------ violations & summary
def seed_logs(api):
    """2 lokasi, 2 kamera, log di sekitar pergantian hari WIB."""
    with api.Session() as db:
        loc_a, loc_b = Location(name="Ruang Konstruksi"), Location(name="Lab Kimia")
        model, apd = AIModel(name="m", version="v1", weights_path="x"), ApdClass(name="Helm")
        db.add_all([loc_a, loc_b, model, apd])
        db.flush()
        cam_a = Camera(name="CAM-01", stream_url="0", location_id=loc_a.id)
        cam_b = Camera(name="CAM-02", stream_url="1", location_id=loc_b.id)
        db.add_all([cam_a, cam_b])
        db.flush()
        snap = api.tmp / "foto.jpg"
        cv2.imwrite(str(snap), np.zeros((8, 8, 3), np.uint8))

        def log(cam, utc, label, violation=True, image=None):
            db.add(DetectionLog(camera_id=cam.id, model_id=model.id, apd_class_id=apd.id,
                                violation_type=label.upper().replace(" ", "_"), label=label,
                                is_violation=violation, confidence=0.8, image_url=image,
                                detected_at=datetime(*utc, tzinfo=timezone.utc)))

        log(cam_a, (2026, 11, 10, 3, 0), "Tanpa Helm", image=str(snap))        # 10 Nov 10:00 WIB
        log(cam_a, (2026, 11, 9, 18, 0), "Tanpa Sarung Tangan")                # 10 Nov 01:00 WIB
        log(cam_a, (2026, 11, 9, 16, 0), "Tanpa Helm")                         #  9 Nov 23:00 WIB
        log(cam_a, (2026, 11, 10, 4, 0), "Pekerja", violation=False)           # patuh
        log(cam_b, (2026, 11, 10, 5, 0), "Tanpa Helm")
        db.commit()
        return str(cam_a.id), str(loc_b.id)


def test_violations_filters_pagination_and_image(api):
    c, h = api.client, auth(api.client)
    cam_a, loc_b = seed_logs(api)
    page = c.get("/violations", headers=h).json()
    assert page["total"] == 4                                        # yang patuh tidak ikut
    assert [i["label"] for i in page["items"]][:2] == ["Tanpa Helm", "Tanpa Helm"]   # terbaru dulu
    first = page["items"][0]
    assert first["camera_name"] == "CAM-02" and first["location_name"] == "Lab Kimia"

    q = lambda s: c.get(f"/violations?{s}", headers=h).json()        # noqa: E731
    assert q("search=sarung")["total"] == 1
    assert q("search=konstruksi")["total"] == 3
    assert q(f"location_id={loc_b}")["total"] == 1
    assert q(f"camera_id={cam_a}&start_date=2026-11-10&end_date=2026-11-10")["total"] == 2
    assert q("start_date=2026-11-09&end_date=2026-11-09")["total"] == 1
    p2 = q("page=2&page_size=3")
    assert len(p2["items"]) == 1 and p2["total"] == 4 and p2["page"] == 2

    with_image = [i for i in page["items"] if i["image_url"]]
    assert len(with_image) == 1
    img = c.get(with_image[0]["image_url"], headers=h)
    assert img.status_code == 200 and img.headers["content-type"] == "image/jpeg"


def test_summary_counts_one_local_day(api):
    c, h = api.client, auth(api.client)
    cam_a, _ = seed_logs(api)
    s = c.get(f"/cameras/{cam_a}/summary?date=2026-11-10", headers=h).json()
    assert s == {"camera_id": cam_a, "date": "2026-11-10", "total": 3, "compliant": 1,
                 "violations": 2, "violation_rate": 0.6667}
    empty = c.get(f"/cameras/{cam_a}/summary?date=2026-01-01", headers=h).json()
    assert empty["total"] == 0 and empty["violation_rate"] == 0.0


# ------------------------------------------------------------------ media & CORS
def test_media_endpoints_accept_token_in_query(api):
    c, h = api.client, auth(api.client)
    token = h["Authorization"].split()[1]
    url = f"/pipeline/cameras/{uuid.uuid4()}/preview.jpg"
    assert c.get(url).status_code == 401
    assert c.get(f"{url}?access_token={token}").status_code == 404   # lolos auth, cuma belum ada frame


def test_cors_preflight(api):
    r = api.client.options("/cameras", headers={"Origin": "http://localhost:5173",
                                                "Access-Control-Request-Method": "GET",
                                                "Access-Control-Request-Headers": "authorization"})
    assert r.status_code == 200 and r.headers["access-control-allow-origin"] in ("*", "http://localhost:5173")
