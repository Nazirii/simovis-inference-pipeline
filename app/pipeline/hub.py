"""InferenceHub: pengatur semua InferenceWorker.

- memuat profil dari configs/profiles/
- memilih profil untuk tiap kamera berdasarkan lokasinya
- membuat 1 InferenceWorker per profil (dipakai bersama kamera-kamera ber-profil sama)
- satu EventWriter dipakai bersama semua worker
Kegagalan di sini (profil rusak, bobot model belum ada) tidak menghentikan app:
kamera tetap capture, masalahnya terlihat di GET /pipeline/status.
"""
from __future__ import annotations

import logging
import threading
from pathlib import Path
from typing import Any, Callable

import numpy as np

from app.core.config import resolve_path, settings
from app.pipeline.engine import InferenceEngine
from app.pipeline.profiles import Profile, load_profiles, resolve_profile
from app.pipeline.worker import InferenceWorker

log = logging.getLogger(__name__)


class InferenceHub:
    def __init__(self, enabled: bool, profiles_dir: Path, snapshot_dir: Path,
                 engine_factory: Callable[[Profile], InferenceEngine] = InferenceEngine.from_profile,
                 writer_factory: Callable[[], Any] | None = None):
        self.enabled = enabled
        self.profiles_dir = Path(profiles_dir)
        self.snapshot_dir = Path(snapshot_dir)
        self._engine_factory = engine_factory
        self._writer_factory = writer_factory or self._default_writer
        self._lock = threading.RLock()
        self._profiles: dict[str, Profile] | None = None
        self._profile_errors: list[str] = []
        self._workers: dict[str, InferenceWorker] = {}
        self._camera_profile: dict[str, str] = {}
        self._unresolved: dict[str, str] = {}
        self._writer = None

    def _default_writer(self):
        from app.pipeline.writer import EventWriter
        return EventWriter(self.snapshot_dir)

    # ------------------------------------------------------------------ #
    def load_profiles(self) -> dict[str, Profile]:
        with self._lock:
            if self._profiles is None:
                self._profiles, self._profile_errors = load_profiles(self.profiles_dir)
                for err in self._profile_errors:
                    log.error("profil: %s", err)
                for p in self._profiles.values():
                    log.info("profil '%s' dimuat (%s, locations=%s, model=%s)", p.name,
                             p.mapper.type, p.spec.locations, p.spec.model.weights_path)
            return self._profiles

    def attach(self, camera_id: str, location: str | None) -> str | None:
        """Daftarkan kamera ke worker profilnya. Return nama profil, atau None kalau
        inference tidak jalan untuk kamera ini (alasannya ada di status)."""
        if not self.enabled:
            return None
        with self._lock:
            self.detach(camera_id)
            profile = resolve_profile(self.load_profiles(), location)
            if profile is None:
                reason = f"tidak ada profil untuk lokasi '{location}' dan tidak ada profil cadangan '*'"
                self._unresolved[camera_id] = reason
                log.warning("kamera %s: %s", camera_id, reason)
                return None
            worker = self._workers.get(profile.name)
            if worker is None or not worker.is_alive() or worker.state in ("error", "stopped"):
                # belum ada, atau thread lama sudah berhenti (mis. model gagal dimuat):
                # buat ulang supaya model dicoba dimuat lagi, kamera lain ikut pindah
                worker = self._start_worker(profile)
                for cid, name in self._camera_profile.items():
                    if name == profile.name:
                        worker.attach(cid)
            worker.attach(camera_id)
            self._camera_profile[camera_id] = profile.name
            return profile.name

    def detach(self, camera_id: str) -> None:
        with self._lock:
            self._unresolved.pop(camera_id, None)
            name = self._camera_profile.pop(camera_id, None)
            worker = self._workers.get(name) if name else None
            if worker is not None:
                worker.detach(camera_id)

    def submit(self, camera_id: str, frame: np.ndarray, timestamp: float | None = None) -> None:
        """Callback on_frame dari CameraWorker. Tanpa lock: cukup lookup dict."""
        worker = self._workers.get(self._camera_profile.get(camera_id, ""))
        if worker is not None:
            worker.submit(camera_id, frame, timestamp)

    def _start_worker(self, profile: Profile) -> InferenceWorker:
        if self._writer is None:
            self._writer = self._writer_factory()
            if self._writer is not None and hasattr(self._writer, "start"):
                self._writer.start()
        on_event = self._writer.submit if self._writer is not None else None
        worker = InferenceWorker(profile, self._engine_factory(profile), on_event=on_event)
        worker.start()
        self._workers[profile.name] = worker
        return worker

    # ------------------------------------------------------------------ #
    def worker_for(self, camera_id: str) -> InferenceWorker | None:
        return self._workers.get(self._camera_profile.get(camera_id, ""))

    def wait_loaded(self, camera_id: str, timeout: float) -> bool:
        """True kalau model kamera ini sudah selesai dimuat (atau kamera tidak punya model)."""
        worker = self.worker_for(camera_id)
        return worker is None or worker.wait_loaded(timeout)

    def preview(self, camera_id: str) -> np.ndarray | None:
        worker = self.worker_for(camera_id)
        return worker.preview(camera_id) if worker is not None else None

    def overlay(self, camera_id: str, frame: np.ndarray) -> np.ndarray:
        """Frame kamera terbaru + kotak hasil inference terakhir (kalau ada)."""
        worker = self.worker_for(camera_id)
        return worker.overlay(camera_id, frame) if worker is not None else frame

    def camera_status(self, camera_id: str) -> dict[str, Any]:
        if not self.enabled:
            return {"state": "disabled", "reason": "PIPELINE_ENABLED=false"}
        if camera_id in self._unresolved:
            return {"state": "no_profile", "reason": self._unresolved[camera_id]}
        worker = self.worker_for(camera_id)
        if worker is None:
            return {"state": "detached"}
        status = worker.camera_status(camera_id) or {"state": worker.state}
        if worker.state == "error":
            status["error"] = worker.error
        return status

    def status(self) -> dict[str, Any]:
        with self._lock:
            profiles = self._profiles or {}
            return {
                "enabled": self.enabled,
                "profiles_dir": str(self.profiles_dir),
                "profiles": [p.describe() for p in profiles.values()],
                "profile_errors": list(self._profile_errors),
                "workers": {name: w.status() for name, w in self._workers.items()},
                "writer": self._writer.status() if self._writer is not None and hasattr(self._writer, "status") else None,
            }

    def shutdown(self) -> None:
        with self._lock:
            workers = list(self._workers.values())
            self._workers.clear()
            self._camera_profile.clear()
            self._unresolved.clear()
            writer, self._writer = self._writer, None
        for w in workers:
            w.stop()
        if writer is not None and hasattr(writer, "stop"):
            writer.stop()


inference_hub = InferenceHub(
    enabled=settings.pipeline_enabled,
    profiles_dir=resolve_path(settings.pipeline_profiles_dir),
    snapshot_dir=resolve_path(settings.pipeline_snapshot_dir),
)
