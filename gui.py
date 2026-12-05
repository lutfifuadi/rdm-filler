#!/usr/bin/env python3
"""
RDM Universal Form Filler - Modern CustomTkinter GUI
Antarmuka grafis modern & ramah pengguna untuk menjalankan otomatisasi RDM tanpa terminal.
"""

import asyncio
import ctypes
import json
import queue
import sys
import threading
import time
import tkinter as tk
import tkinter.font as tkfont
from pathlib import Path
from tkinter import filedialog, messagebox
from typing import Any, Dict, List, Optional, Tuple

import customtkinter as ctk
from dotenv import dotenv_values, set_key

import main as rdm_main

if getattr(sys, "frozen", False):
    BASE_DIR = Path(sys.executable).resolve().parent
else:
    BASE_DIR = Path(__file__).resolve().parent

FORMS_DIR = BASE_DIR / "forms"
DATA_DIR = BASE_DIR / "data"
ENV_FILE = BASE_DIR / ".env"

ctk.set_appearance_mode("Dark")
ctk.set_default_color_theme("blue")


class QueueWriter:
    """Redirect stdout/stderr safely into a thread-safe queue for CustomTkinter."""

    def __init__(self, log_queue: queue.Queue, tag: str = "INFO"):
        self.log_queue = log_queue
        self.tag = tag
        self._buffer = ""

    def write(self, text: str):
        if not text:
            return
        self._buffer += text
        while "\n" in self._buffer:
            line, self._buffer = self._buffer.split("\n", 1)
            self.log_queue.put(("log", line, self.tag))

    def flush(self):
        if self._buffer:
            self.log_queue.put(("log", self._buffer, self.tag))
            self._buffer = ""


class RDMGuiApp(ctk.CTk):
    """Modern CustomTkinter GUI application for RDM Universal Form Filler."""

    def __init__(self):
        super().__init__()

        self.title(f"RDM Auto Filler v{rdm_main.__version__} — Otomatisasi Formulir")
        self.geometry("980x700")
        self.minsize(860, 620)
        self._center_window()
        self.after(50, self._ensure_centered)  # Re-center after window mapped
        self._init_fonts()

        self.log_queue: queue.Queue = queue.Queue()
        self.worker_thread: Optional[threading.Thread] = None
        self.is_running = False
        self.keep_open_stop_event: Optional[threading.Event] = None

        self.forms_map: Dict[str, Dict[str, Any]] = {}
        self.form_display_to_key: Dict[str, str] = {}

        # State variables
        self.selected_form_var = tk.StringVar()
        self.form_info_var = tk.StringVar(value="Pilih jenis formulir terlebih dahulu.")
        self.data_file_var = tk.StringVar()

        self.keep_open_var = tk.BooleanVar(value=True)
        self.headless_var = tk.BooleanVar(value=rdm_main.HEADLESS)
        self.slow_mo_var = tk.IntVar(value=int(rdm_main.SLOW_MO))
        self.slow_mo_label_var = tk.StringVar(value=f"{int(rdm_main.SLOW_MO)} ms")
        self.browser_choice_var = tk.StringVar(value=rdm_main.BROWSER_CHANNEL or "auto")
        self.dark_mode_var = tk.BooleanVar(value=True)
        self.status_var = tk.StringVar(value="Siap digunakan.")
        self.page_title_var = tk.StringVar(value="Otomatisasi Formulir")
        self.user_badge_var = tk.StringVar(value="👤 Akun: Belum Login")
        self.teacher_subjects_var = tk.StringVar(value="")
        self.walas_var = tk.StringVar(value="")
        self.timer_var = tk.StringVar(value="⏱ 00:00")
        self.run_started_at: Optional[float] = None
        self.timer_active = False

        # Settings (.env) state
        self.env_rdm_url = tk.StringVar()
        self.env_login_url = tk.StringVar()
        self.env_username = tk.StringVar()
        self.env_password = tk.StringVar()
        self.show_password_var = tk.BooleanVar(value=False)
        self.prevent_sleep_var = tk.BooleanVar(value=True)

        self._build_layout()
        self._apply_prevent_sleep(self.prevent_sleep_var.get())
        self._load_forms()
        self._load_env_settings()
        self._show_page("run")

        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self.after(100, self._poll_queue)

    def _init_fonts(self):
        """Select Windows 11 Fluent fonts with clean Windows 10 fallbacks."""
        installed = set(tkfont.families())

        def pick(*candidates: str) -> str:
            for name in candidates:
                if name in installed:
                    return name
            return candidates[-1]

        display_family = pick("Segoe UI Variable Display", "Segoe UI")
        body_family = pick("Segoe UI Variable Text", "Segoe UI")
        small_family = pick("Segoe UI Variable Small", "Segoe UI")
        mono_family = pick("Cascadia Mono", "Consolas")

        self.font_title = ctk.CTkFont(family=display_family, size=20, weight="bold")
        self.font_h1 = ctk.CTkFont(family=display_family, size=16, weight="bold")
        self.font_h2 = ctk.CTkFont(family=display_family, size=14, weight="bold")
        self.font_body = ctk.CTkFont(family=body_family, size=13)
        self.font_body_bold = ctk.CTkFont(family=body_family, size=13, weight="bold")
        self.font_small = ctk.CTkFont(family=small_family, size=11)
        self.font_mono = ctk.CTkFont(family=mono_family, size=12)

    def _center_window(self):
        """Center the window on screen."""
        self.update_idletasks()
        # Use the geometry we set (980x700) since winfo_width/height may not be ready yet
        width = 980
        height = 700
        x = (self.winfo_screenwidth() // 2) - (width // 2)
        y = (self.winfo_screenheight() // 2) - (height // 2)
        self.geometry(f"{width}x{height}+{x}+{y}")

    def _ensure_centered(self):
        """Re-center after window is fully mapped (handles multi-monitor/taskbar edge cases)."""
        self.update_idletasks()
        width = 980
        height = 700
        x = (self.winfo_screenwidth() // 2) - (width // 2)
        y = (self.winfo_screenheight() // 2) - (height // 2)
        current_geo = self.geometry()
        if f"+{x}+{y}" not in current_geo:
            self.geometry(f"{width}x{height}+{x}+{y}")

    def _build_layout(self):
        self.grid_columnconfigure(1, weight=1)
        self.grid_rowconfigure(1, weight=1)

        # --- Left Sidebar ---
        self.sidebar = ctk.CTkFrame(self, width=210, corner_radius=0)
        self.sidebar.grid(row=0, column=0, rowspan=3, sticky="nsew")
        self.sidebar.grid_rowconfigure(5, weight=1)  # Push switches to bottom

        ctk.CTkLabel(
            self.sidebar,
            text="RDM Auto Filler",
            font=self.font_title,
        ).grid(row=0, column=0, padx=20, pady=(24, 2), sticky="w")

        ctk.CTkLabel(
            self.sidebar,
            text="Asisten Input Data RDM",
            font=self.font_small,
            text_color=("gray40", "gray65"),
        ).grid(row=1, column=0, padx=20, pady=(0, 22), sticky="w")

        self.nav_buttons: Dict[str, ctk.CTkButton] = {}
        nav_items = [
            ("run", "▶  Otomatisasi"),
            ("settings", "⚙  Pengaturan Akun"),
            ("guide", "ℹ  Panduan Singkat"),
        ]
        for idx, (key, label) in enumerate(nav_items, start=2):
            btn = ctk.CTkButton(
                self.sidebar,
                text=label,
                height=38,
                corner_radius=8,
                anchor="w",
                font=self.font_body_bold,
                command=lambda k=key: self._show_page(k),
            )
            btn.grid(row=idx, column=0, padx=16, pady=6, sticky="ew")
            self.nav_buttons[key] = btn

        # Prevent Sleep & Appearance switches at bottom of sidebar
        self.prevent_sleep_switch = ctk.CTkSwitch(
            self.sidebar,
            text="Prevent Sleep",
            font=self.font_body,
            variable=self.prevent_sleep_var,
            command=self._toggle_prevent_sleep,
        )
        self.prevent_sleep_switch.grid(row=5, column=0, padx=20, pady=(10, 4), sticky="sw")

        self.dark_switch = ctk.CTkSwitch(
            self.sidebar,
            text="Dark Mode",
            font=self.font_body,
            variable=self.dark_mode_var,
            command=self._toggle_appearance,
        )
        self.dark_switch.grid(row=6, column=0, padx=20, pady=(6, 22), sticky="sw")

        # --- Top Header Bar (User Info & Live Timer) ---
        self.top_header = ctk.CTkFrame(self, height=52, corner_radius=0, fg_color=("gray90", "gray14"))
        self.top_header.grid(row=0, column=1, sticky="ew")
        self.top_header.grid_columnconfigure(0, weight=1)

        ctk.CTkLabel(
            self.top_header,
            textvariable=self.page_title_var,
            font=self.font_h1,
            anchor="w",
        ).grid(row=0, column=0, padx=20, pady=12, sticky="w")

        header_right = ctk.CTkFrame(self.top_header, fg_color="transparent")
        header_right.grid(row=0, column=1, padx=18, pady=8, sticky="e")

        self.timer_badge = ctk.CTkLabel(
            header_right,
            textvariable=self.timer_var,
            font=self.font_mono,
            corner_radius=8,
            fg_color=("gray82", "gray22"),
            padx=12,
            pady=5,
        )
        self.timer_badge.pack(side="left", padx=(0, 8))

        self.user_badge = ctk.CTkLabel(
            header_right,
            textvariable=self.user_badge_var,
            font=self.font_body_bold,
            corner_radius=8,
            fg_color=("gray82", "gray22"),
            text_color=("gray25", "gray80"),
            padx=12,
            pady=5,
        )
        self.user_badge.pack(side="left")

        self.subjects_badge = ctk.CTkLabel(
            header_right,
            textvariable=self.teacher_subjects_var,
            font=self.font_small,
            corner_radius=8,
            fg_color=("#1f6e43", "#1e5631"),
            text_color="white",
            padx=10,
            pady=5,
        )
        self.subjects_badge.pack(side="left", padx=(8, 0))
        self.subjects_badge.pack_forget()  # Hidden by default

        self.walas_badge = ctk.CTkLabel(
            header_right,
            textvariable=self.walas_var,
            font=self.font_small,
            corner_radius=8,
            fg_color=("#1f538d", "#1a4a7a"),
            text_color="white",
            padx=10,
            pady=5,
        )
        self.walas_badge.pack(side="left", padx=(8, 0))
        self.walas_badge.pack_forget()  # Hidden by default

        # --- Main Content Container ---
        self.content_area = ctk.CTkFrame(self, corner_radius=0, fg_color="transparent")
        self.content_area.grid(row=1, column=1, sticky="nsew", padx=18, pady=(12, 8))
        self.content_area.grid_rowconfigure(0, weight=1)
        self.content_area.grid_columnconfigure(0, weight=1)

        self.pages: Dict[str, ctk.CTkFrame] = {}
        self._build_run_page()
        self._build_settings_page()
        self._build_guide_page()

        # --- Bottom Status Bar ---
        status_bar = ctk.CTkFrame(self, height=30, corner_radius=0)
        status_bar.grid(row=2, column=1, sticky="ew")
        status_bar.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(
            status_bar,
            textvariable=self.status_var,
            font=self.font_small,
            anchor="w",
        ).grid(row=0, column=0, padx=16, pady=4, sticky="w")

        ctk.CTkLabel(
            status_bar,
            text=f"v{rdm_main.__version__}  |  {rdm_main.__copyright__}",
            font=self.font_small,
            text_color=("gray50", "gray55"),
            anchor="e",
        ).grid(row=0, column=1, padx=16, pady=4, sticky="e")

    def _show_page(self, page_key: str):
        titles = {
            "run": "Otomatisasi Formulir",
            "settings": "Pengaturan Akun",
            "guide": "Panduan Singkat",
        }
        self.page_title_var.set(titles.get(page_key, "RDM Auto Filler"))
        for key, frame in self.pages.items():
            if key == page_key:
                frame.grid(row=0, column=0, sticky="nsew")
            else:
                frame.grid_forget()

        for key, btn in self.nav_buttons.items():
            if key == page_key:
                btn.configure(fg_color=("#1f6aa5", "#1f6aa5"), text_color="white")
            else:
                btn.configure(fg_color=("gray82", "gray24"), text_color=("gray15", "gray90"))

    def _toggle_appearance(self):
        ctk.set_appearance_mode("Dark" if self.dark_mode_var.get() else "Light")

    def _apply_prevent_sleep(self, enabled: bool):
        """Prevent Windows from sleeping/turning off display while the app is running."""
        if sys.platform != "win32":
            return
        ES_CONTINUOUS = 0x80000000
        ES_SYSTEM_REQUIRED = 0x00000001
        ES_DISPLAY_REQUIRED = 0x00000002
        try:
            flags = (
                ES_CONTINUOUS | ES_SYSTEM_REQUIRED | ES_DISPLAY_REQUIRED
                if enabled
                else ES_CONTINUOUS
            )
            ctypes.windll.kernel32.SetThreadExecutionState(flags)
        except Exception:
            pass

    def _toggle_prevent_sleep(self):
        enabled = self.prevent_sleep_var.get()
        self._apply_prevent_sleep(enabled)
        if enabled:
            self.status_var.set("Prevent Sleep aktif (komputer tidak akan sleep selama aplikasi berjalan).")
        else:
            self.status_var.set("Prevent Sleep nonaktif (pengaturan sleep Windows normal).")

    # ------------------------------------------------------------------
    # Page 1: Run Automation
    # ------------------------------------------------------------------
    def _build_run_page(self):
        page = ctk.CTkFrame(self.content_area, fg_color="transparent")
        page.grid_columnconfigure(0, weight=1)
        page.grid_rowconfigure(3, weight=1)
        self.pages["run"] = page

        # Card 1: Form & Data File
        card_src = ctk.CTkFrame(page, corner_radius=12)
        card_src.grid(row=0, column=0, sticky="ew", pady=(0, 12))
        card_src.grid_columnconfigure(1, weight=1)

        ctk.CTkLabel(
            card_src,
            text="1. Formulir & Sumber Data",
            font=self.font_h2,
        ).grid(row=0, column=0, columnspan=3, padx=16, pady=(12, 8), sticky="w")

        ctk.CTkLabel(card_src, text="Jenis Formulir", width=110, anchor="w", font=self.font_body).grid(
            row=1, column=0, padx=(16, 8), pady=6, sticky="w"
        )
        self.form_menu = ctk.CTkOptionMenu(
            card_src,
            variable=self.selected_form_var,
            values=["Memuat..."],
            font=self.font_body,
            dropdown_font=self.font_body,
            command=self._on_form_selected,
            dynamic_resizing=False,
        )
        self.form_menu.grid(row=1, column=1, padx=(0, 8), pady=6, sticky="ew")

        ctk.CTkButton(
            card_src,
            text="Muat Ulang",
            width=110,
            font=self.font_body,
            fg_color=("gray75", "gray28"),
            hover_color=("gray65", "gray36"),
            text_color=("gray10", "gray95"),
            command=self._load_forms,
        ).grid(row=1, column=2, padx=(0, 16), pady=6)

        ctk.CTkLabel(
            card_src,
            textvariable=self.form_info_var,
            font=self.font_small,
            text_color=("gray40", "gray65"),
            anchor="w",
        ).grid(row=2, column=1, columnspan=2, padx=(0, 16), pady=(0, 6), sticky="w")

        ctk.CTkLabel(card_src, text="File Data", width=110, anchor="w", font=self.font_body).grid(
            row=3, column=0, padx=(16, 8), pady=(4, 14), sticky="w"
        )
        ctk.CTkEntry(
            card_src,
            textvariable=self.data_file_var,
            font=self.font_body,
            placeholder_text="Pilih file Excel (.xlsx) atau CSV (.csv)...",
        ).grid(row=3, column=1, padx=(0, 8), pady=(4, 14), sticky="ew")

        ctk.CTkButton(
            card_src,
            text="Pilih File...",
            width=110,
            font=self.font_body_bold,
            command=self._browse_data_file,
        ).grid(row=3, column=2, padx=(0, 16), pady=(4, 14))

        # Card 2: Execution Options
        card_opt = ctk.CTkFrame(page, corner_radius=12)
        card_opt.grid(row=1, column=0, sticky="ew", pady=(0, 12))
        card_opt.grid_columnconfigure(1, weight=1)

        ctk.CTkLabel(
            card_opt,
            text="2. Opsi Eksekusi",
            font=self.font_h2,
        ).grid(row=0, column=0, columnspan=4, padx=16, pady=(12, 8), sticky="w")

        ctk.CTkSwitch(
            card_opt,
            text="Biarkan browser tetap terbuka setelah selesai (--keep-open)",
            font=self.font_body,
            variable=self.keep_open_var,
        ).grid(row=1, column=0, columnspan=2, padx=16, pady=4, sticky="w")

        ctk.CTkSwitch(
            card_opt,
            text="Mode Headless (tanpa tampilan browser)",
            font=self.font_body,
            variable=self.headless_var,
        ).grid(row=1, column=2, columnspan=2, padx=16, pady=4, sticky="w")

        ctk.CTkLabel(card_opt, text="Jeda Aksi (Slow Mo):", font=self.font_body).grid(
            row=2, column=0, padx=(16, 8), pady=(8, 14), sticky="w"
        )
        slider_box = ctk.CTkFrame(card_opt, fg_color="transparent")
        slider_box.grid(row=2, column=1, padx=(0, 16), pady=(8, 14), sticky="ew")
        slider_box.grid_columnconfigure(0, weight=1)

        self.slow_mo_slider = ctk.CTkSlider(
            slider_box,
            from_=0,
            to=2000,
            number_of_steps=40,
            variable=self.slow_mo_var,
            command=self._on_slow_mo_changed,
        )
        self.slow_mo_slider.grid(row=0, column=0, sticky="ew", padx=(0, 8))
        ctk.CTkLabel(slider_box, textvariable=self.slow_mo_label_var, width=60, font=self.font_body).grid(
            row=0, column=1
        )

        ctk.CTkLabel(card_opt, text="Browser:", font=self.font_body).grid(
            row=2, column=2, padx=(16, 8), pady=(8, 14), sticky="w"
        )
        ctk.CTkOptionMenu(
            card_opt,
            variable=self.browser_choice_var,
            values=["auto", "chrome", "msedge", "firefox", "chromium"],
            font=self.font_body,
            dropdown_font=self.font_body,
            width=120,
        ).grid(row=2, column=3, padx=(0, 16), pady=(8, 14), sticky="w")

        # Action Buttons + Progressbar
        action_bar = ctk.CTkFrame(page, fg_color="transparent")
        action_bar.grid(row=2, column=0, sticky="ew", pady=(0, 10))
        action_bar.grid_columnconfigure(0, weight=1)

        btn_row = ctk.CTkFrame(action_bar, fg_color="transparent")
        btn_row.grid(row=0, column=0, sticky="ew")

        self.btn_start = ctk.CTkButton(
            btn_row,
            text="▶  Mulai Otomatisasi",
            height=38,
            font=self.font_body_bold,
            command=lambda: self._start_automation(dry_run=False),
        )
        self.btn_start.pack(side="left", padx=(0, 8))

        self.btn_dry_run = ctk.CTkButton(
            btn_row,
            text="✓  Validasi Data (Dry Run)",
            height=38,
            font=self.font_body,
            fg_color=("gray75", "gray28"),
            hover_color=("gray65", "gray36"),
            text_color=("gray10", "gray95"),
            command=lambda: self._start_automation(dry_run=True),
        )
        self.btn_dry_run.pack(side="left", padx=(0, 8))

        self.btn_close_browser = ctk.CTkButton(
            btn_row,
            text="Tutup Browser",
            height=38,
            font=self.font_body_bold,
            fg_color="#b83b3b",
            hover_color="#962d2d",
            state="disabled",
            command=self._close_kept_browser,
        )
        self.btn_close_browser.pack(side="left", padx=(0, 8))

        ctk.CTkButton(
            btn_row,
            text="Bersihkan Log",
            height=38,
            width=110,
            font=self.font_body,
            fg_color="transparent",
            border_width=1,
            text_color=("gray20", "gray85"),
            command=self._clear_log,
        ).pack(side="right")

        self.progress = ctk.CTkProgressBar(action_bar, mode="indeterminate", height=6)
        self.progress.grid(row=1, column=0, sticky="ew", pady=(8, 0))
        self.progress.set(0)

        # Card 3: Log Output
        card_log = ctk.CTkFrame(page, corner_radius=12)
        card_log.grid(row=3, column=0, sticky="nsew")
        card_log.grid_rowconfigure(1, weight=1)
        card_log.grid_columnconfigure(0, weight=1)

        ctk.CTkLabel(
            card_log,
            text="3. Log & Progres",
            font=self.font_h2,
        ).grid(row=0, column=0, padx=16, pady=(10, 4), sticky="w")

        self.log_text = ctk.CTkTextbox(
            card_log,
            font=self.font_mono,
            corner_radius=8,
            state="disabled",
        )
        self.log_text.grid(row=1, column=0, padx=14, pady=(0, 14), sticky="nsew")
        self.log_text.tag_config("ERROR", foreground="#ff6b6b")
        self.log_text.tag_config("SUCCESS", foreground="#51cf66")
        self.log_text.tag_config("WARNING", foreground="#fcc419")

    # ------------------------------------------------------------------
    # Page 2: Account Settings (.env)
    # ------------------------------------------------------------------
    def _build_settings_page(self):
        page = ctk.CTkFrame(self.content_area, fg_color="transparent")
        page.grid_columnconfigure(0, weight=1)
        self.pages["settings"] = page

        card = ctk.CTkFrame(page, corner_radius=12)
        card.grid(row=0, column=0, sticky="ew")
        card.grid_columnconfigure(1, weight=1)

        ctk.CTkLabel(
            card,
            text="Konfigurasi Login & Server RDM (.env)",
            font=self.font_h1,
        ).grid(row=0, column=0, columnspan=3, padx=20, pady=(18, 4), sticky="w")

        ctk.CTkLabel(
            card,
            text="Pengaturan ini disimpan ke file .env di sebelah aplikasi.",
            font=self.font_small,
            text_color=("gray40", "gray65"),
        ).grid(row=1, column=0, columnspan=3, padx=20, pady=(0, 16), sticky="w")

        fields = [
            ("RDM URL", self.env_rdm_url, False),
            ("Login URL", self.env_login_url, False),
            ("Username", self.env_username, False),
            ("Password", self.env_password, True),
        ]

        for idx, (label, var, is_pass) in enumerate(fields, start=2):
            ctk.CTkLabel(card, text=label, width=110, anchor="w", font=self.font_body).grid(
                row=idx, column=0, padx=(20, 10), pady=8, sticky="w"
            )
            entry = ctk.CTkEntry(card, textvariable=var, font=self.font_body, show="*" if is_pass else "")
            entry.grid(row=idx, column=1, padx=(0, 10), pady=8, sticky="ew")
            if is_pass:
                self.pass_entry = entry
                ctk.CTkSwitch(
                    card,
                    text="Tampilkan",
                    font=self.font_body,
                    variable=self.show_password_var,
                    command=self._toggle_password_visibility,
                ).grid(row=idx, column=2, padx=(0, 20), pady=8, sticky="w")

        btn_box = ctk.CTkFrame(card, fg_color="transparent")
        btn_box.grid(row=6, column=0, columnspan=3, padx=20, pady=(14, 8), sticky="e")

        self.btn_check_login = ctk.CTkButton(
            btn_box,
            text="🔐 Login & Cek Akun",
            height=36,
            font=self.font_body_bold,
            fg_color=("#1f6e43", "#1e5631"),
            hover_color=("#175634", "#174225"),
            command=self._start_login_check,
        )
        self.btn_check_login.pack(side="left", padx=(0, 10))

        ctk.CTkButton(
            btn_box,
            text="Simpan Pengaturan",
            height=36,
            font=self.font_body_bold,
            command=self._save_env_settings,
        ).pack(side="left", padx=(0, 10))

        ctk.CTkButton(
            btn_box,
            text="Muat Ulang",
            height=36,
            font=self.font_body,
            fg_color=("gray75", "gray28"),
            hover_color=("gray65", "gray36"),
            text_color=("gray10", "gray95"),
            command=self._load_env_settings,
        ).pack(side="left")

        self.login_status_var = tk.StringVar(value="")
        self.login_status_label = ctk.CTkLabel(
            card,
            textvariable=self.login_status_var,
            font=self.font_small,
            text_color=("gray40", "gray65"),
            anchor="w",
        )
        self.login_status_label.grid(row=7, column=0, columnspan=3, padx=20, pady=(0, 6), sticky="ew")

        self.login_progress = ctk.CTkProgressBar(card, mode="indeterminate", height=5)
        self.login_progress.grid(row=8, column=0, columnspan=3, padx=20, pady=(0, 16), sticky="ew")
        self.login_progress.set(0)

    # ------------------------------------------------------------------
    # Page 3: Quick Guide
    # ------------------------------------------------------------------
    def _build_guide_page(self):
        page = ctk.CTkFrame(self.content_area, fg_color="transparent")
        page.grid_columnconfigure(0, weight=1)
        self.pages["guide"] = page

        card = ctk.CTkFrame(page, corner_radius=12)
        card.grid(row=0, column=0, sticky="ew")

        ctk.CTkLabel(
            card,
            text="Panduan Singkat Penggunaan",
            font=self.font_h1,
        ).pack(anchor="w", padx=20, pady=(18, 10))

        steps_text = (
            "1. Pastikan server RDM sudah aktif dan dapat diakses.\n\n"
            "2. Buka menu 'Pengaturan Akun' di sebelah kiri untuk mengisi Username & Password RDM Anda,\n"
            "   lalu klik 'Simpan Pengaturan'.\n\n"
            "3. Kembali ke menu 'Otomatisasi':\n"
            "   • Pilih Jenis Formulir (misalnya: siswa, nilai, nilai_sas, guru, atau absensi).\n"
            "   • Klik 'Pilih File...' dan pilih file Excel (.xlsx) atau CSV (.csv).\n"
            "   • (Opsional) Klik 'Validasi Data (Dry Run)' untuk memastikan kolom wajib sudah lengkap.\n\n"
            "4. Klik 'Mulai Otomatisasi'. Browser (Microsoft Edge / Chrome / Firefox) akan terbuka dan mengisi\n"
            "   formulir secara otomatis.\n\n"
            "5. Jika opsi 'Biarkan browser tetap terbuka' aktif, browser tidak akan langsung tertutup\n"
            "   setelah selesai agar Anda dapat memeriksa hasilnya. Klik 'Tutup Browser' jika sudah selesai."
        )
        ctk.CTkLabel(
            card,
            text=steps_text,
            justify="left",
            font=self.font_body,
        ).pack(anchor="w", padx=20, pady=(0, 22))

        # About section
        about_frame = ctk.CTkFrame(card, fg_color=("gray85", "gray20"), corner_radius=8)
        about_frame.pack(fill="x", padx=20, pady=(0, 16))
        about_frame.grid_columnconfigure(0, weight=1)

        ctk.CTkLabel(
            about_frame,
            text="Tentang Aplikasi",
            font=self.font_h2,
        ).grid(row=0, column=0, padx=16, pady=(12, 4), sticky="w")

        about_text = (
            f"RDM Auto Filler v{rdm_main.__version__}\n"
            f"{rdm_main.__copyright__}\n\n"
            "Aplikasi ini dikembangkan untuk memudahkan operator RDM\n"
            "dalam menginput data ke sistem Raport Digital Madrasah."
        )
        ctk.CTkLabel(
            about_frame,
            text=about_text,
            justify="left",
            font=self.font_small,
            text_color=("gray30", "gray70"),
        ).grid(row=1, column=0, padx=16, pady=(0, 12), sticky="w")

    # ------------------------------------------------------------------
    # Logic & Event Handlers
    # ------------------------------------------------------------------
    def _on_slow_mo_changed(self, value: float):
        ms = int(round(value))
        self.slow_mo_var.set(ms)
        self.slow_mo_label_var.set(f"{ms} ms")

    def _toggle_password_visibility(self):
        self.pass_entry.configure(show="" if self.show_password_var.get() else "*")

    def _load_env_settings(self):
        values = dotenv_values(ENV_FILE) if ENV_FILE.exists() else {}
        self.env_rdm_url.set(values.get("RDM_URL", rdm_main.RDM_URL))
        self.env_login_url.set(values.get("LOGIN_URL", rdm_main.LOGIN_URL))
        self.env_username.set(values.get("USERNAME", rdm_main.USERNAME))
        self.env_password.set(values.get("PASSWORD", rdm_main.PASSWORD))

    def _save_env_settings(self):
        if not ENV_FILE.exists():
            ENV_FILE.touch()

        env_path = str(ENV_FILE)
        set_key(env_path, "RDM_URL", self.env_rdm_url.get().strip())
        set_key(env_path, "LOGIN_URL", self.env_login_url.get().strip())
        set_key(env_path, "USERNAME", self.env_username.get().strip())
        set_key(env_path, "PASSWORD", self.env_password.get())

        rdm_main.RDM_URL = self.env_rdm_url.get().strip()
        rdm_main.LOGIN_URL = self.env_login_url.get().strip()
        rdm_main.USERNAME = self.env_username.get().strip()
        rdm_main.PASSWORD = self.env_password.get()

        messagebox.showinfo("Tersimpan", "Pengaturan akun berhasil disimpan ke .env.")

    def _sync_env_to_file(self):
        if not ENV_FILE.exists():
            ENV_FILE.touch()
        env_path = str(ENV_FILE)
        set_key(env_path, "RDM_URL", self.env_rdm_url.get().strip())
        set_key(env_path, "LOGIN_URL", self.env_login_url.get().strip())
        set_key(env_path, "USERNAME", self.env_username.get().strip())
        set_key(env_path, "PASSWORD", self.env_password.get())
        rdm_main.RDM_URL = self.env_rdm_url.get().strip()
        rdm_main.LOGIN_URL = self.env_login_url.get().strip()
        rdm_main.USERNAME = self.env_username.get().strip()
        rdm_main.PASSWORD = self.env_password.get()

    def _start_login_check(self):
        login_url = self.env_login_url.get().strip()
        username = self.env_username.get().strip()
        password = self.env_password.get()
        if not login_url or not username or not password:
            messagebox.showerror("Data Belum Lengkap", "Isi Login URL, Username, dan Password terlebih dahulu.")
            return

        self._sync_env_to_file()
        rdm_main.BROWSER_CHANNEL = self.browser_choice_var.get().strip().lower()

        self.btn_check_login.configure(state="disabled", text="⏳ Memeriksa...")
        self.login_status_var.set("⏳ Sedang memeriksa login ke server RDM...")
        self.login_status_label.configure(text_color=("gray35", "gray75"))
        self.login_progress.start()

        self.user_badge_var.set("⏳ Memeriksa akun...")
        self.user_badge.configure(fg_color=("gray82", "gray22"), text_color=("gray25", "gray80"))
        self.status_var.set("Memeriksa login akun RDM...")

        threading.Thread(
            target=self._login_check_worker,
            args=(login_url, username, password),
            daemon=True,
        ).start()

    def _login_check_worker(self, login_url: str, username: str, password: str):
        try:
            res = asyncio.run(rdm_main.verify_login(login_url, username, password))
            if isinstance(res, dict):
                name = res.get("name", username)
                subjects = res.get("subjects", [])
                walas = res.get("walas")
            else:
                name = str(res)
                subjects = []
                walas = None
            self.log_queue.put(
                ("login_ok", {"name": name, "username": username, "subjects": subjects, "walas": walas}, None)
            )
        except Exception as exc:
            self.log_queue.put(("login_err", str(exc), None))

    def _load_forms(self):
        self.forms_map.clear()
        self.form_display_to_key.clear()
        display_items: List[str] = []

        # Cek multiple lokasi untuk forms (support frozen & dev)
        forms_dirs = [FORMS_DIR]
        if getattr(sys, "frozen", False):
            # PyInstaller: cek _internal/forms dan folder exe
            base = Path(sys.executable).resolve().parent
            forms_dirs.append(base / "_internal" / "forms")
            forms_dirs.append(base / "forms")
            # Juga cek sys._MEIPASS (temp extract folder)
            if hasattr(sys, "_MEIPASS"):
                forms_dirs.append(Path(sys._MEIPASS) / "forms")

        for forms_dir in forms_dirs:
            if forms_dir.exists():
                for f in sorted(forms_dir.glob("*.json")):
                    try:
                        with open(f, "r", encoding="utf-8") as fp:
                            data = json.load(fp)
                        key = f.stem
                        desc = data.get("description", key)
                        display = f"{key} — {desc}"
                        self.forms_map[key] = data
                        self.form_display_to_key[display] = key
                        display_items.append(display)
                    except Exception as exc:
                        self._append_log(f"[ERROR] Gagal membaca {f.name}: {exc}", "ERROR")
                if display_items:
                    break  # Stop at first valid forms dir

        if display_items:
            self.form_menu.configure(values=display_items)
            current = self.selected_form_var.get()
            if current not in self.form_display_to_key:
                self.selected_form_var.set(display_items[0])
            self._on_form_selected()
        else:
            self.form_menu.configure(values=["(Tidak ada formulir)"])
            self.selected_form_var.set("(Tidak ada formulir)")
            self.form_info_var.set("Tidak ada file formulir (*.json) ditemukan di folder forms/.")

    def _on_form_selected(self, _choice=None):
        key = self.form_display_to_key.get(self.selected_form_var.get())
        if not key or key not in self.forms_map:
            return
        data = self.forms_map[key]
        url = data.get("url", "-")
        field_count = len(data.get("fields", {}))
        self.form_info_var.set(f"Target: {url}   •   Jumlah field: {field_count}")

        if not self.data_file_var.get().strip():
            for ext in (".xlsx", ".csv"):
                candidate = DATA_DIR / f"{key}{ext}"
                if candidate.exists():
                    self.data_file_var.set(str(candidate))
                    break

    def _browse_data_file(self):
        initial_dir = str(DATA_DIR if DATA_DIR.exists() else BASE_DIR)
        filepath = filedialog.askopenfilename(
            title="Pilih File Data Siswa/Guru/Nilai",
            initialdir=initial_dir,
            filetypes=[
                ("Excel & CSV Files", "*.xlsx *.xls *.csv"),
                ("Excel Files", "*.xlsx *.xls"),
                ("CSV Files", "*.csv"),
                ("All Files", "*.*"),
            ],
        )
        if filepath:
            self.data_file_var.set(filepath)

    def _clear_log(self):
        self.log_text.configure(state="normal")
        self.log_text.delete("1.0", "end")
        self.log_text.configure(state="disabled")

    def _append_log(self, message: str, tag: str = "INFO"):
        upper = message.upper()
        if "[ERROR]" in upper or "[FAILED]" in upper or "✗" in message:
            tag = "ERROR"
        elif "[SUCCESS]" in upper or "✓" in message:
            tag = "SUCCESS"
        elif "[WARNING]" in upper or "⚠" in message:
            tag = "WARNING"

        self.log_text.configure(state="normal")
        if tag != "INFO":
            self.log_text.insert("end", message + "\n", tag)
        else:
            self.log_text.insert("end", message + "\n")
        self.log_text.see("end")
        self.log_text.configure(state="disabled")

    def _validate_records(
        self, form_def: rdm_main.FormDefinition, data: List[Dict[str, Any]]
    ) -> Tuple[int, List[str]]:
        required = form_def.get_required_fields()
        missing_count = 0
        warnings: List[str] = []

        for i, row in enumerate(data):
            for req in required:
                val = rdm_main.resolve_field_value(row, req)
                if val is None or str(val).strip() == "":
                    warnings.append(f"[WARNING] Baris {i + 1}: Kolom wajib '{req}' kosong atau tidak ditemukan")
                    missing_count += 1

        return missing_count, warnings

    def _set_running_ui(self, running: bool):
        self.is_running = running
        state = "disabled" if running else "normal"
        self.btn_start.configure(state=state)
        self.btn_dry_run.configure(state=state)
        if running:
            self.progress.start()
        else:
            self.progress.stop()
            self.progress.set(0)
            self.btn_close_browser.configure(state="disabled")

    def _start_automation(self, dry_run: bool):
        if self.is_running:
            messagebox.showwarning("Sedang Berjalan", "Proses otomatisasi masih berjalan.")
            return

        form_key = self.form_display_to_key.get(self.selected_form_var.get())
        if not form_key or form_key not in self.forms_map:
            messagebox.showerror("Formulir Belum Dipilih", "Silakan pilih jenis formulir terlebih dahulu.")
            return

        raw_data_path = self.data_file_var.get().strip()
        if not raw_data_path:
            messagebox.showerror("File Data Kosong", "Silakan pilih file data (.xlsx atau .csv).")
            return

        data_path = Path(raw_data_path)
        if not data_path.is_absolute() and not data_path.exists():
            data_path = DATA_DIR / raw_data_path
        if not data_path.exists():
            messagebox.showerror("File Tidak Ditemukan", f"File tidak ditemukan:\n{data_path}")
            return

        try:
            form_def = rdm_main.FormDefinition(self.forms_map[form_key])
            data = rdm_main.DataLoader.load(data_path)
        except Exception as exc:
            messagebox.showerror("Gagal Memuat Data", f"Terjadi kesalahan saat membaca file:\n{exc}")
            return

        self._append_log(f"[INFO] Memuat {len(data)} baris dari {data_path.name}")
        missing_count, warnings = self._validate_records(form_def, data)
        for w in warnings:
            self._append_log(w, "WARNING")

        if missing_count > 0:
            self._append_log(f"[WARNING] Total {missing_count} field wajib belum lengkap.", "WARNING")
            if not dry_run:
                proceed = messagebox.askyesno(
                    "Data Belum Lengkap",
                    f"Ditemukan {missing_count} field wajib yang kosong atau tidak ada.\n\nTetap lanjutkan?",
                )
                if not proceed:
                    self._append_log("[INFO] Dibatalkan oleh pengguna.")
                    return

        if dry_run:
            self._append_log("[DRY RUN] Validasi selesai. Tidak ada data yang dikirim ke server.", "SUCCESS")
            self.status_var.set(f"Validasi selesai ({len(data)} baris, {missing_count} peringatan).")
            return

        rdm_main.HEADLESS = self.headless_var.get()
        rdm_main.SLOW_MO = int(self.slow_mo_var.get())
        rdm_main.BROWSER_CHANNEL = self.browser_choice_var.get().strip().lower()
        keep_open = self.keep_open_var.get()

        self.keep_open_stop_event = threading.Event()
        self.run_started_at = time.perf_counter()
        self.timer_active = True
        self.timer_var.set("⏱ 00:00")
        self.user_badge_var.set("👤 Menghubungkan...")
        self.user_badge.configure(fg_color=("gray82", "gray22"), text_color=("gray25", "gray80"))
        self._set_running_ui(True)
        self.status_var.set(f"Menjalankan otomatisasi '{form_def.name}'...")

        self.worker_thread = threading.Thread(
            target=self._run_worker,
            args=(form_def, data, keep_open, self.keep_open_stop_event),
            daemon=True,
        )
        self.worker_thread.start()

    def _run_worker(
        self,
        form_def: rdm_main.FormDefinition,
        data: List[Dict[str, Any]],
        keep_open: bool,
        stop_event: threading.Event,
    ):
        old_stdout, old_stderr = sys.stdout, sys.stderr
        stdout_writer = QueueWriter(self.log_queue, "INFO")
        stderr_writer = QueueWriter(self.log_queue, "ERROR")
        sys.stdout = stdout_writer
        sys.stderr = stderr_writer

        try:
            t0 = time.perf_counter()
            asyncio.run(self._async_execute(form_def, data, keep_open, stop_event, t0))
            elapsed = time.perf_counter() - t0
            self.log_queue.put(("done", f"Selesai dalam {rdm_main.format_duration(elapsed)}.", None))
        except Exception as exc:
            self.log_queue.put(("log", f"[ERROR] Terjadi kesalahan: {exc}", "ERROR"))
            self.log_queue.put(("done", f"Gagal: {exc}", str(exc)))
        finally:
            stdout_writer.flush()
            stderr_writer.flush()
            sys.stdout = old_stdout
            sys.stderr = old_stderr

    async def _async_execute(
        self,
        form_def: rdm_main.FormDefinition,
        data: List[Dict[str, Any]],
        keep_open: bool,
        stop_event: threading.Event,
        t0: float,
    ):
        filler_cls = rdm_main.get_filler_class(form_def)
        async with filler_cls(form_def, data) as filler:
            filler.on_user_info = lambda name, uname, subjects=None, walas=None: self.log_queue.put(
                ("user_info", {"name": name, "username": uname, "subjects": subjects or [], "walas": walas}, None)
            )
            if hasattr(filler, "on_confirm_kirim"):
                async def _confirm_kirim_cb(classes_list):
                    confirm_event = threading.Event()
                    result = {"ok": False}
                    self.log_queue.put(
                        ("confirm_kirim", {"classes": classes_list, "event": confirm_event, "result": result}, None)
                    )
                    while not confirm_event.is_set() and not stop_event.is_set():
                        await asyncio.sleep(0.1)
                    return result["ok"]

                filler.on_confirm_kirim = _confirm_kirim_cb
            await filler.run(keep_open=keep_open)
            if keep_open:
                elapsed = time.perf_counter() - t0
                self.log_queue.put(("browser_kept_open", elapsed, None))
                while not stop_event.is_set():
                    await asyncio.sleep(0.25)
                await filler.close()

    def _close_kept_browser(self):
        if self.keep_open_stop_event and not self.keep_open_stop_event.is_set():
            self._append_log("[INFO] Menutup browser...")
            self.keep_open_stop_event.set()
            self.btn_close_browser.configure(state="disabled")

    def _format_mmss(self, seconds: float) -> str:
        total = max(0, int(seconds))
        mins, secs = divmod(total, 60)
        hours, mins = divmod(mins, 60)
        if hours > 0:
            return f"{hours:02d}:{mins:02d}:{secs:02d}"
        return f"{mins:02d}:{secs:02d}"

    def _update_user_badges(
        self,
        name: str,
        uname: str,
        subjects: Optional[List[str]] = None,
        walas: Optional[str] = None,
    ):
        label = f"👤 {name}" if name == uname or not uname else f"👤 {name} ({uname})"
        self.user_badge_var.set(label)
        self.user_badge.configure(fg_color=("#1f6e43", "#1e5631"), text_color="white")
        if subjects:
            if len(subjects) > 3:
                preview = ", ".join(subjects[:3]) + f" (+{len(subjects) - 3})"
            else:
                preview = ", ".join(subjects)
            self.teacher_subjects_var.set(f"📚 Mapel: {preview}")
            self.subjects_badge.pack(side="left", padx=(8, 0))
        else:
            self.teacher_subjects_var.set("")
            self.subjects_badge.pack_forget()

        if walas:
            walas_text = "🏫 Wali Kelas" if walas == "Wali Kelas" else f"🏫 Wali Kelas: {walas}"
            self.walas_var.set(walas_text)
            self.walas_badge.pack(side="left", padx=(8, 0))
        else:
            self.walas_var.set("")
            self.walas_badge.pack_forget()

    def _poll_queue(self):
        if self.timer_active and self.run_started_at is not None:
            self.timer_var.set(f"⏱ {self._format_mmss(time.perf_counter() - self.run_started_at)}")

        try:
            while True:
                kind, payload, extra = self.log_queue.get_nowait()
                if kind == "log":
                    self._append_log(payload, extra or "INFO")
                elif kind == "user_info":
                    name = payload.get("name", "")
                    uname = payload.get("username", "")
                    subjects = payload.get("subjects", [])
                    walas = payload.get("walas")
                    self._update_user_badges(name, uname, subjects, walas)
                elif kind == "confirm_kirim":
                    classes_list = payload.get("classes", [])
                    lines = [
                        f"• {c['kelas']} ({c['mapel']})" if c.get("mapel") else f"• {c['kelas']}"
                        for c in classes_list
                    ]
                    msg = (
                        "Semua nilai untuk kelas berikut sudah berhasil diinput:\n\n"
                        + "\n".join(lines)
                        + "\n\nApakah Anda ingin langsung MENGIRIM nilai (klik tombol Kirim) sekarang?\n\n"
                        "• Pilih 'Yes' untuk langsung kirim nilai ke RDM.\n"
                        "• Pilih 'No' untuk membiarkan nilai sebagai draf (belum dikirim)."
                    )
                    try:
                        ans = messagebox.askyesno("Konfirmasi Kirim Nilai", msg)
                    finally:
                        payload["result"]["ok"] = bool(ans) if "ans" in locals() else False
                        payload["event"].set()
                elif kind == "login_ok":
                    self.login_progress.stop()
                    self.login_progress.set(1)
                    self.btn_check_login.configure(state="normal", text="🔐 Login & Cek Akun")
                    name = payload.get("name", "")
                    uname = payload.get("username", "")
                    subjects = payload.get("subjects", [])
                    walas = payload.get("walas")
                    self._update_user_badges(name, uname, subjects, walas)
                    mapel_info = f" | Mapel: {', '.join(subjects)}" if subjects else ""
                    walas_info = f" | Wali Kelas: {walas}" if walas else ""
                    self.login_status_var.set(
                        f"✓ Login berhasil! Terhubung sebagai {name} ({uname}){mapel_info}{walas_info}."
                    )
                    self.login_status_label.configure(text_color=("#1f6e43", "#51cf66"))
                    self.status_var.set(f"Terhubung sebagai {name}.")
                    dialog_msg = f"Akun terverifikasi!\n\nNama: {name}\nUsername: {uname}"
                    if subjects:
                        dialog_msg += f"\nMapel: {', '.join(subjects)}"
                    if walas:
                        dialog_msg += f"\nWali Kelas: {walas}"
                    messagebox.showinfo("Login Berhasil", dialog_msg)
                elif kind == "login_err":
                    self.login_progress.stop()
                    self.login_progress.set(0)
                    self.btn_check_login.configure(state="normal", text="🔐 Login & Cek Akun")
                    self.user_badge_var.set("❌ Gagal Login")
                    self.user_badge.configure(fg_color="#b83b3b", text_color="white")
                    self.teacher_subjects_var.set("")
                    self.subjects_badge.pack_forget()
                    self.walas_var.set("")
                    self.walas_badge.pack_forget()
                    self.login_status_var.set(f"✗ Gagal login: {payload}")
                    self.login_status_label.configure(text_color=("#b83b3b", "#ff6b6b"))
                    self.status_var.set("Login gagal.")
                    messagebox.showerror("Login Gagal", str(payload))
                elif kind == "browser_kept_open":
                    self.timer_active = False
                    if isinstance(payload, (int, float)):
                        self.timer_var.set(f"⏱ {self._format_mmss(payload)}")
                        dur_text = rdm_main.format_duration(payload)
                    else:
                        dur_text = "-"
                    self.progress.stop()
                    self.progress.set(1)
                    self.btn_close_browser.configure(state="normal")
                    self.status_var.set(
                        f"Selesai dalam {dur_text}. Browser dibiarkan terbuka — klik 'Tutup Browser' jika sudah selesai."
                    )
                    self._append_log(
                        f"[INFO] Tahapan A–Z selesai dalam {dur_text}. Browser dibiarkan terbuka.",
                        "SUCCESS",
                    )
                elif kind == "done":
                    self.timer_active = False
                    if self.run_started_at is not None and not self.btn_close_browser.cget("state") == "normal":
                        self.timer_var.set(f"⏱ {self._format_mmss(time.perf_counter() - self.run_started_at)}")
                    self._set_running_ui(False)
                    self.status_var.set(payload)
                    if extra:
                        messagebox.showerror("Otomatisasi Gagal", extra)
        except queue.Empty:
            pass
        finally:
            self.after(100, self._poll_queue)

    def _on_close(self):
        self._apply_prevent_sleep(False)
        if self.is_running and self.keep_open_stop_event and not self.keep_open_stop_event.is_set():
            self.keep_open_stop_event.set()
        self.destroy()


def main():
    app = RDMGuiApp()
    app.mainloop()


if __name__ == "__main__":
    main()
