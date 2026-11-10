# Simovis – Backend

Backend platform deteksi kelengkapan APD: API (FastAPI + PostgreSQL), login, manajemen
lokasi/kamera/user, dan pipeline inference (kamera → model YOLO → catatan pelanggaran).

- [docs/API.md](docs/API.md): daftar endpoint untuk FE
- [docs/PIPELINE.md](docs/PIPELINE.md): cara kerja pipeline & cara memasang model

## Menjalankan di laptop

Butuh Python 3.10+, PostgreSQL, dan Git.

1. Ambil kode dan pasang dependensi:
   ```bash
   git clone https://github.com/ndoyy/PMLD-BE.git
   cd PMLD-BE
   git checkout dev
   python -m venv venv
   source venv/bin/activate          # Windows: venv\Scripts\activate
   pip install -r requirements.txt
   ```
2. Buat database kosong di PostgreSQL (sekali saja), lewat pgAdmin atau:
   ```bash
   psql -U postgres -c "CREATE DATABASE apd_detection;"
   ```
3. Salin `.env.example` menjadi `.env` (Windows: `copy .env.example .env`), lalu sesuaikan
   user/password di `DATABASE_URL`. Isian lain boleh dibiarkan.
4. Buat tabel dan akun Super Admin pertama:
   ```bash
   python create_tables.py
   python scripts/create_admin.py --username admin --password admin123
   ```
5. Jalankan API:
   ```bash
   uvicorn app.main:app --reload
   ```
   - Swagger (coba semua endpoint): http://localhost:8000/docs
   - Halaman uji kamera bawaan BE: http://localhost:8000/pipeline/monitor

   Jalankan satu proses saja (jangan pakai `--workers`), karena kamera dan model hidup di memori proses.

### Deteksi pelanggaran (opsional)

Tanpa langkah ini API tetap jalan dan kamera tetap tampil, hanya belum ada deteksi.

```bash
pip install -r requirements-inference.txt     # ultralytics + PyTorch (unduhan besar)
```

Unduh [yolo11n.pt](https://github.com/ultralytics/assets/releases/download/v8.3.0/yolo11n.pt)
ke folder `models/` (jadi `models/yolo11n.pt`), lalu restart uvicorn.

Profil `configs/profiles/default.yaml` sekarang memakai YOLO umum (COCO) dalam **mode uji**:
semua objek yang terdeteksi (person, car, ...) dicatat sebagai pelanggaran, supaya halaman
Violation Log punya data selama FE dibangun. Model APD dipasang programmer BE
(lihat [docs/PIPELINE.md](docs/PIPELINE.md)).

### Sumber video untuk testing

Tambah kamera lewat `POST /cameras` (atau Swagger) dengan `stream_url`:
- `"0"`: webcam laptop yang menjalankan BE;
- path file video di laptop BE, mis. `"C:/video/contoh.mp4"` (pakai `/`): diputar ulang terus seperti CCTV;
- `rtsp://...`: CCTV / IP camera.

Atau upload rekaman lewat `POST /cameras/upload`.

### Setelah pull versi baru

`create_tables.py` tidak mengubah tabel yang sudah ada. Kalau muncul error seperti
`column users.username does not exist`, berarti schema berubah: jalankan
`python create_tables.py --reset` (**semua data terhapus**), lalu `scripts/create_admin.py` lagi.

### Test

```bash
pip install -r requirements-dev.txt
pytest
```
