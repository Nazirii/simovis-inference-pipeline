"""Alat bantu test: detector palsu supaya pipeline bisa dites tanpa model asli.

Isi frame dipakai sebagai "jawaban" model: kanal hijau terang -> 1 deteksi
"lengkap", kanal merah terang -> 1 deteksi "tidak_lengkap".
"""
import threading
import time

import numpy as np

from app.pipeline.detectors import Detector
from app.pipeline.types import Detection

# bagian mapping profil dua kondisi, dipakai banyak test
TWO_CONDITION_MAPPING = {
    "type": "two_condition",
    "conditions": {
        "lengkap": {"label": "APD lengkap", "violation": False},
        "tidak_lengkap": {"label": "APD tidak lengkap", "violation": True,
                          "violation_type": "APD_TIDAK_LENGKAP", "apd_class": "Kelengkapan APD"},
    },
    "classes": {"Lengkap": "lengkap", "Tidak Lengkap": "tidak_lengkap", "person": None},
}

PROFILE_YAML = """
name: {name}
locations: {locations}
model:
  name: fake-model
  version: v1
  weights_path: models/fake.pt
mapping:
  type: two_condition
  conditions:
    lengkap: {{label: APD lengkap, violation: false}}
    tidak_lengkap:
      label: APD tidak lengkap
      violation: true
      violation_type: APD_TIDAK_LENGKAP
      apd_class: Kelengkapan APD
  classes:
    lengkap: lengkap
    tidak_lengkap: tidak_lengkap
    person: null
events:
  min_consecutive: {min_consecutive}
  cooldown_seconds: {cooldown}
"""


def make_frame(compliant: bool = False, violation: bool = False, size=(48, 64)) -> np.ndarray:
    frame = np.zeros((*size, 3), dtype=np.uint8)
    if compliant:
        frame[:, :, 1] = 255
    if violation:
        frame[:, :, 2] = 255
    return frame


class FakeDetector(Detector):
    def __init__(self, names=("lengkap", "tidak_lengkap", "person"), delay: float = 0.0,
                 fail_on=None):
        self._names = list(names)
        self.delay = delay
        self.fail_on = fail_on        # callable(frame) -> bool: lempar error untuk frame itu
        self.loaded = False
        self.calls = 0
        self.lock = threading.Lock()

    def load(self):
        self.loaded = True

    @property
    def class_names(self):
        return self._names

    def predict(self, frames):
        with self.lock:
            self.calls += 1
        if self.delay:
            time.sleep(self.delay)
        out = []
        for f in frames:
            if self.fail_on and self.fail_on(f):
                raise RuntimeError("model meledak")
            dets = []
            if f[0, 0, 1] > 128:
                dets.append(Detection(0, "lengkap", 0.91, (1, 1, 10, 10)))
            if f[0, 0, 2] > 128:
                dets.append(Detection(1, "tidak_lengkap", 0.87, (12, 1, 22, 10)))
            out.append(dets)
        return out


class RecordingWriter:
    def __init__(self):
        self.events = []

    def submit(self, event):
        self.events.append(event)
        return True

    def stop(self):
        pass

    def status(self):
        return {"recorded": len(self.events)}


def wait_for(predicate, timeout: float = 5.0, interval: float = 0.01) -> bool:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if predicate():
            return True
        time.sleep(interval)
    return predicate()
