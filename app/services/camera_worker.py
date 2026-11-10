import logging
import os
import threading
import time

import cv2

log = logging.getLogger("app.pipeline.capture")


class CameraWorker(threading.Thread):
    """Satu thread per kamera. Membaca stream terus-menerus (supaya buffer RTSP
    tidak menumpuk), menyimpan frame TERBARU saja, dan tiap 1/target_fps detik
    menyerahkan frame ke `on_frame(camera_id, frame, timestamp)`.

    `on_frame` harus cepat (cukup menaruh frame di slot thread inference);
    inference-nya sendiri jalan di thread lain.

    Isi `stream_url`:
    - URL stream (rtsp://..., http://...) untuk CCTV / IP camera;
    - angka ("0", "1", ...) untuk webcam di komputer yang menjalankan BE;
    - path file video lokal: dibaca sesuai FPS aslinya dan diulang terus,
      jadi bisa dipakai sebagai CCTV tiruan untuk testing.
    """

    def __init__(self, camera_id: str, stream_url: str, target_fps: float = 5, on_frame=None,
                 loop_file: bool = True, on_end=None, wait_ready=None, wait_ready_timeout: float = 120):
        super().__init__(daemon=True, name=f"camera-{camera_id[:8]}")
        self.camera_id = camera_id
        self.stream_url = stream_url
        self.target_fps = float(target_fps) if target_fps and target_fps > 0 else 5.0
        self.interval = 1.0 / self.target_fps
        self.is_webcam = stream_url.strip().isdigit()       # "0" -> webcam index 0
        self.is_file = not self.is_webcam and os.path.isfile(stream_url)
        self.loop_file = loop_file

        # callback opsional: dipanggil tiap ada frame baru, misal buat lempar ke inference
        self.on_frame = on_frame
        # dipanggil sekali kalau file video (loop_file=False) habis diputar, mis. tandai upload selesai
        self.on_end = on_end
        self.finished = False
        # opsional (video upload): wait_ready(detik) -> True kalau model sudah siap. Pembacaan
        # ditunda sampai itu, supaya awal video tidak terlewat selama model masih loading.
        self.wait_ready = wait_ready
        self.wait_ready_timeout = wait_ready_timeout

        self.latest_frame = None
        self.lock = threading.Lock()
        self.running = True
        self.connected = False

        self.frames_read = 0
        self.frames_emitted = 0
        self.callback_errors = 0
        self.last_error = None
        self.last_frame_at = None
        self._stop_event = threading.Event()

    # ------------------------------------------------------------------ #
    def _open(self):
        source = int(self.stream_url.strip()) if self.is_webcam else self.stream_url
        cap = cv2.VideoCapture(source)
        if not self.is_file:
            cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
        return cap

    def run(self):
        cap = None
        backoff = 1.0
        frame_period = 0.0
        next_due = 0.0
        frames_since_open = 0
        next_emit = 0.0

        deadline = time.monotonic() + self.wait_ready_timeout
        while self.wait_ready is not None and self.running and time.monotonic() < deadline:
            try:
                if self.wait_ready(0.5):
                    break
            except Exception:
                log.exception("[camera:%s] wait_ready error", self.camera_id)
                break

        while self.running:
            if cap is None:
                cap = self._open()
                if not cap.isOpened():
                    cap.release()
                    cap = None
                    self.connected = False
                    self.last_error = f"gagal membuka {self.stream_url}"
                    log.warning("[camera:%s] gagal connect, coba lagi %.0f dtk", self.camera_id, backoff)
                    if self._stop_event.wait(backoff):
                        break
                    backoff = min(backoff * 2, 10.0)
                    continue
                if not self.connected:
                    log.info("[camera:%s] terhubung: %s", self.camera_id, self.stream_url)
                self.connected = True
                self.last_error = None
                backoff = 1.0
                if self.is_file:
                    fps = cap.get(cv2.CAP_PROP_FPS)
                    frame_period = 1.0 / fps if fps and 1 <= fps <= 240 else 1.0 / 25
                next_due = time.monotonic()
                frames_since_open = 0

            ok, frame = cap.read()
            if not ok:
                cap.release()
                cap = None
                if self.is_file and self.loop_file and frames_since_open > 0:
                    continue  # file habis -> putar ulang dari awal
                if self.is_file and frames_since_open > 0:
                    log.info("[camera:%s] file video selesai", self.camera_id)
                    self.finished = True
                    break
                self.connected = False
                self.last_error = "stream putus" if not self.is_file else "file video tidak bisa dibaca"
                log.warning("[camera:%s] %s, reconnecting...", self.camera_id, self.last_error)
                if self._stop_event.wait(1.0):
                    break
                continue
            frames_since_open += 1

            if self.is_file:
                # tahan laju baca sesuai FPS asli video supaya perilakunya seperti kamera live
                next_due += frame_period
                delay = next_due - time.monotonic()
                if delay > 0:
                    if self._stop_event.wait(delay):
                        break
                elif delay < -1.0:
                    next_due = time.monotonic()  # tertinggal jauh, reset jadwal

            self.frames_read += 1
            # frame terbaru selalu disimpan (dipakai preview supaya tampilan semulus kamera aslinya)
            with self.lock:
                self.latest_frame = frame
            now = time.monotonic()
            if now < next_emit:
                continue
            # jadwal tetap (bukan "sejak frame terakhir") supaya rata-ratanya pas target_fps,
            # mis. kamera 15 fps + target 5 fps tidak jadi ~3,75 fps karena jitter
            next_emit += self.interval
            if next_emit < now:
                next_emit = now + self.interval   # tertinggal jauh (stream sempat macet) -> jadwal ulang
            self.last_frame_at = time.time()
            self.frames_emitted += 1

            if self.on_frame:
                try:
                    self.on_frame(self.camera_id, frame, self.last_frame_at)
                except Exception as exc:  # error di consumer tidak boleh mematikan capture
                    self.callback_errors += 1
                    self.last_error = f"on_frame: {type(exc).__name__}: {exc}"
                    if self.callback_errors <= 3 or self.callback_errors % 100 == 0:
                        log.exception("[camera:%s] on_frame error (#%d)", self.camera_id, self.callback_errors)

        if cap is not None:
            cap.release()
        self.connected = False
        self.running = False
        if self.finished and self.on_end:
            try:
                self.on_end(self.camera_id)
            except Exception:
                log.exception("[camera:%s] on_end error", self.camera_id)

    def get_frame(self):
        with self.lock:
            return self.latest_frame.copy() if self.latest_frame is not None else None

    def stop(self, timeout: float | None = None):
        self.running = False
        self._stop_event.set()
        if timeout and self.is_alive() and threading.current_thread() is not self:
            self.join(timeout)

    def status(self) -> dict:
        return {
            "connected": self.connected,
            "running": self.running and self.is_alive(),
            "source": "webcam" if self.is_webcam else ("file" if self.is_file else "stream"),
            "target_fps": self.target_fps,
            "frames_read": self.frames_read,
            "frames_emitted": self.frames_emitted,
            "callback_errors": self.callback_errors,
            "last_error": self.last_error,
            "last_frame_at": self.last_frame_at,
        }
