"""Backend model. Pipeline cuma kenal antarmuka Detector, jadi ganti framework
cukup tambah kelas baru di sini dan daftarkan di DETECTOR_BACKENDS."""
from __future__ import annotations

from abc import ABC, abstractmethod
from pathlib import Path

import numpy as np

from app.pipeline.types import Detection


class Detector(ABC):
    @abstractmethod
    def load(self) -> None:
        """Muat bobot model (dipanggil sekali, di thread inference)."""

    @property
    @abstractmethod
    def class_names(self) -> list[str]:
        """Daftar nama kelas model, urut sesuai index."""

    @abstractmethod
    def predict(self, frames: list[np.ndarray]) -> list[list[Detection]]:
        """Inference sekumpulan frame BGR (format OpenCV). Return deteksi per frame."""


class UltralyticsDetector(Detector):
    """YOLO via paket ultralytics. Mendukung .pt maupun hasil export (.onnx, dll),
    task detect (pakai bounding box) maupun classify (satu label per frame)."""

    def __init__(self, weights_path: Path, conf: float = 0.5, iou: float = 0.45,
                 imgsz: int = 640, device: str | None = None):
        self.weights_path = Path(weights_path)
        self.conf = conf
        self.iou = iou
        self.imgsz = imgsz
        self.device = device
        self._model = None
        self._names: dict[int, str] = {}

    def load(self) -> None:
        try:
            from ultralytics import YOLO
        except ImportError as exc:
            raise RuntimeError(
                "paket 'ultralytics' belum terpasang. Jalankan: pip install -r requirements-inference.txt"
            ) from exc
        if not self.weights_path.is_file():
            raise FileNotFoundError(f"file bobot model tidak ditemukan: {self.weights_path}")
        self._model = YOLO(str(self.weights_path))
        names = self._model.names
        self._names = dict(names) if isinstance(names, dict) else dict(enumerate(names))
        # pemanasan supaya frame kamera pertama tidak kena waktu inisialisasi
        self.predict([np.zeros((self.imgsz, self.imgsz, 3), dtype=np.uint8)])

    @property
    def class_names(self) -> list[str]:
        return [self._names[i] for i in sorted(self._names)]

    def predict(self, frames: list[np.ndarray]) -> list[list[Detection]]:
        if self._model is None:
            raise RuntimeError("model belum di-load")
        kwargs = {"conf": self.conf, "iou": self.iou, "imgsz": self.imgsz, "verbose": False}
        if self.device is not None:
            kwargs["device"] = self.device
        results = self._model.predict(frames, **kwargs)

        out: list[list[Detection]] = []
        for res in results:
            dets: list[Detection] = []
            if getattr(res, "boxes", None) is not None:
                boxes = res.boxes
                xyxy = boxes.xyxy.cpu().numpy()
                confs = boxes.conf.cpu().numpy()
                classes = boxes.cls.cpu().numpy().astype(int)
                for box, conf, cls in zip(xyxy, confs, classes):
                    dets.append(Detection(
                        class_id=int(cls),
                        class_name=self._names.get(int(cls), str(cls)),
                        confidence=float(conf),
                        bbox=(float(box[0]), float(box[1]), float(box[2]), float(box[3])),
                    ))
            elif getattr(res, "probs", None) is not None:
                top1 = int(res.probs.top1)
                conf = float(res.probs.top1conf)
                if conf >= self.conf:
                    dets.append(Detection(top1, self._names.get(top1, str(top1)), conf, None))
            out.append(dets)
        return out


DETECTOR_BACKENDS: dict[str, type[Detector]] = {
    "ultralytics": UltralyticsDetector,
}


def build_detector(backend: str, weights_path: Path, conf: float, iou: float,
                   imgsz: int, device: str | None) -> Detector:
    cls = DETECTOR_BACKENDS.get(backend)
    if cls is None:
        raise ValueError(f"backend model '{backend}' belum didukung. Tersedia: {sorted(DETECTOR_BACKENDS)}")
    return cls(weights_path=weights_path, conf=conf, iou=iou, imgsz=imgsz, device=device)
