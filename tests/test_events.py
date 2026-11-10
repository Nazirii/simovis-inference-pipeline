from app.pipeline.events import ViolationTracker
from app.pipeline.mapping import build_mapper
from app.pipeline.types import Detection, FrameResult

from tests.helpers import TWO_CONDITION_MAPPING as BASE


MAPPER = build_mapper(BASE)


def frame(cam, t, *names_conf):
    dets = [Detection(0, n, c, (0, 0, 5, 5)) for n, c in names_conf]
    return FrameResult(cam, t, None, MAPPER.map(dets), 1.0)


V = ("tidak_lengkap", 0.8)
OK = ("lengkap", 0.9)


def test_needs_consecutive_frames():
    tr = ViolationTracker(min_consecutive=3, cooldown_seconds=10)
    assert tr.update(frame("c1", 0, V)) == []
    assert tr.update(frame("c1", 1, V)) == []
    emitted = tr.update(frame("c1", 2, V))
    assert len(emitted) == 1 and emitted[0].violation_type == "APD_TIDAK_LENGKAP"


def test_gap_resets_counter():
    tr = ViolationTracker(min_consecutive=2, cooldown_seconds=0)
    tr.update(frame("c1", 0, V))
    tr.update(frame("c1", 1, OK))           # putus
    assert tr.update(frame("c1", 2, V)) == []
    assert len(tr.update(frame("c1", 3, V))) == 1


def test_cooldown_limits_repeat_logs():
    tr = ViolationTracker(min_consecutive=1, cooldown_seconds=10)
    times = [t for t in range(0, 25) if tr.update(frame("c1", t, V))]
    assert times == [0, 10, 20]


def test_cameras_are_independent_and_best_confidence_wins():
    tr = ViolationTracker(min_consecutive=1, cooldown_seconds=10)
    out = tr.update(frame("c1", 0, ("tidak_lengkap", 0.6), ("tidak_lengkap", 0.95)))
    assert out[0].detection.confidence == 0.95
    assert len(tr.update(frame("c2", 1, V))) == 1     # kamera lain tidak kena cooldown c1
    assert tr.update(frame("c1", 1, V)) == []


def test_reset():
    tr = ViolationTracker(min_consecutive=1, cooldown_seconds=100)
    tr.update(frame("c1", 0, V))
    tr.reset("c1")
    assert len(tr.update(frame("c1", 1, V))) == 1


def test_passthrough_logs_each_class_separately():
    pt = build_mapper({"type": "passthrough"})
    tr = ViolationTracker(min_consecutive=2, cooldown_seconds=10)

    def pframe(t, *names):
        return FrameResult("c1", t, None, pt.map([Detection(i, n, 0.8, (0, 0, 5, 5)) for i, n in enumerate(names)]), 1.0)

    assert tr.update(pframe(0, "person", "cup")) == []
    logged = tr.update(pframe(1, "person", "cup"))
    assert sorted(s.violation_type for s in logged) == ["cup", "person"]
    assert tr.update(pframe(2, "person")) == []        # masih cooldown


def test_compliant_condition_is_logged_as_its_own_event():
    tr = ViolationTracker(min_consecutive=1, cooldown_seconds=100)
    out = tr.update(frame("c1", 0, OK, V))
    assert sorted((s.violation_type, s.is_violation) for s in out) == [("APD_TIDAK_LENGKAP", True), ("LENGKAP", False)]
