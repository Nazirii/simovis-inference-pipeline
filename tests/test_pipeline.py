"""Test InferenceHub + InferenceWorker dengan detector palsu (tanpa model asli)."""
import threading
import time

from app.pipeline.engine import InferenceEngine
from app.pipeline.hub import InferenceHub
from app.pipeline.profiles import load_profiles, resolve_profile

from tests.helpers import FakeDetector, RecordingWriter, make_frame, wait_for


def make_hub(directory, tmp_path, detector=None, writer=None):
    detectors = []

    def engine_factory(profile):
        d = detector or FakeDetector()
        detectors.append(d)
        return InferenceEngine(d, profile.mapper)

    writer = writer or RecordingWriter()
    hub = InferenceHub(True, directory, tmp_path / "snap", engine_factory=engine_factory,
                       writer_factory=lambda: writer)
    return hub, writer, detectors


def ready(hub, cam):
    return wait_for(lambda: hub.worker_for(cam) is not None and hub.worker_for(cam).state == "ready")


def test_profile_resolution(profiles_dir):
    d = profiles_dir("lab", '["Lab"]')
    profiles_dir("cadangan", '["*"]')
    profiles, errors = load_profiles(d)
    assert errors == []
    assert resolve_profile(profiles, "LAB").name == "lab"
    assert resolve_profile(profiles, "Pabrik").name == "cadangan"


def test_broken_profile_is_reported_not_fatal(profiles_dir):
    d = profiles_dir("lab", '["Lab"]')
    (d / "rusak.yaml").write_text("name: rusak\nmodel: {name: x}\nmapping: {type: items}\n")
    profiles, errors = load_profiles(d)
    assert list(profiles) == ["lab"]
    assert len(errors) == 1 and "rusak.yaml" in errors[0]


def test_cameras_with_same_profile_share_one_worker(profiles_dir, tmp_path):
    hub, _, detectors = make_hub(profiles_dir("lab", '["Lab"]'), tmp_path)
    try:
        assert hub.attach("cam1", "Lab") == "lab"
        assert hub.attach("cam2", "lab") == "lab"
        assert hub.worker_for("cam1") is hub.worker_for("cam2")
        assert len(detectors) == 1
        assert ready(hub, "cam1")

        hub.submit("cam1", make_frame(violation=True), time.time())
        hub.submit("cam2", make_frame(compliant=True), time.time())
        assert wait_for(lambda: hub.camera_status("cam1")["processed"] >= 1
                        and hub.camera_status("cam2")["processed"] >= 1)
        assert hub.camera_status("cam1")["last_result"]["status"] == "tidak_lengkap"
        assert hub.camera_status("cam2")["last_result"]["status"] == "lengkap"
        assert hub.preview("cam1") is not None
    finally:
        hub.shutdown()


def test_event_emitted_after_debounce_and_cooldown(profiles_dir, tmp_path):
    hub, writer, _ = make_hub(profiles_dir("lab", '["Lab"]', min_consecutive=3, cooldown=10), tmp_path)
    try:
        hub.attach("cam1", "Lab")
        assert ready(hub, "cam1")
        for i, t in enumerate([100.0, 101.0, 102.0, 103.0, 104.0]):
            hub.submit("cam1", make_frame(violation=True), t)
            assert wait_for(lambda: hub.camera_status("cam1")["processed"] == i + 1)
        assert len(writer.events) == 1          # frame ke-3 lolos debounce, sisanya kena cooldown
        ev = writer.events[0]
        assert ev.timestamp == 102.0 and ev.violation_type == "APD_TIDAK_LENGKAP"
        assert ev.apd_class == "Kelengkapan APD" and ev.model.name == "fake-model"
    finally:
        hub.shutdown()


def test_slow_model_keeps_latest_frame_only(profiles_dir, tmp_path):
    hub, _, _ = make_hub(profiles_dir("lab", '["Lab"]'), tmp_path, detector=FakeDetector(delay=0.2))
    try:
        hub.attach("cam1", "Lab")
        assert ready(hub, "cam1")
        for i in range(10):                      # capture jauh lebih cepat dari model
            hub.submit("cam1", make_frame(violation=True), 1000.0 + i)
            time.sleep(0.03)
        assert wait_for(lambda: hub.camera_status("cam1")["last_result"] is not None
                        and hub.worker_for("cam1").latest_result("cam1").timestamp == 1009.0)
        st = hub.camera_status("cam1")
        assert st["dropped"] > 0 and st["processed"] < st["submitted"]
    finally:
        hub.shutdown()


def test_model_error_does_not_kill_worker(profiles_dir, tmp_path):
    det = FakeDetector(fail_on=lambda f: f[0, 0, 0] == 7)
    hub, _, _ = make_hub(profiles_dir("lab", '["Lab"]'), tmp_path, detector=det)
    try:
        hub.attach("cam1", "Lab")
        assert ready(hub, "cam1")
        bad = make_frame()
        bad[0, 0, 0] = 7
        hub.submit("cam1", bad, 1.0)
        assert wait_for(lambda: hub.worker_for("cam1").batch_errors == 1)
        hub.submit("cam1", make_frame(compliant=True), 2.0)
        assert wait_for(lambda: hub.camera_status("cam1")["processed"] == 1)
        assert hub.worker_for("cam1").is_alive()
    finally:
        hub.shutdown()


def test_class_mismatch_puts_worker_in_error(profiles_dir, tmp_path):
    hub, _, _ = make_hub(profiles_dir("lab", '["Lab"]'), tmp_path,
                         detector=FakeDetector(names=("helmet", "vest")))
    try:
        hub.attach("cam1", "Lab")
        assert wait_for(lambda: hub.worker_for("cam1").state == "error")
        st = hub.camera_status("cam1")
        assert st["state"] == "error" and "tidak ada satu pun" in st["error"]
    finally:
        hub.shutdown()


def test_missing_weights_is_reported(profiles_dir, tmp_path):
    # pakai engine asli: bobot models/fake.pt tidak ada -> state error, app tetap jalan
    hub = InferenceHub(True, profiles_dir("lab", '["Lab"]'), tmp_path / "snap",
                       writer_factory=lambda: RecordingWriter())
    try:
        hub.attach("cam1", "Lab")
        assert wait_for(lambda: hub.worker_for("cam1").state == "error")
        assert hub.camera_status("cam1")["error"]
    finally:
        hub.shutdown()


def test_restarting_camera_retries_failed_model(profiles_dir, tmp_path):
    class BrokenOnce(FakeDetector):
        def load(self):
            raise FileNotFoundError("bobot belum ada")

    made = []

    def engine_factory(profile):
        det = BrokenOnce() if not made else FakeDetector()
        made.append(det)
        return InferenceEngine(det, profile.mapper)

    hub = InferenceHub(True, profiles_dir("lab", '["Lab"]'), tmp_path / "snap",
                       engine_factory=engine_factory, writer_factory=lambda: RecordingWriter())
    try:
        hub.attach("cam1", "Lab")
        assert wait_for(lambda: hub.worker_for("cam1").state == "error")
        assert "bobot belum ada" in hub.camera_status("cam1")["error"]
        hub.attach("cam2", "Lab")              # start kamera (lagi) -> model dicoba dimuat ulang
        assert ready(hub, "cam2")
        assert hub.worker_for("cam1") is hub.worker_for("cam2")   # kamera lama ikut pindah
        assert hub.camera_status("cam1")["state"] == "ready"
        assert len(made) == 2
    finally:
        hub.shutdown()


def test_no_matching_profile(profiles_dir, tmp_path):
    hub, _, _ = make_hub(profiles_dir("lab", '["Lab"]'), tmp_path)
    try:
        assert hub.attach("cam1", "Pabrik") is None
        assert hub.camera_status("cam1")["state"] == "no_profile"
    finally:
        hub.shutdown()


def test_detach_stops_processing(profiles_dir, tmp_path):
    hub, _, _ = make_hub(profiles_dir("lab", '["Lab"]'), tmp_path)
    try:
        hub.attach("cam1", "Lab")
        assert ready(hub, "cam1")
        worker = hub.worker_for("cam1")
        hub.detach("cam1")
        hub.submit("cam1", make_frame(violation=True), 1.0)
        time.sleep(0.1)
        assert worker.camera_status("cam1") is None
        assert hub.camera_status("cam1")["state"] == "detached"
    finally:
        hub.shutdown()


def test_overlay_keeps_last_boxes_on_newer_frames(profiles_dir, tmp_path):
    hub, _, _ = make_hub(profiles_dir("lab", '["Lab"]'), tmp_path)
    try:
        hub.attach("cam1", "Lab")
        assert ready(hub, "cam1")
        live = make_frame()                                   # frame kamera terbaru, belum di-inference
        assert (hub.overlay("cam1", live) == live).all()      # belum ada hasil -> apa adanya
        hub.submit("cam1", make_frame(violation=True), time.time())
        assert wait_for(lambda: hub.camera_status("cam1")["processed"] == 1)
        drawn = hub.overlay("cam1", live)
        assert not (drawn == live).all()                      # kotak hasil terakhir digambar di frame baru
        assert (live == make_frame()).all()                   # frame aslinya tidak ikut tercoret

        hub.submit("cam1", make_frame(violation=True), time.time() - 10)   # hasil basi
        assert wait_for(lambda: hub.camera_status("cam1")["processed"] == 2)
        assert (hub.overlay("cam1", live) == live).all()      # hasil > 2 dtk tidak digambar
    finally:
        hub.shutdown()


def test_wait_loaded_blocks_until_model_ready(profiles_dir, tmp_path):
    gate = threading.Event()

    class SlowLoad(FakeDetector):
        def load(self):
            gate.wait(5)

    hub, _, _ = make_hub(profiles_dir("lab", '["Lab"]'), tmp_path, detector=SlowLoad())
    try:
        hub.attach("cam1", "Lab")
        assert hub.wait_loaded("cam1", 0.2) is False      # masih loading
        gate.set()
        assert hub.wait_loaded("cam1", 5) is True
        assert hub.worker_for("cam1").state == "ready"
        assert hub.wait_loaded("kamera-tanpa-model", 0) is True
    finally:
        hub.shutdown()
