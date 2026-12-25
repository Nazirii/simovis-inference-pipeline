# SIMOVIS: realtime PPE detection pipeline

![Illustration: a factory worker without safety gear, with detection boxes and class labels](docs/images/banner.jpg)

Turns CCTV, webcam, or video into a record of safety equipment violations: it runs a YOLO model on several cameras at once, filters the detections into events, and stores them with photo evidence.

**My role:** AI Ops. I built this pipeline to connect a teammate's trained PPE model to live cameras, the database, and the API.
**Team project:** SIMOVIS, PMLD course project at DTEDI UGM. Team repositories: [backend](https://github.com/Nazirii/simovis-backend), [frontend](https://github.com/Nazirii/simovis-frontend). This repository is my own implementation of the inference side with its API. The team's final system, linked above, uses different inference code.

## Highlights

- **Stays realtime:** each camera keeps only its newest frame, so a slow model never builds a growing delay.
- **Batch inference:** cameras that use the same model share one copy of it, and their latest frames are processed in one batch.
- **Nothing blocks:** capture, inference, and database writing run in separate threads.
- **Clean events:** a violation must appear in 3 frames in a row, then has a 10 second cooldown, so one person does not create hundreds of logs.
- **Swap models without code:** YAML profiles choose the model, thresholds, and class meaning for each location.
- **Fault tolerant:** streams reconnect with backoff, and the app keeps running if a model or database write fails.
- **Observable:** a status endpoint and monitor page show FPS, inference time, and dropped frames.

## Architecture

```mermaid
flowchart LR
  C[Capture thread per camera] -->|newest frame| I[Inference thread per model, batched]
  I --> M[Class mapping] --> E[Debounce and cooldown] --> W[Writer thread]
  W --> DB[(PostgreSQL)]
  W --> S[Evidence snapshots]
  I --> P[Annotated preview]
  API[FastAPI] --> DB
  API --> P
```

Details: [docs/PIPELINE.md](docs/PIPELINE.md) and [docs/API.md](docs/API.md) (Indonesian).

## Live video in the team product

I also added annotated live video to the team product: in the backend, an MJPEG stream at the camera frame rate with the latest inference boxes drawn on top, encoded only when someone is watching and shared between viewers; in the frontend, the live view and the server routes that relay the stream.

## Tech stack

Python, FastAPI, Ultralytics YOLO, OpenCV, PostgreSQL, SQLAlchemy, pytest.

## Run locally

Requires Python 3.10+ and PostgreSQL.

```bash
python -m venv venv && source venv/bin/activate
pip install -r requirements.txt -r requirements-inference.txt
cp .env.example .env          # set DATABASE_URL
python create_tables.py
python scripts/create_admin.py --username admin --password <password>
uvicorn app.main:app          # one process only
```

Monitor page: `http://localhost:8000/pipeline/monitor`. Tests (fake detector, no GPU needed): `pip install -r requirements-dev.txt && pytest`.

## Model

Weights are not included. The default profile is a test mode that uses a generic `yolo11n.pt` placed in `models/`. The PPE profile example for the team's YOLO11m model (14 classes) is in `configs/profiles/contoh/`.

## Limitations

- No tracking per person in this version.
- Evidence files are stored on local disk.
- No accuracy or speed benchmark is published yet.
