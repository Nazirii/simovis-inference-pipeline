# API Simovis (untuk FE)

Cara menjalankan BE di laptop ada di [README](../README.md). Setelah jalan, semua endpoint
bisa dicoba langsung di Swagger: http://localhost:8000/docs (klik **Authorize**, isi token).

## Aturan umum

- Base URL: `http://localhost:8000`. Path ditulis **tanpa** `/` di akhir (`/cameras`, bukan `/cameras/`).
- Body & response JSON. ID berupa UUID string.
- Waktu dari server: ISO 8601 dengan zona waktu, mis. `2026-11-10T20:14:20.349710+07:00`.
  Parameter tanggal: `YYYY-MM-DD`, dihitung dalam WIB (`TIMEZONE` di `.env`).
- CORS terbuka untuk semua origin (`CORS_ORIGINS=*`), jadi FE di `localhost:5173`/`3000` bisa langsung fetch.

### Login & token

1. `POST /auth/login` → simpan `access_token`.
2. Kirim di setiap request: header `Authorization: Bearer <access_token>`.
3. Token berlaku 12 jam. Response `401` = token hilang/kedaluwarsa → arahkan ke halaman Login.
4. Logout cukup hapus token di FE (tidak ada endpoint logout).

URL gambar & video di response (`preview_url`, `image_url`, `video_url`) berupa path relatif.
Tag `<img>`/`<video>` tidak bisa mengirim header, jadi untuk URL itu tambahkan base URL dan
token di query: `http://localhost:8000/violations/<id>/image?access_token=<token>`.

Endpoint tanpa login: `POST /auth/login`, `GET /health`.

### Error

| Kode | Arti |
|---|---|
| 400 | permintaan tidak bisa diproses (mis. format video salah, hapus akun sendiri) |
| 401 | belum login / token tidak valid |
| 403 | bukan Super Admin (khusus `/users`) |
| 404 | data tidak ditemukan |
| 409 | bentrok: nama/username sudah dipakai, lokasi masih punya kamera |
| 422 | isi request tidak valid (field kosong, terlalu panjang, UUID salah) |

Bentuk error: `{"detail": "Username atau password salah"}`. Khusus 422, `detail` berupa list:
`{"detail": [{"loc": ["body", "name"], "msg": "String should have at least 1 character", ...}]}`.

## Halaman Figma → endpoint

| Halaman | Endpoint |
|---|---|
| Login | `POST /auth/login`, `GET /auth/me` |
| Monitoring | `GET /cameras`, `GET /locations` (isi dropdown), gambar `preview_url` |
| Monitoring – Add CCTV Feed | `POST /cameras` |
| Monitoring – Add File Upload | `POST /cameras/upload` |
| PPE Analysis | `GET /cameras/{id}`, `GET /cameras/{id}/summary`, `GET /violations?camera_id=`, `preview_url` / `video_url` |
| Location Management | `GET` `POST` `PUT` `DELETE` `/locations` |
| User Management (Super Admin) | `GET` `POST` `PUT` `DELETE` `/users` |
| Violation Log | `GET /violations`, gambar `image_url` |

## Auth

### `POST /auth/login`
```json
{ "username": "admin", "password": "admin123" }
```
Response `200` (username tidak peka huruf besar/kecil):
```json
{
  "access_token": "eyJhbGciOiJIUzI1NiIs...",
  "token_type": "bearer",
  "user": {
    "id": "36af092c-44c2-4d37-aab1-7c903a686860",
    "name": "Super Admin",
    "username": "admin",
    "role": "super_admin",
    "created_at": "2026-11-10T20:13:08.816059+07:00"
  }
}
```
Salah username/password → `401 {"detail": "Username atau password salah"}`.

### `GET /auth/me`
User yang sedang login (bentuk sama dengan `user` di atas). `role`: `super_admin` | `admin`.

## Lokasi

Nama lokasi juga dipakai BE untuk memilih model AI kamera di lokasi itu (diatur programmer
di `configs/profiles/`), FE tidak perlu mengurus ini.

| Endpoint | Keterangan |
|---|---|
| `GET /locations?search=` | daftar, urut nama; `search` mencari di nama lokasi |
| `POST /locations` | body `{"name": "Ruang Konstruksi"}` (1–30 karakter) → `201` |
| `PUT /locations/{id}` | body `{"name": "..."}` |
| `DELETE /locations/{id}` | `204`; `409` kalau masih ada kamera di lokasi itu |

Item:
```json
{ "id": "530edc25-517f-4449-8769-820ef2495027", "name": "Lab Kimia", "camera_count": 1 }
```
Nama yang sama (tidak peka huruf besar/kecil) → `409 {"detail": "Lokasi 'Lab Kimia' sudah ada"}`.

## Kamera

Satu "kamera" = satu sumber video: CCTV/IP camera/webcam (`source_type: "cctv"`) atau video
yang di-upload (`source_type: "upload"`).

```json
{
  "id": "e555c26d-69da-4540-b1b3-ec8ba5a53c90",
  "name": "CAM-GERBANG",
  "location_id": "49be92c9-ede5-4bd2-9369-fd5be655d366",
  "location_name": "Gerbang Utama",
  "source_type": "upload",
  "stream_url": "data/uploads/e555c26d-69da-4540-b1b3-ec8ba5a53c90.mp4",
  "status": "active",
  "is_live": true,
  "target_fps": 5,
  "created_at": "2026-11-10T20:13:11.694701+07:00",
  "preview_url": "/pipeline/cameras/e555c26d-69da-4540-b1b3-ec8ba5a53c90/preview.jpg",
  "video_url": "/cameras/e555c26d-69da-4540-b1b3-ec8ba5a53c90/video"
}
```

| Field | Arti |
|---|---|
| `status` | `active` (dianalisis), `inactive` (di-stop), `done` (video upload selesai dianalisis) |
| `is_live` | `true` kalau BE sedang terhubung ke sumber dan membaca frame (real-time) |
| `preview_url` | JPEG frame terbaru + kotak deteksi; `404` kalau belum ada frame (kamera belum terhubung) |
| `video_url` | file video asli, khusus `upload` (`null` untuk CCTV) |

| Endpoint | Keterangan |
|---|---|
| `GET /cameras?search=&location_id=` | daftar, urut nama; `search` mencari di nama kamera **atau** nama lokasi |
| `GET /cameras/{id}` | satu kamera |
| `POST /cameras` | tambah CCTV, langsung mulai dianalisis → `201` |
| `POST /cameras/upload` | upload video, langsung mulai dianalisis → `201` |
| `GET /cameras/{id}/summary?date=YYYY-MM-DD` | Rangkuman Analisis satu hari (default hari ini) |
| `GET /cameras/{id}/video` | file video upload; mendukung seek (`Range`) |
| `DELETE /cameras/{id}` | `204`; ikut menghapus log, foto pelanggaran, dan file upload kamera itu |
| `POST /cameras/{id}/stop`, `/start` | hentikan / jalankan lagi (upload: dianalisis ulang dari awal) |

### `POST /cameras`
```json
{ "name": "CAM-01", "location_id": "530edc25-517f-4449-8769-820ef2495027", "stream_url": "rtsp://192.168.1.20:554/stream" }
```
`stream_url` boleh: `rtsp://...` / `http://...` (CCTV, IP camera), `"0"` (webcam di laptop yang
menjalankan BE), atau path file video di laptop BE (diputar ulang terus, untuk testing).
Lokasi tidak ada → `404`.

### `POST /cameras/upload`
`multipart/form-data`: `name`, `location_id`, `file` (`.mp4`, `.avi`, `.mkv`).
Video dianalisis sekali dari awal sampai akhir dengan kecepatan aslinya (video 1 menit ±1 menit),
lalu `status` jadi `done`. Format lain → `400`, file rusak → `400 {"detail": "File video tidak bisa dibaca"}`.

```js
const form = new FormData();
form.append("name", "CAM-GERBANG");
form.append("location_id", locationId);
form.append("file", fileInput.files[0]);
await fetch(`${BASE}/cameras/upload`, { method: "POST", headers: { Authorization: `Bearer ${token}` }, body: form });
// jangan set Content-Type sendiri, browser yang mengisi boundary-nya
```

Browser hanya bisa memutar MP4 (H.264) dengan andal; AVI/MKV tetap dianalisis tapi mungkin tidak
bisa diputar di `<video>`.

### `GET /cameras/{id}/summary`
```json
{ "camera_id": "e555c26d-...", "date": "2026-11-10", "total": 100, "compliant": 20, "violations": 80, "violation_rate": 0.8 }
```
`violation_rate` 0–1 (tampilkan `× 100` sebagai persen). Angka ini **jumlah kejadian yang
tercatat**, bukan jumlah orang unik (lihat Batasan).

### Menampilkan live preview
Minta ulang gambar setiap selesai dimuat (seperti `app/static/monitor.html`):
```js
function refresh() {
  img.src = `${BASE}${cam.preview_url}?access_token=${token}&t=${Date.now()}`;
}
img.onload = () => setTimeout(refresh, 100);
img.onerror = () => setTimeout(refresh, 1000);   // 404: kamera belum terhubung
refresh();
```
`?annotated=false` = frame tanpa kotak.

## Pelanggaran (Violation Log)

### `GET /violations`

| Parameter | Keterangan |
|---|---|
| `search` | cari di nama lokasi, nama kamera, atau jenis pelanggaran |
| `location_id`, `camera_id` | filter |
| `start_date`, `end_date` | `YYYY-MM-DD`, keduanya termasuk |
| `page` | mulai 1 (default 1) |
| `page_size` | 1–100 (default 20) |

Urut terbaru dulu. Jumlah halaman = `Math.ceil(total / page_size)`.
```json
{
  "items": [
    {
      "id": "06064eae-3f3d-4965-beba-6845de80e1a7",
      "number": 903,
      "camera_id": "dbd333b2-7e86-429d-80bb-19a8dea1bf4b",
      "camera_name": "CAM-LAB-01",
      "location_id": "530edc25-517f-4449-8769-820ef2495027",
      "location_name": "Lab Kimia",
      "label": "Tanpa Helm",
      "violation_type": "NO_HARDHAT",
      "confidence": 0.89,
      "detected_at": "2026-11-10T20:14:20.349710+07:00",
      "image_url": "/violations/06064eae-3f3d-4965-beba-6845de80e1a7/image"
    }
  ],
  "total": 57,
  "page": 1,
  "page_size": 20
}
```
- `number`: kolom ID di Figma (`#903`).
- `label`: kolom Catatan Pelanggaran. Dengan model uji sekarang isinya nama kelas YOLO
  (`person`, `car`, ...); setelah model APD dipasang jadi `Tanpa Helm`, `Tanpa Rompi`, dst.
- `image_url`: foto dokumentasi (sudah ada kotak deteksinya), bisa `null`.

PPE Analysis memakai endpoint yang sama dengan `camera_id` + `start_date`/`end_date` = tanggal yang dipilih.

### `GET /violations/{id}/image`
JPEG foto dokumentasi.

## User (khusus Super Admin)

Admin biasa mendapat `403` di semua endpoint `/users`.

| Endpoint | Keterangan |
|---|---|
| `GET /users?search=` | daftar, urut nama; `search` mencari di nama atau username |
| `POST /users` | tambah → `201` |
| `PUT /users/{id}` | ubah; kirim field yang diubah saja |
| `DELETE /users/{id}` | `204` |

```json
{ "name": "Salwa Diyah Nafla", "username": "naflaaa2", "role": "admin", "password": "rahasia" }
```
- `name` 1–100 karakter; `username` 3–50 karakter (huruf, angka, `_`, `.`), unik → `409` kalau dipakai;
  `role` `super_admin` | `admin` (default `admin`); `password` 6–72 karakter.
- Response tidak pernah berisi password. Item: `{id, name, username, role, created_at}`.
- Tidak bisa menghapus atau mengubah peran akun sendiri → `400`.

## Lain-lain

- `GET /health` → `{"status": "ok"}`.
- `GET /pipeline/status`: kondisi kamera & model (untuk debug BE).
- `GET /pipeline/monitor`: halaman uji bawaan BE (4 kamera + pelanggaran terbaru), login dengan akun yang sama.
- `GET /detection-logs`: log mentah (lama, tidak dipakai halaman Figma).

## Contoh helper fetch

```js
const BASE = "http://localhost:8000";

async function api(path, { method = "GET", body } = {}) {
  const token = localStorage.getItem("token");
  const res = await fetch(BASE + path, {
    method,
    headers: { "Content-Type": "application/json", ...(token ? { Authorization: `Bearer ${token}` } : {}) },
    body: body ? JSON.stringify(body) : undefined,
  });
  if (res.status === 401) { localStorage.removeItem("token"); location.href = "/login"; return; }
  if (res.status === 204) return null;
  const data = await res.json();
  if (!res.ok) throw new Error(Array.isArray(data.detail) ? data.detail[0].msg : data.detail);
  return data;
}

// const { access_token } = await api("/auth/login", { method: "POST", body: { username, password } });
// localStorage.setItem("token", access_token);
// const page = await api("/violations?page=1&page_size=10&search=helm");
```

## Batasan saat ini

- `summary` dan isi Violation Log adalah **kejadian** yang tercatat: satu jenis pelanggaran harus
  muncul 3 kali berturut-turut, lalu maksimal tercatat sekali tiap 10 detik per kamera. Belum ada
  tracking orang, jadi "100 Pekerja terdeteksi" di Figma belum bisa berarti 100 orang berbeda.
- Model sekarang YOLO umum (mode uji): semua objek terdeteksi dicatat sebagai pelanggaran, `compliant`
  selalu 0. Bentuk response tidak berubah saat model APD dipasang.
- Video upload diputar dari file aslinya (tanpa kotak). Kotak deteksi ada di `preview_url` selama
  dianalisis dan di foto dokumentasi.
- Foto & video disimpan di disk laptop BE (`data/`).
