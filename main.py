#!/usr/bin/env python3
"""
RDM Universal Form Filler - Generic automation for any form type
Supports: siswa, guru, nilai, absensi, dan form custom lainnya
"""

import asyncio
import json
import csv
import argparse
import sys
import threading
from pathlib import Path
from typing import Dict, List, Any, Optional, Tuple
from playwright.async_api import async_playwright
from dotenv import load_dotenv
import os
import re
import time
from datetime import datetime

# Resolve base directory (supports both normal Python and PyInstaller frozen exe)
if getattr(sys, "frozen", False):
    BASE_DIR = Path(sys.executable).resolve().parent
else:
    BASE_DIR = Path(__file__).resolve().parent

# Load environment variables (override=True so .env USERNAME overrides Windows USERNAME)
load_dotenv(dotenv_path=BASE_DIR / ".env", override=True)

# Configuration from .env
RDM_URL = os.getenv("RDM_URL", "https://rdm.sekolah.sch.id")
LOGIN_URL = os.getenv("LOGIN_URL", "https://rdm.sekolah.sch.id/login")
USERNAME = os.getenv("USERNAME", "admin_rdm_anda")
PASSWORD = os.getenv("PASSWORD", "password_anda")
HEADLESS = os.getenv("HEADLESS", "false").lower() == "true"
SLOW_MO = int(os.getenv("SLOW_MO", "100"))
TIMEOUT = int(os.getenv("TIMEOUT", "30000"))
BROWSER_CHANNEL = os.getenv("BROWSER_CHANNEL", "auto").strip().lower()

# App metadata
__version__ = "1.0.17.1"
__author__ = "Lutfi Fuadi Majid"
__organization__ = "Hamiqeis Edukasi Digital"
__copyright__ = f"© 2025 {__organization__} — Developed by {__author__}"

# Persistent browser profile (save login session)
# Set via .env: PERSISTENT_PROFILE=true untuk aktifkan
PERSISTENT_PROFILE = os.getenv("PERSISTENT_PROFILE", "false").lower() == "true"
PROFILE_DIR = os.getenv("PROFILE_DIR", str(BASE_DIR / "browser_profile"))

# Login selectors
SEL_USER = os.getenv('SEL_USER', 'input[name="username"]')
SEL_PASS = os.getenv('SEL_PASS', 'input[name="password"]')
SEL_LOGIN_BTN = os.getenv('SEL_LOGIN_BTN', 'button[type="submit"]')
SEL_DASHBOARD = os.getenv('SEL_DASHBOARD', '.dashboard, #sidebar, .navbar')
# RDM login page year/semester selectors (for versions that require them)
SEL_TAHUN_AJARAN = os.getenv('SEL_TAHUN_AJARAN', 'select[name="tahunajaran"]')
SEL_SEMESTER = os.getenv('SEL_SEMESTER', 'select[name="semester"]')
# Dashboard URL after login (some RDM versions redirect to /apps/guru/dashboard)
DASHBOARD_URL = os.getenv('DASHBOARD_URL', '').strip()


def resolve_form_url(raw_url: str, base_url: str = "") -> str:
    """Resolve a form URL against the active RDM base URL, preserving path/query/fragment."""
    from urllib.parse import urlsplit, urlunsplit

    raw = (raw_url or "").strip()
    if not raw or raw == "-":
        return raw
    target_base = (base_url or RDM_URL or "").strip().rstrip("/")
    if not target_base:
        return raw
    base_parts = urlsplit(target_base)
    raw_parts = urlsplit(raw)
    if not base_parts.scheme or not base_parts.netloc or not raw_parts.scheme:
        return raw
    return urlunsplit((base_parts.scheme, base_parts.netloc, raw_parts.path, raw_parts.query, raw_parts.fragment))


class FormDefinition:
    """Represents a form definition loaded from JSON"""
    
    def __init__(self, data: dict):
        self.name = data["name"]
        self.description = data["description"]
        self.mode = data.get("mode", "standard")
        self.nilai_mode = data.get("nilai_mode", "")
        self.url = data["url"]
        self.container = data["container"]
        self.fields = data["fields"]
        self.buttons = data["buttons"]
        self.success_indicators = data["success_indicators"]
        self.error_indicators = data["error_indicators"]
    
    def get_field_config(self, field_name: str) -> dict:
        return self.fields.get(field_name, {})
    
    def get_required_fields(self) -> List[str]:
        return [k for k, v in self.fields.items() if v.get("required", False)]


FIELD_ALIASES: Dict[str, List[str]] = {
    "nis": ["nis", "nis lokal", "nis_lokal"],
    "nisn": ["nisn"],
    "nama": ["nama", "nama lengkap", "nama siswa", "nama_siswa"],
    "nama_siswa": ["nama_siswa", "nama siswa", "nama"],
    "jk": ["jk", "jenis kelamin", "jenis_kelamin"],
    "tempat_lahir": ["tempat_lahir", "tempat lahir"],
    "tgl_lahir": ["tgl_lahir", "tgl lahir", "tgl lahir (dd-mm-yyyy)", "tanggal lahir"],
    "alamat": ["alamat", "alamat siswa"],
    "hp": ["hp", "nomor hp", "no hp", "no. hp"],
    "nama_ayah": ["nama_ayah", "nama ayah"],
    "nama_ibu": ["nama_ibu", "nama ibu"],
    "nip": ["nip", "nuptk", "nip/nuptk"],
    "nilai_angka": ["nilai_angka", "nilai angka", "nilai"],
    "mapel": ["mapel", "mata pelajaran", "mata_pelajaran"],
    "tp_lm_ke": ["tp_lm_ke", "tp/lm ke", "tp ke", "sumatif ke"],
    "sakit": ["sakit", "s"],
    "ijin": ["ijin", "izin", "i"],
    "alpa": ["alpa", "alpha", "tanpa keterangan", "a"],
    "catatan": ["catatan", "catatan wali kelas", "catatan_wali_kelas", "catatan_walas", "keterangan"],
    "bobot": ["bobot", "bobot nilai", "weight", "persentase", " prosentase"],
}


def resolve_field_value(row: Dict[str, Any], field_name: str) -> Any:
    """Resolve a form field value from a row using exact or alias column names."""
    row_lower = {
        str(k).strip().lower(): ("" if v is None else v)
        for k, v in row.items()
        if k is not None
    }
    candidates = [field_name.lower()] + FIELD_ALIASES.get(field_name.lower(), [])
    for key in candidates:
        if key in row_lower and str(row_lower[key]).strip() != "":
            return row_lower[key]
    return None


def normalize_date_value(val: Any) -> str:
    """Convert dd-mm-yyyy or dd/mm/yyyy into yyyy-mm-dd for HTML date inputs."""
    text = str(val).strip()
    m = re.match(r"^(\d{1,2})[-/](\d{1,2})[-/](\d{4})$", text)
    if m:
        d, mo, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
        try:
            return datetime(y, mo, d).strftime("%Y-%m-%d")
        except ValueError:
            pass
    return text


class DataLoader:
    """Load data from CSV/Excel files"""
    
    @staticmethod
    def load_csv(filepath: Path) -> List[Dict[str, Any]]:
        with open(filepath, 'r', encoding='utf-8') as f:
            reader = csv.DictReader(f)
            return list(reader)
    
    @staticmethod
    def _is_rdm_sumatif_template(wb) -> bool:
        """Detect official RDM Kemenag multi-sheet Sumatif template (SUM 1..SUM 15)."""
        if any(re.match(r"^sum\s*\d+$", s.strip(), re.IGNORECASE) for s in wb.sheetnames):
            return True
        first_ws = wb[wb.sheetnames[0]]
        for row in first_ws.iter_rows(min_row=1, max_row=6, max_col=8, values_only=True):
            for val in row:
                if val is not None and "template nilai sumatif" in str(val).strip().lower():
                    return True
        return False

    @staticmethod
    def _load_rdm_sumatif_workbook(wb) -> List[Dict[str, Any]]:
        """Parse official RDM Kemenag Sumatif Excel workbook across all SUM sheets."""
        records: List[Dict[str, Any]] = []
        loaded_sheets: List[str] = []
        header_markers = {"no", "id siswa", "nis", "nisn", "nama", "nilai"}

        for sheet_name in wb.sheetnames:
            ws = wb[sheet_name]
            tp_match = re.search(r"(\d+)", sheet_name)
            tp_ke = tp_match.group(1) if tp_match else "1"

            kelas_meta = ""
            mapel_meta = ""
            materi_meta = ""
            nama_sumatif_meta = ""
            kktp_meta = ""
            header_row_idx: Optional[int] = None
            headers: List[str] = []

            # Inspect top rows (1..12) for metadata and table header
            top_rows = list(ws.iter_rows(min_row=1, max_row=12, max_col=12, values_only=True))
            for r_idx, row in enumerate(top_rows, start=1):
                cells_lower = {
                    str(c).strip().lower()
                    for c in row
                    if c is not None and str(c).strip() != ""
                }
                if len(cells_lower & header_markers) >= 3:
                    header_row_idx = r_idx
                    headers = [
                        str(c).strip() if c is not None else f"col_{i}"
                        for i, c in enumerate(row)
                    ]
                    break

                # Extract metadata label -> first non-empty value to its right on same row
                for c_idx, cell_val in enumerate(row):
                    if cell_val is None:
                        continue
                    label = str(cell_val).strip().lower().rstrip(":")
                    if label not in ("nama", "kelas/mapel", "materi", "kktp"):
                        continue
                    right_val = ""
                    for rv in row[c_idx + 1:]:
                        if rv is not None and str(rv).strip() != "":
                            right_val = str(rv).strip()
                            break
                    if not right_val:
                        continue
                    if label == "kelas/mapel":
                        if "/" in right_val:
                            k_part, m_part = right_val.split("/", 1)
                            kelas_meta = k_part.strip()
                            mapel_meta = m_part.strip()
                        else:
                            kelas_meta = right_val
                    elif label == "materi":
                        materi_meta = right_val
                    elif label == "kktp":
                        kktp_meta = right_val
                    elif label == "nama":
                        nama_sumatif_meta = right_val

            if header_row_idx is None:
                continue

            # Find Nilai column index
            nilai_idx = None
            for idx, h in enumerate(headers):
                if h.strip().lower() in ("nilai", "nilai_angka", "nilai angka"):
                    nilai_idx = idx
                    break

            sheet_count = 0
            for row in ws.iter_rows(min_row=header_row_idx + 1, max_col=len(headers), values_only=True):
                if all(v is None or str(v).strip() == "" for v in row):
                    continue
                if nilai_idx is not None:
                    n_val = row[nilai_idx] if nilai_idx < len(row) else None
                    if n_val is None or str(n_val).strip() == "":
                        continue

                rec: Dict[str, Any] = {}
                for i, h in enumerate(headers):
                    val = row[i] if i < len(row) else None
                    rec[h] = "" if val is None else str(val).strip()

                no_val = str(rec.get("No", "")).strip().lower()
                if no_val == "contoh":
                    continue

                if kelas_meta and not str(rec.get("Kelas", "")).strip():
                    rec["Kelas"] = kelas_meta
                if mapel_meta and not str(rec.get("Mapel", "")).strip():
                    rec["Mapel"] = mapel_meta
                rec["TP/LM Ke"] = tp_ke
                rec["Materi"] = materi_meta or nama_sumatif_meta or "Capaian Pembelajaran"
                rec["KKTP"] = kktp_meta or "70"
                rec["Jenis"] = "Sumatif"
                records.append(rec)
                sheet_count += 1

            if sheet_count > 0:
                loaded_sheets.append(f"{sheet_name} ({sheet_count})")

        if loaded_sheets:
            print(f"[INFO] Template RDM Sumatif terbaca: {', '.join(loaded_sheets)}")
        else:
            print("[WARNING] Template RDM Sumatif terbaca, tetapi belum ada kolom Nilai yang terisi.")
        return records

    @staticmethod
    def load_excel(filepath: Path) -> List[Dict[str, Any]]:
        import openpyxl
        import pandas as pd

        try:
            wb = openpyxl.load_workbook(filepath, read_only=True, data_only=True)
            try:
                if DataLoader._is_rdm_sumatif_template(wb):
                    return DataLoader._load_rdm_sumatif_workbook(wb)
            finally:
                wb.close()
        except Exception as exc:
            print(f"[WARNING] Pengecekan template RDM dilewati ({exc}), menggunakan pembacaan Excel standar.")

        # Inspect first 10 rows to detect if header is below title rows (e.g. template_nilai.xlsx)
        raw_df = pd.read_excel(filepath, header=None, nrows=10, dtype=str)
        header_row = 0
        header_markers = {"nis", "nis lokal", "nisn", "nama", "nip", "nuptk", "nilai", "kelas", "jenis", "sumatif", "sas"}
        for idx, row in raw_df.iterrows():
            cells = {str(c).strip().lower() for c in row.values if not pd.isna(c)}
            if len(cells & header_markers) >= 2:
                header_row = int(idx)
                break

        df = pd.read_excel(filepath, header=header_row, dtype=str)
        df.columns = [str(c).strip() for c in df.columns]
        records = []
        for rec in df.to_dict("records"):
            cleaned = {k: ("" if pd.isna(v) else v) for k, v in rec.items()}
            # Skip example rows like "Contoh" in template_guru.xlsx or completely empty rows
            no_val = str(cleaned.get("No", "")).strip().lower()
            if no_val == "contoh":
                continue
            if all(str(v).strip() == "" for v in cleaned.values()):
                continue
            records.append(cleaned)
        return records
    
    @classmethod
    def load(cls, filepath: Path) -> List[Dict[str, Any]]:
        ext = filepath.suffix.lower()
        if ext == '.csv':
            return cls.load_csv(filepath)
        elif ext in ('.xlsx', '.xls'):
            return cls.load_excel(filepath)
        else:
            raise ValueError(f"Unsupported file format: {ext}")


def format_duration(seconds: float) -> str:
    """Format duration in seconds into human-readable Indonesian text."""
    total_sec = int(round(seconds))
    mins, secs = divmod(total_sec, 60)
    hours, mins = divmod(mins, 60)
    if hours > 0:
        return f"{hours} jam {mins} menit {secs} detik"
    if mins > 0:
        return f"{mins} menit {secs} detik"
    return f"{seconds:.1f} detik"


class AutomationStopped(Exception):
    """Raised when automation is stopped cooperatively by the user."""


class RDMFormFiller:
    """Main automation class"""
    
    def __init__(self, form_def: FormDefinition, data: List[Dict[str, Any]]):
        self.form_def = form_def
        self.data = data
        self.browser = None
        self.context = None
        self.page = None
        self.playwright = None
        self.success_count = 0
        self.failed_count = 0
        self.errors = []
        self.on_user_info = None
        self.on_confirm_kirim = None
        self.logged_in_name = ""
        self.teacher_subjects = []
        self.walas_class: Optional[str] = None
        self.start_time: Optional[float] = None
        self.elapsed_seconds: Optional[float] = None
        self.pause_event: Optional[threading.Event] = None
        self.stop_event: Optional[threading.Event] = None

    async def _check_pause_stop(self):
        """Check cooperative pause and stop signals."""
        if self.stop_event and self.stop_event.is_set():
            raise AutomationStopped("Otomatisasi dihentikan oleh pengguna.")
        if self.pause_event and self.pause_event.is_set():
            print("[INFO] ⏸️  Otomatisasi dijeda...")
            while self.pause_event.is_set():
                if self.stop_event and self.stop_event.is_set():
                    raise AutomationStopped("Otomatisasi dihentikan oleh pengguna.")
                await asyncio.sleep(0.15)
            print("[INFO] ▶️  Otomatisasi dilanjutkan.")

    async def _sleep_with_check(self, seconds: float):
        """Sleep in short intervals so pause/stop respond promptly."""
        remaining = max(0.0, float(seconds))
        while remaining > 0:
            await self._check_pause_stop()
            step = min(0.2, remaining)
            await asyncio.sleep(step)
            remaining -= step
    
    async def __aenter__(self):
        await self.start()
        return self
    
    async def __aexit__(self, exc_type, exc_val, exc_tb):
        # Only close if not explicitly kept open
        if not getattr(self, 'keep_open', False):
            await self.close()
    
    async def start(self):
        self.playwright = await async_playwright().start()
        launch_kwargs = {
            "headless": HEADLESS,
            "slow_mo": SLOW_MO,
        }
        chromium_launch_kwargs = {
            **launch_kwargs,
            "args": ["--start-maximized"] if not HEADLESS else [],
        }
        channel = BROWSER_CHANNEL

        # Determine browser type and channel
        # chromium-based: "chrome", "msedge", "chromium"
        # firefox: "firefox"
        # auto: try chromium-based first, then firefox
        is_chromium = channel in ("auto", "chrome", "msedge", "chromium")
        is_firefox = channel == "firefox"

        # === PERSISTENT PROFILE: Simpan session login ===
        if PERSISTENT_PROFILE:
            profile_path = Path(PROFILE_DIR)
            profile_path.mkdir(parents=True, exist_ok=True)
            print(f"[INFO] Mode persistent profile AKTIF")
            print(f"[INFO] Profile directory: {profile_path}")

            if channel == "auto":
                # Try chromium-based browsers first (Chrome, Edge)
                for candidate in ("msedge", "chrome", None):
                    try:
                        if candidate:
                            self.context = await self.playwright.chromium.launch_persistent_context(
                                user_data_dir=str(profile_path),
                                channel=candidate,
                                no_viewport=True,
                                **chromium_launch_kwargs
                            )
                            print(f"[INFO] Menggunakan browser: {candidate} (persistent)")
                        else:
                            self.context = await self.playwright.chromium.launch_persistent_context(
                                user_data_dir=str(profile_path),
                                no_viewport=True,
                                **chromium_launch_kwargs
                            )
                            print("[INFO] Menggunakan browser: chromium (persistent)")
                        break
                    except Exception:
                        if candidate is None:
                            # Fallback to Firefox
                            try:
                                self.context = await self.playwright.firefox.launch_persistent_context(
                                    user_data_dir=str(profile_path),
                                    no_viewport=True,
                                    **launch_kwargs
                                )
                                print("[INFO] Menggunakan browser: firefox (persistent)")
                                break
                            except Exception:
                                raise
            elif is_chromium:
                # Chrome, Edge, or Chromium
                chromium_channel = None if channel in ("auto", "chromium") else channel
                self.context = await self.playwright.chromium.launch_persistent_context(
                    user_data_dir=str(profile_path),
                    channel=chromium_channel,
                    no_viewport=True,
                    **chromium_launch_kwargs
                )
                print(f"[INFO] Menggunakan browser: {chromium_channel or 'chromium'} (persistent)")
            else:
                # Firefox
                self.context = await self.playwright.firefox.launch_persistent_context(
                    user_data_dir=str(profile_path),
                    no_viewport=True,
                    **launch_kwargs
                )
                print("[INFO] Menggunakan browser: firefox (persistent)")

            self.browser = None  # Tidak pakai browser langsung
            self.page = self.context.pages[0] if self.context.pages else await self.context.new_page()
            self.page.set_default_timeout(TIMEOUT)
        else:
            # Mode normal (non-persistent)
            if channel == "auto":
                # Try chromium-based browsers first
                for candidate in ("msedge", "chrome", None):
                    try:
                        if candidate:
                            self.browser = await self.playwright.chromium.launch(
                                channel=candidate, **chromium_launch_kwargs
                            )
                            print(f"[INFO] Menggunakan browser: {candidate}")
                        else:
                            self.browser = await self.playwright.chromium.launch(**chromium_launch_kwargs)
                            print("[INFO] Menggunakan browser: chromium (bawaan Playwright)")
                        break
                    except Exception:
                        if candidate is None:
                            # Fallback to Firefox
                            try:
                                self.browser = await self.playwright.firefox.launch(**launch_kwargs)
                                print("[INFO] Menggunakan browser: firefox (bawaan Playwright)")
                                break
                            except Exception:
                                raise
            elif is_chromium:
                # Chrome, Edge, or Chromium
                chromium_channel = None if channel == "chromium" else channel
                self.browser = await self.playwright.chromium.launch(
                    channel=chromium_channel, **chromium_launch_kwargs
                )
                print(f"[INFO] Menggunakan browser: {chromium_channel or 'chromium'}")
            else:
                # Firefox
                self.browser = await self.playwright.firefox.launch(**launch_kwargs)
                print("[INFO] Menggunakan browser: firefox")

            self.context = await self.browser.new_context(no_viewport=True)
            self.page = await self.context.new_page()
            self.page.set_default_timeout(TIMEOUT)
    
    async def close(self):
        # Close persistent context or browser
        if hasattr(self, 'context') and self.context:
            await self.context.close()
        if self.browser:
            await self.browser.close()
        if self.playwright:
            await self.playwright.stop()
    
    async def login(self):
        # Cek apakah sudah login (untuk persistent profile)
        try:
            target_dashboard = DASHBOARD_URL if DASHBOARD_URL else RDM_URL
            await self.page.goto(target_dashboard, wait_until="domcontentloaded", timeout=10000)
            # Cek apakah sudah di dashboard (sudah login)
            dash_loc = self.page.locator(SEL_DASHBOARD)
            if await dash_loc.count() > 0 and await dash_loc.first.is_visible():
                print("[INFO] Session aktif terdeteksi (sudah login), skip login manual")
                await self._extract_user_info()
                return
        except Exception:
            pass

        print(f"[INFO] Login to {LOGIN_URL}")
        await self.page.goto(LOGIN_URL, wait_until="networkidle")
        await self.page.fill(SEL_USER, USERNAME)
        await self.page.fill(SEL_PASS, PASSWORD)
        
        # Handle optional tahun ajaran & semester selectors (some RDM versions)
        await _select_login_period(self.page)
        
        self._login_school_hint = await _extract_school_hint_from_login(self.page)
        await self.page.click(SEL_LOGIN_BTN)
        
        # Wait for login response
        await self.page.wait_for_load_state("networkidle", timeout=TIMEOUT)
        
        # Check if dashboard is already visible at current URL
        dash_loc = self.page.locator(SEL_DASHBOARD)
        dashboard_ready = await dash_loc.count() > 0 and await dash_loc.first.is_visible()
        
        # Navigate to dashboard URL if configured and not already there
        target_dashboard = DASHBOARD_URL if DASHBOARD_URL else RDM_URL
        if target_dashboard and target_dashboard != LOGIN_URL and not dashboard_ready:
            print(f"[INFO] Navigating to dashboard: {target_dashboard}")
            await self.page.goto(target_dashboard, wait_until="domcontentloaded", timeout=TIMEOUT)
            await self.page.wait_for_selector(SEL_DASHBOARD, state="visible", timeout=TIMEOUT)
        elif not dashboard_ready:
            # Wait for dashboard at current URL
            await self.page.wait_for_selector(SEL_DASHBOARD, state="visible", timeout=TIMEOUT)
        
        print("[SUCCESS] Login successful!")
        # Wait for sidebar to load (RDM sidebar loads async)
        try:
            await self.page.wait_for_selector('.c-sidebar a[href*="/apps/guru/kelas/"]', state="visible", timeout=15000)
            print("[INFO] Sidebar loaded")
        except Exception:
            print("[WARNING] Sidebar load timeout, continuing anyway")
        await self._extract_user_info()

    async def _extract_instansi_info(self) -> Dict[str, str]:
        """Extract institution/school info from RDM and enrich from Kemendikdasmen."""
        return await extract_instansi_info(
            self.page, getattr(self, "_login_school_hint", "")
        )

    async def _extract_user_info(self):
        """Read logged-in teacher name from RDM header navbar."""
        name = ""
        try:
            loc = self.page.locator("span.c-header-nav-link")
            await loc.first.wait_for(state="visible", timeout=3000)
            name = (await loc.first.inner_text()).strip()
        except Exception:
            pass
        self.logged_in_name = name or USERNAME
        print(f"[INFO] Akun login: {self.logged_in_name} ({USERNAME})")
        # Fetch teacher subjects & walas status after login before notifying GUI
        await self._fetch_teacher_subjects()
        try:
            self.walas_class = await fetch_walas_info(self.page)
            if self.walas_class:
                print(f"[INFO] Status Wali Kelas: {self.walas_class}")
        except Exception:
            self.walas_class = None

        # Extract institution info
        instansi = await self._extract_instansi_info()
        if instansi.get("nama_sekolah"):
            print(f"[INFO] Instansi: {instansi['nama_sekolah']} ({instansi['domain']})")
        if instansi.get("npsn"):
            print(f"[INFO] NPSN: {instansi['npsn']}")

        # Notify GUI about teacher name, subjects, walas status & instansi
        if self.on_user_info:
            try:
                self.on_user_info(
                    self.logged_in_name,
                    USERNAME,
                    subjects=self.teacher_subjects,
                    walas=self.walas_class,
                    instansi=instansi,
                )
            except Exception as e:
                print(f"[WARNING] Callback user_info error: {e}")

    async def _fetch_teacher_subjects(self):
        """Fetch subjects (mata pelajaran) taught by the logged-in teacher from RDM."""
        try:
            self.teacher_subjects = await fetch_teacher_subjects(self.page, RDM_URL)
            if self.teacher_subjects:
                print(f"[INFO] Mata pelajaran guru: {', '.join(self.teacher_subjects)}")
            else:
                print("[INFO] Tidak terdeteksi mata pelajaran spesifik (guru mungkin mengajar banyak mapel atau akses terbatas)")
        except Exception as e:
            print(f"[WARNING] Gagal mengambil data mata pelajaran guru: {e}")
            self.teacher_subjects = []
    
    def map_data_to_form(self, row: Dict[str, Any]) -> Dict[str, Any]:
        """Map CSV/Excel column names to form field names (case-insensitive + RDM aliases)"""
        mapped = {}
        for field_name in self.form_def.fields:
            value = resolve_field_value(row, field_name)
            if value is not None and str(value).strip() != '':
                mapped[field_name] = value
        
        # Auto-fill mapel field if not in data but teacher_subjects available
        if "mapel" in self.form_def.fields and "mapel" not in mapped:
            if self.teacher_subjects:
                # If only one subject, use it; if multiple, use first one as default
                mapped["mapel"] = self.teacher_subjects[0]
                print(f"[INFO] Auto-filled mapel: {self.teacher_subjects[0]} (dari {len(self.teacher_subjects)} mapel guru)")
            elif "mapel_ampu" in self.form_def.fields and "mapel_ampu" not in mapped:
                if self.teacher_subjects:
                    # For multi-select, join all subjects
                    mapped["mapel_ampu"] = ",".join(self.teacher_subjects)
                    print(f"[INFO] Auto-filled mapel_ampu: {mapped['mapel_ampu']}")
        
        return mapped
    
    async def fill_field(self, field_name: str, value: Any, field_config: dict):
        """Fill a single field based on its type"""
        selector = field_config["selector"]
        field_type = field_config.get("type", "text")
        
        try:
            if field_type == "select":
                # Handle select dropdown
                await self.page.select_option(selector, str(value))
            elif field_type == "date":
                # Handle date input (normalize dd-mm-yyyy to yyyy-mm-dd)
                await self.page.fill(selector, normalize_date_value(value))
            elif field_type == "number":
                # Handle number input
                await self.page.fill(selector, str(value))
            elif field_type == "textarea":
                await self.page.fill(selector, str(value))
            elif field_type == "checkbox":
                if str(value).lower() in ('true', '1', 'yes', 'ya'):
                    await self.page.check(selector)
                else:
                    await self.page.uncheck(selector)
            else:
                # Default: text input
                await self.page.fill(selector, str(value))
            
            print(f"  ✓ {field_config.get('label', field_name)}: {value}")
            return True
            
        except Exception as e:
            print(f"  ✗ {field_config.get('label', field_name)}: Failed - {e}")
            return False
    
    async def fill_form(self, row: Dict[str, Any]):
        """Fill the form with data from a row"""
        target_url = resolve_form_url(self.form_def.url, RDM_URL)
        print(f"[INFO] Navigating to form: {target_url}")
        await self.page.goto(target_url, wait_until="networkidle")
        
        # Wait for form container
        await self.page.wait_for_selector(self.form_def.container, state="visible")
        
        # Map data to form fields
        mapped_data = self.map_data_to_form(row)
        
        print("[INFO] Filling form fields...")
        for field_name, field_config in self.form_def.fields.items():
            if field_name in mapped_data:
                await self.fill_field(field_name, mapped_data[field_name], field_config)
            elif field_config.get("required", False):
                print(f"  ⚠ {field_config.get('label', field_name)}: REQUIRED but empty!")
    
    async def submit_form(self) -> bool:
        """Submit form and check result"""
        print("[INFO] Submitting form...")
        await self.page.click(self.form_def.buttons["submit"])
        await self.page.wait_for_load_state("networkidle")
        
        try:
            # Wait for success or error indicator
            all_indicators = self.form_def.success_indicators + self.form_def.error_indicators
            await self.page.wait_for_selector(
                ", ".join(all_indicators),
                state="visible",
                timeout=10000
            )
            
            # Check for error first (only if visible)
            for indicator in self.form_def.error_indicators:
                loc = self.page.locator(indicator)
                if await loc.count() > 0 and await loc.first.is_visible():
                    print("[ERROR] Form submission failed!")
                    return False
            
            # Check for success (only if visible)
            for indicator in self.form_def.success_indicators:
                loc = self.page.locator(indicator)
                if await loc.count() > 0 and await loc.first.is_visible():
                    print("[SUCCESS] Form submitted successfully!")
                    return True
            
            print("[WARNING] Form submitted but no clear indicator found")
            return True
            
        except Exception as e:
            print(f"[ERROR] Timeout waiting for result: {e}")
            return False
    
    async def process_row(self, row: Dict[str, Any], index: int) -> bool:
        """Process a single data row"""
        # Get display name for logging
        display_fields = ['nama', 'nama_siswa', 'nip', 'nis', 'mapel']
        display_name = "Unknown"
        for f in display_fields:
            if f in row and row[f]:
                display_name = row[f]
                break
        
        print(f"\n{'='*60}")
        print(f"[{index+1}/{len(self.data)}] {self.form_def.description}: {display_name}")
        print(f"{'='*60}")
        
        try:
            await self.fill_form(row)
            success = await self.submit_form()
            
            if success:
                self.success_count += 1
                print(f"[SUCCESS] Record {index+1} processed")
            else:
                self.failed_count += 1
                self.errors.append(f"Row {index+1} ({display_name}): Submit failed")
                print(f"[FAILED] Record {index+1} failed")
            
            return success
            
        except Exception as e:
            self.failed_count += 1
            self.errors.append(f"Row {index+1} ({display_name}): {e}")
            print(f"[ERROR] Record {index+1} exception: {e}")
            return False
    
    async def run(self, keep_open: bool = False):
        """Run the full automation"""
        self.start_time = time.perf_counter()
        self.keep_open = keep_open
        print(f"🚀 RDM Universal Form Filler - {self.form_def.description}")
        print(f"   Form: {self.form_def.name}")
        print(f"   Target: {resolve_form_url(self.form_def.url, RDM_URL)}")
        print(f"   Records: {len(self.data)}")
        print(f"   Headless: {HEADLESS}")
        print(f"   Keep browser open: {keep_open}")
        
        await self.login()
        await self._check_pause_stop()
        
        for i, row in enumerate(self.data):
            await self._check_pause_stop()
            await self.process_row(row, i)
            # Delay between submissions
            await self._sleep_with_check(2)
        
        self.elapsed_seconds = (
            time.perf_counter() - self.start_time if self.start_time is not None else None
        )
        self.print_summary()

    def print_summary(self):
        print(f"\n{'='*60}")
        print("📊 SUMMARY")
        print(f"{'='*60}")
        print(f"Form: {self.form_def.description}")
        if self.logged_in_name:
            print(f"Akun: {self.logged_in_name} ({USERNAME})")
        print(f"Total: {len(self.data)}")
        print(f"Success: {self.success_count}")
        print(f"Failed: {self.failed_count}")
        if self.elapsed_seconds is not None:
            print(f"Total Waktu: {format_duration(self.elapsed_seconds)}")
        
        if self.errors:
            print("\n❌ Errors:")
            for err in self.errors:
                print(f"  - {err}")
        
        print(f"{'='*60}")


async def fetch_teacher_subjects(page, fallback_base_url: str = "") -> List[str]:
    """Extract taught subjects (mata pelajaran) from an authenticated RDM guru page."""
    subjects: List[str] = []
    seen = set()
    generic_labels = {
        "kelas", "nilai", "guru", "dashboard", "beranda", "home",
        "menu", "input nilai", "kelas mengajar", "mata pelajaran", "mapel",
    }

    def _add_subject(raw: str):
        cleaned = re.sub(r"\s+", " ", (raw or "")).strip()
        # Strip trailing badge counts like "Matematika 3"
        cleaned = re.sub(r"\s+\d+$", "", cleaned).strip()
        if not cleaned or cleaned.lower() in generic_labels or cleaned.isdigit():
            return
        if cleaned not in seen:
            seen.add(cleaned)
            subjects.append(cleaned)

    try:
        try:
            await page.wait_for_selector(
                '.c-sidebar, a[href*="/apps/guru/"]',
                state="attached",
                timeout=3000,
            )
        except Exception:
            pass

        # 1. Check sidebar dropdowns containing class links (/apps/guru/kelas/)
        dropdown_titles = await page.evaluate(
            """() => {
                const titles = [];
                const dropdowns = document.querySelectorAll('.c-sidebar-nav-dropdown, li.nav-item.nav-dropdown');
                for (const dd of dropdowns) {
                    if (!dd.querySelector('a[href*="/apps/guru/kelas/"]')) continue;
                    const toggle = dd.querySelector(':scope > a.c-sidebar-nav-dropdown-toggle, :scope > a.nav-dropdown-toggle, :scope > a');
                    if (toggle) {
                        const txt = (toggle.innerText || toggle.textContent || '').trim();
                        if (txt) titles.push(txt);
                    }
                }
                return titles;
            }"""
        )
        for title in dropdown_titles or []:
            _add_subject(title)

        # 2. Check class links themselves for subject info (e.g. "7A - Matematika" or title attr)
        class_links = await page.eval_on_selector_all(
            'a[href*="/apps/guru/kelas/"]',
            'els => els.map(e => ({text: (e.innerText || "").trim(), href: e.getAttribute("href") || "", title: e.getAttribute("title") || e.getAttribute("data-original-title") || ""}))',
        )
        if not subjects:
            for item in class_links:
                for candidate in (item.get("title", ""), item.get("text", "")):
                    if " - " in candidate:
                        _add_subject(candidate.split(" - ", 1)[1])
                    elif " | " in candidate:
                        _add_subject(candidate.split(" | ", 1)[1])

        # 3. Check mapel <select> dropdowns on current page
        if not subjects:
            options = await page.eval_on_selector_all(
                "select[name*='mapel'] option, select[id*='mapel'] option",
                "els => els.map(e => ({value: e.value, text: (e.innerText || '').trim()})).filter(o => o.value && o.value != '0')",
            )
            for opt in options:
                _add_subject(opt.get("text", ""))

        # 4. Safe fallback to /apps/guru/mapel (restores previous URL afterwards)
        if not subjects:
            current_url = page.url or ""
            if "/apps/" in current_url:
                base_root = current_url.split("/apps/")[0].rstrip("/")
            else:
                base_root = (fallback_base_url or RDM_URL).rstrip("/")

            prev_url = current_url
            try:
                mapel_url = f"{base_root}/apps/guru/mapel"
                await page.goto(mapel_url, wait_until="domcontentloaded", timeout=8000)
                await page.wait_for_selector("table, select[name*='mapel'], .c-body", timeout=4000)

                table_subjects = await page.evaluate(
                    """() => {
                        const out = [];
                        const table = document.querySelector('table');
                        if (!table) return out;
                        const headers = Array.from(table.querySelectorAll('thead th')).map(th => (th.innerText || '').toLowerCase());
                        let colIdx = headers.findIndex(h => h.includes('mapel') || h.includes('mata pelajaran'));
                        if (colIdx < 0) colIdx = 0;
                        for (const tr of table.querySelectorAll('tbody tr')) {
                            const tds = tr.querySelectorAll('td');
                            const cell = tds[colIdx] || tds[0];
                            if (cell) {
                                const txt = (cell.innerText || '').trim();
                                if (txt) out.push(txt);
                            }
                        }
                        return out;
                    }"""
                )
                for s in table_subjects or []:
                    _add_subject(s)
            except Exception:
                pass
            finally:
                if prev_url and page.url != prev_url:
                    try:
                        await page.goto(prev_url, wait_until="domcontentloaded", timeout=8000)
                    except Exception:
                        pass

        # 5. Last resort: extract non-generic mapel segment from /apps/guru/kelas/{kelas}/{mapel}
        if not subjects and class_links:
            ignored_segments = {"sumatif", "sas", "pas", "pts", "nilai", "absensi", "index", "edit", "home"}
            for item in class_links:
                href = item.get("href") or ""
                if "/apps/guru/kelas/" in href:
                    after_kelas = href.split("/apps/guru/kelas/", 1)[1].strip("/")
                    segs = [s for s in after_kelas.split("/") if s]
                    if len(segs) >= 2 and segs[-1].lower() not in ignored_segments:
                        _add_subject(segs[-1])

    except Exception as exc:
        print(f"[WARNING] Gagal membaca daftar mapel guru: {exc}")

    return sorted(subjects)


async def fetch_walas_info(page) -> Optional[str]:
    """Detect if the logged-in teacher is a Wali Kelas and return their homeroom class."""
    try:
        walas_links = await page.locator('.c-sidebar a[href*="/apps/guru/walas/"]').count()
        if walas_links == 0:
            return None

        body_text = await page.evaluate(
            "() => (document.querySelector('.c-body')?.innerText || '')"
        )
        m = re.search(
            r"Wali\s+Kelas\s+Kelas\s*:\s*(?:Kelas\s+)?([^\r\n]+)",
            body_text or "",
            re.IGNORECASE,
        )
        if m:
            cls_name = m.group(1).strip()
            if cls_name:
                return cls_name
        return "Wali Kelas"
    except Exception:
        return None


async def fetch_teacher_classes(page) -> List[Dict[str, str]]:
    """Extract taught classes and their parent subject (mapel) from RDM guru sidebar."""
    results: List[Dict[str, str]] = []
    seen = set()
    try:
        raw_links = await page.evaluate(
            """() => {
                const items = [];
                const links = document.querySelectorAll('.c-sidebar a[href*="/apps/guru/kelas/"]');
                for (const a of links) {
                    const text = (a.innerText || a.textContent || '').trim();
                    const href = a.getAttribute('href') || '';
                    let mapel = '';
                    const dd = a.closest('.c-sidebar-nav-dropdown, li.nav-item.nav-dropdown');
                    if (dd) {
                        const toggle = dd.querySelector(':scope > a.c-sidebar-nav-dropdown-toggle, :scope > a.nav-dropdown-toggle, :scope > a');
                        if (toggle) mapel = (toggle.innerText || toggle.textContent || '').trim();
                    }
                    items.push({ text, href, mapel });
                }
                return items;
            }"""
        )
        for item in raw_links or []:
            kelas = re.sub(r"\s+", " ", (item.get("text") or "")).strip()
            mapel = re.sub(r"\s+", " ", (item.get("mapel") or "")).strip()
            mapel = re.sub(r"\s+\d+$", "", mapel).strip()
            if not kelas:
                continue
            key = (kelas.lower(), mapel.lower())
            if key not in seen:
                seen.add(key)
                results.append({"kelas": kelas, "mapel": mapel})
    except Exception as exc:
        print(f"[WARNING] Gagal membaca daftar kelas mengajar: {exc}")
    return results


async def _extract_school_hint_from_login(page) -> str:
    """Extract institution name displayed on the RDM login page before submitting."""
    try:
        hint = await page.evaluate(
            """() => {
                const h4 = document.querySelector('h4');
                if (h4 && h4.innerText && h4.innerText.trim().length > 2) {
                    return h4.innerText.trim();
                }
                const meta = document.querySelector('meta[name="author"]');
                if (meta) {
                    const c = (meta.getAttribute('content') || '').trim();
                    if (c && !/kementerian agama|rapor digital|rdm/i.test(c)) {
                        return c;
                    }
                }
                return '';
            }"""
        )
        return (hint or "").strip()
    except Exception:
        return ""


def _lookup_satpen_kemendikdasmen(school_name: str, jenjang_hint: str = "") -> Dict[str, str]:
    """Look up NPSN, status, jenjang, and alamat from Kemendikdasmen referensi."""
    import html as html_lib
    import urllib.parse
    import urllib.request

    query = re.sub(r"\s+", " ", (school_name or "").strip())
    if len(query) < 5:
        return {}

    url = f"https://referensi.data.kemendikdasmen.go.id/satpen/cari?q={urllib.parse.quote(query)}"
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=10) as resp:
        page_html = resp.read().decode("utf-8", "ignore")

    rows = re.findall(r"<tr[^>]*>(.*?)</tr>", page_html, re.S)
    if len(rows) <= 1:
        return {}

    def _clean(fragment: str) -> str:
        return re.sub(r"\s+", " ", html_lib.unescape(re.sub(r"<[^>]+>", " ", fragment))).strip()

    norm_query = re.sub(r"[^A-Z0-9]", "", query.upper())
    norm_jenjang = (jenjang_hint or "").strip().upper()
    best: Optional[Dict[str, str]] = None
    best_score = -1

    for row in rows[1:]:
        tds = re.findall(r"<td[^>]*>(.*?)</td>", row, re.S)
        if len(tds) < 6:
            continue
        npsn = _clean(tds[1])
        nama = _clean(tds[2])
        bentuk = _clean(tds[3])
        status_raw = _clean(tds[4])
        regions = [_clean(m) for m in re.findall(r'<div[^>]*class="search-region"[^>]*>(.*?)</div>', tds[5], re.S)]
        regions = [r for r in regions if r]
        if len(regions) >= 2:
            wilayah = regions[0].replace(" · ", ", ")
            alamat = f"{regions[-1]}, {wilayah}"
        elif regions:
            alamat = regions[0].replace(" · ", ", ")
        else:
            alamat = _clean(tds[5])

        norm_nama = re.sub(r"[^A-Z0-9]", "", nama.upper())
        score = 0
        if norm_nama == norm_query:
            score += 100
        elif norm_query in norm_nama or norm_nama in norm_query:
            score += 50
        if norm_jenjang and bentuk.upper() == norm_jenjang:
            score += 30

        if score > best_score:
            best_score = score
            status_fmt = "Negeri" if status_raw.upper() == "NEGERI" else ("Swasta" if status_raw.upper() == "SWASTA" else status_raw.title())
            best = {
                "nama_sekolah": nama,
                "npsn": npsn,
                "jenjang": bentuk,
                "status": status_fmt,
                "alamat": alamat,
            }
            if score >= 130:
                break

    return best or {}


async def fetch_rdm_classes(login_url: str, username: str, password: str) -> List[Dict[str, Any]]:
    """Fetch all Tingkat and Kelas from /apps/proktor/cetakrapor (or cetakraporra for RA).
    Returns a list of dicts: [{'tingkat': 'VII', 'kelas_id': '123', 'kelas_nama': 'VII-A'}, ...]
    """
    pw = await async_playwright().start()
    browser = None
    try:
        browser = await _launch_headless_browser(pw)
        page = await browser.new_page()

        # Skip heavy visual assets during account verification (keep stylesheets/scripts for accurate DOM & visibility)
        async def _abort_heavy_assets(route):
            if route.request.resource_type in ("image", "media", "font"):
                await route.abort()
            else:
                await route.continue_()

        await page.route("**/*", _abort_heavy_assets)
        school_hint = await _login_headless_page(page, login_url, username, password)
        
        # Determine the correct cetakrapor URL
        current_url = page.url or ""
        if "/apps/" in current_url:
            base_root = current_url.split("/apps/")[0].rstrip("/")
        else:
            base_root = login_url.split("/login")[0].rstrip("/")
        
        # Try to detect if it's RA (cetakraporra)
        cetakrapor_url = f"{base_root}/apps/proktor/cetakrapor"
        try:
            await page.goto(cetakrapor_url, wait_until="domcontentloaded", timeout=15000)
            # Check if page has content or redirects to cetakraporra
            await page.wait_for_selector("select", timeout=5000)
        except Exception:
            # Try RA version
            cetakrapor_url = f"{base_root}/apps/proktor/cetakraporra"
            await page.goto(cetakrapor_url, wait_until="domcontentloaded", timeout=15000)
            await page.wait_for_selector("select", timeout=5000)
        
        # Extract Tingkat options
        tingkat_select = page.locator("select").first
        tingkat_options = await tingkat_select.evaluate(
            "el => Array.from(el.options).map(o => ({value: o.value, text: o.text.trim()})).filter(o => o.value)"
        )
        
        all_classes = []
        
        for t_opt in tingkat_options:
            tingkat_value = t_opt["value"]
            tingkat_text = t_opt["text"]
            
            # Select tingkat
            await tingkat_select.select_option(value=tingkat_value)
            
            # Wait for Kelas dropdown to populate
            kelas_select = page.locator("select").nth(1)
            for _ in range(20):
                kelas_options = await kelas_select.evaluate(
                    "el => Array.from(el.options).map(o => ({value: o.value, text: o.text.trim()})).filter(o => o.value)"
                )
                if kelas_options:
                    break
                await asyncio.sleep(0.2)
            
            for k_opt in kelas_options:
                all_classes.append({
                    "tingkat": tingkat_text,
                    "tingkat_id": tingkat_value,
                    "kelas_id": k_opt["value"],
                    "kelas_nama": k_opt["text"],
                })
        
        return all_classes
    finally:
        if browser:
            await browser.close()
        await pw.stop()


async def extract_instansi_info(page, school_hint: str = "") -> Dict[str, str]:
    """Extract institution info from RDM DOM/JS and enrich missing fields."""
    info = {
        "domain": "",
        "nama_sekolah": "",
        "npsn": "",
        "status": "",
        "jenjang": "",
        "alamat": "",
    }

    try:
        from urllib.parse import urlparse
        info["domain"] = urlparse(page.url).netloc
    except Exception:
        pass

    selectors = [
        ("nama_sekolah", "span.c-header-brand-text"),
        ("nama_sekolah", ".c-header-navbar .brand-text"),
        ("nama_sekolah", "a.navbar-brand"),
        ("nama_sekolah", ".sidebar-brand .brand-text"),
        ("nama_sekolah", ".c-header .school-name"),
        ("nama_sekolah", "[data-school-name]"),
        ("npsn", ".c-footer .npsn, .footer .npsn, [data-npsn]"),
        ("status", ".c-footer .status, .footer .status, [data-status]"),
        ("jenjang", ".c-footer .jenjang, .footer .jenjang, [data-jenjang]"),
        ("alamat", ".c-footer .alamat, .footer .alamat, [data-alamat]"),
    ]
    for field, selector in selectors:
        if info[field]:
            continue
        try:
            loc = page.locator(selector)
            if await loc.count() > 0 and await loc.first.is_visible():
                text = (await loc.first.inner_text()).strip()
                if text and len(text) > 1:
                    info[field] = text
        except Exception:
            continue

    if not info["nama_sekolah"] and school_hint:
        info["nama_sekolah"] = school_hint.strip()

    if not info["nama_sekolah"]:
        try:
            for ms in ('meta[property="og:site_name"]', 'meta[name="application-name"]', 'meta[name="school-name"]'):
                loc = page.locator(ms)
                if await loc.count() > 0:
                    content = await loc.first.get_attribute("content")
                    if content and content.strip():
                        info["nama_sekolah"] = content.strip()
                        break
        except Exception:
            pass

    if not info["jenjang"]:
        try:
            jenjang_code = await page.evaluate("() => typeof RDM_JENJANG !== 'undefined' ? String(RDM_JENJANG) : ''")
            jenjang_map = {"1": "RA", "2": "MI", "3": "MTs", "4": "MA"}
            if jenjang_code in jenjang_map:
                info["jenjang"] = jenjang_map[jenjang_code]
        except Exception:
            pass

    if not info["nama_sekolah"] and info["domain"]:
        domain_parts = info["domain"].split(".")
        if len(domain_parts) >= 3:
            possible = domain_parts[-3].replace("-", " ").replace("_", " ").upper()
            if len(possible) > 2:
                info["nama_sekolah"] = possible

    if info["nama_sekolah"] and not all(info[k] for k in ("npsn", "status", "jenjang", "alamat")):
        try:
            enriched = await asyncio.to_thread(_lookup_satpen_kemendikdasmen, info["nama_sekolah"], info["jenjang"])
            for k in ("npsn", "status", "jenjang", "alamat"):
                if not info[k] and enriched.get(k):
                    info[k] = enriched[k]
            if enriched.get("nama_sekolah") and len(enriched["nama_sekolah"]) >= len(info["nama_sekolah"]):
                info["nama_sekolah"] = enriched["nama_sekolah"]
        except Exception:
            pass

    if not info["status"] and info["nama_sekolah"]:
        upper_name = info["nama_sekolah"].upper()
        if re.match(r"^(MAN|MTSN|MIN|SDN|SMPN|SMAN|SMKN)\b", upper_name):
            info["status"] = "Negeri"
        elif re.match(r"^(MAS|MTSS|MIS)\b", upper_name):
            info["status"] = "Swasta"

    return info


async def _launch_headless_browser(pw, headless: bool = True):
    """Launch a Chromium-based browser using configured BROWSER_CHANNEL."""
    launch_kwargs = {"headless": headless, "slow_mo": 0}
    if BROWSER_CHANNEL == "auto":
        for candidate in ("msedge", "chrome", None):
            try:
                return (
                    await pw.chromium.launch(channel=candidate, **launch_kwargs)
                    if candidate
                    else await pw.chromium.launch(**launch_kwargs)
                )
            except Exception:
                if candidate is None:
                    raise
    if BROWSER_CHANNEL in ("msedge", "chrome"):
        return await pw.chromium.launch(channel=BROWSER_CHANNEL, **launch_kwargs)
    return await pw.chromium.launch(**launch_kwargs)


def _normalize_period_choice(val: str) -> str:
    """Normalize GUI/user academic year or semester choice; empty means auto/default active."""
    cleaned = (val or "").strip()
    if not cleaned or cleaned.lower() in ("otomatis", "otomatis (aktif)", "aktif", "default", "auto"):
        return ""
    return cleaned


def fetch_rdm_period_options(login_url: str, timeout: int = 12) -> Dict[str, Any]:
    """Fetch available Tahun Pelajaran and Semester options from the RDM login page."""
    import html as _html
    import ssl
    import urllib.request

    url = (login_url or "").strip()
    if not url:
        raise ValueError("Login URL belum diisi.")

    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"
            )
        },
    )
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE

    with urllib.request.urlopen(req, timeout=timeout, context=ctx) as resp:
        raw_html = resp.read().decode("utf-8", errors="ignore")

    def _parse_select(name_or_id: str) -> tuple[List[str], str]:
        pattern = re.compile(
            rf'<select[^>]+(?:name|id)\s*=\s*["\']{re.escape(name_or_id)}["\'][^>]*>(.*?)</select>',
            re.IGNORECASE | re.DOTALL,
        )
        m = pattern.search(raw_html)
        if not m:
            return [], ""
        inner = m.group(1)
        opt_re = re.compile(
            r'<option([^>]*)>(.*?)</option>',
            re.IGNORECASE | re.DOTALL,
        )
        items: List[str] = []
        default_item = ""
        for attrs, label_raw in opt_re.findall(inner):
            val_m = re.search(r'value\s*=\s*["\']([^"\']*)["\']', attrs, re.IGNORECASE)
            val = val_m.group(1).strip() if val_m else ""
            label = re.sub(r"\s+", " ", _html.unescape(re.sub(r"<[^>]+>", "", label_raw))).strip()
            if not val or not label or label.startswith("-"):
                continue
            if label not in items:
                items.append(label)
            if re.search(r'\bselected\b', attrs, re.IGNORECASE) and not default_item:
                default_item = label
        if not default_item and items:
            default_item = items[0]
        return items, default_item

    tahun_list, default_tahun = _parse_select("tahunajaran")
    semester_list, default_semester = _parse_select("semester")
    return {
        "tahun_ajaran": tahun_list,
        "default_tahun_ajaran": default_tahun,
        "semester": semester_list,
        "default_semester": default_semester,
    }


async def _select_login_period(
    page,
    tahun_ajaran: str = "",
    semester: str = "",
) -> Dict[str, str]:
    """Select optional tahun ajaran & semester dropdowns on the RDM login page."""
    ta_target = _normalize_period_choice(tahun_ajaran)
    sem_target = _normalize_period_choice(semester)
    selected_info = {"tahun_ajaran": "", "semester": ""}

    async def _pick_select(selector: str, target: str, field_label: str) -> str:
        loc = page.locator(selector)
        if await loc.count() == 0 or not await loc.first.is_visible():
            if target:
                print(f"[WARNING] Dropdown {field_label} tidak ditemukan di halaman login; pilihan '{target}' dilewati.")
            return ""
        opts = await loc.first.evaluate(
            """el => Array.from(el.options).map((o, idx) => ({
                index: idx,
                value: (o.value || '').trim(),
                text: (o.text || '').trim(),
                selected: !!o.selected
            }))"""
        )
        valid_opts = [o for o in opts if o["value"] and o["text"] and not o["text"].startswith("-")]
        if not valid_opts:
            return ""

        if target:
            target_l = target.lower()
            matched = next(
                (o for o in valid_opts if o["text"].lower() == target_l or o["value"] == target),
                None,
            )
            if not matched:
                matched = next((o for o in valid_opts if target_l in o["text"].lower()), None)
            if not matched:
                avail = ", ".join(o["text"] for o in valid_opts)
                raise ValueError(
                    f"{field_label} '{target}' tidak ditemukan di halaman login RDM. Pilihan tersedia: {avail}"
                )
            await loc.first.select_option(value=matched["value"])
            print(f"[INFO] Selected {field_label}: {matched['text']}")
            return matched["text"]

        # Auto/default: keep server-preselected valid option if present, else first valid option
        preselected = next((o for o in valid_opts if o["selected"]), None)
        chosen = preselected or valid_opts[0]
        await loc.first.select_option(value=chosen["value"])
        print(f"[INFO] Selected {field_label} (aktif): {chosen['text']}")
        return chosen["text"]

    try:
        selected_info["tahun_ajaran"] = await _pick_select(SEL_TAHUN_AJARAN, ta_target, "Tahun Pelajaran")
    except ValueError:
        raise
    except Exception as e:
        print(f"[DEBUG] Tahun ajaran selection skipped: {e}")

    try:
        selected_info["semester"] = await _pick_select(SEL_SEMESTER, sem_target, "Semester")
    except ValueError:
        raise
    except Exception as e:
        print(f"[DEBUG] Semester selection skipped: {e}")

    return selected_info


async def _login_headless_page(
    page,
    login_url: str,
    username: str,
    password: str,
    tahun_ajaran: str = "",
    semester: str = "",
) -> str:
    """Navigate to login_url and authenticate, raising on invalid credentials or timeout."""
    page.set_default_timeout(15000)
    await page.goto(login_url, wait_until="domcontentloaded", timeout=20000)
    school_hint = await _extract_school_hint_from_login(page)
    await page.fill(SEL_USER, username)
    await page.fill(SEL_PASS, password)
    
    # Handle optional tahun ajaran & semester selectors
    await _select_login_period(page, tahun_ajaran=tahun_ajaran, semester=semester)
    
    await page.click(SEL_LOGIN_BTN)

    combined_sel = f"{SEL_DASHBOARD}, .c-header, .c-sidebar, .alert-danger, .swal2-error"
    err_loc = page.locator(".alert-danger, .swal2-error")
    dash_loc = page.locator(f"{SEL_DASHBOARD}, .c-header, .c-sidebar")

    deadline = asyncio.get_running_loop().time() + 20.0
    while asyncio.get_running_loop().time() < deadline:
        remaining_ms = max(500, int((deadline - asyncio.get_running_loop().time()) * 1000))
        try:
            await page.wait_for_selector(combined_sel, state="visible", timeout=remaining_ms)
        except Exception as exc:
            # Retry briefly if navigation destroyed execution context; otherwise break on timeout
            if "Execution context was destroyed" in str(exc):
                await asyncio.sleep(0.1)
                continue
        if await err_loc.count() > 0 and await err_loc.first.is_visible():
            raise ValueError("Username atau password salah.")
        if await dash_loc.count() > 0 and await dash_loc.first.is_visible():
            return school_hint
        await asyncio.sleep(0.1)
    raise TimeoutError("Login timeout — periksa URL RDM atau koneksi server.")


async def _ensure_guru_dashboard_ready(page, login_url: str) -> None:
    """Ensure the authenticated page is on the guru dashboard and sidebar class links are loaded."""
    dash_loc = page.locator(SEL_DASHBOARD)
    dashboard_ready = await dash_loc.count() > 0 and await dash_loc.first.is_visible()

    target_dashboard = DASHBOARD_URL if DASHBOARD_URL else login_url.split("/login")[0]
    if target_dashboard and target_dashboard != login_url and not dashboard_ready:
        print(f"[INFO] Navigating to dashboard: {target_dashboard}")
        await page.goto(target_dashboard, wait_until="domcontentloaded", timeout=20000)
        await page.wait_for_selector(SEL_DASHBOARD, state="visible", timeout=10000)
    elif not dashboard_ready:
        await page.wait_for_selector(SEL_DASHBOARD, state="visible", timeout=10000)

    # Wait for sidebar/class links to attach (exclude header /kelas// placeholders; dropdown items may be collapsed)
    try:
        await page.wait_for_selector(
            '.c-sidebar a[href*="/apps/guru/kelas/"]:not([href*="/kelas//"])',
            state="attached",
            timeout=15000,
        )
        print("[INFO] Sidebar loaded")
    except Exception:
        print("[WARNING] Sidebar load timeout, continuing anyway")


async def verify_login(login_url: str, username: str, password: str) -> Dict[str, Any]:
    """Verify RDM credentials in a headless browser and return logged-in name, subjects, walas & classes."""
    if not username or not password:
        raise ValueError("Username dan Password wajib diisi.")

    pw = await async_playwright().start()
    browser = None
    try:
        browser = await _launch_headless_browser(pw)
        page = await browser.new_page()

        # Skip heavy visual assets during account verification (keep stylesheets/scripts for accurate DOM & visibility)
        async def _abort_heavy_assets(route):
            if route.request.resource_type in ("image", "media", "font"):
                await route.abort()
            else:
                await route.continue_()

        await page.route("**/*", _abort_heavy_assets)
        school_hint = await _login_headless_page(page, login_url, username, password)
        await _ensure_guru_dashboard_ready(page, login_url)

        name = ""
        try:
            user_loc = page.locator("span.c-header-nav-link")
            await user_loc.first.wait_for(state="visible", timeout=3000)
            name = (await user_loc.first.inner_text()).strip()
        except Exception:
            pass

        subjects = await fetch_teacher_subjects(page, login_url.split("/login")[0])
        walas = await fetch_walas_info(page)
        classes = await fetch_teacher_classes(page)
        
        # Extract institution info
        instansi = await extract_instansi_info(page, school_hint)

        return {"name": name or username, "subjects": subjects, "walas": walas, "classes": classes, "instansi": instansi}
    finally:
        if browser:
            await browser.close()
        await pw.stop()


async def generate_template_from_rdm(
    login_url: str,
    username: str,
    password: str,
    output_path: Path,
    on_progress=None,
) -> Dict[str, Any]:
    """Login to RDM, scrape students (NISN & Nama) for every taught class, and save a ready-to-fill .xlsx template."""
    import openpyxl
    from openpyxl.styles import Alignment, Font, PatternFill

    if not username or not password:
        raise ValueError("Username dan Password wajib diisi.")

    pw = await async_playwright().start()
    browser = None
    try:
        browser = await _launch_headless_browser(pw)
        page = await browser.new_page()

        # Skip heavy visual assets during account verification (keep stylesheets/scripts for accurate DOM & visibility)
        async def _abort_heavy_assets(route):
            if route.request.resource_type in ("image", "media", "font"):
                await route.abort()
            else:
                await route.continue_()

        await page.route("**/*", _abort_heavy_assets)
        school_hint = await _login_headless_page(page, login_url, username, password)
        await _ensure_guru_dashboard_ready(page, login_url)

        current_url = page.url or ""
        base_root = (
            current_url.split("/apps/")[0].rstrip("/")
            if "/apps/" in current_url
            else login_url.split("/login")[0].rstrip("/")
        )

        raw_classes = await page.evaluate(
            """() => {
                const items = [];
                let links = document.querySelectorAll('.c-sidebar a[href*="/apps/guru/kelas/"]');
                if (!links.length) {
                    links = document.querySelectorAll('a[href*="/apps/guru/kelas/"]');
                }
                for (const a of links) {
                    const text = (a.innerText || a.textContent || '').trim();
                    const href = a.getAttribute('href') || '';
                    let mapel = '';
                    const dd = a.closest('.c-sidebar-nav-dropdown, li.nav-item.nav-dropdown');
                    if (dd) {
                        const toggle = dd.querySelector(':scope > a.c-sidebar-nav-dropdown-toggle, :scope > a.nav-dropdown-toggle, :scope > a');
                        if (toggle) mapel = (toggle.innerText || toggle.textContent || '').trim();
                    }
                    items.push({ text, href, mapel });
                }
                return items;
            }"""
        )

        classes: List[Dict[str, str]] = []
        seen_urls = set()
        for item in raw_classes or []:
            href = item.get("href") or ""
            kelas = re.sub(r"\s+", " ", (item.get("text") or "")).strip()
            mapel = re.sub(r"\s+", " ", (item.get("mapel") or "")).strip()
            mapel = re.sub(r"\s+\d+$", "", mapel).strip()
            if not kelas or "/kelas//" in href:
                continue
            if not href.startswith("http"):
                href = f"{base_root}/{href.lstrip('/')}"
            m_kelas = re.search(r"(.*/apps/guru/kelas/[^/?#]+)", href)
            base_kelas = m_kelas.group(1) if m_kelas else href.rstrip("/").rsplit("/", 1)[0]
            if base_kelas in seen_urls:
                continue
            seen_urls.add(base_kelas)
            classes.append({"kelas": kelas, "mapel": mapel, "base_url": base_kelas})

        if not classes:
            raise ValueError("Tidak ditemukan kelas mengajar di sidebar akun ini.")

        all_rows: List[Tuple[str, str, str, str]] = []
        class_summary: List[Dict[str, Any]] = []

        for idx, cls_info in enumerate(classes, start=1):
            kelas = cls_info["kelas"]
            mapel = cls_info["mapel"]
            base_kelas = cls_info["base_url"]
            if on_progress:
                on_progress(idx, len(classes), kelas, mapel)

            sas_url = f"{base_kelas}/sas"
            await page.goto(sas_url, wait_until="networkidle", timeout=30000)
            try:
                await page.wait_for_selector(
                    ".c-body table tbody tr input.form-control, .c-body table tbody tr:not(:has(.dataTables_empty)) td",
                    state="visible",
                    timeout=15000,
                )
            except Exception:
                class_summary.append({"kelas": kelas, "mapel": mapel, "count": 0})
                continue

            # Expand DataTables length to All (-1) or 100 if DataTables API is not used
            length_sel = page.locator('.c-body select[name*="_length"]')
            if await length_sel.count() > 0:
                try:
                    await length_sel.first.select_option("-1")
                    await asyncio.sleep(0.35)
                except Exception:
                    try:
                        await length_sel.first.select_option("100")
                        await asyncio.sleep(0.35)
                    except Exception:
                        pass

            students = await page.evaluate(
                """() => {
                    const out = [];
                    const table = document.querySelector('.c-body table');
                    if (!table) return out;

                    let rowNodes = [];
                    if (window.jQuery && window.jQuery.fn && window.jQuery.fn.DataTable && window.jQuery.fn.DataTable.isDataTable(table)) {
                        try {
                            rowNodes = Array.from(window.jQuery(table).DataTable().rows().nodes());
                        } catch (e) {}
                    }
                    if (!rowNodes.length) {
                        rowNodes = Array.from(table.querySelectorAll('tbody tr'));
                    }

                    for (const tr of rowNodes) {
                        if (tr.querySelector('.dataTables_empty')) continue;
                        const tds = Array.from(tr.querySelectorAll('td')).map(td => (td.innerText || td.textContent || '').trim());
                        if (tds.length < 2) continue;

                        let nisn = '';
                        let nama = '';
                        for (const cell of tds) {
                            const clean = cell.replace(/\\s+/g, '');
                            if (!nisn && /^\\d{6,}$/.test(clean)) {
                                nisn = clean;
                            } else if (!nama && cell && !/^\\d+$/.test(clean)) {
                                nama = cell.replace(/\\s+/g, ' ').trim();
                            }
                        }
                        if (!nisn && tds[1]) nisn = tds[1].replace(/\\s+/g, '');
                        if (!nama && tds[2]) nama = tds[2].replace(/\\s+/g, ' ').trim();
                        if (nisn || nama) {
                            out.push({ nisn, nama });
                        }
                    }
                    return out;
                }"""
            )

            count = 0
            for st in students or []:
                nisn = (st.get("nisn") or "").strip()
                nama = (st.get("nama") or "").strip()
                if not nisn and not nama:
                    continue
                all_rows.append((kelas, mapel, nisn, nama))
                count += 1
            class_summary.append({"kelas": kelas, "mapel": mapel, "count": count})

        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "Nilai_Multi_Kelas"

        headers = ["Kelas", "Mapel", "NISN", "Nama", "TP_LM_Ke", "KKTP", "Materi", "Sumatif", "SAS"]
        ws.append(headers)

        header_fill = PatternFill(start_color="1F4E78", end_color="1F4E78", fill_type="solid")
        header_font = Font(bold=True, color="FFFFFF")
        for col_idx in range(1, len(headers) + 1):
            cell = ws.cell(row=1, column=col_idx)
            cell.fill = header_fill
            cell.font = header_font
            cell.alignment = Alignment(horizontal="center", vertical="center")

        for r_idx, (kelas, mapel, nisn, nama) in enumerate(all_rows, start=2):
            ws.append([kelas, mapel, str(nisn), nama, 1, 70, "Capaian Pembelajaran", "", ""])
            ws.cell(row=r_idx, column=3).number_format = "@"

        ws.freeze_panes = "A2"
        col_widths = [14, 24, 16, 34, 12, 10, 26, 12, 12]
        for col_idx, width in enumerate(col_widths, start=1):
            col_letter = openpyxl.utils.get_column_letter(col_idx)
            ws.column_dimensions[col_letter].width = width

        output_path = Path(output_path)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        wb.save(output_path)

        return {
            "output_path": str(output_path),
            "total_classes": len(classes),
            "total_students": len(all_rows),
            "class_summary": class_summary,
        }
    finally:
        if browser:
            await browser.close()
        await pw.stop()


async def download_legger_from_rdm(
    login_url: str,
    username: str,
    password: str,
    output_dir: Path,
    on_progress=None,
) -> Dict[str, Any]:
    """Login to RDM and download Legger Excel file(s) for Wali Kelas or Proktor."""
    if not username or not password:
        raise ValueError("Username dan Password wajib diisi.")

    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    pw = await async_playwright().start()
    browser = None
    try:
        browser = await _launch_headless_browser(pw)
        page = await browser.new_page()
        await _login_headless_page(page, login_url, username, password)
        if "/proktor/" not in (page.url or ""):
            await _ensure_guru_dashboard_ready(page, login_url)

        current_url = page.url or ""
        is_proktor = "/proktor/" in current_url
        if "/apps/" in current_url:
            base_root = current_url.split("/apps/")[0].rstrip("/")
        elif is_proktor:
            base_root = current_url.split("/proktor/")[0].rstrip("/")
        else:
            base_root = login_url.split("/login")[0].rstrip("/")

        walas_kelas = ""
        if not is_proktor:
            try:
                walas_info = await fetch_walas_info(page)
                if isinstance(walas_info, dict):
                    walas_kelas = (walas_info.get("kelas") or "").strip()
                elif isinstance(walas_info, str):
                    walas_kelas = walas_info.strip()
            except Exception:
                pass

        candidate_pages: List[str] = []
        if is_proktor:
            discovered_proktor_pages: List[str] = []
            sidebar_links: List[str] = []
            try:
                sidebar_links = await page.evaluate(
                    """() => {
                        const out = [];
                        for (const a of document.querySelectorAll('a[href]')) {
                            const href = a.href || '';
                            if (!href || href.startsWith('javascript:') || href.endsWith('#')) continue;
                            const lower = href.toLowerCase();
                            if (lower.includes('/proktor/') && !out.includes(href)) {
                                out.push(href);
                            }
                        }
                        return out;
                    }"""
                )
                for href in sidebar_links:
                    lower = href.lower()
                    if any(k in lower for k in ("legger", "rapor", "cetak", "rekap")):
                        discovered_proktor_pages.append(href)
            except Exception:
                discovered_proktor_pages = []
                sidebar_links = []

            if on_progress and sidebar_links:
                all_menus = ", ".join(u.split("/proktor/")[-1] for u in sidebar_links)
                on_progress(0, 0, f"Menu Proktor ({len(sidebar_links)}): {all_menus}")

            prefix = f"{base_root}/apps/proktor" if "/apps/" in current_url else f"{base_root}/proktor"
            raw_candidates = [
                current_url,
                *discovered_proktor_pages,
                f"{prefix}/rapor",
                f"{prefix}/legger",
                f"{prefix}/cetak/legger",
                f"{prefix}/cetak/rapor",
            ]
            for url in raw_candidates:
                if url and url not in candidate_pages:
                    candidate_pages.append(url)
        else:
            candidate_pages.append(f"{base_root}/apps/guru/walas/rapor")

        legger_links = []
        last_nav_error: Optional[str] = None
        page_diagnostics: List[str] = []
        for idx_page, target_url in enumerate(candidate_pages):
            if on_progress:
                on_progress(0, 0, f"Membuka {target_url}...")
            if not (idx_page == 0 and target_url == current_url):
                try:
                    resp = await page.goto(target_url, wait_until="networkidle", timeout=30000)
                    if resp is not None and resp.status >= 400:
                        last_nav_error = f"HTTP {resp.status} pada {target_url}"
                        print(f"[WARNING] Auto Legger skip {target_url}: HTTP {resp.status}")
                        continue
                except Exception as nav_exc:
                    last_nav_error = f"{target_url}: {nav_exc}"
                    print(f"[WARNING] Auto Legger gagal membuka {target_url}: {nav_exc}")
                    continue

            found = await page.evaluate(
                """() => {
                    const out = [];
                    const seen = new Set();
                    const candidates = Array.from(document.querySelectorAll('a[href]')).filter((a) => {
                        if (a.closest('.c-sidebar')) return false;
                        const href = (a.getAttribute('href') || '').toLowerCase();
                        const text = (a.innerText || a.textContent || '').toLowerCase();
                        const title = (a.getAttribute('title') || a.getAttribute('data-original-title') || '').toLowerCase();
                        if (href.includes('leggerexcel')) return true;
                        if (href.includes('legger') && !href.startsWith('#') && !href.startsWith('javascript:')) {
                            return true;
                        }
                        if ((text.includes('legger') || title.includes('legger')) && (href.includes('excel') || href.includes('xlsx') || href.includes('cetak') || href.includes('download'))) {
                            return true;
                        }
                        return false;
                    });
                    for (const a of candidates) {
                        const href = a.getAttribute('href') || '';
                        if (!href || seen.has(href)) continue;
                        seen.add(href);
                        let label = (a.innerText || a.textContent || a.getAttribute('title') || '').trim();
                        const row = a.closest('tr');
                        if (row) {
                            const rowTxt = (row.innerText || '').replace(/\\s+/g, ' ').trim();
                            if (rowTxt) label = rowTxt.slice(0, 60);
                        }
                        out.push({ href, label });
                    }
                    return out;
                }"""
            )
            if found:
                legger_links = found
                break

            # On /apps/proktor/cetakrapor, Legger Excel links appear after selecting Tingkat & Kelas
            if is_proktor and "/cetakrapor" in target_url:
                try:
                    sels = page.locator("select")
                    if await sels.count() >= 2:
                        tingkat_opts = await sels.nth(0).evaluate(
                            "el => Array.from(el.options).map(o => ({v: o.value, t: o.text.trim()}))"
                        )
                        valid_tingkat = [o for o in tingkat_opts if o["v"]]
                        discovered_by_kelas: List[Dict[str, str]] = []
                        href_template: Optional[str] = None
                        sample_kelas_val: Optional[str] = None

                        for t_opt in valid_tingkat:
                            if on_progress:
                                on_progress(0, 0, f"Membaca daftar kelas Tingkat {t_opt['t']}...")
                            await sels.nth(0).select_option(value=t_opt["v"])
                            # Wait for second select (Kelas) to populate
                            kelas_opts: List[Dict[str, str]] = []
                            for _ in range(25):
                                kelas_opts = await sels.nth(1).evaluate(
                                    "el => Array.from(el.options).map(o => ({v: o.value, t: o.text.trim()}))"
                                )
                                if len([o for o in kelas_opts if o["v"]]) > 0:
                                    break
                                await asyncio.sleep(0.2)

                            valid_kelas = [o for o in kelas_opts if o["v"]]
                            if not valid_kelas:
                                continue

                            if href_template is None:
                                first_k = valid_kelas[0]
                                await sels.nth(1).select_option(value=first_k["v"])
                                for _ in range(25):
                                    sample_href = await page.evaluate(
                                        """() => {
                                            const a = document.querySelector('a[href*="leggerexcel"]');
                                            return a ? a.href : null;
                                        }"""
                                    )
                                    if sample_href and first_k["v"] in sample_href:
                                        href_template = sample_href
                                        sample_kelas_val = first_k["v"]
                                        break
                                    await asyncio.sleep(0.2)

                            if href_template and sample_kelas_val:
                                for k_opt in valid_kelas:
                                    discovered_by_kelas.append(
                                        {
                                            "href": href_template.replace(sample_kelas_val, k_opt["v"]),
                                            "label": k_opt["t"],
                                        }
                                    )

                        if discovered_by_kelas:
                            legger_links = discovered_by_kelas
                            break
                except Exception as cetak_exc:
                    print(f"[WARNING] Gagal membaca filter cetakrapor: {cetak_exc}")

            if is_proktor:
                try:
                    diag = await page.evaluate(
                        """() => {
                            const selects = Array.from(document.querySelectorAll('select')).map(s => {
                                const name = s.name || s.id || '?';
                                const opts = Array.from(s.options).slice(0, 4).map(o => o.text.trim()).join('|');
                                return `${name}[${s.options.length}:${opts}]`;
                            });
                            const btns = Array.from(document.querySelectorAll('a, button')).filter(el => {
                                if (el.closest('.c-sidebar')) return false;
                                const t = (el.innerText || el.getAttribute('title') || el.getAttribute('onclick') || el.getAttribute('href') || '').toLowerCase();
                                return t.includes('legger') || t.includes('excel') || t.includes('cetak') || t.includes('rapor') || t.includes('unduh');
                            }).slice(0, 8).map(el => {
                                const tag = el.tagName.toLowerCase();
                                const txt = (el.innerText || el.getAttribute('title') || '').replace(/\\s+/g, ' ').trim().slice(0, 25);
                                const href = el.getAttribute('href') || '';
                                const oc = el.getAttribute('onclick') || '';
                                return `${tag}("${txt}" href=${href} onclick=${oc})`;
                            });
                            const rows = document.querySelectorAll('table tbody tr').length;
                            return { url: location.pathname, rows, selects, btns };
                        }"""
                    )
                    page_diagnostics.append(
                        f"{diag['url']} (rows={diag['rows']}, selects={diag['selects']}, btns={diag['btns']})"
                    )
                except Exception:
                    pass

        if not legger_links:
            if on_progress and page_diagnostics:
                for d in page_diagnostics:
                    on_progress(0, 0, f"Diagnostik: {d}")
            detail = f" ({last_nav_error})" if last_nav_error else ""
            raise ValueError(
                f"Link Legger Excel tidak ditemukan. Pastikan akun ini memiliki akses Wali Kelas atau Proktor RDM.{detail}"
            )

        downloaded_files: List[str] = []
        total = len(legger_links)
        for idx, item in enumerate(legger_links, start=1):
            href = item["href"]
            lbl = item.get("label") or f"kelas_{idx}"
            if on_progress:
                on_progress(idx, total, f"Mengunduh Legger {idx}/{total} ({lbl})...")

            async with page.expect_download(timeout=30000) as dl_info:
                await page.evaluate(
                    """(h) => {
                        let a = document.querySelector(`a[href="${h}"]`);
                        if (a) {
                            a.click();
                            return;
                        }
                        a = document.createElement('a');
                        a.href = h;
                        a.style.display = 'none';
                        document.body.appendChild(a);
                        a.click();
                        a.remove();
                    }""",
                    href,
                )
            download = await dl_info.value
            suggested = download.suggested_filename or f"legger_{idx}.xlsx"
            ext = Path(suggested).suffix or ".xlsx"
            if total == 1 and walas_kelas:
                safe_cls = re.sub(r"[^A-Za-z0-9._-]+", "_", walas_kelas).strip("_")
                filename = f"Legger_{safe_cls}_{username}{ext}"
            elif total == 1:
                filename = f"Legger_{username}{ext}"
            else:
                safe_lbl = re.sub(r"[^A-Za-z0-9._-]+", "_", item.get("label") or f"kelas_{idx}").strip("_")
                filename = f"Legger_{idx:02d}_{safe_lbl}{ext}"

            dest = output_dir / filename
            await download.save_as(str(dest))
            downloaded_files.append(str(dest))

        return {
            "output_dir": str(output_dir),
            "files": downloaded_files,
            "count": len(downloaded_files),
            "walas": walas_kelas,
        }
    finally:
        if browser:
            await browser.close()
        await pw.stop()


async def fetch_rdm_classes(
    login_url: str,
    username: str,
    password: str,
    headless: bool = True,
    tahun_ajaran: str = "",
    semester: str = "",
) -> List[Dict[str, Any]]:
    """Login to RDM as Proktor and fetch the list of Tingkat and Kelas from /apps/proktor/cetakrapor."""
    if not username or not password:
        raise ValueError("Username dan Password wajib diisi.")

    pw = await async_playwright().start()
    browser = None
    try:
        browser = await _launch_headless_browser(pw, headless=headless)
        page = await browser.new_page()
        page.set_default_timeout(25000)
        await page.set_viewport_size({"width": 1280, "height": 800})
        await _login_headless_page(
            page,
            login_url,
            username,
            password,
            tahun_ajaran=tahun_ajaran,
            semester=semester,
        )

        current_url = page.url or ""
        is_proktor = "/proktor" in current_url
        if "/apps/" in current_url:
            base_root = current_url.split("/apps/")[0].rstrip("/")
        elif is_proktor:
            base_root = current_url.split("/proktor")[0].rstrip("/")
        else:
            base_root = login_url.split("/login")[0].rstrip("/")

        prefix = f"{base_root}/apps/proktor" if "/apps/" in current_url else f"{base_root}/proktor"
        candidate_urls = [
            f"{prefix}/cetakrapor",
            f"{prefix}/cetakraporra",
            current_url,
        ]

        target_page = None
        for u in candidate_urls:
            try:
                resp = await page.goto(u, wait_until="domcontentloaded", timeout=20000)
                if resp and resp.status < 400:
                    target_page = u
                    break
            except Exception:
                continue

        if not target_page:
            target_page = candidate_urls[0]

        await asyncio.sleep(1.5)

        # 1. Try fetching directly via internal API in page context
        classes_data = await page.evaluate(
            """async () => {
                try {
                    const res = await fetch("proktor/kelas/datatingkat", {
                        method: "POST",
                        headers: { "X-Requested-With": "XMLHttpRequest", "Content-Type": "application/json" }
                    });
                    if (res.ok) {
                        const json = await res.json();
                        if (json && json.tingkat && json.kelas) {
                            const tMap = {};
                            for (const t of json.tingkat) {
                                tMap[String(t.tingkat_id)] = t.tingkat_nama;
                            }
                            return json.kelas.map(k => ({
                                tingkat_id: String(k.tingkat_id),
                                tingkat_nama: tMap[String(k.tingkat_id)] || `Tingkat ${k.tingkat_id}`,
                                kelas_id: String(k.kelas_id),
                                nama_kelas: k.nama_kelas || k.kelas_nama || `Kelas ${k.kelas_id}`
                            }));
                        }
                    }
                } catch (e) {}
                return null;
            }"""
        )

        if classes_data and len(classes_data) > 0:
            return classes_data

        # 2. Fallback: inspect DOM selects
        for _ in range(25):
            sels = page.locator("select")
            if await sels.count() >= 2:
                break
            await asyncio.sleep(0.4)

        sels = page.locator("select")
        if await sels.count() < 2:
            return []

        tingkat_opts = await sels.nth(0).evaluate(
            "el => Array.from(el.options).map(o => ({v: o.value, t: o.text.trim()}))"
        )
        valid_tingkat = [o for o in tingkat_opts if o["v"]]

        result_classes: List[Dict[str, Any]] = []
        for t_opt in valid_tingkat:
            await sels.nth(0).select_option(value=t_opt["v"])
            kelas_opts: List[Dict[str, str]] = []
            for _ in range(25):
                kelas_opts = await sels.nth(1).evaluate(
                    "el => Array.from(el.options).map(o => ({v: o.value, t: o.text.trim()}))"
                )
                if len([o for o in kelas_opts if o["v"]]) > 0:
                    break
                await asyncio.sleep(0.2)

            for k_opt in kelas_opts:
                if k_opt["v"]:
                    result_classes.append({
                        "tingkat_id": str(t_opt["v"]),
                        "tingkat_nama": t_opt["t"],
                        "kelas_id": str(k_opt["v"]),
                        "nama_kelas": k_opt["t"],
                    })

        return result_classes
    finally:
        if browser:
            await browser.close()
        await pw.stop()


BIODATA_EXCEL_COLUMNS: List[Tuple[str, str, bool]] = [
    ("No", "no", False),
    ("Tingkat", "tingkat", False),
    ("Kelas", "kelas", False),
    ("NIS", "nis", True),
    ("NISN", "nisn", True),
    ("NIK", "nik", True),
    ("Nama Lengkap", "nama", False),
    ("L/P", "jk", False),
    ("Tempat Lahir", "tempat_lahir", False),
    ("Tanggal Lahir", "tgl_lahir", False),
    ("Agama", "agama", False),
    ("Status Keluarga", "status_keluarga", False),
    ("Anak Ke", "anak_ke", False),
    ("Alamat", "alamat", False),
    ("No. HP / Telp", "hp", True),
    ("Sekolah Asal", "sekolah_asal", False),
    ("Diterima Di Kelas", "diterima_kelas", False),
    ("Tanggal Diterima", "diterima_tgl", False),
    ("Nama Ayah", "nama_ayah", False),
    ("NIK Ayah", "nik_ayah", True),
    ("Pekerjaan Ayah", "pekerjaan_ayah", False),
    ("Nama Ibu", "nama_ibu", False),
    ("NIK Ibu", "nik_ibu", True),
    ("Pekerjaan Ibu", "pekerjaan_ibu", False),
    ("Alamat Orang Tua", "alamat_ortu", False),
    ("No. HP Orang Tua", "hp_ortu", True),
    ("Nama Wali", "nama_wali", False),
    ("Pekerjaan Wali", "pekerjaan_wali", False),
    ("Alamat Wali", "alamat_wali", False),
    ("No. HP Wali", "hp_wali", True),
]


def _pick_biodata_val(sources: List[Dict[str, Any]], keys: List[str]) -> str:
    """Return the first non-empty string value from candidate dicts and keys."""
    for src in sources:
        if not isinstance(src, dict):
            continue
        for k in keys:
            val = src.get(k)
            if val is None:
                continue
            s = str(val).strip()
            if s and s.lower() not in ("none", "null"):
                return s
    return ""


def _extract_student_biodata_row(
    st: Dict[str, Any],
    tingkat_nama: str,
    nama_kelas: str,
    ident_data: Optional[Dict[str, Any]] = None,
) -> Dict[str, str]:
    """Normalize a student biodata record from RDM datasiswa/identitas payloads."""
    sources: List[Dict[str, Any]] = []
    if isinstance(ident_data, dict):
        if isinstance(ident_data.get("siswa"), dict):
            sources.append(ident_data["siswa"])
        sources.append(ident_data)
    sources.append(st or {})

    jk_raw = _pick_biodata_val(sources, ["siswa_gender", "siswa_jk", "jk", "jenis_kelamin", "gender"])
    jk_upper = jk_raw.upper()
    if jk_upper.startswith("L"):
        jk_norm = "L"
    elif jk_upper.startswith("P"):
        jk_norm = "P"
    else:
        jk_norm = jk_raw

    return {
        "tingkat": tingkat_nama or _pick_biodata_val(sources, ["tingkat_nama", "tingkat"]),
        "kelas": nama_kelas or _pick_biodata_val(sources, ["nama_kelas", "kelas_nama", "kelas", "rombel"]),
        "nis": _pick_biodata_val(sources, ["siswa_nis", "nis", "nis_lokal"]),
        "nisn": _pick_biodata_val(sources, ["siswa_nisn", "nisn"]),
        "nik": _pick_biodata_val(sources, ["siswa_nik", "nik"]),
        "nama": _pick_biodata_val(sources, ["siswa_nama", "nama_siswa", "nama"]),
        "jk": jk_norm,
        "tempat_lahir": _pick_biodata_val(sources, ["siswa_tempat", "tempat_lahir", "tmp_lahir", "siswa_tmp_lahir"]),
        "tgl_lahir": _pick_biodata_val(sources, ["siswa_tgllahir", "siswa_tgl_lahir", "tgl_lahir", "tanggal_lahir"]),
        "agama": _pick_biodata_val(sources, ["siswa_agama", "agama"]),
        "status_keluarga": _pick_biodata_val(sources, ["siswa_status", "status_keluarga", "status_dalam_keluarga"]),
        "anak_ke": _pick_biodata_val(sources, ["siswa_anakke", "siswa_anak_ke", "anak_ke"]),
        "alamat": _pick_biodata_val(sources, ["siswa_alamat", "alamat", "alamat_siswa"]),
        "hp": _pick_biodata_val(sources, ["siswa_telpon", "siswa_hp", "siswa_nohp", "hp", "no_hp", "telpon"]),
        "sekolah_asal": _pick_biodata_val(sources, ["sekolah_asal", "siswa_sekolah_asal", "asal_sekolah"]),
        "diterima_kelas": _pick_biodata_val(sources, ["diterima_kelas", "siswa_diterima_kelas", "kelas_diterima"]),
        "diterima_tgl": _pick_biodata_val(sources, ["diterima_tgl", "siswa_diterima_tgl", "tgl_diterima"]),
        "nama_ayah": _pick_biodata_val(sources, ["ayah_nama", "nama_ayah", "siswa_ayah"]),
        "nik_ayah": _pick_biodata_val(sources, ["ayah_nik", "nik_ayah"]),
        "pekerjaan_ayah": _pick_biodata_val(sources, ["ayah_pekerjaan", "pekerjaan_ayah", "ayah_kerja"]),
        "nama_ibu": _pick_biodata_val(sources, ["ibu_nama", "nama_ibu", "siswa_ibu"]),
        "nik_ibu": _pick_biodata_val(sources, ["ibu_nik", "nik_ibu"]),
        "pekerjaan_ibu": _pick_biodata_val(sources, ["ibu_pekerjaan", "pekerjaan_ibu", "ibu_kerja"]),
        "alamat_ortu": _pick_biodata_val(sources, ["ortu_alamat", "alamat_ortu"]),
        "hp_ortu": _pick_biodata_val(sources, ["ortu_telpon", "ortu_hp", "hp_ortu", "telpon_ortu"]),
        "nama_wali": _pick_biodata_val(sources, ["wali_nama", "nama_wali"]),
        "pekerjaan_wali": _pick_biodata_val(sources, ["wali_pekerjaan", "pekerjaan_wali", "wali_kerja"]),
        "alamat_wali": _pick_biodata_val(sources, ["wali_alamat", "alamat_wali"]),
        "hp_wali": _pick_biodata_val(sources, ["wali_telpon", "wali_hp", "hp_wali", "telpon_wali"]),
    }


def _write_biodata_excel(rows: List[Dict[str, str]], dest_path: Path, sheet_title: str = "Biodata Siswa") -> None:
    """Write formatted student biodata rows (with Tingkat & Kelas) to an .xlsx workbook."""
    import openpyxl
    from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
    from openpyxl.utils import get_column_letter

    wb = openpyxl.Workbook()
    ws = wb.active
    clean_title = re.sub(r"[\\/*?:\[\]]+", "_", sheet_title).strip("_")[:31] or "Biodata Siswa"
    ws.title = clean_title

    headers = [col[0] for col in BIODATA_EXCEL_COLUMNS]
    ws.append(headers)

    header_fill = PatternFill(start_color="1F4E78", end_color="1F4E78", fill_type="solid")
    header_font = Font(bold=True, color="FFFFFF")
    thin_side = Side(style="thin", color="D0D7DE")
    cell_border = Border(left=thin_side, right=thin_side, top=thin_side, bottom=thin_side)

    for col_idx in range(1, len(headers) + 1):
        c = ws.cell(row=1, column=col_idx)
        c.fill = header_fill
        c.font = header_font
        c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        c.border = cell_border
    ws.row_dimensions[1].height = 24

    max_lens = [len(h) for h in headers]
    for idx_r, row_dict in enumerate(rows, start=1):
        excel_row = idx_r + 1
        vals: List[Any] = []
        for c_i, (_hdr, key, is_text_id) in enumerate(BIODATA_EXCEL_COLUMNS):
            val: Any = idx_r if key == "no" else (row_dict.get(key) or "")
            vals.append(val)
            s_len = len(str(val))
            if s_len > max_lens[c_i]:
                max_lens[c_i] = s_len
        ws.append(vals)

        for c_i, (_hdr, key, is_text_id) in enumerate(BIODATA_EXCEL_COLUMNS, start=1):
            cell = ws.cell(row=excel_row, column=c_i)
            cell.border = cell_border
            if is_text_id:
                cell.number_format = "@"
            if key in ("no", "tingkat", "jk", "anak_ke"):
                cell.alignment = Alignment(horizontal="center", vertical="center")
            else:
                cell.alignment = Alignment(horizontal="left", vertical="center")

    for c_i, width_val in enumerate(max_lens, start=1):
        col_letter = get_column_letter(c_i)
        ws.column_dimensions[col_letter].width = max(8, min(42, width_val + 4))

    ws.freeze_panes = "A2"
    ws.auto_filter.ref = f"A1:{get_column_letter(len(headers))}{max(1, len(rows) + 1)}"
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(dest_path)


GURU_EXCEL_COLUMNS: List[Tuple[str, str, bool]] = [
    ("No", "no", False),
    ("Status", "status", False),
    ("Nama Lengkap", "nama", False),
    ("Gelar Depan", "gelar_depan", False),
    ("Gelar Belakang", "gelar_belakang", False),
    ("NIP", "nip", True),
    ("NUPTK", "nuptk", True),
    ("NPK / PegID", "npk", True),
    ("NIK", "nik", True),
    ("NRG", "nrg", True),
    ("L/P", "jk", False),
    ("Tempat Lahir", "tempat_lahir", False),
    ("Tanggal Lahir", "tgl_lahir", False),
    ("Agama", "agama", False),
    ("Status Kepegawaian", "status_pegawai", False),
    ("Pangkat / Golongan", "golongan", False),
    ("Jabatan / Tugas", "jabatan", False),
    ("Mata Pelajaran", "mapel", False),
    ("Wali Kelas", "wali_kelas", False),
    ("Jam Mengajar", "jam_mengajar", False),
    ("Pendidikan Terakhir", "pendidikan", False),
    ("Jurusan / Prodi", "jurusan", False),
    ("Sertifikasi", "sertifikasi", False),
    ("TMT", "tmt", False),
    ("Alamat", "alamat", False),
    ("No. HP / Telp", "hp", True),
    ("Email", "email", False),
    ("Username RDM", "username", True),
]


def _normalize_list_or_text(val: Any) -> str:
    """Flatten string, list of strings, or list of dicts into a clean comma-separated string."""
    if val is None:
        return ""
    if isinstance(val, str):
        s = re.sub(r"<[^>]+>", " ", val)
        s = re.sub(r"\s+", " ", s).strip()
        return "" if s.lower() in ("none", "null", "-") else s
    if isinstance(val, (int, float, bool)):
        return str(val).strip()
    if isinstance(val, list):
        parts: List[str] = []
        for item in val:
            if isinstance(item, dict):
                txt = _pick_biodata_val(
                    [item],
                    ["nama_mapel", "mapel_nama", "nama_kelas", "kelas_nama", "nama", "label", "text", "title"],
                )
                if txt and txt not in parts:
                    parts.append(txt)
            else:
                txt = _normalize_list_or_text(item)
                if txt and txt not in parts:
                    parts.append(txt)
        return ", ".join(parts)
    if isinstance(val, dict):
        return _pick_biodata_val([val], ["nama", "label", "text", "title", "value"])
    return str(val).strip()


def _is_teacher_active(sources: List[Dict[str, Any]], dom_text: str = "") -> Tuple[bool, str]:
    """Determine whether a teacher record is active (status aktif) from JSON fields or DOM text."""
    status_keys = [
        "guru_aktif",
        "guru_status",
        "status_aktif",
        "sts_aktif",
        "is_active",
        "is_aktif",
        "aktif",
        "active",
        "gtk_status",
        "status_guru",
        "status",
    ]
    kepeg_tokens = ("pns", "pppk", "honorer", "honor", "gtt", "gty", "non-pns", "non pns", "kontrak", "tetap", "cpns")
    inactive_tokens = ("tidak aktif", "nonaktif", "non-aktif", "non aktif", "inactive", "pensiun", "mutasi", "resign", "keluar", "meninggal", "berhenti", "cuti")

    raw_val: Any = None
    for src in sources:
        if not isinstance(src, dict):
            continue
        for k in status_keys:
            if k in src and src[k] is not None and str(src[k]).strip() != "":
                candidate = str(src[k]).strip()
                cand_low = re.sub(r"<[^>]+>", " ", candidate).strip().lower()
                # Skip employment-type values stored under generic "status" key
                if k == "status" and any(tok in cand_low for tok in kepeg_tokens) and "aktif" not in cand_low:
                    continue
                raw_val = src[k]
                break
        if raw_val is not None:
            break

    if raw_val is not None:
        if isinstance(raw_val, bool):
            return (True, "Aktif") if raw_val else (False, "Nonaktif")
        if isinstance(raw_val, (int, float)):
            return (True, "Aktif") if int(raw_val) == 1 else (False, "Nonaktif")
        clean = re.sub(r"<[^>]+>", " ", str(raw_val))
        clean = re.sub(r"\s+", " ", clean).strip()
        low = clean.lower()
        if any(tok in low for tok in inactive_tokens) or low in ("0", "false", "no", "tidak", "tdk", "n", "non"):
            return (False, clean if clean and clean != "0" else "Nonaktif")
        if "aktif" in low or low in ("1", "true", "yes", "ya", "y", "on", "active"):
            return (True, "Aktif")
        return (True, clean)

    if dom_text:
        d_low = re.sub(r"\s+", " ", dom_text).strip().lower()
        if any(tok in d_low for tok in inactive_tokens):
            return (False, "Nonaktif")
        if "aktif" in d_low or "active" in d_low:
            return (True, "Aktif")

    # Default to active when no explicit status column/flag is exposed
    return (True, "Aktif")


def _extract_teacher_detail_row(sources: List[Dict[str, Any]], status_label: str = "Aktif") -> Dict[str, str]:
    """Normalize a teacher detail record from RDM guru/gtk/edit payloads."""
    expanded: List[Dict[str, Any]] = []
    for src in sources:
        if not isinstance(src, dict):
            continue
        for nested_key in ("guru", "gtk", "biodata", "detail", "data", "row"):
            nested = src.get(nested_key)
            if isinstance(nested, dict):
                expanded.append(nested)
        expanded.append(src)

    jk_raw = _pick_biodata_val(expanded, ["guru_gender", "guru_jk", "gtk_jk", "jk", "jenis_kelamin", "gender"])
    jk_up = jk_raw.upper()
    if jk_up.startswith("L") or jk_up == "1":
        jk_norm = "L"
    elif jk_up.startswith("P") or jk_up == "2":
        jk_norm = "P"
    else:
        jk_norm = jk_raw

    gelar_depan = _pick_biodata_val(expanded, ["guru_gelar_depan", "gelar_depan", "gelar_dpn"])
    gelar_belakang = _pick_biodata_val(expanded, ["guru_gelar_belakang", "guru_gelar", "gelar_belakang", "gelar_blk", "gelar"])
    nama_raw = _pick_biodata_val(expanded, ["guru_nama", "nama_guru", "gtk_nama", "nama_lengkap", "nama"])

    mapel_val = ""
    for src in expanded:
        for mk in ("mapel", "guru_mapel", "mata_pelajaran", "mapel_ampu", "mengajar", "tugas_mapel"):
            if mk in src and src[mk]:
                mapel_val = _normalize_list_or_text(src[mk])
                if mapel_val:
                    break
        if mapel_val:
            break

    wali_val = ""
    for src in expanded:
        for wk in ("wali_kelas", "walas", "guru_walas", "kelas_wali", "nama_kelas_wali"):
            if wk in src and src[wk]:
                wali_val = _normalize_list_or_text(src[wk])
                if wali_val:
                    break
        if wali_val:
            break

    jabatan_val = _pick_biodata_val(
        expanded,
        ["guru_jabatan", "jabatan", "tugas_tambahan", "guru_tugas", "gtk_jabatan", "role", "level_nama", "jenis_ptk"],
    )

    return {
        "status": status_label,
        "nama": re.sub(r"<[^>]+>", " ", nama_raw).strip(),
        "gelar_depan": gelar_depan,
        "gelar_belakang": gelar_belakang,
        "nip": _pick_biodata_val(expanded, ["guru_nip", "nip", "gtk_nip"]),
        "nuptk": _pick_biodata_val(expanded, ["guru_nuptk", "nuptk", "gtk_nuptk"]),
        "npk": _pick_biodata_val(expanded, ["guru_npk", "npk", "pegid", "guru_pegid", "id_pegawai", "npk_pegid"]),
        "nik": _pick_biodata_val(expanded, ["guru_nik", "nik", "gtk_nik", "no_ktp"]),
        "nrg": _pick_biodata_val(expanded, ["guru_nrg", "nrg"]),
        "jk": jk_norm,
        "tempat_lahir": _pick_biodata_val(expanded, ["guru_tempat", "guru_tempat_lahir", "tempat_lahir", "tmp_lahir"]),
        "tgl_lahir": _pick_biodata_val(expanded, ["guru_tgllahir", "guru_tgl_lahir", "tgl_lahir", "tanggal_lahir"]),
        "agama": _pick_biodata_val(expanded, ["guru_agama", "agama"]),
        "status_pegawai": _pick_biodata_val(
            expanded,
            ["guru_kepegawaian", "status_kepegawaian", "status_pegawai", "kepegawaian", "sts_pegawai", "status_gtk"],
        ),
        "golongan": _pick_biodata_val(expanded, ["guru_golongan", "golongan", "pangkat_golongan", "pangkat"]),
        "jabatan": jabatan_val,
        "mapel": mapel_val,
        "wali_kelas": wali_val,
        "jam_mengajar": _pick_biodata_val(expanded, ["jam_mengajar", "jtm", "total_jam", "jumlah_jam"]),
        "pendidikan": _pick_biodata_val(
            expanded,
            ["guru_pendidikan", "pendidikan_terakhir", "pendidikan", "jenjang_pendidikan", "ijazah"],
        ),
        "jurusan": _pick_biodata_val(expanded, ["guru_jurusan", "jurusan", "prodi", "program_studi"]),
        "sertifikasi": _pick_biodata_val(expanded, ["guru_sertifikasi", "sertifikasi", "status_sertifikasi", "no_sertifikat"]),
        "tmt": _pick_biodata_val(expanded, ["guru_tmt", "tmt", "tmt_awal", "tmt_mengajar", "tgl_masuk"]),
        "alamat": _pick_biodata_val(expanded, ["guru_alamat", "alamat", "alamat_guru", "alamat_domisili"]),
        "hp": _pick_biodata_val(
            expanded,
            ["guru_telpon", "guru_telepon", "guru_hp", "guru_nohp", "no_hp", "hp", "telpon", "telepon", "wa", "no_wa"],
        ),
        "email": _pick_biodata_val(expanded, ["guru_email", "email", "email_guru"]),
        "username": _pick_biodata_val(expanded, ["guru_username", "username", "kode_guru", "user_login"]),
    }


def _write_guru_excel(rows: List[Dict[str, str]], dest_path: Path, sheet_title: str = "Data Guru Aktif") -> None:
    """Write formatted active teacher detail rows to an .xlsx workbook."""
    import openpyxl
    from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
    from openpyxl.utils import get_column_letter

    wb = openpyxl.Workbook()
    ws = wb.active
    clean_title = re.sub(r"[\\/*?:\[\]]+", "_", sheet_title).strip("_")[:31] or "Data Guru Aktif"
    ws.title = clean_title

    headers = [col[0] for col in GURU_EXCEL_COLUMNS]
    ws.append(headers)

    header_fill = PatternFill(start_color="1F4E78", end_color="1F4E78", fill_type="solid")
    header_font = Font(bold=True, color="FFFFFF")
    thin_side = Side(style="thin", color="D0D7DE")
    cell_border = Border(left=thin_side, right=thin_side, top=thin_side, bottom=thin_side)

    for col_idx in range(1, len(headers) + 1):
        c = ws.cell(row=1, column=col_idx)
        c.fill = header_fill
        c.font = header_font
        c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        c.border = cell_border
    ws.row_dimensions[1].height = 24

    max_lens = [len(h) for h in headers]
    for idx_r, row_dict in enumerate(rows, start=1):
        excel_row = idx_r + 1
        vals: List[Any] = []
        for c_i, (_hdr, key, _is_text_id) in enumerate(GURU_EXCEL_COLUMNS):
            val: Any = idx_r if key == "no" else (row_dict.get(key) or "")
            vals.append(val)
            s_len = len(str(val))
            if s_len > max_lens[c_i]:
                max_lens[c_i] = s_len
        ws.append(vals)

        for c_i, (_hdr, key, is_text_id) in enumerate(GURU_EXCEL_COLUMNS, start=1):
            cell = ws.cell(row=excel_row, column=c_i)
            cell.border = cell_border
            if is_text_id:
                cell.number_format = "@"
            if key in ("no", "status", "jk"):
                cell.alignment = Alignment(horizontal="center", vertical="center")
            else:
                cell.alignment = Alignment(horizontal="left", vertical="center")

    for c_i, width_val in enumerate(max_lens, start=1):
        col_letter = get_column_letter(c_i)
        ws.column_dimensions[col_letter].width = max(10, min(42, width_val + 4))

    ws.freeze_panes = "A2"
    ws.auto_filter.ref = f"A1:{get_column_letter(len(headers))}{max(1, len(rows) + 1)}"
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(dest_path)


def _clean_rdm_html_cell(val: Any) -> str:
    """Strip HTML tags and &nbsp; entities from RDM DataTables cell strings."""
    if val is None:
        return ""
    s = str(val).replace("&nbsp;", " ")
    s = re.sub(r"<[^>]+>", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def _extract_teacher_list_from_json(payload: Any) -> List[Dict[str, Any]]:
    """Extract a list of normalized teacher dicts from an RDM proktor/guru/data JSON response."""
    raw_items: List[Any] = []
    if isinstance(payload, list):
        raw_items = payload
    elif isinstance(payload, dict):
        for key in ("data", "guru", "gtk", "rows", "aaData", "result"):
            val = payload.get(key)
            if isinstance(val, list) and val:
                raw_items = val
                break
            if isinstance(val, dict) and val:
                # RDM proktor/guru/data returns an object keyed by encrypted guru_id
                raw_items = list(val.values())
                break
    if not raw_items:
        return []

    sample_dicts = [x for x in raw_items if isinstance(x, dict)]
    if not sample_dicts:
        return []

    # Unwrap RDM's { "0".."9", "dataEdit": { "edit": { guru_id, guru_nama, guru_aktif, ... } } } format
    normalized: List[Dict[str, Any]] = []
    has_rdm_data_edit = any(
        isinstance(d.get("dataEdit"), dict) and isinstance(d["dataEdit"].get("edit"), dict)
        for d in sample_dicts[:5]
    )
    if has_rdm_data_edit:
        for d in sample_dicts:
            de = d.get("dataEdit")
            ed = de.get("edit") if isinstance(de, dict) else None
            merged: Dict[str, Any] = dict(ed) if isinstance(ed, dict) else {}
            # Merge table display columns confirmed from live RDM proktor/guru/data:
            # 2=NUPTK, 3=Nama, 4=JK, 5=TTL, 6=Pendidikan, 7=Kode Login/Username, 8=Wali Kelas, 9=Jam Mengajar
            col_user = _clean_rdm_html_cell(d.get("7"))
            col_walas = _clean_rdm_html_cell(d.get("8"))
            col_jam = _clean_rdm_html_cell(d.get("9"))
            if col_user and not merged.get("username"):
                merged["username"] = col_user
            if col_walas and not merged.get("wali_kelas"):
                merged["wali_kelas"] = col_walas
            if col_jam and not merged.get("jam_mengajar"):
                merged["jam_mengajar"] = col_jam
            if merged:
                normalized.append(merged)
        return normalized

    teacher_markers = (
        "guru_nama", "nama_guru", "guru_nip", "guru_nuptk", "nuptk", "nip",
        "guru_id", "id_guru", "guru_nik", "guru_npk", "pegid", "gtk_nama",
        "guru_status", "guru_aktif", "guru_telpon", "guru_email",
    )
    first_keys = set()
    for d in sample_dicts[:5]:
        first_keys.update(str(k).lower() for k in d.keys())
    if not any(m in first_keys for m in teacher_markers):
        return []
    return sample_dicts


def _map_dom_header_to_teacher_dict(headers: List[str], cells: List[str], status_hint: str = "") -> Dict[str, Any]:
    """Map HTML table headers and row cells into a generic teacher dict."""
    row_dict: Dict[str, Any] = {}
    for idx, raw_hdr in enumerate(headers):
        val = cells[idx].strip() if idx < len(cells) else ""
        if not val:
            continue
        h = re.sub(r"\s+", " ", raw_hdr).strip().lower()
        if any(k in h for k in ("aksi", "action", "operasi", "pilihan", "edit", "hapus")):
            continue
        if h in ("no", "no.", "#"):
            continue
        if "nuptk" in h:
            row_dict.setdefault("nuptk", val)
        elif "nip" in h and "nuptk" not in h:
            row_dict.setdefault("nip", val)
        elif "npk" in h or "pegid" in h:
            row_dict.setdefault("npk", val)
        elif "nik" in h:
            row_dict.setdefault("nik", val)
        elif "nrg" in h:
            row_dict.setdefault("nrg", val)
        elif "nama" in h and "mapel" not in h and "kelas" not in h:
            row_dict.setdefault("nama", val)
        elif h in ("jk", "l/p", "lp") or "kelamin" in h or "gender" in h:
            row_dict.setdefault("jk", val)
        elif "tempat" in h and "lahir" in h:
            row_dict.setdefault("tempat_lahir", val)
        elif ("tgl" in h or "tanggal" in h) and "lahir" in h:
            row_dict.setdefault("tgl_lahir", val)
        elif "ttl" in h or ("tempat" in h and "tgl" in h):
            parts = [p.strip() for p in val.split(",", 1)]
            if len(parts) == 2:
                row_dict.setdefault("tempat_lahir", parts[0])
                row_dict.setdefault("tgl_lahir", parts[1])
            else:
                row_dict.setdefault("tempat_lahir", val)
        elif "agama" in h:
            row_dict.setdefault("agama", val)
        elif "kepegawaian" in h or "pegawai" in h:
            row_dict.setdefault("status_kepegawaian", val)
        elif "golongan" in h or "pangkat" in h:
            row_dict.setdefault("golongan", val)
        elif "jabatan" in h or "tugas" in h:
            row_dict.setdefault("jabatan", val)
        elif "mapel" in h or "pelajaran" in h or "mengajar" in h:
            row_dict.setdefault("mapel", val)
        elif "wali" in h or "walas" in h:
            row_dict.setdefault("wali_kelas", val)
        elif "pendidikan" in h or "ijazah" in h:
            row_dict.setdefault("pendidikan", val)
        elif "jurusan" in h or "prodi" in h:
            row_dict.setdefault("jurusan", val)
        elif "sertifikasi" in h:
            row_dict.setdefault("sertifikasi", val)
        elif "tmt" in h:
            row_dict.setdefault("tmt", val)
        elif "alamat" in h:
            row_dict.setdefault("alamat", val)
        elif "hp" in h or "telp" in h or "telepon" in h or "wa" in h or "kontak" in h:
            row_dict.setdefault("hp", val)
        elif "email" in h or "mail" in h:
            row_dict.setdefault("email", val)
        elif "username" in h or "kode" in h:
            row_dict.setdefault("username", val)
        elif "status" in h or "aktif" in h:
            row_dict.setdefault("status", val)
    if status_hint and "status" not in row_dict:
        row_dict["status"] = status_hint
    return row_dict


async def _fetch_active_teachers_from_rdm(
    page: Any,
    base_root: str,
    use_apps_prefix: bool = True,
    on_progress: Optional[Any] = None,
    cancel_event: Optional[Any] = None,
) -> Tuple[List[Dict[str, str]], int, int]:
    """
    Navigate to the RDM proktor teacher page, capture detailed teacher records
    (via intercepted AJAX JSON, DataTables API, optional detail endpoint probe, and DOM fallback),
    and return (active_rows, total_found, inactive_skipped).
    """
    if on_progress:
        on_progress(0, 0, "Mengambil data guru dari API RDM (proktor/guru/data)...")

    # 1. Primary path (confirmed in RDM source: ApiServer.get("proktor/guru/data") sends POST)
    raw_records: List[Dict[str, Any]] = []
    api_candidates = [
        "proktor/guru/data",
        f"{base_root}/proktor/guru/data",
        f"{base_root}/apps/proktor/guru/data",
    ]
    for api_url in api_candidates:
        if cancel_event and cancel_event.is_set():
            raise asyncio.CancelledError("Download dibatalkan oleh pengguna.")
        try:
            api_payload = await asyncio.wait_for(
                page.evaluate(
                    """async (url) => {
                        try {
                            const r = await fetch(url, {
                                method: 'POST',
                                headers: { 'X-Requested-With': 'XMLHttpRequest' },
                                credentials: 'same-origin'
                            });
                            if (!r.ok) return null;
                            const txt = await r.text();
                            if (!txt || !txt.trim().startsWith('{') && !txt.trim().startsWith('[')) return null;
                            return JSON.parse(txt);
                        } catch (e) {
                            return null;
                        }
                    }""",
                    api_url,
                ),
                timeout=20.0,
            )
            extracted = _extract_teacher_list_from_json(api_payload)
            if extracted:
                raw_records = extracted
                if on_progress:
                    on_progress(0, len(raw_records), f"Berhasil membaca {len(raw_records)} data guru dari {api_url}.")
                break
        except Exception:
            continue

    # 2. Fallback: navigate to AngularJS SPA route (/apps/proktor/dataguru) and intercept responses
    if not raw_records:
        if on_progress:
            on_progress(0, 0, "API langsung belum merespons, membuka halaman Data Guru di RDM...")

        candidate_urls: List[str] = []
        try:
            sidebar_hrefs = await page.evaluate(
                """() => {
                    const links = Array.from(document.querySelectorAll('a[href]'));
                    return links
                        .map(a => ({ href: a.href || '', text: (a.innerText || '').trim().toLowerCase() }))
                        .filter(x => {
                            const h = x.href.toLowerCase();
                            return (h.includes('/proktor/') && (h.includes('/dataguru') || h.includes('/guru') || h.includes('/gtk') || h.includes('/ptk')))
                                || (x.text.includes('data guru') || x.text === 'guru' || x.text.includes('ptk'));
                        })
                        .filter(x => !x.href.toLowerCase().includes('/tambah') && !x.href.toLowerCase().includes('/hapus'))
                        .map(x => x.href);
                }"""
            )
            for u in sidebar_hrefs or []:
                if u and u not in candidate_urls:
                    candidate_urls.append(u)
        except Exception:
            pass

        prefixes = [f"{base_root}/apps/proktor", f"{base_root}/proktor"]
        if not use_apps_prefix:
            prefixes = [f"{base_root}/proktor", f"{base_root}/apps/proktor"]
        for pref in prefixes:
            for suffix in ("/dataguru", "/guru", "/gtk"):
                u = f"{pref}{suffix}"
                if u not in candidate_urls:
                    candidate_urls.append(u)

        captured_json_rows: List[Dict[str, Any]] = []

        async def _on_response(resp: Any) -> None:
            try:
                ct = (resp.headers.get("content-type") or "").lower()
                url_l = (resp.url or "").lower()
                if "json" not in ct and not any(k in url_l for k in ("guru", "gtk", "ptk", "data")):
                    return
                if resp.status >= 400:
                    return
                if any(k in url_l for k in ("datatingkat", "datasiswa", "kelas", "login", "notif")):
                    return
                data = await resp.json()
                extracted = _extract_teacher_list_from_json(data)
                if extracted and len(extracted) >= len(captured_json_rows):
                    captured_json_rows.clear()
                    captured_json_rows.extend(extracted)
            except Exception:
                pass

        page.on("response", _on_response)
        loaded_url = ""
        try:
            for u in candidate_urls:
                if cancel_event and cancel_event.is_set():
                    raise asyncio.CancelledError("Download dibatalkan oleh pengguna.")
                try:
                    resp = await page.goto(u, wait_until="domcontentloaded", timeout=25000)
                    if not resp or resp.status >= 400:
                        continue
                    await asyncio.sleep(1.8)
                    has_table_or_json = bool(captured_json_rows) or (
                        await page.evaluate(
                            """() => {
                                const t = document.querySelector('table.dataTable, table');
                                if (t && t.querySelectorAll('tbody tr').length > 0) return true;
                                const body = (document.body ? document.body.innerText : '').toLowerCase();
                                return body.includes('guru') && (body.includes('nuptk') || body.includes('nip') || body.includes('aktif'));
                            }"""
                        )
                    )
                    if has_table_or_json:
                        loaded_url = u
                        break
                except Exception:
                    continue

            if not loaded_url:
                raise ValueError(
                    "Halaman Data Guru tidak ditemukan di RDM. Pastikan akun yang digunakan adalah akun Proktor/Operator."
                )

            # Wait briefly for AJAX table to finish loading
            for _ in range(25):
                if cancel_event and cancel_event.is_set():
                    raise asyncio.CancelledError("Download dibatalkan oleh pengguna.")
                busy = await page.evaluate(
                    """() => {
                        const proc = document.querySelector('.dataTables_processing');
                        return !!(proc && proc.offsetParent !== null && getComputedStyle(proc).display !== 'none');
                    }"""
                )
                if not busy and (captured_json_rows or await page.locator("table tbody tr").count() > 0):
                    break
                await asyncio.sleep(0.3)

            # Try reading AngularJS $rootScope.dataguru / DataTables JS API
            ng_or_dt = await page.evaluate(
                """() => {
                    try {
                        if (window.angular) {
                            const el = document.querySelector('[ng-app], body');
                            const sc = window.angular.element(el).scope();
                            const rs = sc && sc.$root;
                            if (rs && Array.isArray(rs.dataguru) && rs.dataguru.length > 0) {
                                return rs.dataguru;
                            }
                        }
                    } catch (e) {}
                    try {
                        if (window.jQuery && window.jQuery.fn && window.jQuery.fn.DataTable) {
                            const tables = window.jQuery('table.dataTable');
                            for (let i = 0; i < tables.length; i++) {
                                const dt = window.jQuery(tables[i]).DataTable();
                                if (dt && dt.rows) {
                                    const arr = dt.rows().data().toArray();
                                    if (Array.isArray(arr) && arr.length > 0 && typeof arr[0] === 'object' && !Array.isArray(arr[0])) {
                                        return arr;
                                    }
                                }
                            }
                        }
                    } catch (e) {}
                    return null;
                }"""
            )
            if isinstance(ng_or_dt, list) and ng_or_dt:
                raw_records = [x for x in ng_or_dt if isinstance(x, dict)]
            elif captured_json_rows:
                raw_records = list(captured_json_rows)

            # DOM fallback
            if not raw_records:
                dom_rows_data: List[Dict[str, Any]] = []
                try:
                    await page.evaluate(
                        """() => {
                            const sel = document.querySelector('select[name$="_length"]');
                            if (sel) {
                                const opts = Array.from(sel.options);
                                const allOpt = opts.find(o => o.value === '-1' || (o.text || '').toLowerCase().includes('semua') || (o.text || '').toLowerCase().includes('all'));
                                if (allOpt) {
                                    sel.value = allOpt.value;
                                    sel.dispatchEvent(new Event('change', { bubbles: true }));
                                } else if (opts.length > 0) {
                                    sel.value = opts[opts.length - 1].value;
                                    sel.dispatchEvent(new Event('change', { bubbles: true }));
                                }
                            }
                        }"""
                    )
                    await asyncio.sleep(1.0)
                except Exception:
                    pass

                seen_dom_keys = set()
                for _page_idx in range(30):
                    if cancel_event and cancel_event.is_set():
                        raise asyncio.CancelledError("Download dibatalkan oleh pengguna.")
                    tbl_data = await page.evaluate(
                        """() => {
                            const table = document.querySelector('table.dataTable') || document.querySelector('table');
                            if (!table) return { headers: [], rows: [] };
                            const headers = Array.from(table.querySelectorAll('thead th')).map(th => (th.innerText || '').trim());
                            const rows = Array.from(table.querySelectorAll('tbody tr')).map(tr => {
                                if (tr.querySelector('.dataTables_empty')) return null;
                                const cells = Array.from(tr.querySelectorAll('td')).map(td => (td.innerText || '').trim());
                                const rowText = (tr.innerText || '').trim();
                                let tid = tr.getAttribute('data-id') || '';
                                const actionEl = tr.querySelector('[data-id], button[onclick], a[onclick], a[href*="/edit"], a[href*="/detail"]');
                                if (!tid && actionEl) {
                                    tid = actionEl.getAttribute('data-id') || '';
                                    if (!tid) {
                                        const oc = actionEl.getAttribute('onclick') || '';
                                        const m = oc.match(/['"]([A-Za-z0-9_=+\\/-]{2,})['"]/);
                                        if (m) tid = m[1];
                                    }
                                    if (!tid) {
                                        const hf = actionEl.getAttribute('href') || '';
                                        const m2 = hf.match(/(?:edit|detail|biodata)\\/([^/?#]+)/i);
                                        if (m2) tid = m2[1];
                                    }
                                }
                                return { cells, rowText, tid };
                            }).filter(Boolean);
                            return { headers, rows };
                        }"""
                    )
                    headers = tbl_data.get("headers") or []
                    rows_list = tbl_data.get("rows") or []
                    for r in rows_list:
                        cells = r.get("cells") or []
                        row_sig = "|".join(cells[:5])
                        if not row_sig or row_sig in seen_dom_keys:
                            continue
                        seen_dom_keys.add(row_sig)
                        mapped = _map_dom_header_to_teacher_dict(headers, cells, status_hint="")
                        mapped["_dom_text"] = r.get("rowText") or ""
                        if r.get("tid"):
                            mapped["_teacher_id"] = r["tid"]
                        dom_rows_data.append(mapped)

                    moved_next = await page.evaluate(
                        """() => {
                            const nextBtn = document.querySelector('.paginate_button.next:not(.disabled), li.next:not(.disabled) a, a[aria-label="Next"]');
                            if (!nextBtn) return false;
                            const parent = nextBtn.closest('li, .paginate_button');
                            if (parent && parent.classList.contains('disabled')) return false;
                            nextBtn.click();
                            return true;
                        }"""
                    )
                    if not moved_next:
                        break
                    await asyncio.sleep(0.8)

                raw_records = dom_rows_data
        finally:
            try:
                page.remove_listener("response", _on_response)
            except Exception:
                pass

    if not raw_records:
        raise ValueError("Tidak ada data guru yang berhasil dibaca dari halaman Data Guru RDM.")

    # Filter active teachers first, and keep their IDs for optional detail endpoint enrichment
    active_items: List[Tuple[Dict[str, Any], str, str]] = []
    inactive_skipped = 0
    for rec in raw_records:
        dom_txt = str(rec.get("_dom_text") or "")
        is_act, st_lbl = _is_teacher_active([rec], dom_text=dom_txt)
        if not is_act:
            inactive_skipped += 1
            continue
        tid = str(
            rec.get("_teacher_id")
            or rec.get("guru_id")
            or rec.get("id_guru")
            or rec.get("id")
            or rec.get("enc_id")
            or ""
        ).strip()
        # Strip HTML tags if tid came from rendered button HTML
        if "<" in tid or "onclick" in tid.lower():
            m_tid = re.search(r"['\"]([A-Za-z0-9_=+/\-]{2,})['\"]", tid)
            tid = m_tid.group(1) if m_tid else ""
        active_items.append((rec, st_lbl, tid))

    if on_progress:
        on_progress(
            0,
            len(active_items),
            f"Ditemukan {len(active_items)} guru aktif dari total {len(raw_records)} data guru ({inactive_skipped} nonaktif dilewati).",
        )

    if raw_records and not active_items:
        sample_keys = sorted({str(k) for r in raw_records[:3] for k in r.keys() if not str(k).startswith("_")})
        status_summary: List[str] = []
        for sk in ("guru_aktif", "guru_status", "status_aktif", "sts_aktif", "status", "aktif", "is_active", "is_aktif", "active", "gtk_status", "status_guru"):
            vals = sorted({str(r.get(sk)) for r in raw_records[:30] if sk in r and r.get(sk) is not None})
            if vals:
                status_summary.append(f"{sk}={vals[:5]}")
        raise ValueError(
            f"Ditemukan {len(raw_records)} data guru, tetapi 0 lolos filter status aktif.\n"
            f"Nilai status terdeteksi: {', '.join(status_summary) or '-'}\n"
            f"Nama field (keys): {', '.join(sample_keys[:20])}"
        )

    # Probe detail/edit JSON endpoint once using the first active teacher with an ID
    detail_ep_template = ""
    page_prefix = f"{base_root}/apps/proktor" if "/apps/" in (page.url or "") else f"{base_root}/proktor"
    probe_templates = [
        f"{page_prefix}/guru/detail/{{id}}",
        f"{page_prefix}/guru/edit/{{id}}",
        f"{page_prefix}/guru/getguru/{{id}}",
        f"{page_prefix}/guru/getdata/{{id}}",
        f"{page_prefix}/guru/biodata/{{id}}",
        f"{page_prefix}/dataguru/detail/{{id}}",
    ]
    first_with_id = next((tid for (_r, _s, tid) in active_items if tid), "")
    if first_with_id:
        try:
            probe_res = await asyncio.wait_for(
                page.evaluate(
                    """async ([tid, templates]) => {
                        for (const tpl of templates) {
                            const url = tpl.replace('{id}', encodeURIComponent(tid));
                            try {
                                const r = await fetch(url, {
                                    headers: { 'X-Requested-With': 'XMLHttpRequest' },
                                    credentials: 'same-origin'
                                });
                                if (!r.ok) continue;
                                const ct = (r.headers.get('content-type') || '').toLowerCase();
                                if (!ct.includes('json')) continue;
                                const j = await r.json();
                                const d = j && (j.data || j.guru || j);
                                if (d && typeof d === 'object' && !Array.isArray(d) && Object.keys(d).length >= 3) {
                                    return tpl;
                                }
                            } catch (e) {}
                        }
                        return '';
                    }""",
                    [first_with_id, probe_templates],
                ),
                timeout=20.0,
            )
            if isinstance(probe_res, str) and probe_res:
                detail_ep_template = probe_res
        except Exception:
            pass

    enriched_rows: List[Dict[str, str]] = []
    total_act = len(active_items)
    for idx_g, (rec, st_lbl, tid) in enumerate(active_items, start=1):
        if cancel_event and cancel_event.is_set():
            raise asyncio.CancelledError("Download dibatalkan oleh pengguna.")
        sources: List[Dict[str, Any]] = [rec]
        if detail_ep_template and tid:
            try:
                det_url = detail_ep_template.replace("{id}", tid)
                det_data = await asyncio.wait_for(
                    page.evaluate(
                        """async (url) => {
                            try {
                                const r = await fetch(url, {
                                    headers: { 'X-Requested-With': 'XMLHttpRequest' },
                                    credentials: 'same-origin'
                                });
                                if (!r.ok) return null;
                                const j = await r.json();
                                return (j && typeof j === 'object') ? j : null;
                            } catch (e) {
                                return null;
                            }
                        }""",
                        det_url,
                    ),
                    timeout=12.0,
                )
                if isinstance(det_data, dict):
                    sources.insert(0, det_data)
            except Exception:
                pass
            if on_progress and (idx_g == 1 or idx_g % 10 == 0 or idx_g == total_act):
                on_progress(idx_g, total_act, f"Mengambil detail guru aktif ({idx_g}/{total_act})...")

        row_norm = _extract_teacher_detail_row(sources, status_label=st_lbl)
        if row_norm.get("nama") or row_norm.get("nip") or row_norm.get("nuptk") or row_norm.get("nik"):
            enriched_rows.append(row_norm)

    if active_items and not enriched_rows:
        sample_keys = sorted({str(k) for r in raw_records[:3] for k in r.keys() if not str(k).startswith("_")})
        raise ValueError(
            f"Ditemukan {len(active_items)} guru aktif, tetapi kolom Nama/NIP/NUPTK/NIK tidak cocok dengan format RDM.\n"
            f"Nama field (keys): {', '.join(sample_keys[:25])}"
        )

    enriched_rows.sort(key=lambda r: (r.get("nama") or "").lower())
    return enriched_rows, len(raw_records), inactive_skipped


async def download_cetak_rapor_from_rdm(
    login_url: str,
    username: str,
    password: str,
    output_dir: Path,
    doc_types: List[str],
    selected_classes: Optional[List[Dict[str, Any]]] = None,
    folder_structure: str = "doc_type",
    headless: bool = True,
    cancel_event: Optional[Any] = None,
    on_progress: Optional[Any] = None,
    max_workers: int = 2,
    skip_existing: bool = True,
    reset_every_n_classes: int = 5,
    tahun_ajaran: str = "",
    semester: str = "",
) -> Dict[str, Any]:
    """
    Download Cetak Rapor batch (Rapor, Nilai, Sampul, Identitas, Legger) from /apps/proktor/cetakrapor.
    Supports past academic year/semester selection, auto-skip (resume), periodic browser context reset + auto re-login, and parallel workers.
    """
    if not username or not password:
        raise ValueError("Username dan Password wajib diisi.")
    if not doc_types:
        raise ValueError("Pilih minimal satu jenis dokumen untuk diunduh.")

    ta_clean = _normalize_period_choice(tahun_ajaran)
    sem_clean = _normalize_period_choice(semester)

    output_dir = Path(output_dir)
    if ta_clean or sem_clean:
        period_parts = []
        if ta_clean:
            period_parts.append(re.sub(r'[\\/:*?"<>|\s]+', "-", ta_clean).strip("-"))
        if sem_clean:
            period_parts.append(re.sub(r'[\\/:*?"<>|\s]+', "_", sem_clean).strip("_"))
        period_folder = "_".join(p for p in period_parts if p)
        if period_folder:
            output_dir = output_dir / period_folder
    output_dir.mkdir(parents=True, exist_ok=True)

    pw = await async_playwright().start()
    browser = None
    downloaded_files: List[str] = []
    all_biodata_rows: List[Dict[str, str]] = []
    biodata_lock = asyncio.Lock()
    classes_processed = 0
    skipped_count = 0

    DOC_NAMES = {
        "rapor": "Rapor",
        "nilai": "Nilai",
        "sampul": "Sampul",
        "identitas": "Identitas",
        "legger_pdf": "Legger_PDF",
        "legger_excel": "Legger_Excel",
        "legger_detail": "Legger_Detail",
        "template_rdm": "Template_RDM",
        "biodata_siswa": "Biodata_Siswa",
        "data_guru_aktif": "Data_Guru",
    }
    class_doc_types = [dt for dt in doc_types if dt != "data_guru_aktif"]

    def _get_target_dir(doc_type: str, safe_cls: str) -> Path:
        doc_label = DOC_NAMES.get(doc_type, doc_type.capitalize())
        if folder_structure == "class":
            return output_dir / safe_cls
        return output_dir / doc_label

    def _is_doc_downloaded(doc_type: str, safe_cls: str) -> bool:
        target_dir = _get_target_dir(doc_type, safe_cls)
        doc_label = DOC_NAMES.get(doc_type, doc_type.capitalize())
        if doc_type == "template_rdm":
            p = target_dir / f"Template_{safe_cls}.xlsx"
            return p.exists() and p.stat().st_size > 0
        if doc_type == "legger_excel":
            p = target_dir / f"Legger_{safe_cls}.xlsx"
            return p.exists() and p.stat().st_size > 0
        if doc_type == "legger_detail":
            p = target_dir / f"Legger_Detail_{safe_cls}.xlsx"
            return p.exists() and p.stat().st_size > 0
        if doc_type == "biodata_siswa":
            p = target_dir / f"Biodata_Siswa_{safe_cls}.xlsx"
            return p.exists() and p.stat().st_size > 0
        single_p = target_dir / f"{doc_label}_{safe_cls}.pdf"
        part1_p = target_dir / f"{doc_label}_{safe_cls}_part1.pdf"
        return (single_p.exists() and single_p.stat().st_size > 0) or (
            part1_p.exists() and part1_p.stat().st_size > 0
        )

    async def _open_cetakrapor_context(target_url: Optional[str] = None):
        ctx = await browser.new_context(viewport={"width": 1280, "height": 800})
        pg = await ctx.new_page()
        pg.set_default_timeout(35000)
        await _login_headless_page(
            pg,
            login_url,
            username,
            password,
            tahun_ajaran=ta_clean,
            semester=sem_clean,
        )

        resolved_url = target_url
        if not resolved_url:
            current_url = pg.url or ""
            is_proktor = "/proktor" in current_url
            if "/apps/" in current_url:
                base_root = current_url.split("/apps/")[0].rstrip("/")
            elif is_proktor:
                base_root = current_url.split("/proktor")[0].rstrip("/")
            else:
                base_root = login_url.split("/login")[0].rstrip("/")

            prefix = f"{base_root}/apps/proktor" if "/apps/" in current_url else f"{base_root}/proktor"
            candidate_urls = [
                f"{prefix}/cetakrapor",
                f"{prefix}/cetakraporra",
                current_url,
            ]
            for u in candidate_urls:
                try:
                    resp = await pg.goto(u, wait_until="domcontentloaded", timeout=25000)
                    if resp and resp.status < 400:
                        resolved_url = u
                        break
                except Exception:
                    continue
            if not resolved_url:
                resolved_url = candidate_urls[0]
        else:
            await pg.goto(resolved_url, wait_until="domcontentloaded", timeout=25000)

        await asyncio.sleep(1.5)
        return ctx, pg, resolved_url

    async def _select_class_and_wait(
        pg: Any, idx_c: int, total_cls: int, tingkat_id_val: str, kelas_id_val: str, cls_name: str
    ) -> int:
        sels = pg.locator('select:not([name$="_length"])')
        try:
            await sels.nth(0).select_option(value=tingkat_id_val)
        except Exception as e:
            if on_progress:
                on_progress(idx_c, total_cls, f"Gagal memilih tingkat {tingkat_id_val} ({e})")
            return -1

        for _ in range(30):
            if cancel_event and cancel_event.is_set():
                raise asyncio.CancelledError("Download dibatalkan oleh pengguna.")
            val_ok = await sels.nth(1).evaluate(
                "(el, kid) => Array.from(el.options).some(o => String(o.value) === String(kid))",
                kelas_id_val,
            )
            if val_ok:
                break
            await asyncio.sleep(0.2)

        try:
            await sels.nth(1).select_option(value=kelas_id_val)
        except Exception as e:
            if on_progress:
                on_progress(idx_c, total_cls, f"Gagal memilih kelas {cls_name} ({e})")
            return -1

        await asyncio.sleep(0.4)
        for attempt in range(40):
            if cancel_event and cancel_event.is_set():
                raise asyncio.CancelledError("Download dibatalkan oleh pengguna.")
            res_count = await pg.evaluate(
                """() => {
                    const proc = document.querySelector('.dataTables_processing');
                    if (proc && proc.offsetParent !== null && getComputedStyle(proc).display !== 'none') return -1;
                    const table = document.querySelector('table.dataTable, table');
                    if (!table) return -1;
                    const rows = table.querySelectorAll('tbody tr');
                    if (rows.length === 0) return -1;
                    if (rows.length === 1) {
                        const emptyCell = rows[0].querySelector('.dataTables_empty');
                        const txt = (rows[0].innerText || '').toLowerCase();
                        if (emptyCell || txt.includes('no data') || txt.includes('tidak ada data')) return 0;
                    }
                    return rows.length;
                }"""
            )
            if res_count > 0:
                return res_count
            if res_count == 0 and attempt >= 12:
                return 0
            await asyncio.sleep(0.3)
        return 0

    try:
        browser = await _launch_headless_browser(pw, headless=headless)
        if on_progress:
            on_progress(0, 0, "Melakukan autentikasi ke RDM...")
        init_ctx, init_page, target_page = await _open_cetakrapor_context()

        # Optional one-shot export: Data Guru Aktif (not per-class)
        if "data_guru_aktif" in doc_types:
            current_url = init_page.url or ""
            use_apps_pref = "/apps/" in current_url
            if "/apps/" in current_url:
                guru_base_root = current_url.split("/apps/")[0].rstrip("/")
            elif "/proktor" in current_url:
                guru_base_root = current_url.split("/proktor")[0].rstrip("/")
            else:
                guru_base_root = login_url.split("/login")[0].rstrip("/")

            guru_rows, total_guru_found, guru_inactive_skipped = await _fetch_active_teachers_from_rdm(
                init_page,
                base_root=guru_base_root,
                use_apps_prefix=use_apps_pref,
                on_progress=on_progress,
                cancel_event=cancel_event,
            )
            guru_dir = output_dir if folder_structure == "class" else (output_dir / "Data_Guru")
            guru_dest = guru_dir / "Data_Guru_Aktif.xlsx"
            _write_guru_excel(guru_rows, guru_dest, sheet_title="Data Guru Aktif")
            downloaded_files.append(str(guru_dest))
            if on_progress:
                on_progress(
                    len(guru_rows),
                    max(len(guru_rows), total_guru_found),
                    f"Tersimpan: {guru_dest.name} ({len(guru_rows)} guru aktif, {guru_inactive_skipped} nonaktif dilewati)",
                )
            if not class_doc_types:
                await init_ctx.close()
                return {
                    "output_dir": str(output_dir),
                    "files": downloaded_files,
                    "total_files": len(downloaded_files),
                    "classes_processed": 0,
                    "skipped_classes": 0,
                    "guru_active_count": len(guru_rows),
                    "guru_total_found": total_guru_found,
                    "cancelled": False,
                }
            try:
                await init_page.goto(target_page, wait_until="domcontentloaded", timeout=25000)
                await asyncio.sleep(1.0)
            except Exception:
                pass

        # Ensure classes list
        classes_to_process = selected_classes
        if not classes_to_process:
            if on_progress:
                on_progress(0, 0, "Membaca daftar kelas dari RDM...")
            classes_to_process = await init_page.evaluate(
                """async () => {
                    try {
                        const res = await fetch("proktor/kelas/datatingkat", {
                            method: "POST",
                            headers: { "X-Requested-With": "XMLHttpRequest", "Content-Type": "application/json" }
                        });
                        if (res.ok) {
                            const json = await res.json();
                            if (json && json.tingkat && json.kelas) {
                                const tMap = {};
                                for (const t of json.tingkat) {
                                    tMap[String(t.tingkat_id)] = t.tingkat_nama;
                                }
                                return json.kelas.map(k => ({
                                    tingkat_id: String(k.tingkat_id),
                                    tingkat_nama: tMap[String(k.tingkat_id)] || `Tingkat ${k.tingkat_id}`,
                                    kelas_id: String(k.kelas_id),
                                    nama_kelas: k.nama_kelas || k.kelas_nama || `Kelas ${k.kelas_id}`
                                }));
                            }
                        }
                    } catch (e) {}
                    return null;
                }"""
            )

        if not classes_to_process:
            # Fallback DOM
            for _ in range(25):
                sels = init_page.locator("select")
                if await sels.count() >= 2:
                    break
                await asyncio.sleep(0.4)
            sels = init_page.locator("select")
            if await sels.count() >= 2:
                tingkat_opts = await sels.nth(0).evaluate(
                    "el => Array.from(el.options).map(o => ({v: o.value, t: o.text.trim()}))"
                )
                valid_tingkat = [o for o in tingkat_opts if o["v"]]
                classes_to_process = []
                for t_opt in valid_tingkat:
                    await sels.nth(0).select_option(value=t_opt["v"])
                    kelas_opts = []
                    for _ in range(25):
                        kelas_opts = await sels.nth(1).evaluate(
                            "el => Array.from(el.options).map(o => ({v: o.value, t: o.text.trim()}))"
                        )
                        if len([o for o in kelas_opts if o["v"]]) > 0:
                            break
                        await asyncio.sleep(0.2)
                    for k_opt in kelas_opts:
                        if k_opt["v"]:
                            classes_to_process.append({
                                "tingkat_id": str(t_opt["v"]),
                                "tingkat_nama": t_opt["t"],
                                "kelas_id": str(k_opt["v"]),
                                "nama_kelas": k_opt["t"],
                            })

        if not classes_to_process:
            await init_ctx.close()
            raise ValueError("Tidak dapat menemukan daftar kelas di halaman cetak rapor RDM.")

        total_classes = len(classes_to_process)

        # Filter out classes whose requested documents already exist (resume support)
        pending_items: List[Tuple[int, Dict[str, Any], List[str]]] = []
        for idx_c, cls_info in enumerate(classes_to_process, start=1):
            nama_kelas = cls_info.get("nama_kelas") or cls_info.get("kelas_nama") or f"Kelas_{cls_info['kelas_id']}"
            safe_cls = re.sub(r"[^A-Za-z0-9._-]+", "_", nama_kelas).strip("_")
            if skip_existing:
                missing_docs = [dt for dt in class_doc_types if not _is_doc_downloaded(dt, safe_cls)]
                if not missing_docs:
                    skipped_count += 1
                    classes_processed += 1
                    if on_progress:
                        on_progress(idx_c, total_classes, f"[{idx_c}/{total_classes}] [SKIP] Semua dokumen {nama_kelas} sudah ada.")
                    continue
            else:
                missing_docs = list(class_doc_types)
            pending_items.append((idx_c, cls_info, missing_docs))

        if not pending_items:
            await init_ctx.close()
            if on_progress:
                on_progress(total_classes, total_classes, f"Semua dokumen ({total_classes} kelas) sudah lengkap!")
            return {
                "output_dir": str(output_dir),
                "files": downloaded_files,
                "total_files": 0,
                "classes_processed": classes_processed,
                "skipped_classes": skipped_count,
                "cancelled": False,
            }

        worker_count = max(1, min(max_workers, len(pending_items)))
        if on_progress:
            on_progress(
                0,
                total_classes,
                f"Memulai pengunduhan {len(pending_items)} kelas ({skipped_count} dilewati) dengan {worker_count} worker paralel...",
            )

        queue: asyncio.Queue = asyncio.Queue()
        for item in pending_items:
            queue.put_nowait(item)

        async def _worker(worker_id: int, reuse_init: bool = False):
            nonlocal classes_processed
            ctx = init_ctx if reuse_init else None
            pg = init_page if reuse_init else None
            handled_since_reset = 0

            try:
                while not queue.empty():
                    if cancel_event and cancel_event.is_set():
                        raise asyncio.CancelledError("Download dibatalkan oleh pengguna.")

                    try:
                        idx_c, cls_info, missing_docs = queue.get_nowait()
                    except asyncio.QueueEmpty:
                        break

                    tingkat_id = str(cls_info["tingkat_id"])
                    kelas_id = str(cls_info["kelas_id"])
                    nama_kelas = cls_info.get("nama_kelas") or cls_info.get("kelas_nama") or f"Kelas_{kelas_id}"
                    safe_cls = re.sub(r"[^A-Za-z0-9._-]+", "_", nama_kelas).strip("_")

                    # Periodic context reset or session check to avoid memory bloat / expired session
                    need_new_ctx = (ctx is None) or (
                        reset_every_n_classes > 0 and handled_since_reset >= reset_every_n_classes
                    )
                    if not need_new_ctx and pg is not None:
                        try:
                            if "/login" in (pg.url or "").lower():
                                need_new_ctx = True
                        except Exception:
                            need_new_ctx = True

                    if need_new_ctx:
                        if ctx is not None:
                            try:
                                await ctx.close()
                            except Exception:
                                pass
                        if on_progress:
                            on_progress(idx_c, total_classes, f"[W{worker_id}] Membuka sesi baru RDM...")
                        ctx, pg, _ = await _open_cetakrapor_context(target_page)
                        handled_since_reset = 0

                    if on_progress:
                        on_progress(idx_c, total_classes, f"[{idx_c}/{total_classes}] Membuka {nama_kelas}...")

                    student_count = await _select_class_and_wait(
                        pg, idx_c, total_classes, tingkat_id, kelas_id, nama_kelas
                    )
                    if student_count < 0:
                        # Retry once with a fresh context in case session expired mid-select
                        try:
                            await ctx.close()
                        except Exception:
                            pass
                        ctx, pg, _ = await _open_cetakrapor_context(target_page)
                        handled_since_reset = 0
                        student_count = await _select_class_and_wait(
                            pg, idx_c, total_classes, tingkat_id, kelas_id, nama_kelas
                        )
                        if student_count < 0:
                            continue

                    if student_count == 0:
                        if on_progress:
                            on_progress(idx_c, total_classes, f"[{idx_c}/{total_classes}] Kelas {nama_kelas} kosong (0 siswa), dilewati.")
                        handled_since_reset += 1
                        classes_processed += 1
                        continue

                    await asyncio.sleep(0.6)

                    for doc_type in missing_docs:
                        if cancel_event and cancel_event.is_set():
                            raise asyncio.CancelledError("Download dibatalkan oleh pengguna.")

                        doc_label = DOC_NAMES.get(doc_type, doc_type.capitalize())
                        target_dir = _get_target_dir(doc_type, safe_cls)
                        target_dir.mkdir(parents=True, exist_ok=True)

                        if on_progress:
                            on_progress(idx_c, total_classes, f"[{idx_c}/{total_classes}] Menyiapkan {doc_label} {nama_kelas}...")

                        # A. Handle Template RDM (.xlsx)
                        if doc_type == "template_rdm":
                            try:
                                students = await pg.evaluate(
                                    """() => {
                                        const out = [];
                                        const rows = document.querySelectorAll('table.dataTable tbody tr, table tbody tr');
                                        for (const tr of rows) {
                                            const tds = Array.from(tr.querySelectorAll('td')).map(td => (td.innerText || '').trim());
                                            if (tds.length < 3) continue;
                                            let nisn = tds[1] || '';
                                            let nama = tds[2] || '';
                                            if (nisn || nama) {
                                                out.push({ nisn, nama });
                                            }
                                        }
                                        return out;
                                    }"""
                                )
                                if students:
                                    import openpyxl
                                    from openpyxl.styles import Font, PatternFill, Alignment

                                    wb = openpyxl.Workbook()
                                    ws = wb.active
                                    ws.title = safe_cls[:30]
                                    headers = ["Kelas", "NISN", "Nama", "TP_1", "TP_2", "TP_3", "SAS"]
                                    ws.append(headers)
                                    header_fill = PatternFill(start_color="1F4E78", end_color="1F4E78", fill_type="solid")
                                    header_font = Font(bold=True, color="FFFFFF")
                                    for col_idx in range(1, len(headers) + 1):
                                        c = ws.cell(row=1, column=col_idx)
                                        c.fill = header_fill
                                        c.font = header_font
                                        c.alignment = Alignment(horizontal="center", vertical="center")

                                    for r_i, st in enumerate(students, start=2):
                                        ws.append([nama_kelas, str(st.get("nisn") or ""), st.get("nama") or "", "", "", "", ""])
                                        ws.cell(row=r_i, column=2).number_format = "@"

                                    dest = target_dir / f"Template_{safe_cls}.xlsx"
                                    wb.save(dest)
                                    downloaded_files.append(str(dest))
                                    if on_progress:
                                        on_progress(idx_c, total_classes, f"[{idx_c}/{total_classes}] Tersimpan: {dest.name}")
                            except Exception as t_exc:
                                if on_progress:
                                    on_progress(idx_c, total_classes, f"Gagal membuat Template {nama_kelas}: {t_exc}")
                            continue

                        # A2. Handle Legger Detail Per Sub-Mapel (.xlsx via /cetak/data/nilai)
                        if doc_type == "legger_detail":
                            try:
                                students_list = await pg.evaluate(
                                    """async ([kid, tid]) => {
                                        const dsUrl = new URL('/proktor/siswa/datasiswa', window.location.origin).href;
                                        const dsResp = await fetch(dsUrl, {
                                            method: 'POST',
                                            headers: {
                                                'Content-Type': 'application/x-www-form-urlencoded; charset=UTF-8',
                                                'X-Requested-With': 'XMLHttpRequest'
                                            },
                                            body: `kelas_id=${encodeURIComponent(kid)}&tingkat_id=${encodeURIComponent(tid)}`,
                                            signal: AbortSignal.timeout(20000)
                                        });
                                        if (!dsResp.ok) throw new Error('Gagal membaca daftar siswa dari RDM');
                                        const dsJson = await dsResp.json();
                                        return Array.isArray(dsJson) ? dsJson : (dsJson.data || dsJson.siswa || []);
                                    }""",
                                    [kelas_id, tingkat_id],
                                )

                                mapel_list = []
                                mapel_aktif = []
                                meta = {}
                                st_rows = []
                                total_st = len(students_list or [])

                                for idx_s, st in enumerate(students_list or [], start=1):
                                    if cancel_event and cancel_event.is_set():
                                        raise asyncio.CancelledError("Download dibatalkan oleh pengguna.")
                                    sid = str(st.get("siswa_id") or st.get("id") or "")
                                    if not sid:
                                        continue
                                    st_name = st.get("siswa_nama") or st.get("nama") or sid
                                    if on_progress:
                                        on_progress(idx_c, total_classes, f"[{safe_cls}] Menarik nilai detail {idx_s}/{total_st}: {st_name}")

                                    n_res = None
                                    for _retry in range(2):
                                        try:
                                            n_res = await asyncio.wait_for(
                                                pg.evaluate(
                                                    """async ([kid, sid]) => {
                                                        const nilaiUrl = new URL('/cetak/data/nilai', window.location.origin).href;
                                                        const nResp = await fetch(nilaiUrl, {
                                                            method: 'POST',
                                                            headers: {
                                                                'Content-Type': 'application/json',
                                                                'X-Requested-With': 'XMLHttpRequest'
                                                            },
                                                            body: JSON.stringify({ kelas_id: String(kid), siswa_id: String(sid) }),
                                                            signal: AbortSignal.timeout(15000)
                                                        });
                                                        if (!nResp.ok) return null;
                                                        const nJson = await nResp.json();
                                                        return nJson && nJson.data ? nJson.data : null;
                                                    }""",
                                                    [kelas_id, sid],
                                                ),
                                                timeout=20.0,
                                            )
                                            break
                                        except Exception:
                                            await asyncio.sleep(0.5)
                                    if not n_res:
                                        continue
                                    if not mapel_list and isinstance(n_res.get("mapel"), list):
                                        mapel_list = n_res["mapel"]
                                    if not mapel_aktif and isinstance(n_res.get("mapel_aktif"), list):
                                        mapel_aktif = [str(x) for x in n_res["mapel_aktif"]]
                                    if not meta.get("lembaga") and isinstance(n_res.get("lembaga"), dict):
                                        ta = n_res.get("tahunajaran")
                                        sm = n_res.get("semester")
                                        meta = {
                                            "lembaga": n_res["lembaga"].get("nama") or "",
                                            "tahunajaran": (ta.get("tahunajaran_nama") or ta.get("nama") or "") if isinstance(ta, dict) else str(ta or ""),
                                            "semester": (sm.get("semester_nama") or sm.get("nama") or "") if isinstance(sm, dict) else str(sm or ""),
                                        }
                                    rapor_obj = n_res.get("rapor") or {}
                                    sem_key = str(n_res.get("semester_id") or "")
                                    sem_scores = rapor_obj.get(sem_key)
                                    if not isinstance(sem_scores, dict) and isinstance(rapor_obj, dict) and rapor_obj:
                                        sem_scores = next(iter(rapor_obj.values()), {})
                                    scores = {}
                                    if isinstance(sem_scores, dict):
                                        for mid, val in sem_scores.items():
                                            scores[str(mid)] = val.get("n", "") if isinstance(val, dict) else ""
                                    st_rows.append({
                                        "nis": st.get("siswa_nis") or st.get("nis") or "",
                                        "nisn": st.get("siswa_nisn") or st.get("nisn") or "",
                                        "nama": st_name,
                                        "jk": st.get("siswa_gender") or st.get("siswa_jk") or st.get("jk") or "",
                                        "scores": scores,
                                    })

                                detail_res = {"rows": st_rows, "mapel": mapel_list, "mapel_aktif": mapel_aktif, "meta": meta}
                                if st_rows:
                                    import openpyxl
                                    from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
                                    from openpyxl.utils import get_column_letter

                                    m_lookup = {str(m.get("mapel_id")): m for m in (detail_res.get("mapel") or [])}
                                    active_ids = [str(x) for x in (detail_res.get("mapel_aktif") or [])]
                                    if not active_ids:
                                        seen_ids = set()
                                        for r in st_rows:
                                            for k in (r.get("scores") or {}).keys():
                                                if k not in seen_ids:
                                                    seen_ids.add(k)
                                                    active_ids.append(k)

                                    mapel_cols = []
                                    for mid in active_ids:
                                        m_obj = m_lookup.get(mid, {})
                                        m_name = re.sub(r"\s+", " ", str(m_obj.get("mapel_nama") or mid)).strip()
                                        m_alias = re.sub(r"\s+", " ", str(m_obj.get("mapel_alias") or "")).strip()
                                        col_label = f"{m_name} ({m_alias})" if m_alias else m_name
                                        mapel_cols.append((mid, col_label))

                                    wb = openpyxl.Workbook()
                                    ws = wb.active
                                    ws.title = safe_cls[:30]

                                    meta = detail_res.get("meta") or {}
                                    ws.cell(row=1, column=1, value=f"LEGGER DETAIL PER SUB-MAPEL - {nama_kelas}").font = Font(bold=True, size=13)
                                    meta_parts = [p for p in [meta.get("lembaga"), meta.get("tahunajaran"), meta.get("semester")] if p]
                                    if meta_parts:
                                        ws.cell(row=2, column=1, value=" | ".join(meta_parts)).font = Font(italic=True, size=10)

                                    headers = ["No", "NIS", "NISN", "Nama", "JK"] + [lbl for _, lbl in mapel_cols] + ["Jumlah", "Rata-Rata"]
                                    header_row = 4

                                    header_fill = PatternFill(start_color="1F4E78", end_color="1F4E78", fill_type="solid")
                                    header_font = Font(bold=True, color="FFFFFF")
                                    thin_side = Side(style="thin", color="D0D7DE")
                                    cell_border = Border(left=thin_side, right=thin_side, top=thin_side, bottom=thin_side)

                                    for col_idx, h_text in enumerate(headers, start=1):
                                        c = ws.cell(row=header_row, column=col_idx, value=h_text)
                                        c.fill = header_fill
                                        c.font = header_font
                                        c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
                                        c.border = cell_border
                                    ws.row_dimensions[header_row].height = 30

                                    for idx_r, st in enumerate(st_rows, start=1):
                                        r_num = header_row + idx_r
                                        scores_dict = st.get("scores") or {}
                                        numeric_vals = []
                                        row_vals = [
                                            idx_r,
                                            str(st.get("nis") or ""),
                                            str(st.get("nisn") or ""),
                                            st.get("nama") or "",
                                            st.get("jk") or "",
                                        ]
                                        for mid, _ in mapel_cols:
                                            raw_v = scores_dict.get(mid, "")
                                            num_v = raw_v
                                            if isinstance(raw_v, str) and raw_v.strip():
                                                try:
                                                    f_v = float(raw_v.replace(",", "."))
                                                    num_v = int(f_v) if f_v.is_integer() else f_v
                                                    numeric_vals.append(f_v)
                                                except ValueError:
                                                    pass
                                            elif isinstance(raw_v, (int, float)):
                                                numeric_vals.append(float(raw_v))
                                            row_vals.append(num_v)

                                        total_v = round(sum(numeric_vals), 2) if numeric_vals else 0
                                        if isinstance(total_v, float) and total_v.is_integer():
                                            total_v = int(total_v)
                                        avg_v = round(sum(numeric_vals) / len(numeric_vals), 2) if numeric_vals else 0
                                        row_vals.extend([total_v, avg_v])

                                        ws.append(row_vals)
                                        ws.cell(row=r_num, column=2).number_format = "@"
                                        ws.cell(row=r_num, column=3).number_format = "@"
                                        for c_i in range(1, len(headers) + 1):
                                            cell = ws.cell(row=r_num, column=c_i)
                                            cell.border = cell_border
                                            if c_i in (1, 2, 3, 5) or c_i > 5:
                                                cell.alignment = Alignment(horizontal="center", vertical="center")

                                    ws.freeze_panes = "F5"
                                    for c_i in range(1, len(headers) + 1):
                                        col_letter = get_column_letter(c_i)
                                        if c_i == 1:
                                            ws.column_dimensions[col_letter].width = 5
                                        elif c_i in (2, 3):
                                            ws.column_dimensions[col_letter].width = 14
                                        elif c_i == 4:
                                            ws.column_dimensions[col_letter].width = 32
                                        elif c_i == 5:
                                            ws.column_dimensions[col_letter].width = 5
                                        else:
                                            ws.column_dimensions[col_letter].width = max(13, min(24, len(headers[c_i - 1]) + 2))

                                    dest = target_dir / f"Legger_Detail_{safe_cls}.xlsx"
                                    wb.save(dest)
                                    downloaded_files.append(str(dest))
                                    if on_progress:
                                        on_progress(idx_c, total_classes, f"[{idx_c}/{total_classes}] Tersimpan: {dest.name} ({len(st_rows)} siswa, {len(mapel_cols)} mapel)")
                                else:
                                    if on_progress:
                                        on_progress(idx_c, total_classes, f"[{idx_c}/{total_classes}] Tidak ada data nilai detail untuk {nama_kelas}.")
                            except Exception as ld_exc:
                                if on_progress:
                                    on_progress(idx_c, total_classes, f"Gagal membuat Legger Detail {nama_kelas}: {ld_exc}")
                            continue

                        # A3. Handle Biodata Siswa Lengkap dengan Kelas (.xlsx)
                        if doc_type == "biodata_siswa":
                            try:
                                tingkat_nama_cls = str(cls_info.get("tingkat_nama") or "").strip()
                                students_list = await pg.evaluate(
                                    """async ([kid, tid]) => {
                                        const dsUrl = new URL('/proktor/siswa/datasiswa', window.location.origin).href;
                                        const dsResp = await fetch(dsUrl, {
                                            method: 'POST',
                                            headers: {
                                                'Content-Type': 'application/x-www-form-urlencoded; charset=UTF-8',
                                                'X-Requested-With': 'XMLHttpRequest'
                                            },
                                            body: `kelas_id=${encodeURIComponent(kid)}&tingkat_id=${encodeURIComponent(tid)}`,
                                            signal: AbortSignal.timeout(20000)
                                        });
                                        if (!dsResp.ok) throw new Error('Gagal membaca daftar siswa dari RDM');
                                        const dsJson = await dsResp.json();
                                        return Array.isArray(dsJson) ? dsJson : (dsJson.data || dsJson.siswa || []);
                                    }""",
                                    [kelas_id, tingkat_id],
                                )

                                detail_keys = {
                                    "siswa_tempat", "tempat_lahir", "tmp_lahir",
                                    "siswa_alamat", "alamat", "ayah_nama", "nama_ayah",
                                    "ibu_nama", "nama_ibu", "siswa_nik", "nik",
                                }
                                sample_st = students_list[0] if students_list else {}
                                has_inline_detail = any(
                                    str(sample_st.get(k) or "").strip() not in ("", "None", "null")
                                    for k in detail_keys
                                )

                                cls_biodata_rows: List[Dict[str, str]] = []
                                total_st = len(students_list or [])
                                ident_endpoint: Optional[str] = None

                                for idx_s, st in enumerate(students_list or [], start=1):
                                    if cancel_event and cancel_event.is_set():
                                        raise asyncio.CancelledError("Download dibatalkan oleh pengguna.")

                                    ident_data = None
                                    if not has_inline_detail:
                                        sid = str(st.get("siswa_id") or st.get("id") or "")
                                        if sid:
                                            st_name = st.get("siswa_nama") or st.get("nama") or sid
                                            if on_progress:
                                                on_progress(
                                                    idx_c,
                                                    total_classes,
                                                    f"[{safe_cls}] Mengambil biodata {idx_s}/{total_st}: {st_name}",
                                                )
                                            endpoints = [ident_endpoint] if ident_endpoint else ["/cetak/data/identitas", "/cetak/data/rapor"]
                                            for _retry in range(2):
                                                try:
                                                    res_probe = await asyncio.wait_for(
                                                        pg.evaluate(
                                                            """async ([kid, sid, eps]) => {
                                                                for (const ep of eps) {
                                                                    try {
                                                                        const u = new URL(ep, window.location.origin).href;
                                                                        const r = await fetch(u, {
                                                                            method: 'POST',
                                                                            headers: {
                                                                                'Content-Type': 'application/json',
                                                                                'X-Requested-With': 'XMLHttpRequest'
                                                                            },
                                                                            body: JSON.stringify({ kelas_id: String(kid), siswa_id: String(sid) }),
                                                                            signal: AbortSignal.timeout(15000)
                                                                        });
                                                                        if (r.ok) {
                                                                            const j = await r.json();
                                                                            const d = j && (j.data || j);
                                                                            if (d && typeof d === 'object') {
                                                                                return { ep, data: d };
                                                                            }
                                                                        }
                                                                    } catch (e) {}
                                                                }
                                                                return null;
                                                            }""",
                                                            [kelas_id, sid, endpoints],
                                                        ),
                                                        timeout=20.0,
                                                    )
                                                    if res_probe and isinstance(res_probe, dict):
                                                        ident_endpoint = res_probe.get("ep") or ident_endpoint
                                                        ident_data = res_probe.get("data")
                                                    break
                                                except Exception:
                                                    await asyncio.sleep(0.4)

                                    row_obj = _extract_student_biodata_row(
                                        st,
                                        tingkat_nama=tingkat_nama_cls,
                                        nama_kelas=nama_kelas,
                                        ident_data=ident_data,
                                    )
                                    cls_biodata_rows.append(row_obj)

                                if cls_biodata_rows:
                                    dest = target_dir / f"Biodata_Siswa_{safe_cls}.xlsx"
                                    _write_biodata_excel(cls_biodata_rows, dest, sheet_title=safe_cls)
                                    downloaded_files.append(str(dest))
                                    async with biodata_lock:
                                        all_biodata_rows.extend(cls_biodata_rows)
                                    if on_progress:
                                        on_progress(
                                            idx_c,
                                            total_classes,
                                            f"[{idx_c}/{total_classes}] Tersimpan: {dest.name} ({len(cls_biodata_rows)} siswa)",
                                        )
                                else:
                                    if on_progress:
                                        on_progress(
                                            idx_c,
                                            total_classes,
                                            f"[{idx_c}/{total_classes}] Tidak ada data biodata siswa untuk {nama_kelas}.",
                                        )
                            except Exception as bd_exc:
                                if on_progress:
                                    on_progress(idx_c, total_classes, f"Gagal membuat Biodata Siswa {nama_kelas}: {bd_exc}")
                            continue

                        # B. Handle Legger Excel (.xlsx)
                        if doc_type == "legger_excel":
                            try:
                                legger_href = await pg.evaluate(
                                    """(kid) => {
                                        const a = document.querySelector(`a[href*="leggerexcel/${kid}"], a[href*="leggerexcel"]`);
                                        return a ? a.getAttribute('href') : null;
                                    }""",
                                    kelas_id,
                                )
                                if not legger_href:
                                    legger_href = f"cetak/rapor/leggerexcel/{kelas_id}"

                                async with pg.expect_download(timeout=35000) as dl_info:
                                    await pg.evaluate(
                                        """(h) => {
                                            let a = document.querySelector(`a[href="${h}"]`);
                                            if (a) { a.click(); return; }
                                            a = document.createElement('a');
                                            a.href = h;
                                            document.body.appendChild(a);
                                            a.click();
                                            a.remove();
                                        }""",
                                        legger_href,
                                    )
                                dl = await dl_info.value
                                dest = target_dir / f"Legger_{safe_cls}.xlsx"
                                await dl.save_as(str(dest))
                                downloaded_files.append(str(dest))
                                if on_progress:
                                    on_progress(idx_c, total_classes, f"[{idx_c}/{total_classes}] Tersimpan: {dest.name}")
                            except Exception as l_exc:
                                if on_progress:
                                    on_progress(idx_c, total_classes, f"Gagal download Legger Excel {nama_kelas}: {l_exc}")
                            continue

                        # C. Handle PDF Documents (Rapor, Nilai, Sampul, Identitas, Legger PDF)
                        click_res = await pg.evaluate(
                            """(dtype) => {
                                const header = document.querySelector('.card-header');
                                if (!header) return { success: false, err: "Header tidak ditemukan" };
                                const buttons = Array.from(document.querySelectorAll('.card-header button, .card-header a, .dropdown-menu button, .dropdown-menu a'));
                                let target = null;
                                for (const b of buttons) {
                                    const txt = (b.innerText || b.textContent || '').trim().toLowerCase();
                                    const href = (b.getAttribute('href') || '').toLowerCase();
                                    if (dtype === "rapor" && (txt.includes('semua rapor') || txt === 'rapor')) { target = b; break; }
                                    if (dtype === "nilai" && (txt.includes('semua nilai') || txt === 'nilai')) { target = b; break; }
                                    if (dtype === "sampul" && txt.includes('sampul')) { target = b; break; }
                                    if (dtype === "identitas" && txt.includes('identitas')) { target = b; break; }
                                    if (dtype === "legger_pdf" && (txt.includes('legger pdf') || href.includes('cetakleggerrapor'))) { target = b; break; }
                                }
                                if (target) {
                                    target.click();
                                    return { success: true };
                                }
                                return { success: false, not_found: true };
                            }""",
                            doc_type,
                        )

                        if not click_res.get("success"):
                            if on_progress:
                                on_progress(idx_c, total_classes, f"Dokumen {doc_label} tidak tersedia untuk kelas {nama_kelas}, dilewati.")
                            continue

                        modal_detected = False
                        loop = asyncio.get_running_loop()
                        start_ts = loop.time()
                        last_progress_ts = start_ts
                        last_p_info = ""
                        stall_timeout = 120.0
                        max_total_timeout = 900.0

                        while True:
                            if cancel_event and cancel_event.is_set():
                                raise asyncio.CancelledError("Download dibatalkan oleh pengguna.")

                            now_ts = loop.time()
                            if (now_ts - start_ts) > max_total_timeout or (now_ts - last_progress_ts) > stall_timeout:
                                break

                            p_info = await pg.evaluate(
                                """() => {
                                    const p = document.getElementById('rdmProgres');
                                    if (!p || getComputedStyle(p).display === 'none') return null;
                                    const j = (p.querySelector('.judul') || {}).textContent || '';
                                    const n = (p.querySelector('.nama') || {}).textContent || '';
                                    const r = (p.querySelector('.rincian') || {}).textContent || '';
                                    return `${j} ${r} ${n}`.trim();
                                }"""
                            )
                            if p_info:
                                if p_info != last_p_info:
                                    last_p_info = p_info
                                    last_progress_ts = now_ts
                                if on_progress:
                                    on_progress(idx_c, total_classes, f"[{safe_cls}] {p_info}")

                            modal_state = await pg.evaluate(
                                """() => {
                                    const p = document.querySelector('.swal2-popup.swal2-show, .swal2-modal');
                                    if (!p) return null;
                                    const title = (p.querySelector('.swal2-title') || {}).textContent || '';
                                    const isError = p.classList.contains('swal2-error') || title.toLowerCase().includes('gagal') || title.toLowerCase().includes('error');

                                    const unduhBtns = Array.from(p.querySelectorAll('button[data-unduh]'));
                                    const unduhCount = unduhBtns.length;

                                    const cancelBtn = p.querySelector('.swal2-cancel');
                                    const cancelText = cancelBtn ? (cancelBtn.textContent || '').trim().toLowerCase() : '';
                                    const hasSingleUnduh = cancelText.includes('unduh') || title.toLowerCase().includes('pdf siap');

                                    const confirmBtn = p.querySelector('.swal2-confirm');
                                    const confirmText = confirmBtn ? (confirmBtn.textContent || '').trim().toLowerCase() : '';
                                    const hasServerDownload = confirmText.includes('download');

                                    return { title, isError, unduhCount, hasSingleUnduh, hasServerDownload };
                                }"""
                            )

                            if modal_state:
                                modal_detected = True

                                if modal_state.get("isError"):
                                    err_msg = modal_state.get("title") or "Error tidak diketahui"
                                    if on_progress:
                                        on_progress(idx_c, total_classes, f"[{safe_cls}] Error RDM: {err_msg}")
                                    await pg.keyboard.press("Escape")
                                    await asyncio.sleep(0.5)
                                    break

                                # Multi-part PDF (>25 students)
                                if modal_state.get("unduhCount", 0) > 0:
                                    p_count = modal_state["unduhCount"]
                                    if on_progress:
                                        on_progress(idx_c, total_classes, f"[{safe_cls}] PDF {doc_label} siap ({p_count} bagian). Mengunduh...")
                                    for p_i in range(p_count):
                                        if cancel_event and cancel_event.is_set():
                                            raise asyncio.CancelledError("Download dibatalkan oleh pengguna.")
                                        part_sel = f'button[data-unduh="{p_i}"]'
                                        async with pg.expect_download(timeout=45000) as dl_info:
                                            await pg.click(part_sel)
                                        dl = await dl_info.value
                                        dest = target_dir / f"{doc_label}_{safe_cls}_part{p_i + 1}.pdf"
                                        await dl.save_as(str(dest))
                                        downloaded_files.append(str(dest))
                                        if on_progress:
                                            on_progress(idx_c, total_classes, f"[{safe_cls}] Tersimpan: {dest.name}")
                                        await asyncio.sleep(0.4)

                                    await pg.evaluate("""() => {
                                        const btn = document.querySelector('.swal2-confirm');
                                        if (btn) btn.click();
                                    }""")
                                    await asyncio.sleep(0.5)
                                    break

                                # Single PDF file
                                elif modal_state.get("hasSingleUnduh"):
                                    if on_progress:
                                        on_progress(idx_c, total_classes, f"[{safe_cls}] PDF {doc_label} siap. Mengunduh...")
                                    async with pg.expect_download(timeout=45000) as dl_info:
                                        await pg.evaluate(
                                            """() => {
                                                const btn = document.querySelector('.swal2-cancel');
                                                if (btn) btn.click();
                                                else {
                                                    const b = Array.from(document.querySelectorAll('button')).find(x => (x.innerText || '').toLowerCase().includes('unduh'));
                                                    if (b) b.click();
                                                }
                                            }"""
                                        )
                                    dl = await dl_info.value
                                    dest = target_dir / f"{doc_label}_{safe_cls}.pdf"
                                    await dl.save_as(str(dest))
                                    downloaded_files.append(str(dest))
                                    if on_progress:
                                        on_progress(idx_c, total_classes, f"[{safe_cls}] Tersimpan: {dest.name}")
                                    await asyncio.sleep(0.5)
                                    break

                                # Server-side fallback download
                                elif modal_state.get("hasServerDownload"):
                                    if on_progress:
                                        on_progress(idx_c, total_classes, f"[{safe_cls}] Mengunduh {doc_label} dari server...")
                                    async with pg.expect_download(timeout=45000) as dl_info:
                                        await pg.click(".swal2-confirm")
                                    dl = await dl_info.value
                                    dest = target_dir / f"{doc_label}_{safe_cls}.pdf"
                                    await dl.save_as(str(dest))
                                    downloaded_files.append(str(dest))
                                    if on_progress:
                                        on_progress(idx_c, total_classes, f"[{safe_cls}] Tersimpan: {dest.name}")
                                    await asyncio.sleep(0.5)
                                    break

                            await asyncio.sleep(0.5)

                        if not modal_detected:
                            if on_progress:
                                on_progress(idx_c, total_classes, f"[{safe_cls}] Timeout menunggu PDF {doc_label}. Mereset halaman...")
                            try:
                                await pg.reload(wait_until="domcontentloaded", timeout=25000)
                                await asyncio.sleep(1.0)
                                await _select_class_and_wait(pg, idx_c, total_classes, tingkat_id, kelas_id, nama_kelas)
                                await asyncio.sleep(0.5)
                            except Exception:
                                pass

                    handled_since_reset += 1
                    classes_processed += 1
            finally:
                if ctx is not None:
                    try:
                        await ctx.close()
                    except Exception:
                        pass

        worker_tasks = [
            asyncio.create_task(_worker(w_idx + 1, reuse_init=(w_idx == 0)))
            for w_idx in range(worker_count)
        ]
        try:
            await asyncio.gather(*worker_tasks)
        except BaseException:
            for t in worker_tasks:
                if not t.done():
                    t.cancel()
            await asyncio.gather(*worker_tasks, return_exceptions=True)
            raise

        if "biodata_siswa" in doc_types and all_biodata_rows:
            all_biodata_rows.sort(
                key=lambda r: (
                    (r.get("tingkat") or "").lower(),
                    (r.get("kelas") or "").lower(),
                    (r.get("nama") or "").lower(),
                )
            )
            combined_dir = output_dir if folder_structure == "class" else (output_dir / "Biodata_Siswa")
            combined_dest = combined_dir / "Biodata_Siswa_Lengkap.xlsx"
            _write_biodata_excel(all_biodata_rows, combined_dest, sheet_title="Biodata Siswa")
            downloaded_files.append(str(combined_dest))
            if on_progress:
                on_progress(
                    total_classes,
                    total_classes,
                    f"Tersimpan file gabungan: {combined_dest.name} ({len(all_biodata_rows)} siswa)",
                )

        return {
            "output_dir": str(output_dir),
            "files": downloaded_files,
            "total_files": len(downloaded_files),
            "classes_processed": classes_processed,
            "skipped_classes": skipped_count,
            "cancelled": False,
        }
    except asyncio.CancelledError:
        return {
            "output_dir": str(output_dir),
            "files": downloaded_files,
            "total_files": len(downloaded_files),
            "classes_processed": classes_processed,
            "cancelled": True,
        }
    finally:
        if browser:
            await browser.close()
        await pw.stop()


def _clean_id(val: Any) -> str:
    """Normalize NISN/numeric IDs from Excel (strip trailing .0)."""
    s = str(val).strip()
    if s.endswith(".0") and s[:-2].isdigit():
        return s[:-2]
    return s


def _clean_score(val: Any) -> str:
    """Normalize numeric score from Excel (e.g. 85.0 -> 85)."""
    s = str(val).strip()
    if s.endswith(".0"):
        try:
            return str(int(float(s)))
        except ValueError:
            pass
    return s


class RDMGuruMultiFiller(RDMFormFiller):
    """Multi-class automation for RDM Guru: Sumatif (TP/LM) + SAS across multiple classes."""

    @staticmethod
    def _norm_kelas(name: str) -> str:
        return re.sub(r"[\s._-]+", "", name).lower()

    @staticmethod
    def _norm_mapel(name: str) -> str:
        s = re.sub(r"\s+", " ", (name or "")).strip().lower()
        return re.sub(r"[^a-z0-9]+", "", s)

    @staticmethod
    def _strip_mapel_prefix(name: str) -> str:
        """Strip RDM subject code prefix such as 'SB-Seni dan Budaya' -> 'Seni dan Budaya'."""
        s = re.sub(r"\s+", " ", (name or "")).strip()
        if "-" in s:
            prefix, rest = s.split("-", 1)
            if 1 <= len(prefix.strip()) <= 6 and rest.strip():
                return rest.strip()
        return s

    async def discover_classes(self) -> List[Dict[str, str]]:
        """Read class links and parent subject (mapel) from RDM guru sidebar after login."""
        current_url = self.page.url or ""
        if "/apps/" in current_url:
            base_root = current_url.split("/apps/")[0].rstrip("/")
        else:
            base_root = RDM_URL.rstrip("/")

        raw_links = await self.page.evaluate(
            """() => {
                const results = [];
                const links = document.querySelectorAll('a[href*="/apps/guru/kelas/"]');
                for (const a of links) {
                    const text = (a.innerText || '').trim();
                    const href = a.getAttribute('href') || '';
                    let mapel = '';
                    const dd = a.closest('.c-sidebar-nav-dropdown, li.nav-item.nav-dropdown');
                    if (dd) {
                        const toggle = dd.querySelector(':scope > a.c-sidebar-nav-dropdown-toggle, :scope > a.nav-dropdown-toggle, :scope > a');
                        if (toggle) {
                            mapel = (toggle.innerText || toggle.textContent || '').trim();
                        }
                    }
                    results.push({ text, href, mapel });
                }
                return results;
            }"""
        )
        entries: List[Dict[str, str]] = []
        seen_urls = set()
        for item in raw_links or []:
            href = item.get("href") or ""
            text = (item.get("text") or "").strip()
            mapel = re.sub(r"\s+", " ", (item.get("mapel") or "")).strip()
            if not text or "/kelas//" in href:
                continue
            if not href.startswith("http"):
                href = f"{base_root}/{href.lstrip('/')}"
            m_kelas = re.search(r"(.*/apps/guru/kelas/[^/?#]+)", href)
            base_kelas = m_kelas.group(1) if m_kelas else href.rstrip("/").rsplit("/", 1)[0]
            if base_kelas in seen_urls:
                continue
            seen_urls.add(base_kelas)
            entries.append({
                "kelas": text,
                "norm_kelas": self._norm_kelas(text),
                "mapel": mapel,
                "norm_mapel": self._norm_mapel(mapel),
                "norm_mapel_clean": self._norm_mapel(self._strip_mapel_prefix(mapel)),
                "base_url": base_kelas,
            })
        return entries

    def _resolve_class_url(
        self, class_entries: List[Dict[str, str]], kelas_name: str, mapel_name: str = ""
    ) -> tuple:
        """Resolve base_url for a (kelas, mapel) pair, returning (base_url, error_msg)."""
        nk = self._norm_kelas(kelas_name)
        matches = [e for e in class_entries if e["norm_kelas"] == nk]
        if not matches:
            return None, f"Kelas '{kelas_name}' tidak ditemukan di sidebar RDM."

        if not mapel_name:
            if len(matches) == 1:
                return matches[0]["base_url"], None
            avail = ", ".join(m["mapel"] or m["base_url"] for m in matches)
            return None, (
                f"Kelas '{kelas_name}' ditemukan di lebih dari 1 mapel ({avail}). "
                "Isi kolom 'Mapel' agar tidak salah input."
            )

        nm = self._norm_mapel(mapel_name)
        nm_clean = self._norm_mapel(self._strip_mapel_prefix(mapel_name))

        exact = [
            e for e in matches
            if e["norm_mapel"] == nm or e["norm_mapel_clean"] == nm_clean or e["norm_mapel_clean"] == nm
        ]
        if len(exact) == 1:
            return exact[0]["base_url"], None

        fuzzy = [
            e for e in matches
            if nm_clean and (nm_clean in e["norm_mapel"] or e["norm_mapel_clean"] in nm_clean)
        ]
        if len(fuzzy) == 1:
            return fuzzy[0]["base_url"], None

        avail = ", ".join(m["mapel"] or "-" for m in matches)
        return None, f"Mapel '{mapel_name}' untuk kelas '{kelas_name}' tidak ditemukan di sidebar RDM (tersedia: {avail})."

    def _group_rows(self) -> Dict[tuple, Dict[str, Any]]:
        """Group Excel/CSV rows by (Kelas, Mapel) -> Sumatif (per TP/LM) and SAS."""
        grouped: Dict[tuple, Dict[str, Any]] = {}
        for row in self.data:
            kelas = resolve_field_value(row, "kelas")
            nisn = resolve_field_value(row, "nisn")
            if not kelas or not nisn:
                continue
            kelas_str = str(kelas).strip()
            mapel_val = resolve_field_value(row, "mapel")
            mapel_str = str(mapel_val).strip() if mapel_val else ""
            nisn_str = _clean_id(nisn)
            entry = grouped.setdefault((kelas_str, mapel_str), {"sumatif": {}, "sas": []})

            tp_ke = str(_clean_score(resolve_field_value(row, "tp_lm_ke") or "1"))
            kktp = str(_clean_score(resolve_field_value(row, "kktp") or "70"))
            materi = str(resolve_field_value(row, "materi") or "Capaian Pembelajaran").strip()

            # Check long format: Jenis + Nilai
            jenis = resolve_field_value(row, "jenis")
            nilai_single = resolve_field_value(row, "nilai") or resolve_field_value(row, "nilai_angka")
            if jenis and nilai_single is not None and str(nilai_single).strip() != "":
                j_low = str(jenis).strip().lower()
                score = _clean_score(nilai_single)
                if "sas" in j_low:
                    entry["sas"].append((nisn_str, score))
                else:
                    grp = entry["sumatif"].setdefault(
                        tp_ke, {"kktp": kktp, "materi": materi, "scores": []}
                    )
                    grp["scores"].append((nisn_str, score))
                continue

            # Wide format: Sumatif column(s) and/or SAS column (with optional Materi N / KKTP N)
            materi_per_tp: Dict[str, str] = {}
            kktp_per_tp: Dict[str, str] = {}
            for col_key, col_val in row.items():
                if col_key is None or col_val is None or str(col_val).strip() == "":
                    continue
                ck = str(col_key).strip().lower()
                if ck.startswith("materi"):
                    suffix = re.sub(r"[^0-9]", "", ck)
                    if suffix:
                        materi_per_tp[suffix] = str(col_val).strip()
                elif ck.startswith("kktp"):
                    suffix = re.sub(r"[^0-9]", "", ck)
                    if suffix:
                        kktp_per_tp[suffix] = str(_clean_score(col_val))

            for col_key, col_val in row.items():
                if col_key is None or col_val is None or str(col_val).strip() == "":
                    continue
                ck = str(col_key).strip().lower()
                if ck.startswith("sumatif"):
                    suffix = re.sub(r"[^0-9]", "", ck)
                    tp_num = suffix if suffix else tp_ke
                    tp_kktp = kktp_per_tp.get(tp_num, kktp)
                    tp_materi = materi_per_tp.get(tp_num, materi)
                    grp = entry["sumatif"].setdefault(
                        tp_num, {"kktp": tp_kktp, "materi": tp_materi, "scores": []}
                    )
                    if tp_num in materi_per_tp and grp["materi"] == "Capaian Pembelajaran":
                        grp["materi"] = materi_per_tp[tp_num]
                    if tp_num in kktp_per_tp and grp["kktp"] == "70":
                        grp["kktp"] = kktp_per_tp[tp_num]
                    grp["scores"].append((nisn_str, _clean_score(col_val)))
                elif ck in ("sas", "nilai_sas", "asas"):
                    entry["sas"].append((nisn_str, _clean_score(col_val)))

        return grouped

    def _build_fallback_names(self) -> Dict[str, str]:
        """Build mapping NISN -> Nama Siswa from all data rows for fallback search."""
        fallback = {}
        for row in self.data:
            nisn = resolve_field_value(row, "nisn")
            nama = resolve_field_value(row, "nama") or resolve_field_value(row, "nama_siswa")
            if nisn and nama:
                nisn_clean = _clean_id(nisn)
                nama_clean = str(nama).strip()
                if nisn_clean and nama_clean:
                    fallback[nisn_clean] = nama_clean
        print(f"[INFO] Fallback nama tersedia untuk {len(fallback)} NISN")
        return fallback

    async def _fill_table_scores(
        self, scope_selector: str, input_selector: str, scores: List[tuple], label: str,
        kelas_name: str = "", mapel_name: str = ""
    ) -> int:
        """
        Filter table by NISN via DataTables Search, fill scores.
        Fallback: search by Nama if NISN not found.
        Track missing NISN for report.
        """
        search_loc = self.page.locator(f'{scope_selector} input[type="search"]')
        has_search = await search_loc.count() > 0

        filled = 0
        for nisn, score in scores:
            await self._check_pause_stop()
            # === TRY 1: Search by NISN (primary) ===
            found = False
            if has_search:
                await search_loc.first.fill(nisn)
                await search_loc.first.dispatch_event("keyup")
                await asyncio.sleep(0.3)  # wait for DataTables filter

            loc = self.page.locator(f'{scope_selector} tr:has-text("{nisn}") {input_selector}')
            if await loc.count() > 0:
                await loc.first.fill(score)
                filled += 1
                found = True

            # === TRY 2: Fallback search by Nama (if NISN not found) ===
            if not found and hasattr(self, 'fallback_names') and nisn in self.fallback_names:
                nama = self.fallback_names[nisn]
                print(f"  ↳ NISN {nisn} tidak ketemu, coba cari via Nama: {nama}")

                if has_search:
                    await search_loc.first.fill(nama)
                    await search_loc.first.dispatch_event("keyup")
                    await asyncio.sleep(0.3)

                loc_nama = self.page.locator(f'{scope_selector} tr:has-text("{nama}") {input_selector}')
                if await loc_nama.count() > 0:
                    await loc_nama.first.fill(score)
                    filled += 1
                    found = True
                    print(f"  ✓ Berhasil isi via Nama: {nama} (NISN: {nisn})")
                else:
                    print(f"  ⚠ Nama '{nama}' juga tidak ditemukan di tabel {label}")

            # === TRACK MISSING ===
            if not found:
                self.missing_nisn.append({
                    "nisn": nisn,
                    "nama": self.fallback_names.get(nisn, ""),
                    "kelas": kelas_name,
                    "mapel": mapel_name,
                    "label": label,
                    "score": score,
                })
                print(f"  ❌ NISN {nisn} TIDAK DITEMUKAN di {label} (Kelas: {kelas_name}, Mapel: {mapel_name})")

        # Clear search
        if has_search:
            await search_loc.first.fill("")
            await search_loc.first.dispatch_event("keyup")

        return filled

    async def _fill_sumatif_tp(self, base_url: str, tp_ke: str, meta: Dict[str, Any],
                                kelas_name: str = "", mapel_name: str = ""):
        """Open Sumatif page, click Tambah, fill TP/LM modal, and save."""
        sumatif_url = f"{base_url}/sumatif"
        print(f"[INFO] Membuka Sumatif (TP/LM {tp_ke}): {sumatif_url}")
        await self.page.goto(sumatif_url, wait_until="domcontentloaded", timeout=60000)
        await self.page.wait_for_selector('button:has-text("Tambah")', state="visible", timeout=20000)

        await self.page.click('button:has-text("Tambah")')
        await self.page.wait_for_selector(".modal.show", state="visible", timeout=10000)

        await self.page.fill('.modal.show input[placeholder="Contoh:1"]', tp_ke)
        await self.page.fill('.modal.show input[placeholder="Contoh:65"]', meta.get("kktp") or "70")
        materi_text = (meta.get("materi") or "").strip() or "Capaian Pembelajaran"
        await self.page.fill(".modal.show textarea", materi_text)

        filled = await self._fill_table_scores(
            ".modal.show", 'input.form-control[placeholder="00"]', meta["scores"], "Sumatif",
            kelas_name, mapel_name
        )

        print(f"[INFO] Terisi {filled}/{len(meta['scores'])} nilai Sumatif TP/LM {tp_ke}. Menyimpan...")
        await self.page.click('.modal.show button[type="submit"]')
        await self.page.wait_for_load_state("domcontentloaded")
        await asyncio.sleep(1.5)

    async def _fill_sas(self, base_url: str, scores: List[tuple],
                         kelas_name: str = "", mapel_name: str = ""):
        """Open SAS page, fill student scores by NISN, and save."""
        sas_url = f"{base_url}/sas"
        print(f"[INFO] Membuka SAS: {sas_url}")
        await self.page.goto(sas_url, wait_until="domcontentloaded", timeout=60000)
        await self.page.wait_for_selector(".c-body table tbody tr input.form-control", state="visible", timeout=20000)

        filled = await self._fill_table_scores(
            ".c-body", "input.form-control", scores, "SAS",
            kelas_name, mapel_name
        )

        print(f"[INFO] Terisi {filled}/{len(scores)} nilai SAS. Menyimpan...")
        await self.page.click('.c-body button[type="submit"]:has-text("Simpan")')
        await self.page.wait_for_load_state("domcontentloaded")
        await asyncio.sleep(2.5)

    async def _kirim_nilai(self, base_url: str, mapel_name: str = "") -> bool:
        """
        Klik tombol 'Kirim' di halaman Penilaian.
        URL: {base_url}/penilaian (contoh: http://localhost:8000/apps/guru/kelas/[ID_kelas_encrypted]/penilaian)
        """
        # URL halaman penilaian (tempat tombol Kirim berada)
        penilaian_url = f"{base_url.rstrip('/')}/penilaian"

        print(f"[INFO] Membuka halaman Penilaian untuk Kirim Nilai: {penilaian_url}")
        await self.page.goto(penilaian_url, wait_until="networkidle", timeout=60000)
        try:
            await self.page.wait_for_selector(
                '.c-body button.btn-success:has-text("Kirim"), .c-body button.btn-danger:has-text("Batal Kirim")',
                state="visible",
                timeout=15000,
            )
        except Exception:
            pass

        # Cek apakah nilai sudah berstatus Terkirim (tombol Batal Kirim aktif)
        batal_loc = self.page.locator('button.btn-danger:has-text("Batal Kirim")')
        if await batal_loc.count() > 0 and await batal_loc.first.is_visible():
            print(f"[INFO] Nilai di {penilaian_url} sudah berstatus Terkirim (Batal Kirim aktif).")
            return True

        # Cari tombol Kirim (hindari mencocokkan tombol 'Batal Kirim')
        kirim_selectors = [
            'button.btn-success:has-text("Kirim")',
            'button.btn-primary:has-text("Kirim")',
            'button:has-text("Kirim Nilai")',
            'button:has-text("Kirim")',
            'a.btn-success:has-text("Kirim")',
            'a:has-text("Kirim")',
            '[onclick*="kirimNilai"]',
            '[ng-click*="kirimNilai"]',
        ]

        kirim_btn = None
        for sel in kirim_selectors:
            loc = self.page.locator(sel)
            cnt = await loc.count()
            for idx in range(cnt):
                cand = loc.nth(idx)
                if not await cand.is_visible():
                    continue
                txt = (await cand.inner_text()).strip().lower()
                if "batal" in txt:
                    continue
                kirim_btn = cand
                print(f"[INFO] Ditemukan tombol Kirim: {sel}")
                break
            if kirim_btn:
                break

        if not kirim_btn:
            print(f"[WARNING] Tombol 'Kirim' tidak ditemukan di {penilaian_url}. Mencoba via API langsung...")
            # Fallback ke API lama (pengetahuan/keterampilan) untuk kompatibilitas
            mapel_lower = (mapel_name or "").lower()
            is_keterampilan = any(k in mapel_lower for k in [
                "keterampilan", "praktek", "unjuk kerja", "portofolio", "proyek", "kesenian", "olahraga", "pkwu"
            ])
            nilai_page = "keterampilan" if is_keterampilan else "pengetahuan"
            return await self._kirim_nilai_via_api(base_url, nilai_page)

        try:
            await kirim_btn.click()
            await asyncio.sleep(1)

            # Handle SweetAlert confirmation (RDM pakai Swal.fire)
            try:
                # Tunggu SweetAlert muncul
                await self.page.wait_for_selector('.swal2-popup', state="visible", timeout=5000)

                # Klik tombol "Ya" / "Kirim" di SweetAlert
                confirm_btn = self.page.locator('.swal2-popup button.swal2-confirm, .swal2-popup button:has-text("Ya"), .swal2-popup button:has-text("Kirim")')
                if await confirm_btn.count() > 0:
                    await confirm_btn.first.click()
                    print("[INFO] Konfirmasi Kirim Nilai diklik")
                else:
                    # Fallback: tekan Enter
                    await self.page.keyboard.press("Enter")

            except Exception:
                # Tidak ada SweetAlert, mungkin langsung proses
                pass

            # Tunggu proses selesai (tombol berubah jadi Batal Kirim atau SweetAlert/alert muncul)
            try:
                await self.page.wait_for_selector(
                    '.c-body button.btn-danger:has-text("Batal Kirim"), .swal2-success, .swal2-error, .alert-success, .alert-danger',
                    state="visible",
                    timeout=15000,
                )
                batal_after = self.page.locator('.c-body button.btn-danger:has-text("Batal Kirim")')
                success_loc = self.page.locator('.swal2-success, .alert-success')
                if (await batal_after.count() > 0 and await batal_after.first.is_visible()) or (
                    await success_loc.count() > 0 and await success_loc.first.is_visible()
                ):
                    print("[SUCCESS] Nilai berhasil dikirim!")
                    return True
                else:
                    error_loc = self.page.locator('.swal2-error, .alert-danger')
                    if await error_loc.count() > 0:
                        err_text = await error_loc.first.inner_text()
                        print(f"[ERROR] Gagal kirim nilai: {err_text}")
                    return False
            except Exception:
                print("[WARNING] Timeout menunggu hasil kirim nilai")
                return False

        except Exception as e:
            print(f"[ERROR] Gagal klik tombol Kirim: {e}")
            return False

    async def _kirim_nilai_via_api(self, base_url: str, nilai_page: str) -> bool:
        """Fallback: kirim nilai via API langsung (POST ke endpoint kirimnilai)."""
        try:
            # Ambil data siswa dari tabel untuk dikirim
            # Kita perlu scrape NISN dan nilai rapor dari tabel
            print("[INFO] Mencoba kirim nilai via API...")

            # Navigate ke halaman nilai untuk scrape data
            await self.page.goto(f"{base_url}/{nilai_page}", wait_until="domcontentloaded", timeout=60000)
            await asyncio.sleep(1)

            # Scrape data siswa dari DataTable
            siswa_data = await self.page.evaluate("""() => {
                const rows = document.querySelectorAll('.c-body table tbody tr');
                const data = [];
                rows.forEach(row => {
                    const nisn = row.querySelector('td:nth-child(2)')?.innerText?.trim() ||
                               row.querySelector('[data-nisn]')?.getAttribute('data-nisn') || '';
                    const rapor = row.querySelector('input[name*="rapor"]')?.value ||
                                  row.querySelector('td:nth-last-child(2)')?.innerText?.trim() || '';
                    const predikat = row.querySelector('select[name*="predikat"]')?.value ||
                                     row.querySelector('td:nth-last-child(1)')?.innerText?.trim() || '';
                    if (nisn && rapor) {
                        data.push({ siswa_id: nisn, rapor: rapor, predikat: predikat, desc: '' });
                    }
                });
                return data;
            }""")

            if not siswa_data:
                print("[WARNING] Tidak ada data siswa untuk dikirim")
                return False

            # Kirim via API
            endpoint = f"guru/{nilai_page}/kirimnilai"
            result = await self.page.evaluate(f"""async () => {{
                const response = await fetch('{base_url.split('/apps/')[0]}/{endpoint}', {{
                    method: 'POST',
                    headers: {{
                        'Content-Type': 'application/json',
                        'X-Requested-With': 'XMLHttpRequest'
                    }},
                    body: JSON.stringify({{
                        selectKelas: '{base_url.split('/').pop()}',
                        kirimnilai: {json.dumps(siswa_data)}
                    }})
                }});
                return await response.json();
            }}""")

            if result.get("success"):
                print("[SUCCESS] Nilai berhasil dikirim via API!")
                return True
            else:
                print(f"[ERROR] Gagal kirim nilai via API: {result.get('message', 'Unknown error')}")
                return False

        except Exception as e:
            print(f"[ERROR] Gagal kirim nilai via API: {e}")
            return False

    async def _set_bobot(
        self,
        base_url: str,
        jam_perminggu: str,
        bobot_sumatif: str,
        bobot_sas: str,
        kelas_name: str = "",
        mapel_name: str = "",
    ):
        """Open /bobot page for the class, fill Jam Perminggu, Sumatif, and SAS weights, and save."""
        bobot_url = f"{base_url.rstrip('/')}/bobot"
        label = f"{kelas_name} ({mapel_name})" if mapel_name else kelas_name
        print(
            f"[INFO] Mengatur Bobot {label}: Jam/Minggu={jam_perminggu}, "
            f"Sumatif={bobot_sumatif}, SAS={bobot_sas} ({bobot_url})"
        )
        await self.page.goto(bobot_url, wait_until="domcontentloaded", timeout=60000)
        await self.page.wait_for_selector(".c-body input", state="visible", timeout=20000)
        await self._check_pause_stop()

        async def _fill_bobot_input(label_keywords: List[str], fallback_idx: int, value: str):
            loc = None
            for kw in label_keywords:
                cand = self.page.locator(
                    f'.c-body input[name*="{kw}" i]:not([type="hidden"]), '
                    f'.c-body .form-group:has-text("{kw}") input:not([type="hidden"]), '
                    f'.c-body .row:has-text("{kw}") input:not([type="hidden"])'
                )
                if await cand.count() == 1:
                    loc = cand.first
                    break
            if loc is None:
                all_inputs = self.page.locator('.c-body input:not([type="hidden"])')
                if await all_inputs.count() > fallback_idx:
                    loc = all_inputs.nth(fallback_idx)
            if loc is None:
                raise RuntimeError(f"Input '{label_keywords[0]}' tidak ditemukan di halaman Bobot.")
            await loc.fill(str(value))
            await loc.dispatch_event("input")
            await loc.dispatch_event("change")
            await loc.dispatch_event("keyup")

        await _fill_bobot_input(["jam", "Jumlah Jam"], 0, jam_perminggu)
        await _fill_bobot_input(["sumatif", "Sumatif"], 1, bobot_sumatif)
        await _fill_bobot_input(["sas", "SAS"], 2, bobot_sas)

        simpan_btn = self.page.locator(
            '.c-body button[type="submit"]:has-text("Simpan"), .c-body button:has-text("Simpan")'
        )
        if await simpan_btn.count() == 0:
            raise RuntimeError("Tombol 'Simpan' tidak ditemukan di halaman Bobot.")
        await simpan_btn.first.click()
        await self.page.wait_for_load_state("domcontentloaded")
        await self._sleep_with_check(1.5)
        print(f"[INFO] ✓ Bobot tersimpan untuk {label}.")

    async def run(
        self,
        keep_open: bool = False,
        delay: float = 2.0,
        delay_class: float = 3.0,
        pause_each_class: bool = False,
        pause_on_error: bool = False,
        set_bobot: bool = False,
        jam_perminggu: str = "2",
        bobot_sumatif: str = "7",
        bobot_sas: str = "3",
        nilai_mode: str = "",
    ):
        """Run multi-class Sumatif & SAS automation with jeda/pause support."""
        self.start_time = time.perf_counter()
        self.keep_open = keep_open
        # Jeda settings
        self.delay = delay
        self.delay_class = delay_class
        self.pause_each_class = pause_each_class
        self.pause_on_error = pause_on_error
        self.set_bobot = set_bobot
        self.jam_perminggu = str(jam_perminggu).strip() or "2"
        self.bobot_sumatif = str(bobot_sumatif).strip() or "7"
        self.bobot_sas = str(bobot_sas).strip() or "0"
        mode_norm = (nilai_mode or getattr(self.form_def, "nilai_mode", "") or "all").strip().lower()
        run_sumatif = mode_norm in ("all", "sumatif", "semua")
        run_sas = mode_norm in ("all", "sas", "asas", "semua")
        mode_label = (
            "Sumatif Saja"
            if (run_sumatif and not run_sas)
            else "SAS / ASAS Saja"
            if (run_sas and not run_sumatif)
            else "Semua (Sumatif & SAS)"
        )

        # Track missing NISN: list of dict {nisn, nama, kelas, mapel, label_type}
        self.missing_nisn = []
        # Build fallback map: nisn -> nama siswa (dari data Excel)
        self.fallback_names = self._build_fallback_names()
        print(f"🚀 RDM Multi-Kelas Nilai Filler - {self.form_def.description}")
        print(f"   Records: {len(self.data)}")
        print(f"   Headless: {HEADLESS}")
        print(f"   Keep browser open: {keep_open}")
        print(f"   ⏱️  Delay operasi: {delay}s | Delay kelas: {delay_class}s"
              f"{' | Pause tiap kelas: ON' if pause_each_class else ''}"
              f"{' | Pause error: ON' if pause_on_error else ''}")
        print(f"   Mode Nilai: {mode_label}")
        if self.set_bobot:
            print(
                f"   ⚖️  Atur Bobot: ON (Jam/Minggu={self.jam_perminggu}, "
                f"Sumatif={self.bobot_sumatif}, SAS={self.bobot_sas})"
            )

        await self.login()
        classes = await self.discover_classes()
        print(f"[INFO] Ditemukan {len(classes)} kelas di sidebar RDM.")

        grouped = self._group_rows()
        if not grouped:
            print("[WARNING] Tidak ada baris valid (butuh kolom 'Kelas' dan 'NISN').")
            return

        processed_classes: List[Dict[str, str]] = []
        for idx, ((kelas_name, mapel_name), payload) in enumerate(grouped.items()):
            await self._check_pause_stop()
            label = f"{kelas_name} | Mapel: {mapel_name}" if mapel_name else kelas_name
            print(f"\n{'='*60}")
            print(f"📚 Memproses Kelas: {label} ({idx+1}/{len(grouped)})")
            print(f"{'='*60}")
            base_url, err_msg = self._resolve_class_url(classes, kelas_name, mapel_name)
            if not base_url:
                print(f"[ERROR] {err_msg}")
                self.failed_count += 1
                self.errors.append(err_msg)
                if self.pause_on_error:
                    await self._pause("Error resolve URL, tekan Enter untuk lanjut...")
                continue

            try:
                class_ok = False
                if self.set_bobot:
                    await self._check_pause_stop()
                    await self._set_bobot(
                        base_url,
                        self.jam_perminggu,
                        self.bobot_sumatif,
                        self.bobot_sas,
                        kelas_name,
                        mapel_name,
                    )
                    await self._jeda_operasi()

                if run_sumatif:
                    for tp_ke, meta in payload["sumatif"].items():
                        await self._check_pause_stop()
                        await self._fill_sumatif_tp(base_url, tp_ke, meta, kelas_name, mapel_name)
                        self.success_count += 1
                        class_ok = True
                        await self._jeda_operasi()

                if run_sas and payload["sas"]:
                    await self._check_pause_stop()
                    await self._fill_sas(base_url, payload["sas"], kelas_name, mapel_name)
                    self.success_count += 1
                    class_ok = True
                    await self._jeda_operasi()

                if not class_ok:
                    print(f"[INFO] Tidak ada nilai yang sesuai mode '{mode_label}' untuk {label}, dilewati.")

                if class_ok:
                    processed_classes.append({
                        "kelas": kelas_name,
                        "mapel": mapel_name,
                        "label": label,
                        "base_url": base_url,
                    })
            except Exception as exc:
                self.failed_count += 1
                self.errors.append(f"Kelas {label}: {exc}")
                print(f"[ERROR] Gagal memproses kelas {label}: {exc}")
                if self.pause_on_error:
                    await self._pause(f"Error: {exc}, tekan Enter untuk lanjut...")

            # === JEDA ANTAR KELAS ===
            if idx < len(grouped) - 1:  # Not the last class
                await self._jeda_kelas(label)

        # === KONFIRMASI KIRIM NILAI SETELAH SEMUA KELAS MASUK ===
        if processed_classes:
            should_kirim = False
            if self.on_confirm_kirim:
                try:
                    res = self.on_confirm_kirim(processed_classes)
                    if asyncio.iscoroutine(res):
                        res = await res
                    should_kirim = bool(res)
                except Exception as exc:
                    print(f"[WARNING] Konfirmasi kirim error: {exc}")
            elif sys.stdin and sys.stdin.isatty():
                ans = input("\nSemua nilai sudah masuk. Kirim nilai sekarang ke RDM? (y/N): ").strip().lower()
                should_kirim = ans in ("y", "ya", "yes")

            if should_kirim:
                print(f"\n{'='*60}")
                print("📤 Mengirim Nilai ke RDM...")
                print(f"{'='*60}")
                for item in processed_classes:
                    print(f"[INFO] Mengirim nilai untuk {item['label']}...")
                    try:
                        kirim_ok = await self._kirim_nilai(item["base_url"], item["mapel"])
                        if kirim_ok:
                            print(f"[SUCCESS] Nilai {item['label']} berhasil dikirim!")
                        else:
                            print(f"[WARNING] Gagal kirim nilai {item['label']} (mungkin butuh dicek manual)")
                            if self.pause_on_error:
                                await self._pause("Gagal kirim nilai, tekan Enter untuk lanjut...")
                    except Exception as exc:
                        self.failed_count += 1
                        self.errors.append(f"Kirim {item['label']}: {exc}")
                        print(f"[ERROR] Gagal kirim nilai {item['label']}: {exc}")
            else:
                print("[INFO] Pengiriman nilai dilewati oleh user (nilai tersimpan sebagai draf).")

            # === PAUSE MANUAL TIAP KELAS ===
            if self.pause_each_class:
                await self._pause(f"Selesai {label}. Tekan Enter untuk lanjut ke kelas berikutnya...")

        self.elapsed_seconds = (
            time.perf_counter() - self.start_time if self.start_time is not None else None
        )
        self.print_summary()

    async def _jeda_operasi(self):
        """Jeda antar operasi (sumatif, sas, kirim)."""
        if self.delay > 0:
            print(f"  ⏳ Jeda {self.delay}s...")
            await self._sleep_with_check(self.delay)

    async def _jeda_kelas(self, current_label: str):
        """Jeda antar kelas."""
        if self.delay_class > 0:
            print(f"  ⏳ Jeda antar kelas {self.delay_class}s (selesai: {current_label})...")
            await self._sleep_with_check(self.delay_class)

    async def _pause(self, message: str = "Tekan Enter untuk lanjut..."):
        """Pause manual - tunggu input user."""
        print(f"\n  ⏸️  {message}")
        # Use asyncio to not block event loop
        loop = asyncio.get_event_loop()
        await loop.run_in_executor(None, input, "  > ")
        print(f"  ▶️  Lanjut...")

    def print_summary(self):
        """Override: Print summary + Missing NISN Report + Save CSV."""
        # Call parent summary first
        super().print_summary()

        # === MISSING NISN REPORT ===
        if hasattr(self, 'missing_nisn') and self.missing_nisn:
            print(f"\n{'='*60}")
            print(f"⚠️  NISN TIDAK DITEMUKAN: {len(self.missing_nisn)}")
            print(f"{'='*60}")

            # Group by kelas+mapel for readability
            from collections import defaultdict
            grouped_missing = defaultdict(list)
            for m in self.missing_nisn:
                key = f"{m['kelas']} | {m['mapel']} ({m['label']})"
                grouped_missing[key].append(m)

            for group_key, items in grouped_missing.items():
                print(f"\n📚 {group_key} ({len(items)} siswa):")
                for m in items:
                    nama = f" ({m['nama']})" if m['nama'] else ""
                    print(f"  - NISN: {m['nisn']}{nama}  [Score: {m['score']}]")

            # Save to CSV
            self._save_missing_nisn_csv()

            print(f"{'='*60}")
        elif hasattr(self, 'missing_nisn'):
            print(f"\n✅ Semua NISN ditemukan di sistem!")

    def _save_missing_nisn_csv(self):
        """Save missing NISN report to CSV file."""
        import csv
        from datetime import datetime

        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        filename = f"missing_nisn_{timestamp}.csv"

        try:
            with open(filename, 'w', newline='', encoding='utf-8') as f:
                writer = csv.writer(f)
                writer.writerow(["NISN", "Nama Siswa", "Kelas", "Mapel", "Tipe Nilai", "Nilai", "Timestamp"])
                for m in self.missing_nisn:
                    writer.writerow([
                        m['nisn'],
                        m['nama'],
                        m['kelas'],
                        m['mapel'],
                        m['label'],
                        m['score'],
                        datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                    ])
            print(f"📄 Laporan missing NISN disimpan: {filename}")
        except Exception as e:
            print(f"[WARNING] Gagal simpan CSV missing NISN: {e}")


class RDMWalasFiller(RDMFormFiller):
    """Automation for RDM Wali Kelas pages (Absen Siswa & Catatan Wali Kelas)."""

    def _resolve_walas_url(self) -> str:
        """Build target /apps/guru/walas/... URL using the active logged-in host."""
        current_url = self.page.url or ""
        base_root = (
            current_url.split("/apps/")[0].rstrip("/")
            if "/apps/" in current_url
            else RDM_URL.rstrip("/")
        )
        form_url = self.form_def.url or ""
        if "/apps/" in form_url:
            path = "/apps/" + form_url.split("/apps/", 1)[1].lstrip("/")
        else:
            path = "/apps/guru/walas/absen"
        return f"{base_root}{path}"

    async def run(self, keep_open: bool = False):
        """Fill Wali Kelas Absen or Catatan table by NISN and submit."""
        self.start_time = time.perf_counter()
        self.keep_open = keep_open
        print(f"🚀 RDM Wali Kelas Filler - {self.form_def.description}")
        print(f"   Records: {len(self.data)}")
        print(f"   Headless: {HEADLESS}")
        print(f"   Keep browser open: {keep_open}")

        await self.login()
        target_url = self._resolve_walas_url()
        print(f"[INFO] Membuka halaman Wali Kelas: {target_url}")
        await self.page.goto(target_url, wait_until="networkidle", timeout=60000)
        await self.page.wait_for_selector(".c-body table", state="visible", timeout=20000)

        # Wait briefly if DataTables AJAX is still populating rows
        try:
            await self.page.wait_for_selector(
                ".c-body table tbody tr:not(:has(.dataTables_empty))",
                timeout=4000,
            )
        except Exception:
            pass

        empty_loc = self.page.locator(".c-body table tbody .dataTables_empty")
        if await empty_loc.count() > 0 and await empty_loc.first.is_visible():
            msg = "Tabel Wali Kelas masih kosong (belum ada data siswa di halaman RDM ini)."
            print(f"[WARNING] {msg}")
            self.errors.append(msg)
            self.elapsed_seconds = time.perf_counter() - self.start_time
            self.print_summary()
            return

        search_loc = self.page.locator('.c-body input[type="search"]')
        has_search = await search_loc.count() > 0
        is_catatan = "catatan" in self.form_def.name.lower() or "catatan" in target_url.lower()

        for i, row in enumerate(self.data, start=1):
            await self._check_pause_stop()
            nisn_raw = resolve_field_value(row, "nisn")
            nama_raw = resolve_field_value(row, "nama") or resolve_field_value(row, "nama_siswa")
            lookup = _clean_id(nisn_raw) if nisn_raw else (str(nama_raw).strip() if nama_raw else "")
            if not lookup:
                continue

            try:
                if has_search:
                    await search_loc.first.fill(lookup)
                    await search_loc.first.dispatch_event("keyup")

                tr_loc = self.page.locator(f'.c-body table tbody tr:has-text("{lookup}")')
                if await tr_loc.count() == 0:
                    raise ValueError(f"Siswa '{lookup}' tidak ditemukan di tabel Wali Kelas.")

                if is_catatan:
                    catatan_val = resolve_field_value(row, "catatan")
                    if catatan_val is None or str(catatan_val).strip() == "":
                        continue
                    field_loc = tr_loc.first.locator("textarea, input.form-control, input[type='text']")
                    await field_loc.first.fill(str(catatan_val).strip())
                else:
                    sakit_val = resolve_field_value(row, "sakit")
                    ijin_val = resolve_field_value(row, "ijin")
                    alpa_val = resolve_field_value(row, "alpa")
                    num_inputs = tr_loc.first.locator("input[type='number'], input.form-control")
                    for idx, val in enumerate((sakit_val, ijin_val, alpa_val)):
                        if val is not None and str(val).strip() != "" and await num_inputs.count() > idx:
                            await num_inputs.nth(idx).fill(_clean_score(val))

                self.success_count += 1
                print(f"  ✓ [{i}/{len(self.data)}] Terisi untuk {lookup}")
            except Exception as exc:
                self.failed_count += 1
                self.errors.append(f"Row {i} ({lookup}): {exc}")
                print(f"  ✗ [{i}/{len(self.data)}] Gagal ({lookup}): {exc}")

        if has_search:
            await search_loc.first.fill("")
            await search_loc.first.dispatch_event("keyup")

        if self.success_count > 0:
            await self._check_pause_stop()
            submit_sel = self.form_def.buttons.get(
                "submit", '.c-body button[type="submit"]:has-text("Simpan")'
            )
            print("[INFO] Menyimpan data Wali Kelas...")
            await self.page.click(submit_sel)
            await self.page.wait_for_load_state("domcontentloaded")
            await asyncio.sleep(2.0)

        self.elapsed_seconds = time.perf_counter() - self.start_time
        self.print_summary()


def get_filler_class(form_def: FormDefinition):
    """Select the appropriate filler class based on form definition mode."""
    mode = getattr(form_def, "mode", "standard")
    if mode == "guru_multi":
        return RDMGuruMultiFiller
    if mode == "walas":
        return RDMWalasFiller
    return RDMFormFiller


def list_forms():
    """List available form definitions"""
    forms_dir = Path("forms")
    if not forms_dir.exists():
        print("No forms directory found")
        return
    
    print("\n📋 Available Forms:")
    print("-" * 60)
    for f in sorted(forms_dir.glob("*.json")):
        with open(f, 'r', encoding='utf-8') as fp:
            data = json.load(fp)
        print(f"  {data['name']:15} - {data['description']}")
        print(f"  {'':15}   URL: {data['url']}")
        print(f"  {'':15}   Fields: {len(data['fields'])}")
        print()


def list_data_files():
    """List available data files"""
    data_dir = Path("data")
    if not data_dir.exists():
        print("No data directory found")
        return
    
    print("\n📁 Available Data Files:")
    print("-" * 60)
    for f in sorted(data_dir.glob("*.csv")) + sorted(data_dir.glob("*.xlsx")):
        print(f"  {f.name}")


async def main():
    parser = argparse.ArgumentParser(
        description=f"RDM Universal Form Filler v{__version__} — {__copyright__}"
    )
    parser.add_argument("form", nargs="?", help="Form name (siswa, nilai, guru, absensi)")
    parser.add_argument("data", nargs="?", help="Data file (csv/xlsx) in data/ folder")
    parser.add_argument("--list-forms", action="store_true", help="List available forms")
    parser.add_argument("--list-data", action="store_true", help="List available data files")
    parser.add_argument("--dry-run", action="store_true", help="Validate only, don't submit")
    parser.add_argument("--keep-open", action="store_true", help="Keep browser open after completion")
    parser.add_argument("--version", action="version", version=f"RDM Universal Form Filler v{__version__} — {__copyright__}")
    # === JEDA/PAUSE FEATURES ===
    parser.add_argument("--delay", type=float, default=2.0, help="Delay antar operasi (detik), default: 2.0")
    parser.add_argument("--delay-class", type=float, default=3.0, help="Delay antar kelas (detik), default: 3.0")
    parser.add_argument("--pause-each-class", action="store_true", help="Jeda manual (tekan Enter) setelah setiap kelas")
    parser.add_argument("--pause-on-error", action="store_true", help="Jeda manual saat error terjadi")

    args = parser.parse_args()
    
    if args.list_forms:
        list_forms()
        return
    
    if args.list_data:
        list_data_files()
        return
    
    if not args.form or not args.data:
        parser.print_help()
        print("\nExamples:")
        print("  python main.py siswa siswa.csv")
        print("  python main.py nilai nilai.csv")
        print("  python main.py guru guru.csv")
        print("  python main.py absensi absensi.csv")
        print("  python main.py --list-forms")
        print("  python main.py --list-data")
        return
    
    # Load form definition
    form_file = Path("forms") / f"{args.form}.json"
    if not form_file.exists():
        print(f"[ERROR] Form definition not found: {form_file}")
        print("Run with --list-forms to see available forms")
        sys.exit(1)
    
    with open(form_file, 'r', encoding='utf-8') as f:
        form_def = FormDefinition(json.load(f))
    
    # Load data
    data_file = Path("data") / args.data
    if not data_file.exists():
        print(f"[ERROR] Data file not found: {data_file}")
        print("Run with --list-data to see available data files")
        sys.exit(1)
    
    data = DataLoader.load(data_file)
    print(f"[INFO] Loaded {len(data)} records from {data_file}")
    
    # Validate required fields
    required = form_def.get_required_fields()
    missing_count = 0
    for i, row in enumerate(data):
        # Normalize row keys to lowercase for case-insensitive matching
        row_lower = {}
        for k, v in row.items():
            if k is not None:
                row_lower[k.lower()] = v if v is not None else ''
        
        for req in required:
            req_lower = req.lower()
            # Check using lowercase keys for case-insensitive matching
            if req_lower not in row_lower:
                print(f"[WARNING] Row {i+1}: Missing required field '{req}'")
                missing_count += 1
            elif row_lower[req_lower] == '':
                print(f"[WARNING] Row {i+1}: Required field '{req}' is empty")
                missing_count += 1
    
    if missing_count > 0:
        print(f"[WARNING] Total {missing_count} missing required fields")
        if not args.dry_run:
            confirm = input("Continue anyway? (y/N): ")
            if confirm.lower() != 'y':
                print("Aborted.")
                return
    
    if args.dry_run:
        print("[DRY RUN] Validation complete. No data submitted.")
        return
    
    # Run automation
    filler_cls = get_filler_class(form_def)
    async with filler_cls(form_def, data) as filler:
        # Pass delay/pause args to run() if it's RDMGuruMultiFiller
        if filler_cls.__name__ == "RDMGuruMultiFiller":
            await filler.run(
                keep_open=args.keep_open,
                delay=args.delay,
                delay_class=args.delay_class,
                pause_each_class=args.pause_each_class,
                pause_on_error=args.pause_on_error,
            )
        else:
            await filler.run(keep_open=args.keep_open)


if __name__ == "__main__":
    asyncio.run(main())