"""Penyaring event yang akan dicatat ke detection_logs.

Yang dihitung hanya subjek yang punya `violation_type`: pelanggaran di mapping
two_condition, atau semua deteksi di mapping passthrough.

Kamera jalan 5 fps, jadi satu orang tanpa APD bisa menghasilkan 5 deteksi per
detik. ViolationTracker memastikan:
- debounce: pelanggaran harus muncul di `min_consecutive` frame berturut-turut
  (menyaring deteksi kedip/false positive sesaat);
- cooldown: setelah dicatat, jenis pelanggaran yang sama di kamera yang sama
  baru dicatat lagi setelah `cooldown_seconds`.
Waktu yang dipakai adalah waktu capture frame, bukan jam saat diproses.
"""
from __future__ import annotations

from app.pipeline.types import FrameResult, MappedSubject


class ViolationTracker:
    def __init__(self, min_consecutive: int = 3, cooldown_seconds: float = 10.0):
        self.min_consecutive = max(1, int(min_consecutive))
        self.cooldown_seconds = max(0.0, float(cooldown_seconds))
        self._hits: dict[tuple[str, str], int] = {}
        self._last_emit: dict[tuple[str, str], float] = {}

    def update(self, result: FrameResult) -> list[MappedSubject]:
        """Return subjek (confidence tertinggi) untuk tiap jenis pelanggaran yang perlu dicatat."""
        cam = result.source_id
        current: dict[str, MappedSubject] = {}
        for s in result.subjects:
            vt = s.violation_type
            if not vt:  # tidak dicatat (mis. kondisi patuh)
                continue
            best = current.get(vt)
            if best is None or s.detection.confidence > best.detection.confidence:
                current[vt] = s

        # jenis pelanggaran yang tidak muncul di frame ini -> hitungan berturut-turut putus
        for key in [k for k in self._hits if k[0] == cam and k[1] not in current]:
            self._hits[key] = 0

        to_emit: list[MappedSubject] = []
        for vt, subject in current.items():
            key = (cam, vt)
            self._hits[key] = self._hits.get(key, 0) + 1
            if self._hits[key] < self.min_consecutive:
                continue
            last = self._last_emit.get(key)
            if last is not None and result.timestamp - last < self.cooldown_seconds:
                continue
            self._last_emit[key] = result.timestamp
            to_emit.append(subject)
        return to_emit

    def reset(self, source_id: str) -> None:
        for d in (self._hits, self._last_emit):
            for key in [k for k in d if k[0] == source_id]:
                del d[key]
