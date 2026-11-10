import logging
import uuid

from app.core.config import resolve_path
from app.pipeline.hub import InferenceHub, inference_hub
from app.services.camera_worker import CameraWorker

log = logging.getLogger("app.pipeline.capture")


class CameraManager:
    """Singleton yang nge-track semua CameraWorker yang lagi jalan.
    Di-import dan dipakai bareng di seluruh app (main.py, api/cameras.py).

    Kalau `on_frame` tidak diisi, frame kamera otomatis dikirim ke pipeline
    inference sesuai profil LOKASI kamera (lihat app/pipeline/hub.py)."""

    def __init__(self, hub: InferenceHub = inference_hub):
        self.workers: dict[str, CameraWorker] = {}
        self.hub = hub

    def start_camera(self, camera_id: str, stream_url: str, target_fps: int = 5, on_frame=None,
                     location: str | None = None, loop_file: bool = True, on_end=None):
        current = self.workers.get(camera_id)
        if current is not None and current.running and current.is_alive():
            return  # udah jalan, skip
        wait_ready = None
        if on_frame is None and self.hub.attach(camera_id, location) is not None:
            on_frame = self.hub.submit
            if not loop_file:   # video upload: mulai baca setelah model siap
                wait_ready = lambda timeout: self.hub.wait_loaded(camera_id, timeout)  # noqa: E731
        worker = CameraWorker(camera_id, stream_url, target_fps, on_frame=on_frame,
                              loop_file=loop_file, on_end=on_end, wait_ready=wait_ready)
        worker.start()
        self.workers[camera_id] = worker

    def start_from_record(self, camera):
        """Start dari objek models.Camera. Profil model dipilih dari nama lokasinya.
        Video upload diputar sekali saja; setelah habis status kamera jadi "done"."""
        location = camera.location.name if camera.location is not None else None
        if camera.source_type == "upload":
            self.start_camera(str(camera.id), str(resolve_path(camera.stream_url)), camera.target_fps,
                              location=location, loop_file=False, on_end=self._mark_done)
        else:
            self.start_camera(str(camera.id), camera.stream_url, camera.target_fps, location=location)

    @staticmethod
    def _mark_done(camera_id: str):
        from app.core.database import SessionLocal
        from app.models.camera import Camera
        with SessionLocal() as db:
            camera = db.get(Camera, uuid.UUID(camera_id))
            if camera is not None and camera.status == "active":
                camera.status = "done"
                db.commit()
        log.info("[camera:%s] video upload selesai dianalisis", camera_id)

    def stop_camera(self, camera_id: str, timeout: float | None = None):
        worker = self.workers.pop(camera_id, None)
        if worker:
            worker.stop(timeout)
        self.hub.detach(camera_id)

    def stop_all(self):
        for cid in list(self.workers):
            self.stop_camera(cid, timeout=3)
        self.hub.shutdown()

    def get_frame(self, camera_id: str):
        worker = self.workers.get(camera_id)
        return worker.get_frame() if worker else None

    def frame_version(self, camera_id: str) -> int | None:
        """Nomor frame terbaru (naik tiap frame dibaca). Dipakai preview untuk tahu ada frame baru."""
        worker = self.workers.get(camera_id)
        return worker.frames_read if worker else None

    def status(self):
        return {
            cid: {
                "connected": w.connected,
                "running": w.running and w.is_alive(),
                "profile": (self.hub.camera_status(cid) or {}).get("profile"),
            }
            for cid, w in self.workers.items()
        }

    def pipeline_status(self):
        return {
            cid: {"capture": w.status(), "inference": self.hub.camera_status(cid)}
            for cid, w in self.workers.items()
        }


# singleton, di-import di mana-mana biar semua nunjuk ke instance yang sama
camera_manager = CameraManager()
