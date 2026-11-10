"""InferenceWorker: 1 thread per profil (= 1 model), dipakai bersama oleh semua
kamera yang memakai profil itu.

Tiap kamera punya slot berisi frame TERBARU saja. Kalau inference lebih lambat
dari capture, frame lama ditimpa (dihitung sebagai `dropped`) supaya hasil
selalu mengikuti kondisi terkini, bukan antrean yang makin telat.
Model hanya dipakai di thread ini, jadi aman tanpa lock.
"""
from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass
from typing import Any, Callable

import numpy as np

from app.pipeline.engine import InferenceEngine, annotate
from app.pipeline.events import ViolationTracker
from app.pipeline.profiles import Profile
from app.pipeline.types import FramePacket, FrameResult, ViolationEvent

log = logging.getLogger(__name__)


@dataclass
class CameraStats:
    submitted: int = 0
    processed: int = 0
    dropped: int = 0
    events: int = 0
    last_result: FrameResult | None = None


class InferenceWorker(threading.Thread):
    def __init__(self, profile: Profile, engine: InferenceEngine,
                 on_event: Callable[[ViolationEvent], Any] | None = None):
        super().__init__(daemon=True, name=f"inference-{profile.name}")
        self.profile = profile
        self.engine = engine
        self.on_event = on_event
        events = profile.spec.events
        self.tracker = ViolationTracker(events.min_consecutive, events.cooldown_seconds)

        self.state = "starting"      # starting -> loading -> ready | error -> stopped
        self.error: str | None = None
        self._loaded = threading.Event()   # di-set saat model selesai dimuat (siap atau gagal)
        self.batch_errors = 0
        self.last_batch_error: str | None = None
        self._ema_ms: float | None = None
        self._ema_fps: float | None = None
        self._last_batch_at: float | None = None

        self._cond = threading.Condition()
        self._slots: dict[str, FramePacket] = {}
        self._stats: dict[str, CameraStats] = {}
        self._running = True

    # ------------------------------------------------------------------ #
    # dipanggil dari thread lain
    # ------------------------------------------------------------------ #
    def attach(self, camera_id: str) -> None:
        with self._cond:
            self._stats.setdefault(camera_id, CameraStats())

    def detach(self, camera_id: str) -> None:
        with self._cond:
            self._slots.pop(camera_id, None)
            self._stats.pop(camera_id, None)
            self.tracker.reset(camera_id)

    @property
    def camera_ids(self) -> list[str]:
        with self._cond:
            return list(self._stats)

    def submit(self, camera_id: str, frame: np.ndarray, timestamp: float | None = None) -> None:
        """Dipanggil thread capture. Cepat & tidak pernah menunggu inference."""
        if self.state != "ready":
            return
        with self._cond:
            stats = self._stats.get(camera_id)
            if stats is None:
                return
            stats.submitted += 1
            if camera_id in self._slots:
                stats.dropped += 1
            self._slots[camera_id] = FramePacket(camera_id, frame, timestamp or time.time())
            self._cond.notify()

    def wait_loaded(self, timeout: float | None = None) -> bool:
        """Tunggu sampai model selesai dimuat (siap atau gagal). False kalau masih loading."""
        return self._loaded.wait(timeout)

    def stop(self, timeout: float = 5.0) -> None:
        self._running = False
        self._loaded.set()
        with self._cond:
            self._cond.notify_all()
        if self.is_alive() and threading.current_thread() is not self:
            self.join(timeout)

    # ------------------------------------------------------------------ #
    def run(self) -> None:
        self.state = "loading"
        try:
            warnings = self.engine.load()
        except Exception as exc:
            self.state = "error"
            self.error = f"{type(exc).__name__}: {exc}"
            log.error("profil '%s': model gagal dimuat -> %s", self.profile.name, self.error)
            self._loaded.set()
            return
        for w in warnings:
            log.warning("profil '%s': %s", self.profile.name, w)
        self.state = "ready"
        self._loaded.set()
        log.info("profil '%s': model siap (%s), kelas: %s", self.profile.name,
                 self.profile.weights_path.name, self.engine.detector.class_names)

        while self._running:
            with self._cond:
                while self._running and not self._slots:
                    self._cond.wait(timeout=0.5)
                if not self._running:
                    break
                batch = list(self._slots.values())
                self._slots.clear()
            self._process(batch)
        self.state = "stopped"

    def _process(self, batch: list[FramePacket]) -> None:
        try:
            results = self.engine.process(batch)
        except Exception as exc:  # satu batch gagal tidak boleh mematikan thread
            self.batch_errors += 1
            self.last_batch_error = f"{type(exc).__name__}: {exc}"
            log.exception("profil '%s': inference gagal", self.profile.name)
            return

        now = time.monotonic()
        if self._last_batch_at is not None:
            fps = len(batch) / max(now - self._last_batch_at, 1e-6)
            self._ema_fps = fps if self._ema_fps is None else 0.8 * self._ema_fps + 0.2 * fps
        self._last_batch_at = now

        for result in results:
            ms = result.inference_ms
            self._ema_ms = ms if self._ema_ms is None else 0.8 * self._ema_ms + 0.2 * ms
            with self._cond:
                stats = self._stats.get(result.source_id)
                if stats is None:  # kamera di-detach saat inference berjalan
                    continue
                stats.processed += 1
                stats.last_result = result
                to_emit = self.tracker.update(result)
            for subject in to_emit:
                self._emit(result, subject)

    def _emit(self, result: FrameResult, subject) -> None:
        ev = self.profile.spec.events
        event = ViolationEvent(
            camera_id=result.source_id,
            profile=self.profile.name,
            model=self.profile.model_ref,
            violation_type=subject.violation_type or subject.condition,
            apd_class=subject.apd_class or subject.label,
            confidence=subject.detection.confidence,
            timestamp=result.timestamp,
            frame=result.frame,
            subjects=result.subjects,
            is_violation=subject.is_violation,
            label=subject.label,
            save_snapshot=ev.save_snapshot,
            log_to_db=ev.log_to_db,
        )
        with self._cond:
            stats = self._stats.get(result.source_id)
            if stats is not None:
                stats.events += 1
        log.info("kamera %s: %s (conf %.2f)", result.source_id, event.violation_type, event.confidence)
        if self.on_event is not None:
            try:
                self.on_event(event)
            except Exception:
                log.exception("on_event gagal")

    # ------------------------------------------------------------------ #
    def latest_result(self, camera_id: str) -> FrameResult | None:
        with self._cond:
            stats = self._stats.get(camera_id)
            return stats.last_result if stats else None

    def preview(self, camera_id: str) -> np.ndarray | None:
        result = self.latest_result(camera_id)
        return annotate(result) if result is not None else None

    def overlay(self, camera_id: str, frame: np.ndarray, max_age: float = 2.0) -> np.ndarray:
        """Gambar hasil inference terakhir di atas `frame` (frame kamera terbaru).
        Hasil yang lebih tua dari `max_age` detik tidak digambar (supaya kotak tidak
        'nyangkut' kalau inference berhenti)."""
        result = self.latest_result(camera_id)
        if result is None or time.time() - result.timestamp > max_age:
            return frame
        if result.frame.shape[:2] != frame.shape[:2]:   # resolusi kamera berubah
            return frame
        return annotate(result, frame)

    def camera_status(self, camera_id: str) -> dict[str, Any] | None:
        with self._cond:
            stats = self._stats.get(camera_id)
            if stats is None:
                return None
            last = stats.last_result
            return {
                "profile": self.profile.name,
                "state": self.state,
                "submitted": stats.submitted,
                "processed": stats.processed,
                "dropped": stats.dropped,
                "events": stats.events,
                "last_result": last.summary() if last else None,
            }

    def status(self) -> dict[str, Any]:
        return {
            "state": self.state,
            "error": self.error,
            "weights": str(self.profile.weights_path),
            "model_classes": self.engine.detector.class_names if self.state == "ready" else [],
            "warnings": self.engine.warnings,
            "cameras": self.camera_ids,
            "avg_inference_ms": round(self._ema_ms, 1) if self._ema_ms is not None else None,
            "inference_fps": round(self._ema_fps, 2) if self._ema_fps is not None else None,
            "batch_errors": self.batch_errors,
            "last_batch_error": self.last_batch_error,
        }
