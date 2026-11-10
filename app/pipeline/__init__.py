"""Pipeline inference APD.

Alur: CameraWorker (1 thread per kamera) -> slot frame terbaru -> InferenceWorker
(1 thread per profil/model) -> mapping hasil model -> ViolationTracker -> EventWriter
(1 thread: simpan snapshot + detection_logs).

Modul di package ini sengaja tidak meng-import database di __init__, supaya
detector/mapping/engine bisa dipakai di script offline tanpa koneksi DB.
"""
import logging

logger = logging.getLogger("app.pipeline")
if not logger.handlers:
    _handler = logging.StreamHandler()
    _handler.setFormatter(logging.Formatter("[%(levelname)s] [%(name)s] %(message)s"))
    logger.addHandler(_handler)
    logger.setLevel(logging.INFO)
    logger.propagate = False
