# RDM Universal Form Filler

![Version](https://img.shields.io/badge/version-1.0.0-blue)
![Author](https://img.shields.io/badge/author-Lutfi%20Fuadi%20Majid-green)
![Organization](https://img.shields.io/badge/org-Hamiqeis%20Edukasi%20Digital-orange)
![License](https://img.shields.io/badge/license-MIT-yellow)

Script otomatisasi **universal** untuk menginput data ke sistem **RDM (Raport Digital Madrasah)** menggunakan Python dan Playwright.

**Bisa dipakai untuk form apa saja:** Siswa, Guru, Nilai, Absensi, dan form custom lainnya.

## 🎯 Fitur

- ✅ **Universal** - Satu script untuk semua jenis form
- ✅ **Config-driven** - Definisi form di JSON, data di CSV/Excel
- ✅ Login otomatis ke sistem RDM
- ✅ Mendukung multiple tipe field: text, select, date, number, textarea, checkbox
- ✅ Validasi required fields sebelum submit
- ✅ Dry-run mode untuk test tanpa submit
- ✅ Konfigurasi via file `.env` (aman untuk kredensial)
- ✅ Mode headless/non-headless untuk debugging
- ✅ Ringkasan hasil: success/failed count + error details

## 📋 Prasyarat

- Python 3.10+
- Playwright browsers (Chromium)

## 🚀 Instalasi

```bash
# 1. Navigate to project
cd D:\Project\rdm-auto-siswa

# 2. Activate virtual environment
venv\Scripts\activate

# 3. Install dependencies
pip install -r requirements.txt

# 4. Install Playwright browsers
playwright install chromium
```

## 📁 Struktur Project

```
rdm-auto-siswa/
├── main.py                 # Script universal utama
├── create_sample_data.py   # Generator data sample (legacy)
├── requirements.txt        # Python dependencies
├── .env                    # Konfigurasi environment (URL, credential)
├── README.md               # Dokumentasi ini
├── forms/                  # Definisi form (JSON)
│   ├── siswa.json
│   ├── nilai.json
│   ├── guru.json
│   └── absensi.json
├── data/                   # Data input (CSV/Excel)
│   ├── siswa.csv
│   ├── nilai.csv
│   ├── guru.csv
│   └── absensi.csv
└── venv/                   # Virtual environment
```

## ⚙️ Konfigurasi

### 1. File `.env` (WAJIB DIEDIT)

```env
# URL RDM sekolah Anda
RDM_URL=https://rdm.sekolah.sch.id
LOGIN_URL=https://rdm.sekolah.sch.id/login

# Kredensial login RDM
USERNAME=admin_rdm_anda
PASSWORD=password_anda

# Pengaturan browser
HEADLESS=false          # true = tanpa UI, false = dengan UI (untuk debugging)
SLOW_MO=100             # Delay antar aksi (ms)
TIMEOUT=30000           # Timeout default (ms)

# Selector login (biasanya standar)
SEL_USER='input[name="username"]'
SEL_PASS='input[name="password"]'
SEL_LOGIN_BTN='button[type="submit"]'
SEL_DASHBOARD='.dashboard, #sidebar, .navbar'
```

### 2. Folder `forms/` - Definisi Form (JSON)

Setiap form punya file JSON sendiri di `forms/`. Contoh struktur:

```json
{
  "name": "nilai",
  "description": "Form Input Nilai Siswa",
  "url": "https://rdm.sekolah.sch.id/proktor/nilai/tambah",
  "container": "form#form_nilai, form[id*='nilai']",
  "fields": {
    "tahun_ajaran": {
      "label": "Tahun Ajaran",
      "selector": "select[name=\"tahun_ajaran\"]",
      "type": "select",
      "required": true
    },
    "nilai_angka": {
      "label": "Nilai Angka",
      "selector": "input[name=\"nilai_angka\"]",
      "type": "number",
      "required": true,
      "validation": { "min": 0, "max": 100 }
    }
  },
  "buttons": {
    "submit": "button[type=\"submit\"], button:has-text(\"Simpan\")",
    "cancel": "button:has-text(\"Batal\")"
  },
  "success_indicators": [".swal2-success", ".alert-success", "text=Berhasil"],
  "error_indicators": [".swal2-error", ".alert-danger", "text=Gagal"]
}
```

**Field Properties:**
| Property | Required | Description |
|----------|----------|-------------|
| `label` | Ya | Label tampilan untuk logging |
| `selector` | Ya | CSS selector (Playwright) |
| `type` | Ya | `text`, `select`, `date`, `number`, `textarea`, `checkbox`, `email` |
| `required` | Ya | `true`/`false` - validasi sebelum submit |
| `options` | Select only | Object mapping value->label untuk dropdown |
| `validation` | number only | `{min, max}` untuk validasi angka |
| `readonly` | Optional | `true` jika field read-only (skip fill) |
| `multiple` | Select only | `true` untuk multi-select |

### 3. Folder `data/` - Data Input (CSV/Excel)

Nama kolom CSV **harus cocok** dengan nama field di JSON (case-insensitive).

Contoh `data/nilai.csv`:
```csv
TAHUN_AJARAN,SEMESTER,ROMBEL,MAPEL,NIS,NAMA_SISWA,NILAI_ANGKA,NILAI_HURUF,PREDIKAT,DESKRIPSI
2024/2025,1,XII.F-1,Matematika,1311327300010001,YASYFA RUMAISHA FAWWAZ,85,B,A,Sangat memahami konsep
```

## 🏃 Cara Menjalankan

### 1. Lihat form yang tersedia
```bash
python main.py --list-forms
```

Output:
```
📋 Available Forms:
------------------------------------------------------------
  absensi          - Form Input Absensi Siswa
                     URL: https://rdm.sekolah.sch.id/proktor/absensi/tambah
                     Fields: 11
  guru             - Form Input Data Guru
                     URL: https://rdm.sekolah.sch.id/proktor/guru/tambah
                     Fields: 12
  nilai            - Form Input Nilai Siswa
                     URL: https://rdm.sekolah.sch.id/proktor/nilai/tambah
                     Fields: 10
  siswa            - Form Input Data Siswa
                     URL: https://rdm.sekolah.sch.id/proktor/siswa/tambah
                     Fields: 14
```

### 2. Lihat data file yang tersedia
```bash
python main.py --list-data
```

Output:
```
📁 Available Data Files:
------------------------------------------------------------
  absensi.csv
  guru.csv
  nilai.csv
  siswa.csv
```

### 3. Dry-run (validasi saja, tidak submit)
```bash
python main.py siswa siswa.csv --dry-run
```

### 4. Jalankan otomatisasi untuk real
```bash
# Input siswa
python main.py siswa siswa.csv

# Input nilai
python main.py nilai nilai.csv

# Input guru
python main.py guru guru.csv

# Input absensi
python main.py absensi absensi.csv
```

### 5. Pakai file Excel (.xlsx)
```bash
python main.py siswa siswa.xlsx
```

## 🔧 Menambah Form Baru

1. Buat file JSON di `forms/` (contoh: `forms/ekstrakurikuler.json`)
2. Definisikan field-fieldnya sesuai form RDM
3. Siapkan data CSV di `data/ekstrakurikuler.csv`
4. Jalankan: `python main.py ekstrakurikuler ekstrakurikuler.csv`

## 🎨 Custom Selector Tips

Cari selector di browser:
1. Buka RDM di Chrome
2. F12 → Inspect element pada field form
3. Right-click → Copy → Copy selector
4. Paste ke JSON `selector` field

**Best practice selector:**
- Pakai `name` attribute: `input[name="nis"]`
- Pakai `placeholder`: `input[placeholder*="NIS" i]` (case-insensitive)
- Pakai `id`: `#nis`
- Fallback multiple: `input[name="nis"], input[placeholder*="NIS" i]`

## 📦 Requirements

```
playwright>=1.40.0
pandas>=2.0.0
openpyxl>=3.1.0
python-dotenv>=1.0.0
```

Install:
```bash
pip install -r requirements.txt
playwright install chromium
```

## 📝 Contoh Output

```
🚀 RDM Universal Form Filler - Form Input Nilai Siswa
   Form: nilai
   Target: https://rdm.sekolah.sch.id/proktor/nilai/tambah
   Records: 10
   Headless: False

[INFO] Login to https://rdm.sekolah.sch.id/login
[SUCCESS] Login successful!

============================================================
[1/10] Form Input Nilai Siswa: YASYFA RUMAISHA FAWWAZ
============================================================
[INFO] Navigating to form: https://rdm.sekolah.sch.id/proktor/nilai/tambah
[INFO] Filling form fields...
  ✓ Tahun Ajaran: 2024/2025
  ✓ Semester: 1
  ✓ Rombel/Kelas: XII.F-1
  ✓ Mata Pelajaran: Matematika
  ✓ NIS Siswa: 1311327300010001
  ✓ Nilai Angka: 85
  ✓ Predikat: A
  ✓ Deskripsi/Keterangan: Sangat memahami konsep
[INFO] Submitting form...
[SUCCESS] Form submitted successfully!
[SUCCESS] Record 1 processed

...

============================================================
📊 SUMMARY
============================================================
Form: Form Input Nilai Siswa
Total: 10
Success: 10
Failed: 0
============================================================
```

## ⚠️ Catatan Penting

1. **Gunakan dengan bijak** - Untuk keperluan administrasi sekolah yang sah
2. **Backup data** - Selalu backup sebelum proses massal
3. **Test dulu** - Coba `--dry-run` lalu 1-2 record sebelum massal
4. **Selector unik** - Pastikan selector di JSON cukup spesifik
5. **Rate limiting** - Delay 2 detik antar submit (bisa diubah di code)
6. **CAPTCHA** - Script tidak handle CAPTCHA, matikan di RDM jika perlu

## 🐛 Troubleshooting

| Masalah | Solusi |
|---------|--------|
| Selector tidak cocok | Inspect element di browser, update `selector` di JSON |
| Login gagal | Cek kredensial `.env`, cek selector login |
| Timeout | Tambah `TIMEOUT` dan `SLOW_MO` di `.env` |
| Field required kosong | Cek nama kolom CSV cocok dengan field JSON (case-insensitive) |
| Dropdown tidak terisi | Pastikan `value` di CSV cocok dengan `options` di JSON |

## 🛠️ Rebuild Executable (`.exe`) Mandiri

Jika ada pembaruan pada `main.py` atau `gui.py` dan Anda ingin membangun ulang `RDM_Auto_Filler.exe`:

1. Tutup aplikasi `RDM_Auto_Filler.exe` jika sedang berjalan.
2. **Cara praktis:** Double-click file `Build_EXE.bat` di folder `D:\Project\rdm-auto-siswa`, atau jalankan manual lewat **CMD / PowerShell**:
   ```powershell
   venv\Scripts\python.exe -m PyInstaller --noconfirm RDM_Auto_Filler.spec
   ```
3. Tunggu hingga muncul pesan `[SUKSES] Build selesai!` / `Build complete!`. File `.exe` terbaru tersedia di `dist\RDM_Auto_Filler.exe`.

---

**Dibuat untuk memudahkan operator RDM Madrasah** 🏫

---

**RDM Auto Filler v1.0.0**  
© 2025 Hamiqeis Edukasi Digital — Developed by Lutfi Fuadi Majid