# Pipeline inference APD

## Alur

```
CameraWorker                     InferenceWorker                    EventWriter
(1 thread per kamera)            (1 thread per profil = 1 model)    (1 thread)

baca stream terus-menerus        slot "frame terbaru" per kamera    simpan snapshot .jpg
tiap 1/target_fps detik  ──────▶ batch inference model    ────────▶ tulis detection_logs
on_frame(cam, frame, ts)         mapping -> status frame   event
                                 debounce + cooldown
```

- Satu thread capture per kamera membaca stream tanpa henti supaya buffer RTSP
  tidak menumpuk. Tiap `1/target_fps` detik frame diserahkan ke thread inference.
- Thread inference dibuat per profil, bukan per kamera: satu model di memori dipakai
  bersama kamera-kamera yang profilnya sama, dan model hanya disentuh satu thread
  (aman tanpa lock). Profil dipilih dari **lokasi** kamera; lokasi dengan profil berbeda
  otomatis dapat thread + model sendiri.
- Antara capture dan inference cuma ada slot ukuran 1 per kamera. Kalau model lebih
  lambat dari kamera, frame lama ditimpa (dihitung `dropped`), jadi hasil selalu
  mengikuti kondisi terkini, bukan antrean yang makin telat.
- Penulisan snapshot + DB di thread terpisah, supaya DB lambat/mati tidak menahan inference.
- Kalau profil rusak atau bobot model belum ada, app tetap jalan: kamera tetap capture,
  penyebabnya terlihat di `GET /pipeline/status`.

Kode: `app/pipeline/` (hub, worker, engine, detectors, mapping, events, writer, profiles)
dan `app/services/camera_worker.py`, `app/services/camera_manager.py`.

## Uji cepat: 4 kamera + halaman monitor

1. Setup dasar sesuai [README](../README.md) (database, `.env`, `create_tables.py`, `create_admin.py`).
2. `pip install -r requirements-inference.txt`, lalu pastikan `models/yolo11n.pt` ada
   (profil `default.yaml` memakai model YOLO ini dengan mapping `passthrough`).
3. Isi kamera (maks 4, urut jadi Kamera 1–4), atau tambah lewat `POST /cameras`:
   `python scripts/setup_cameras.py 0 rtsp://... video.mp4 --location "Lab"`
   - `0`, `1`, ... = webcam di komputer yang menjalankan BE
   - `rtsp://` / `http://` = CCTV / IP camera
   - path file video = CCTV tiruan (diputar ulang terus)
4. `uvicorn app.main:app --reload`, buka `http://localhost:8000/pipeline/monitor`, login.

Halaman monitor (`app/static/monitor.html`) menampilkan untuk tiap kamera: preview
ber-anotasi (maks ±15 gambar/dtk), status koneksi, status model, fps kamera & inference,
frame yang dilewati, jumlah log, dan objek yang terdeteksi; plus 15 pelanggaran terbaru.

## Memasang model

1. `pip install -r requirements-inference.txt` (menarik ultralytics + PyTorch).
2. Taruh file bobot di `models/`, mis. `models/yolo11m_ppe_v001.pt` (folder ini di-ignore git).
3. Lihat nama kelas model:
   `python -c "from ultralytics import YOLO; print(YOLO('models/yolo11m_ppe_v001.pt').names)"`
4. Buat profil di `configs/profiles/` (contoh siap pakai untuk model APD:
   `configs/profiles/contoh/ppe_yolo11m.yaml`). Atur `weights_path`, `imgsz`, `conf`,
   `locations`, dan mapping-nya sesuai nama kelas model.
5. Uji offline tanpa DB/API:
   `python scripts/infer_video.py --video contoh.mp4 --out hasil.mp4 --jsonl hasil.jsonl`
6. Restart uvicorn, pantau `GET /pipeline/status` atau halaman monitor.

## Profil (`configs/profiles/*.yaml`)

| Bagian | Isi |
|---|---|
| `name` | nama unik profil |
| `locations` | nama lokasi (tabel `locations`) yang memakai profil ini; `"*"` = cadangan |
| `model` | `name`, `version`, `backend` (sekarang `ultralytics`), `weights_path`, `conf`, `iou`, `imgsz`, `device` |
| `mapping` | cara menerjemahkan kelas model (lihat bawah) |
| `events` | `min_consecutive`, `cooldown_seconds`, `save_snapshot`, `log_to_db` |

Pemilihan profil: nama lokasi kamera yang cocok persis (tidak peka huruf besar/kecil) menang;
kalau tidak ada, pakai profil `"*"`; kalau tidak ada juga, kamera hanya capture (status
`no_profile`). Kalau ada lebih dari satu profil `"*"`, yang dipakai file pertama menurut
urutan nama (ada peringatan di log), jadi saat model APD dijadikan cadangan, pindahkan
`default.yaml` ke `contoh/`. File di `configs/profiles/contoh/` tidak dibaca app.

Profil dibaca sekali saat app start, jadi setelah mengubah YAML, restart uvicorn
(`--reload` hanya memantau file .py). Kalau model gagal dimuat (mis. bobot belum ada),
cukup taruh bobotnya lalu stop + start salah satu kamera: model dicoba dimuat ulang.

## Mapping

Model tiap lokasi bisa punya kelas berbeda, jadi terjemahannya ada di profil, bukan di kode.
Nama kelas tidak peka huruf besar/kecil, spasi, atau tanda `-`. Hasil mapping per objek:
`label` (teks Catatan Pelanggaran), `violation_type` (kode), dan pelanggaran/patuh.

`per_class` (untuk model APD, contoh `contoh/ppe_yolo11m.yaml`): tiap kelas model diberi
`label` dan `violation: true/false`, opsional `apd_class` dan `min_confidence`. Kelas yang tidak
disebut diabaikan. `violation_type` = nama kelas huruf besar (`NO-Hardhat` → `NO_HARDHAT`).
```yaml
mapping:
  type: per_class
  classes:
    NO-Hardhat: {label: Tanpa Helm, violation: true, apd_class: Helm}
    Person:     {label: Pekerja, violation: false}
```

`passthrough` (dipakai `default.yaml` sekarang): tanpa terjemahan, nama kelas dari
`model.names` diteruskan apa adanya sebagai `label` dan `violation_type`. Opsi `violation`
(default `false`): `true` = semua deteksi dianggap pelanggaran (mode uji); `apd_class`
(default `Deteksi YOLO`). Status frame: `terdeteksi` atau `tidak_ada_objek`.

`two_condition`: tepat dua kondisi, satu `violation: false` (patuh) dan satu `violation: true`
(pelanggaran), contoh di `contoh/two_condition.yaml`. `classes` mengarahkan nama kelas model ke
salah satu kondisi; `null` berarti kelas sengaja diabaikan (mis. `person`).

Status satu frame: pelanggaran kalau ada minimal satu objek melanggar, patuh kalau semua
patuh, `tidak_ada_objek` kalau tidak ada objek.

Menambah tipe mapping baru: buat config Pydantic + subclass `BaseMapper` di
`app/pipeline/mapping.py`, lalu daftarkan di `MAPPERS`. Pipeline, tracker, dan writer tidak
perlu diubah.

## Event & penyimpanan

- Debounce: objek dengan `violation_type` yang sama harus muncul di `min_consecutive` frame
  inference berturut-turut.
- Cooldown: per kamera per `violation_type`, maksimal satu log tiap `cooldown_seconds`.
  Belum ada tracking orang, jadi dua orang melanggar bersamaan di satu kamera tercatat
  sebagai satu event.
- Pelanggaran **dan** kejadian patuh sama-sama dicatat ke `detection_logs`
  (`is_violation` true/false), supaya Rangkuman Analisis bisa menghitung patuh vs pelanggaran.
  Kolom lain: `number` (nomor urut tampilan, sequence Postgres), `label`, `violation_type`,
  `confidence`, `detected_at` (waktu frame ditangkap), `model_id`/`apd_class_id` (baris
  `ai_models`/`apd_classes`, dibuat otomatis dari profil).
- Snapshot ber-anotasi hanya untuk pelanggaran: `data/snapshots/<camera_id>/`, path-nya di
  `image_url`, disajikan lewat `GET /violations/{id}/image`.

## Video upload

`POST /cameras/upload` menyimpan file ke `data/uploads/<camera_id>.<ext>` lalu membuat kamera
`source_type: upload`. CameraWorker membaca file itu **sekali** dengan kecepatan aslinya (tidak
diulang), menunggu dulu sampai model selesai dimuat supaya awal video tidak terlewat. Setelah
habis, status kamera jadi `done`. Kalau uvicorn di-restart saat analisis belum selesai, video
dianalisis ulang dari awal.

## Endpoint pipeline

Daftar endpoint untuk FE ada di [API.md](API.md). Yang khusus pipeline (perlu login):

- `GET /pipeline/status`: profil yang dimuat, error profil, worker per model (state,
  kelas model, peringatan mapping, ms/frame, fps), per kamera (capture + hasil terakhir),
  dan status writer.
- `GET /pipeline/cameras/{camera_id}/preview.jpg`: frame kamera terbaru, ditumpuk kotak dan
  label dari hasil inference terakhir. Kotak itu dipakai terus sampai hasil berikutnya keluar
  (maks 2 detik), jadi tampilan mulus walau inference cuma ±5 kali per detik.
  `?annotated=false` = frame mentah.
- `GET /pipeline/monitor`: halaman monitor (lihat "Uji cepat").

## Testing

```
pip install -r requirements-dev.txt
pytest
```

Test memakai detector palsu dan SQLite, jadi tidak butuh model, GPU, maupun Postgres.

## Batasan saat ini

- Jalankan uvicorn dengan satu worker proses: kamera dan model hidup di memori proses.
- Snapshot & video upload disimpan di disk lokal (`data/`), belum MinIO.
- Hitungan Rangkuman Analisis = jumlah event (lihat debounce/cooldown), bukan jumlah orang unik.
