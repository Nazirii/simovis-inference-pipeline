import time

import cv2
import numpy as np
import pytest

from app.services.camera_worker import CameraWorker

from tests.helpers import wait_for


@pytest.fixture
def video(tmp_path):
    """Video 2 detik @30 fps; index frame disimpan di kanal biru (idx * 4)."""
    path = tmp_path / "cctv_tiruan.avi"
    w = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"MJPG"), 30, (64, 48))
    for i in range(60):
        f = np.zeros((48, 64, 3), np.uint8)
        f[:, :, 0] = i * 4
        w.write(f)
    w.release()
    return str(path)


def frame_index(frame):
    return int(round(frame[:, :, 0].mean() / 4))


def test_file_is_paced_like_live_camera(video):
    got = []
    worker = CameraWorker("cam", video, target_fps=5, on_frame=lambda cid, f, ts: got.append(frame_index(f)))
    worker.start()
    time.sleep(1.5)
    worker.stop(timeout=2)
    # 1.5 dtk @5 fps -> ~7 frame, tersebar sepanjang video (tiap ~6 frame), bukan frame 0 terus
    assert 5 <= len(got) <= 10
    assert got == sorted(got) and got[-1] >= 30
    assert worker.status()["source"] == "file"


def test_file_loops(video):
    worker = CameraWorker("cam", video, target_fps=30)
    worker.start()
    assert wait_for(lambda: worker.frames_read > 70, timeout=5)   # > 60 frame -> sudah diputar ulang
    worker.stop(timeout=2)


def test_on_frame_error_does_not_kill_capture(video):
    def boom(cid, frame, ts):
        raise RuntimeError("consumer error")

    worker = CameraWorker("cam", video, target_fps=10, on_frame=boom)
    worker.start()
    assert wait_for(lambda: worker.callback_errors >= 3)
    assert worker.is_alive() and worker.status()["running"]
    worker.stop(timeout=2)
    assert not worker.is_alive()


def test_bad_source_retries_and_reports(tmp_path):
    worker = CameraWorker("cam", "rtsp://127.0.0.1:9/tidak-ada", target_fps=5)
    worker.start()
    assert wait_for(lambda: worker.last_error is not None, timeout=10)
    assert worker.is_alive() and not worker.connected
    worker.stop(timeout=3)


def test_numeric_stream_url_is_webcam_index():
    worker = CameraWorker("cam", "0", target_fps=5)
    assert worker.is_webcam and not worker.is_file
    assert worker.status()["source"] == "webcam"
    assert CameraWorker("cam", "rtsp://10.0.0.5/live").status()["source"] == "stream"


def test_missing_webcam_is_reported_not_fatal():
    worker = CameraWorker("cam", "9", target_fps=5)    # tidak ada /dev/video9
    worker.start()
    assert wait_for(lambda: worker.last_error is not None, timeout=10)
    assert worker.is_alive() and not worker.connected
    worker.stop(timeout=3)


def test_latest_frame_follows_camera_not_inference_rate(video):
    sent = []
    worker = CameraWorker("cam", video, target_fps=1, on_frame=lambda cid, f, ts: sent.append(frame_index(f)))
    worker.start()
    time.sleep(0.6)
    idx = frame_index(worker.get_frame())
    worker.stop(timeout=2)
    assert len(sent) == 1          # ke model baru 1 frame (target 1 fps)
    assert idx >= 10               # tapi frame untuk preview terus maju (~30 fps)


def test_upload_plays_once_then_calls_on_end(video):
    ended = []
    worker = CameraWorker("cam", video, target_fps=30, loop_file=False, on_end=ended.append)
    worker.start()
    worker.join(timeout=5)                         # video 2 dtk, tidak diulang
    assert not worker.is_alive() and worker.finished and ended == ["cam"]
    assert worker.frames_read == 60


def test_upload_waits_for_model_before_reading(video):
    ready = {"v": False}
    got = []
    worker = CameraWorker("cam", video, target_fps=30, loop_file=False,
                          on_frame=lambda cid, f, ts: got.append(frame_index(f)),
                          wait_ready=lambda t: (time.sleep(min(t, 0.05)), ready["v"])[1])
    worker.start()
    time.sleep(0.5)
    assert worker.frames_read == 0 and got == []   # model belum siap -> belum baca
    ready["v"] = True
    worker.join(timeout=5)
    assert got[0] == 0                             # analisis mulai dari frame pertama
    assert worker.finished


def test_stop_while_waiting_for_model(video):
    worker = CameraWorker("cam", video, loop_file=False, wait_ready=lambda t: (time.sleep(min(t, 0.05)), False)[1])
    worker.start()
    worker.stop(timeout=2)
    assert not worker.is_alive() and not worker.finished
