#!/usr/bin/env python3
"""
RDM Universal Form Filler - Modern CustomTkinter GUI
Antarmuka grafis modern & ramah pengguna untuk menjalankan otomatisasi RDM tanpa terminal.
"""

import asyncio
import ctypes
import hashlib
import json
import os
import queue
import sys
import threading
import time
import tkinter as tk
import tkinter.font as tkfont
from datetime import datetime
from pathlib import Path
from tkinter import filedialog, messagebox
from typing import Any, Dict, List, Optional, Tuple

import customtkinter as ctk
from dotenv import dotenv_values, set_key

import main as rdm_main
from security import SecurityManager

if getattr(sys, "frozen", False):
    BASE_DIR = Path(sys.executable).resolve().parent
else:
    BASE_DIR = Path(__file__).resolve().parent

FORMS_DIR = BASE_DIR / "forms"
DATA_DIR = BASE_DIR / "data"
ENV_FILE = BASE_DIR / ".env"
PROFILE_CACHE_FILE = BASE_DIR / ".rdm_profile_cache.json"
PROFILE_CACHE_TTL_SECONDS = 24 * 60 * 60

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


class LoginSuccessDialog(ctk.CTkToplevel):
    """Modern modal dialog displaying verified RDM account details."""

    def __init__(
        self,
        parent: "RDMGuiApp",
        name: str,
        username: str,
        subjects: Optional[List[str]] = None,
        walas: Optional[str] = None,
        classes: Optional[List[Dict[str, str]]] = None,
        instansi: Optional[Dict[str, str]] = None,
    ):
        super().__init__(parent)
        self.withdraw()
        self.title("Login Berhasil")
        self.resizable(False, False)
        self.transient(parent)
        self.protocol("WM_DELETE_WINDOW", self._close)

        container = ctk.CTkFrame(self, fg_color="transparent")
        container.pack(fill="x", padx=24, pady=20)

        # Success icon badge
        badge = ctk.CTkLabel(
            container,
            text="✓",
            width=48,
            height=48,
            corner_radius=24,
            fg_color=("#1f6e43", "#1e5631"),
            text_color="white",
            font=ctk.CTkFont(family=parent.font_title.cget("family"), size=24, weight="bold"),
        )
        badge.pack(pady=(0, 10))

        ctk.CTkLabel(
            container,
            text="Login Berhasil!",
            font=parent.font_h1,
        ).pack()

        ctk.CTkLabel(
            container,
            text="Akun RDM Anda telah terverifikasi dan siap digunakan.",
            font=parent.font_small,
            text_color=("gray45", "gray65"),
        ).pack(pady=(2, 14))

        # Details card
        card = ctk.CTkFrame(
            container,
            corner_radius=10,
            fg_color=("gray92", "gray17"),
            border_width=1,
            border_color=("gray82", "gray26"),
        )
        card.pack(fill="x", pady=(0, 14))
        card.grid_columnconfigure(1, weight=1)

        rows: List[Tuple[str, str, bool]] = [
            ("Nama", name or "-", False),
            ("Username", username or "-", True),
        ]
        if subjects:
            rows.append(("Mapel", ", ".join(subjects), False))
        if classes:
            grouped_cls: Dict[str, List[str]] = {}
            for item in classes:
                m = (item.get("mapel") or "").strip()
                k = (item.get("kelas") or "").strip()
                if k:
                    grouped_cls.setdefault(m, []).append(k)
            if len(grouped_cls) > 1:
                cls_text = "\n".join(
                    f"{m or 'Umum'}: {', '.join(ks)}" for m, ks in grouped_cls.items()
                )
            else:
                cls_text = ", ".join(k for ks in grouped_cls.values() for k in ks)
            rows.append((f"Kelas ({len(classes)})", cls_text, False))
        if walas:
            rows.append(("Wali Kelas", walas, False))
        if instansi and instansi.get("nama_sekolah"):
            instansi_text = instansi["nama_sekolah"]
            if instansi.get("npsn"):
                instansi_text += f" (NPSN: {instansi['npsn']})"
            if instansi.get("domain"):
                instansi_text += f" [{instansi['domain']}]"
            rows.append(("Instansi", instansi_text, False))
        elif instansi and instansi.get("domain"):
            rows.append(("Instansi", instansi["domain"], False))

        for idx, (label, value, is_mono) in enumerate(rows):
            top_pad = 12 if idx == 0 else 4
            bot_pad = 12 if idx == len(rows) - 1 else 4
            ctk.CTkLabel(
                card,
                text=label,
                font=parent.font_small,
                text_color=("gray45", "gray60"),
                anchor="w",
                width=82,
            ).grid(row=idx, column=0, padx=(14, 8), pady=(top_pad, bot_pad), sticky="nw")

            ctk.CTkLabel(
                card,
                text=value,
                font=parent.font_mono if is_mono else parent.font_body_bold,
                anchor="w",
                justify="left",
                wraplength=290,
            ).grid(row=idx, column=1, padx=(0, 14), pady=(top_pad, bot_pad), sticky="ew")

        ok_btn = ctk.CTkButton(
            container,
            text="OK, Mengerti",
            height=38,
            corner_radius=8,
            font=parent.font_body_bold,
            fg_color=("#1f6e43", "#1e5631"),
            hover_color=("#175634", "#174225"),
            command=self._close,
        )
        ok_btn.pack(fill="x")

        self.bind("<Return>", lambda _e: self._close())
        self.bind("<KP_Enter>", lambda _e: self._close())
        self.bind("<Escape>", lambda _e: self._close())

        self.minsize(430, 1)
        self.update_idletasks()
        req_w = self.winfo_reqwidth()
        req_h = self.winfo_reqheight()
        px = parent.winfo_rootx()
        py = parent.winfo_rooty()
        pw = parent.winfo_width()
        ph = parent.winfo_height()
        x = max(0, px + (pw - req_w) // 2)
        y = max(0, py + (ph - req_h) // 2)
        self.geometry(f"+{x}+{y}")

        self.deiconify()
        self.lift()
        self.grab_set()
        ok_btn.focus_set()

    def _close(self):
        try:
            self.grab_release()
        except Exception:
            pass
        self.destroy()


class LoginPromptDialog(ctk.CTkToplevel):
    """Startup modal dialog prompting the user to log in to RDM."""

    def __init__(self, parent: "RDMGuiApp"):
        super().__init__(parent)
        self.parent_app = parent
        self.withdraw()
        self.title("Login Akun RDM")
        self.resizable(False, False)
        self.transient(parent)
        self.protocol("WM_DELETE_WINDOW", self._close)

        container = ctk.CTkFrame(self, fg_color="transparent")
        container.pack(fill="both", expand=True, padx=24, pady=20)

        badge = ctk.CTkLabel(
            container,
            text="🔐",
            width=48,
            height=48,
            corner_radius=24,
            fg_color=("#1f6aa5", "#1f6aa5"),
            text_color="white",
            font=ctk.CTkFont(family=parent.font_title.cget("family"), size=22),
        )
        badge.pack(pady=(0, 10))

        ctk.CTkLabel(
            container,
            text="Login Akun RDM",
            font=parent.font_h1,
        ).pack()

        ctk.CTkLabel(
            container,
            text="Masuk menggunakan akun RDM Anda untuk memuat profil & mulai otomatisasi.",
            font=parent.font_small,
            text_color=("gray45", "gray65"),
            wraplength=380,
        ).pack(pady=(2, 14))

        card = ctk.CTkFrame(
            container,
            corner_radius=10,
            fg_color=("gray92", "gray17"),
            border_width=1,
            border_color=("gray82", "gray26"),
        )
        card.pack(fill="x", pady=(0, 12))
        card.grid_columnconfigure(1, weight=1)

        ctk.CTkLabel(
            card,
            text="Login URL",
            font=parent.font_small,
            text_color=("gray45", "gray65"),
            anchor="w",
            width=90,
        ).grid(row=0, column=0, padx=(14, 8), pady=(14, 6), sticky="w")
        self.url_entry = ctk.CTkEntry(
            card,
            textvariable=parent.env_login_url,
            width=280,
            height=34,
            font=parent.font_mono,
            placeholder_text="https://rdm.sekolah.sch.id/",
        )
        self.url_entry.grid(row=0, column=1, columnspan=2, padx=(0, 14), pady=(14, 6), sticky="ew")

        ctk.CTkLabel(
            card,
            text="Username",
            font=parent.font_small,
            text_color=("gray45", "gray65"),
            anchor="w",
            width=90,
        ).grid(row=1, column=0, padx=(14, 8), pady=6, sticky="w")
        self.user_entry = ctk.CTkEntry(
            card,
            textvariable=parent.env_username,
            width=280,
            height=34,
            font=parent.font_body,
            placeholder_text="NUPTK / NIP / Username RDM",
        )
        self.user_entry.grid(row=1, column=1, columnspan=2, padx=(0, 14), pady=6, sticky="ew")

        ctk.CTkLabel(
            card,
            text="Password",
            font=parent.font_small,
            text_color=("gray45", "gray65"),
            anchor="w",
            width=90,
        ).grid(row=2, column=0, padx=(14, 8), pady=(6, 14), sticky="w")
        self.pass_entry = ctk.CTkEntry(
            card,
            textvariable=parent.env_password,
            width=200,
            height=34,
            font=parent.font_body,
            show="*",
            placeholder_text="Password RDM",
        )
        self.pass_entry.grid(row=2, column=1, padx=(0, 8), pady=(6, 14), sticky="ew")

        self._show_pw_var = tk.BooleanVar(value=False)
        ctk.CTkSwitch(
            card,
            text="Lihat",
            width=60,
            font=parent.font_small,
            variable=self._show_pw_var,
            command=self._toggle_pw,
        ).grid(row=2, column=2, padx=(0, 14), pady=(6, 14), sticky="e")

        self.status_var = tk.StringVar(value="")
        self.status_label = ctk.CTkLabel(
            container,
            textvariable=self.status_var,
            font=parent.font_small,
            text_color=("gray45", "gray70"),
            wraplength=390,
            justify="left",
        )
        self.status_label.pack(fill="x", pady=(0, 6))

        self.progress = ctk.CTkProgressBar(container, mode="indeterminate", height=6)
        self.progress.set(0)
        self.progress.pack(fill="x", pady=(0, 14))

        btn_row = ctk.CTkFrame(container, fg_color="transparent")
        btn_row.pack(fill="x")
        btn_row.grid_columnconfigure(0, weight=1)
        btn_row.grid_columnconfigure(1, weight=2)

        self.btn_skip = ctk.CTkButton(
            btn_row,
            text="Nanti Saja",
            height=38,
            corner_radius=8,
            font=parent.font_body,
            fg_color=("gray75", "gray28"),
            hover_color=("gray65", "gray36"),
            text_color=("gray10", "gray95"),
            command=self._close,
        )
        self.btn_skip.grid(row=0, column=0, padx=(0, 6), sticky="ew")

        self.btn_login = ctk.CTkButton(
            btn_row,
            text="🔐  Login & Masuk",
            height=38,
            corner_radius=8,
            font=parent.font_body_bold,
            fg_color=("#1f6e43", "#1e5631"),
            hover_color=("#185836", "#164427"),
            command=self._submit,
        )
        self.btn_login.grid(row=0, column=1, padx=(6, 0), sticky="ew")

        self.bind("<Return>", lambda _e: self._submit())
        self.bind("<Escape>", lambda _e: self._close())

        self.update_idletasks()
        px, py = parent.winfo_rootx(), parent.winfo_rooty()
        pw, ph = parent.winfo_width(), parent.winfo_height()
        req_w, req_h = self.winfo_reqwidth(), self.winfo_reqheight()
        x = max(0, px + (pw - req_w) // 2)
        y = max(0, py + (ph - req_h) // 2)
        self.geometry(f"+{x}+{y}")

        self.deiconify()
        self.lift()
        self.grab_set()
        if not parent.env_username.get().strip():
            self.user_entry.focus_set()
        elif not parent.env_password.get():
            self.pass_entry.focus_set()
        else:
            self.btn_login.focus_set()

    def _toggle_pw(self):
        self.pass_entry.configure(show="" if self._show_pw_var.get() else "*")

    def _submit(self):
        if str(self.btn_login.cget("state")) == "disabled":
            return
        self.parent_app._sync_rdm_from_login()
        if not self.parent_app._start_login_check():
            return
        self.btn_login.configure(state="disabled", text="⏳ Memeriksa...")
        self.btn_skip.configure(state="disabled")
        self.status_var.set("⏳ Sedang memeriksa login ke server RDM...")
        self.status_label.configure(text_color=("gray35", "gray75"))
        self.progress.start()

    def on_login_success(self):
        self.progress.stop()
        self._close()

    def on_login_error(self, message: str):
        self.progress.stop()
        self.progress.set(0)
        self.btn_login.configure(state="normal", text="🔐  Login & Masuk")
        self.btn_skip.configure(state="normal")
        self.status_var.set(f"✗ {message}")
        self.status_label.configure(text_color=("#b83b3b", "#ff6b6b"))

    def _close(self):
        try:
            self.grab_release()
        except Exception:
            pass
        self.parent_app._login_prompt_dialog = None
        self.destroy()


class ConfirmKirimDialog(ctk.CTkToplevel):
    """Modern modal confirmation dialog before submitting grades to RDM."""

    def __init__(self, parent: "RDMGuiApp", classes_list: List[Dict[str, str]]):
        super().__init__(parent)
        self.withdraw()
        self.title("Konfirmasi Kirim Nilai")
        self.resizable(False, False)
        self.transient(parent)
        self.result: bool = False
        self.protocol("WM_DELETE_WINDOW", lambda: self._choose(False))

        container = ctk.CTkFrame(self, fg_color="transparent")
        container.pack(fill="x", padx=24, pady=20)

        # Top icon badge
        badge = ctk.CTkLabel(
            container,
            text="?",
            width=52,
            height=52,
            corner_radius=26,
            fg_color=("#1f6aa5", "#1a4a7a"),
            text_color="white",
            font=ctk.CTkFont(family=parent.font_title.cget("family"), size=24, weight="bold"),
        )
        badge.pack(pady=(2, 12))

        ctk.CTkLabel(
            container,
            text="Konfirmasi Kirim Nilai",
            font=parent.font_h1,
        ).pack()

        ctk.CTkLabel(
            container,
            text="Semua nilai untuk kelas berikut sudah berhasil diinput:",
            font=parent.font_small,
            text_color=("gray45", "gray65"),
        ).pack(pady=(3, 14))

        # Class list card (scrollable when many classes)
        use_scroll = len(classes_list) > 5
        if use_scroll:
            list_box = ctk.CTkScrollableFrame(
                container,
                height=140,
                corner_radius=10,
                fg_color=("gray92", "gray17"),
                border_width=1,
                border_color=("gray82", "gray26"),
            )
        else:
            list_box = ctk.CTkFrame(
                container,
                corner_radius=10,
                fg_color=("gray92", "gray17"),
                border_width=1,
                border_color=("gray82", "gray26"),
            )
        list_box.pack(fill="x", pady=(0, 14))

        for idx, item in enumerate(classes_list):
            kelas = item.get("kelas", "-")
            mapel = item.get("mapel", "")
            row_frame = ctk.CTkFrame(list_box, fg_color="transparent")
            top_p = 10 if (not use_scroll and idx == 0) else 4
            bot_p = 10 if (not use_scroll and idx == len(classes_list) - 1) else 4
            row_frame.pack(fill="x", padx=12, pady=(top_p, bot_p))

            ctk.CTkLabel(
                row_frame,
                text="✓",
                width=22,
                height=22,
                corner_radius=11,
                fg_color=("#1f6e43", "#1e5631"),
                text_color="white",
                font=parent.font_small,
            ).pack(side="left", padx=(0, 10))

            ctk.CTkLabel(
                row_frame,
                text=kelas,
                font=parent.font_body_bold,
                anchor="w",
            ).pack(side="left")

            if mapel:
                ctk.CTkLabel(
                    row_frame,
                    text=mapel,
                    font=parent.font_small,
                    text_color=("gray40", "gray65"),
                    anchor="e",
                ).pack(side="right", padx=(10, 0))

        # Question & option hints
        ctk.CTkLabel(
            container,
            text="Apakah Anda ingin langsung MENGIRIM nilai sekarang?",
            font=parent.font_body_bold,
            wraplength=370,
            justify="center",
        ).pack(pady=(0, 8))

        hint_card = ctk.CTkFrame(
            container,
            corner_radius=8,
            fg_color=("gray94", "gray15"),
            border_width=1,
            border_color=("gray84", "gray24"),
        )
        hint_card.pack(fill="x", pady=(0, 18))

        ctk.CTkLabel(
            hint_card,
            text="•  Yes  —  Langsung kirim nilai ke RDM (tombol Kirim).",
            font=parent.font_small,
            text_color=("gray25", "gray80"),
            anchor="w",
        ).pack(fill="x", padx=12, pady=(8, 2))

        ctk.CTkLabel(
            hint_card,
            text="•  No   —  Biarkan nilai sebagai draf (belum dikirim).",
            font=parent.font_small,
            text_color=("gray25", "gray80"),
            anchor="w",
        ).pack(fill="x", padx=12, pady=(2, 8))

        # Footer buttons: No on LEFT, Yes on RIGHT
        btn_row = ctk.CTkFrame(container, fg_color="transparent")
        btn_row.pack(fill="x")
        btn_row.grid_columnconfigure(0, weight=1)
        btn_row.grid_columnconfigure(1, weight=1)

        no_btn = ctk.CTkButton(
            btn_row,
            text="No  (Simpan Draf)",
            height=38,
            corner_radius=8,
            font=parent.font_body,
            fg_color=("gray78", "gray26"),
            hover_color=("gray68", "gray34"),
            text_color=("gray10", "gray95"),
            command=lambda: self._choose(False),
        )
        no_btn.grid(row=0, column=0, padx=(0, 6), sticky="ew")

        yes_btn = ctk.CTkButton(
            btn_row,
            text="Yes, Kirim Nilai",
            height=38,
            corner_radius=8,
            font=parent.font_body_bold,
            fg_color=("#1f6e43", "#1e5631"),
            hover_color=("#175634", "#174225"),
            text_color="white",
            command=lambda: self._choose(True),
        )
        yes_btn.grid(row=0, column=1, padx=(6, 0), sticky="ew")

        self.bind("<Return>", lambda _e: self._choose(True))
        self.bind("<KP_Enter>", lambda _e: self._choose(True))
        self.bind("<Escape>", lambda _e: self._choose(False))

        self.minsize(430, 1)
        self.update_idletasks()
        req_w = self.winfo_reqwidth()
        req_h = self.winfo_reqheight()
        px = parent.winfo_rootx()
        py = parent.winfo_rooty()
        pw = parent.winfo_width()
        ph = parent.winfo_height()
        x = max(0, px + (pw - req_w) // 2)
        y = max(0, py + (ph - req_h) // 2)
        self.geometry(f"+{x}+{y}")

        self.deiconify()
        self.lift()
        self.grab_set()
        yes_btn.focus_set()

    def _choose(self, value: bool):
        self.result = value
        try:
            self.grab_release()
        except Exception:
            pass
        self.destroy()


class ModernDropdown(ctk.CTkFrame):
    """Custom styled dropdown with a modern floating card popup list."""

    def __init__(
        self,
        master,
        variable: tk.StringVar,
        values: Optional[List[str]] = None,
        font=None,
        dropdown_font=None,
        command=None,
        **kwargs,
    ):
        super().__init__(
            master,
            height=38,
            corner_radius=5,
            border_width=1,
            border_color=("#cbd5e1", "#334155"),
            fg_color=("#ffffff", "#1d222b"),
            **kwargs,
        )
        self.grid_propagate(False)
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(0, weight=1)

        self.variable = variable
        self._values: List[str] = list(values or [])
        self._font = font
        self._dropdown_font = dropdown_font or font
        self._command = command
        self._popup: Optional[ctk.CTkToplevel] = None
        self._outside_bind_id = None
        self._esc_bind_id = None
        self._cfg_bind_id = None

        self._label = ctk.CTkLabel(
            self,
            textvariable=self.variable,
            font=self._font,
            text_color=("gray10", "gray95"),
            anchor="w",
        )
        self._label.grid(row=0, column=0, padx=(12, 6), pady=4, sticky="ew")

        self._arrow_box = ctk.CTkFrame(
            self,
            width=30,
            height=28,
            corner_radius=4,
            fg_color=("#e2e8f0", "#2a3241"),
        )
        self._arrow_box.grid_propagate(False)
        self._arrow_box.grid(row=0, column=1, padx=(0, 5), pady=4)
        self._arrow_box.grid_columnconfigure(0, weight=1)
        self._arrow_box.grid_rowconfigure(0, weight=1)

        self._arrow_lbl = ctk.CTkLabel(
            self._arrow_box,
            text="▾",
            font=self._font,
            text_color=("gray25", "gray85"),
        )
        self._arrow_lbl.grid(row=0, column=0)

        for widget in (self, self._label, self._arrow_box, self._arrow_lbl):
            widget.configure(cursor="hand2")
            widget.bind("<Button-1>", self._toggle_popup)
            widget.bind("<Enter>", self._on_enter)
            widget.bind("<Leave>", self._on_leave)

    def _on_enter(self, _event=None):
        self.configure(border_color=("#60a5fa", "#3b82f6"))
        self._arrow_box.configure(fg_color=("#cbd5e1", "#384358"))

    def _on_leave(self, _event=None):
        if self._popup is None or not self._popup.winfo_exists():
            self.configure(border_color=("#cbd5e1", "#334155"))
        self._arrow_box.configure(fg_color=("#e2e8f0", "#2a3241"))

    def configure(self, require_redraw=False, **kwargs):
        if "values" in kwargs:
            self._values = list(kwargs.pop("values") or [])
        if "command" in kwargs:
            self._command = kwargs.pop("command")
        if kwargs:
            super().configure(require_redraw=require_redraw, **kwargs)

    def _toggle_popup(self, _event=None):
        if self._popup is not None and self._popup.winfo_exists():
            self._close_popup()
        else:
            self._open_popup()
        return "break"

    def _open_popup(self):
        if not self._values:
            return
        self._close_popup()

        root = self.winfo_toplevel()
        self.update_idletasks()
        x = self.winfo_rootx()
        y = self.winfo_rooty() + self.winfo_height() + 4
        width = max(self.winfo_width(), 140)

        popup = ctk.CTkToplevel(self)
        popup.withdraw()
        popup.overrideredirect(True)
        try:
            popup.attributes("-topmost", True)
        except Exception:
            pass

        # Transparent outer background for crisp rounded card corners on Windows
        trans_key = "#010101"
        try:
            popup.configure(fg_color=trans_key)
            popup.wm_attributes("-transparentcolor", trans_key)
        except Exception:
            pass

        card = ctk.CTkFrame(
            popup,
            corner_radius=5,
            border_width=1,
            border_color=("#94a3b8", "#3b475c"),
            fg_color=("#ffffff", "#1a202c"),
        )
        card.pack(fill="both", expand=True)

        use_scroll = len(self._values) > 7
        if use_scroll:
            container = ctk.CTkScrollableFrame(
                card,
                fg_color="transparent",
                width=width - 16,
                height=268,
            )
            container.pack(fill="both", expand=True, padx=6, pady=6)
        else:
            container = ctk.CTkFrame(card, fg_color="transparent")
            container.pack(fill="both", expand=True, padx=6, pady=6)

        current_val = self.variable.get()
        for idx, item in enumerate(self._values):
            is_selected = item == current_val
            prefix = "✓  " if is_selected else "     "
            btn = ctk.CTkButton(
                container,
                text=f"{prefix}{item}",
                height=34,
                corner_radius=4,
                anchor="w",
                font=self._font if is_selected else self._dropdown_font,
                fg_color=("#eff6ff", "#24344d") if is_selected else "transparent",
                hover_color=("#e0f2fe", "#2d405e") if is_selected else ("#f1f5f9", "#252e3f"),
                text_color=("#1d4ed8", "#60a5fa") if is_selected else ("gray15", "gray90"),
                command=lambda val=item: self._select_item(val),
            )
            btn.pack(fill="x", pady=(0 if idx == 0 else 2, 0))

        popup.update_idletasks()
        pop_h = popup.winfo_reqheight()
        screen_h = self.winfo_screenheight()
        if y + pop_h > screen_h - 40:
            y = max(10, self.winfo_rooty() - pop_h - 4)

        # Call tk.Toplevel.geometry directly to avoid CTk double-scaling on high-DPI Windows
        tk.Toplevel.geometry(popup, f"{width}x{pop_h}+{x}+{y}")
        popup.deiconify()
        popup.lift()

        self._popup = popup
        self._arrow_lbl.configure(text="▴")
        self.configure(border_color=("#3b82f6", "#3b82f6"))

        popup.bind("<Escape>", lambda _e: self._close_popup())
        self.after(50, lambda: self._bind_outside_close(root, popup))

    def _bind_outside_close(self, root, popup):
        if self._popup is not popup or not popup.winfo_exists():
            return
        self._outside_bind_id = root.bind("<Button-1>", self._on_root_click, add="+")
        self._esc_bind_id = root.bind("<Escape>", lambda _e: self._close_popup(), add="+")
        self._cfg_bind_id = root.bind("<Configure>", self._on_root_configure, add="+")

    def _on_root_configure(self, event):
        if event.widget == self.winfo_toplevel():
            self._close_popup()

    def _on_root_click(self, event):
        if self._popup is None or not self._popup.winfo_exists():
            return
        w_str = str(event.widget)
        if w_str.startswith(str(self)) or w_str.startswith(str(self._popup)):
            return
        self._close_popup()

    def _select_item(self, value: str):
        self.variable.set(value)
        self._close_popup()
        if self._command:
            self._command(value)

    def _close_popup(self):
        try:
            root = self.winfo_toplevel()
            if self._outside_bind_id is not None:
                root.unbind("<Button-1>", self._outside_bind_id)
            if self._esc_bind_id is not None:
                root.unbind("<Escape>", self._esc_bind_id)
            if self._cfg_bind_id is not None:
                root.unbind("<Configure>", self._cfg_bind_id)
        except Exception:
            pass
        self._outside_bind_id = None
        self._esc_bind_id = None
        self._cfg_bind_id = None
        if self._popup is not None:
            try:
                if self._popup.winfo_exists():
                    self._popup.destroy()
            except Exception:
                pass
            self._popup = None
        try:
            self._arrow_lbl.configure(text="▾")
            self.configure(border_color=("#cbd5e1", "#334155"))
        except Exception:
            pass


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
        self.pause_event: Optional[threading.Event] = None
        self.stop_event: Optional[threading.Event] = None
        self.pause_started_at: Optional[float] = None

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
        self.instansi_var = tk.StringVar(value="")
        self.instansi_data: Optional[Dict[str, str]] = None  # Data instansi dari RDM (domain, nama_sekolah, npsn, status, jenjang, alamat)
        # User profile data (populated after login)
        self.profile_name: str = ""
        self.profile_username: str = ""
        self.profile_subjects: List[str] = []
        self.profile_walas: Optional[str] = None
        self.profile_classes: List[Dict[str, str]] = []
        self._login_prompt_dialog: Optional[LoginPromptDialog] = None
        self._silent_login_mode: bool = False
        self.timer_var = tk.StringVar(value="⏱ 00:00")
        self.run_started_at: Optional[float] = None
        self.timer_active = False
        self.current_time_var = tk.StringVar(value="")
        self._update_current_time()  # Initial update

        # Settings (.env) state
        self._syncing_urls = False
        self.env_rdm_url = tk.StringVar()
        self.env_login_url = tk.StringVar()
        self.env_rdm_url.trace_add("write", lambda *_: self._sync_login_from_rdm())
        self.env_login_url.trace_add("write", lambda *_: self._sync_rdm_from_login())
        self.env_username = tk.StringVar()
        self.env_password = tk.StringVar()
        self.show_password_var = tk.BooleanVar(value=False)
        self.prevent_sleep_var = tk.BooleanVar(value=True)

        # Bobot settings (RDM Guru Multi-Kelas)
        self.set_bobot_var = tk.BooleanVar(value=False)
        self.bobot_jam_var = tk.StringVar(value="2")
        self.bobot_sumatif_var = tk.StringVar(value="7")
        self.bobot_sas_var = tk.StringVar(value="3")
        self.bobot_preview_var = tk.StringVar(value="(70% / 30%)")
        self.bobot_sumatif_var.trace_add("write", lambda *_: self._update_bobot_preview())
        self.bobot_sas_var.trace_add("write", lambda *_: self._update_bobot_preview())
        self.nilai_mode_var = tk.StringVar(value="Semua (Sumatif & SAS)")
        self.delay_op_var = tk.StringVar(value="2.0")
        self.delay_class_var = tk.StringVar(value="3.0")

        # Download Center state
        self.dl_output_dir_var = tk.StringVar(value=str(DATA_DIR / "Download_RDM"))
        self.dl_headless_var = tk.BooleanVar(value=True)
        self.dl_folder_struct_var = tk.StringVar(value="Per Jenis Dokumen")
        self.dl_tahun_var = tk.StringVar(value="Otomatis (Aktif)")
        self.dl_semester_var = tk.StringVar(value="Otomatis (Aktif)")
        self.dl_periods_loaded = False
        self.dl_scope_var = tk.StringVar(value="all")
        self.dl_doc_vars: Dict[str, tk.BooleanVar] = {
            "rapor": tk.BooleanVar(value=True),
            "nilai": tk.BooleanVar(value=True),
            "sampul": tk.BooleanVar(value=False),
            "identitas": tk.BooleanVar(value=False),
            "legger_pdf": tk.BooleanVar(value=False),
            "legger_excel": tk.BooleanVar(value=False),
            "legger_detail": tk.BooleanVar(value=False),
            "template_rdm": tk.BooleanVar(value=False),
            "biodata_siswa": tk.BooleanVar(value=False),
            "data_guru_aktif": tk.BooleanVar(value=False),
        }
        self.dl_classes_data: List[Dict[str, Any]] = []
        self.dl_class_vars: Dict[str, tk.BooleanVar] = {}
        self.dl_is_running = False
        self.dl_cancel_event = threading.Event()
        self.dl_status_var = tk.StringVar(value="Siap mengunduh dokumen RDM.")

        self._build_layout()
        self._apply_prevent_sleep(self.prevent_sleep_var.get())
        self._load_forms()
        self._load_env_settings()
        self._init_security()  # Initialize single-login enforcement
        self._show_page("run")

        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self.after(100, self._poll_queue)
        self.after(200, self._startup_auth_flow)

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
        self.sidebar = ctk.CTkFrame(self, width=220, corner_radius=0)
        self.sidebar.grid(row=0, column=0, rowspan=3, sticky="nsew")
        self.sidebar.grid_columnconfigure(0, weight=1)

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
        ).grid(row=1, column=0, padx=20, pady=(0, 18), sticky="w")

        self.nav_buttons: Dict[str, ctk.CTkButton] = {}
        nav_items = [
            ("run", "▶  Otomatisasi"),
            ("download", "📥  Pusat Download"),
            ("profile", "👤  Profil"),
            ("settings", "⚙  Pengaturan Akun"),
            ("guide", "ℹ  Panduan Singkat"),
        ]
        nav_start_row = 2
        for idx, (key, label) in enumerate(nav_items, start=nav_start_row):
            btn = ctk.CTkButton(
                self.sidebar,
                text=label,
                height=38,
                corner_radius=8,
                anchor="w",
                font=self.font_body_bold,
                command=lambda k=key: self._show_page(k),
            )
            btn.grid(row=idx, column=0, padx=16, pady=4, sticky="ew")
            self.nav_buttons[key] = btn

        # Empty spacer row pushes bottom controls down without colliding with nav items
        spacer_row = nav_start_row + len(nav_items)
        self.sidebar.grid_rowconfigure(spacer_row, weight=1)

        ctk.CTkFrame(
            self.sidebar,
            height=1,
            fg_color=("gray80", "gray26"),
        ).grid(row=spacer_row + 1, column=0, padx=16, pady=(8, 12), sticky="ew")

        # Prevent Sleep & Appearance switches at bottom of sidebar
        sidebar_bottom = ctk.CTkFrame(self.sidebar, fg_color="transparent")
        sidebar_bottom.grid(row=spacer_row + 2, column=0, padx=20, pady=(0, 20), sticky="sew")

        self.prevent_sleep_switch = ctk.CTkSwitch(
            sidebar_bottom,
            text="Prevent Sleep",
            font=self.font_body,
            variable=self.prevent_sleep_var,
            command=self._toggle_prevent_sleep,
        )
        self.prevent_sleep_switch.pack(anchor="w", pady=(0, 10))

        self.dark_switch = ctk.CTkSwitch(
            sidebar_bottom,
            text="Dark Mode",
            font=self.font_body,
            variable=self.dark_mode_var,
            command=self._toggle_appearance,
        )
        self.dark_switch.pack(anchor="w")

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

        self.instansi_badge = ctk.CTkLabel(
            header_right,
            textvariable=self.instansi_var,
            font=self.font_small,
            corner_radius=8,
            fg_color=("#4b5563", "#374151"),
            text_color="white",
            padx=10,
            pady=5,
        )
        self.instansi_badge.pack(side="left", padx=(8, 0))
        self.instansi_badge.pack_forget()  # Hidden by default

        # --- Main Content Container ---
        self.content_area = ctk.CTkFrame(self, corner_radius=0, fg_color="transparent")
        self.content_area.grid(row=1, column=1, sticky="nsew", padx=18, pady=(12, 8))
        self.content_area.grid_rowconfigure(0, weight=1)
        self.content_area.grid_columnconfigure(0, weight=1)

        self.pages: Dict[str, ctk.CTkFrame] = {}
        self._build_run_page()
        self._build_download_page()
        self._build_profile_page()
        self._build_settings_page()
        self._build_guide_page()

        # --- Bottom Status Bar ---
        status_bar = ctk.CTkFrame(self, height=30, corner_radius=0)
        status_bar.grid(row=2, column=1, sticky="ew")
        status_bar.grid_columnconfigure(0, weight=1)  # Status message (expands)
        status_bar.grid_columnconfigure(1, weight=0)  # Current time (fixed)
        status_bar.grid_columnconfigure(2, weight=0)  # Version info (fixed)
        ctk.CTkLabel(
            status_bar,
            textvariable=self.status_var,
            font=self.font_small,
            anchor="w",
        ).grid(row=0, column=0, padx=16, pady=4, sticky="w")

        # Current time in the middle of status bar
        self.current_time_badge = ctk.CTkLabel(
            status_bar,
            textvariable=self.current_time_var,
            font=self.font_mono,
            corner_radius=6,
            fg_color=("gray82", "gray22"),
            padx=10,
            pady=2,
        )
        self.current_time_badge.grid(row=0, column=1, padx=8, pady=4)

        ctk.CTkLabel(
            status_bar,
            text=f"v{rdm_main.__version__}  |  {rdm_main.__copyright__}",
            font=self.font_small,
            text_color=("gray50", "gray55"),
            anchor="e",
        ).grid(row=0, column=2, padx=16, pady=4, sticky="e")

    def _show_page(self, page_key: str):
        titles = {
            "run": "Otomatisasi Formulir",
            "download": "Pusat Download Dokumen RDM",
            "profile": "Profil Akun & Instansi",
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

        if page_key == "download" and not self.dl_periods_loaded and self.env_login_url.get().strip():
            self._dl_start_fetch_periods(silent=True)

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

    def _init_security(self):
        """Initialize single-login enforcement (mutex + credential fingerprint)."""
        self.security = None
        try:
            # Build config from .env
            from dotenv import dotenv_values
            env_values = dotenv_values(ENV_FILE) if ENV_FILE.exists() else {}
            config = {
                "ENFORCE_SINGLE_LOGIN": env_values.get("ENFORCE_SINGLE_LOGIN", "true"),
            }
            self.security = SecurityManager(config=config)

            # Acquire app mutex (prevent multiple instances on same machine)
            if not self.security.acquire_mutex():
                messagebox.showerror(
                    "Aplikasi Sudah Berjalan",
                    "RDM Auto Filler sudah berjalan di latar belakang.\n\nHanya diperbolehkan satu instance per komputer."
                )
                self.after(100, self.destroy)
                return

            # Start heartbeat to keep lock file fresh
            self._security_heartbeat()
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
        page.grid_rowconfigure(3, weight=1, minsize=170)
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
        form_row = ctk.CTkFrame(card_src, fg_color="transparent")
        form_row.grid(row=1, column=1, padx=(0, 8), pady=6, sticky="ew")

        self.form_menu = ModernDropdown(
            form_row,
            variable=self.selected_form_var,
            values=["Memuat..."],
            font=self.font_body_bold,
            dropdown_font=self.font_body,
            command=self._on_form_selected,
        )
        self.form_menu.pack(side="left", fill="x", expand=True)

        ctk.CTkButton(
            form_row,
            text="↻ Muat Ulang",
            width=116,
            height=38,
            corner_radius=10,
            font=self.font_body,
            fg_color=("gray75", "gray28"),
            hover_color=("gray65", "gray36"),
            text_color=("gray10", "gray95"),
            command=self._load_forms,
        ).pack(side="left", padx=(8, 0))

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

        file_btn_box = ctk.CTkFrame(card_src, fg_color="transparent")
        file_btn_box.grid(row=3, column=2, padx=(0, 16), pady=(4, 14), sticky="e")

        ctk.CTkButton(
            file_btn_box,
            text="Pilih File...",
            width=96,
            font=self.font_body_bold,
            command=self._browse_data_file,
        ).pack(side="left", padx=(0, 6))

        ctk.CTkButton(
            file_btn_box,
            text="👁 Preview",
            width=90,
            font=self.font_body,
            fg_color=("gray75", "gray28"),
            hover_color=("gray65", "gray36"),
            text_color=("gray10", "gray95"),
            command=self._preview_data_file,
        ).pack(side="left", padx=(0, 6))

        self.btn_gen_template = ctk.CTkButton(
            file_btn_box,
            text="📥 Template RDM",
            width=128,
            font=self.font_body_bold,
            fg_color=("#1f6e43", "#1e5631"),
            hover_color=("#175634", "#174225"),
            command=self._start_generate_template,
        )
        self.btn_gen_template.pack(side="left", padx=(0, 6))

        self.btn_auto_legger = ctk.CTkButton(
            file_btn_box,
            text="📊 Auto Legger",
            width=124,
            font=self.font_body_bold,
            fg_color=("#1f4e78", "#1a3f63"),
            hover_color=("#163a59", "#132f4a"),
            command=self._start_download_legger,
        )
        self.btn_auto_legger.pack(side="left")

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
        self.browser_menu = ModernDropdown(
            card_opt,
            variable=self.browser_choice_var,
            values=["auto", "chrome", "msedge", "firefox", "chromium"],
            font=self.font_body_bold,
            dropdown_font=self.font_body,
            width=148,
        )
        self.browser_menu.grid(row=2, column=3, padx=(0, 16), pady=(8, 10), sticky="w")

        # Row 3: Optional Bobot Settings for Guru Multi-Kelas
        bobot_row = ctk.CTkFrame(card_opt, fg_color="transparent")
        bobot_row.grid(row=3, column=0, columnspan=4, padx=16, pady=(0, 14), sticky="ew")
        self.bobot_row = bobot_row

        ctk.CTkSwitch(
            bobot_row,
            text="Atur Bobot Nilai",
            font=self.font_body,
            variable=self.set_bobot_var,
            command=self._toggle_bobot_inputs,
        ).pack(side="left", padx=(0, 14))

        ctk.CTkLabel(bobot_row, text="Jam/Minggu:", font=self.font_small).pack(side="left", padx=(0, 4))
        self.bobot_jam_entry = ctk.CTkEntry(
            bobot_row, textvariable=self.bobot_jam_var, width=48, font=self.font_body, justify="center"
        )
        self.bobot_jam_entry.pack(side="left", padx=(0, 12))

        ctk.CTkLabel(bobot_row, text="Sumatif:", font=self.font_small).pack(side="left", padx=(0, 4))
        self.bobot_sumatif_entry = ctk.CTkEntry(
            bobot_row, textvariable=self.bobot_sumatif_var, width=48, font=self.font_body, justify="center"
        )
        self.bobot_sumatif_entry.pack(side="left", padx=(0, 12))

        ctk.CTkLabel(bobot_row, text="SAS:", font=self.font_small).pack(side="left", padx=(0, 4))
        self.bobot_sas_entry = ctk.CTkEntry(
            bobot_row, textvariable=self.bobot_sas_var, width=48, font=self.font_body, justify="center"
        )
        self.bobot_sas_entry.pack(side="left", padx=(0, 10))

        self.bobot_preview_label = ctk.CTkLabel(
            bobot_row,
            textvariable=self.bobot_preview_var,
            font=self.font_small,
            text_color=("gray45", "gray65"),
        )
        self.bobot_preview_label.pack(side="left")
        self._toggle_bobot_inputs()

        # Row 4: Mode Nilai (Semua / Sumatif Saja / SAS Saja) for Guru Multi-Kelas
        mode_row = ctk.CTkFrame(card_opt, fg_color="transparent")
        mode_row.grid(row=4, column=0, columnspan=4, padx=16, pady=(0, 14), sticky="ew")
        self.mode_row = mode_row

        ctk.CTkLabel(mode_row, text="Bagian Nilai:", font=self.font_body).pack(side="left", padx=(0, 10))
        self.nilai_mode_seg = ctk.CTkSegmentedButton(
            mode_row,
            values=["Semua (Sumatif & SAS)", "Sumatif Saja", "SAS / ASAS Saja"],
            variable=self.nilai_mode_var,
            font=self.font_small,
        )
        self.nilai_mode_seg.pack(side="left", padx=(0, 18))

        ctk.CTkLabel(mode_row, text="Jeda Operasi (dtk):", font=self.font_small).pack(side="left", padx=(0, 4))
        self.delay_op_entry = ctk.CTkEntry(
            mode_row, textvariable=self.delay_op_var, width=50, font=self.font_body, justify="center"
        )
        self.delay_op_entry.pack(side="left", padx=(0, 12))

        ctk.CTkLabel(mode_row, text="Jeda Kelas (dtk):", font=self.font_small).pack(side="left", padx=(0, 4))
        self.delay_class_entry = ctk.CTkEntry(
            mode_row, textvariable=self.delay_class_var, width=50, font=self.font_body, justify="center"
        )
        self.delay_class_entry.pack(side="left")

        # Action Buttons + Progressbar
        action_bar = ctk.CTkFrame(page, fg_color="transparent")
        action_bar.grid(row=2, column=0, sticky="ew", pady=(0, 10))
        action_bar.grid_columnconfigure(0, weight=1)

        btn_row = ctk.CTkFrame(action_bar, fg_color="transparent")
        btn_row.grid(row=0, column=0, sticky="ew")

        self.btn_start = ctk.CTkButton(
            btn_row,
            text="▶  Mulai",
            height=38,
            width=100,
            font=self.font_body_bold,
            command=lambda: self._start_automation(dry_run=False),
        )
        self.btn_start.pack(side="left", padx=(0, 6))

        self.btn_dry_run = ctk.CTkButton(
            btn_row,
            text="✓  Validasi",
            height=38,
            width=105,
            font=self.font_body,
            fg_color=("gray75", "gray28"),
            hover_color=("gray65", "gray36"),
            text_color=("gray10", "gray95"),
            command=lambda: self._start_automation(dry_run=True),
        )
        self.btn_dry_run.pack(side="left", padx=(0, 6))

        self.btn_pause = ctk.CTkButton(
            btn_row,
            text="||  Jeda",
            height=38,
            width=92,
            font=self.font_body_bold,
            fg_color=("#d97706", "#b45309"),
            hover_color=("#b45309", "#92400e"),
            text_color="white",
            state="disabled",
            command=self._toggle_pause,
        )
        self.btn_pause.pack(side="left", padx=(0, 6))

        self.btn_stop = ctk.CTkButton(
            btn_row,
            text="■  Stop",
            height=38,
            width=85,
            font=self.font_body_bold,
            fg_color="#b83b3b",
            hover_color="#962d2d",
            text_color="white",
            state="disabled",
            command=self._stop_automation,
        )
        self.btn_stop.pack(side="left", padx=(0, 6))

        self.btn_close_browser = ctk.CTkButton(
            btn_row,
            text="✕  Tutup",
            height=38,
            width=92,
            font=self.font_body_bold,
            fg_color="#b83b3b",
            hover_color="#962d2d",
            state="disabled",
            command=self._close_kept_browser,
        )
        self.btn_close_browser.pack(side="left", padx=(0, 6))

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

        ctk.CTkButton(
            btn_row,
            text="💾 Simpan Log",
            height=38,
            width=112,
            font=self.font_body,
            fg_color="transparent",
            border_width=1,
            text_color=("gray20", "gray85"),
            command=self._save_log,
        ).pack(side="right", padx=(0, 6))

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
    # Page 1B: Pusat Download Dokumen RDM
    # ------------------------------------------------------------------
    def _build_download_page(self):
        page = ctk.CTkFrame(self.content_area, fg_color="transparent")
        page.grid_columnconfigure(0, weight=1)
        page.grid_rowconfigure(3, weight=1, minsize=170)
        self.pages["download"] = page

        # Card 1: Folder & Options
        card_cfg = ctk.CTkFrame(page, corner_radius=12)
        card_cfg.grid(row=0, column=0, sticky="ew", pady=(0, 8))
        card_cfg.grid_columnconfigure(1, weight=1)

        ctk.CTkLabel(
            card_cfg,
            text="1. Folder Tujuan & Pengaturan",
            font=self.font_h2,
        ).grid(row=0, column=0, columnspan=3, padx=16, pady=(10, 6), sticky="w")

        ctk.CTkLabel(card_cfg, text="Folder Simpan", width=115, anchor="w", font=self.font_body).grid(
            row=1, column=0, padx=(16, 8), pady=4, sticky="w"
        )
        ctk.CTkEntry(
            card_cfg,
            textvariable=self.dl_output_dir_var,
            font=self.font_body,
            height=34,
        ).grid(row=1, column=1, padx=(0, 8), pady=4, sticky="ew")

        folder_btns = ctk.CTkFrame(card_cfg, fg_color="transparent")
        folder_btns.grid(row=1, column=2, padx=(0, 16), pady=4, sticky="e")

        ctk.CTkButton(
            folder_btns,
            text="Pilih Folder...",
            width=105,
            height=34,
            font=self.font_body_bold,
            command=self._dl_browse_output_dir,
        ).pack(side="left", padx=(0, 6))

        ctk.CTkButton(
            folder_btns,
            text="📂 Buka",
            width=74,
            height=34,
            font=self.font_body,
            fg_color=("gray75", "gray28"),
            hover_color=("gray65", "gray36"),
            text_color=("gray10", "gray95"),
            command=self._dl_open_output_dir,
        ).pack(side="left")

        ctk.CTkLabel(card_cfg, text="Struktur Folder", width=115, anchor="w", font=self.font_body).grid(
            row=2, column=0, padx=(16, 8), pady=4, sticky="w"
        )
        opt_row = ctk.CTkFrame(card_cfg, fg_color="transparent")
        opt_row.grid(row=2, column=1, columnspan=2, padx=(0, 16), pady=4, sticky="ew")

        ctk.CTkOptionMenu(
            opt_row,
            values=["Per Jenis Dokumen", "Per Kelas"],
            variable=self.dl_folder_struct_var,
            width=175,
            height=30,
            font=self.font_body,
        ).pack(side="left", padx=(0, 20))

        ctk.CTkSwitch(
            opt_row,
            text="Mode Headless (tanpa tampilan browser)",
            font=self.font_body,
            variable=self.dl_headless_var,
        ).pack(side="left")

        ctk.CTkLabel(card_cfg, text="Tahun Pelajaran", width=115, anchor="w", font=self.font_body).grid(
            row=3, column=0, padx=(16, 8), pady=(4, 10), sticky="w"
        )
        period_row = ctk.CTkFrame(card_cfg, fg_color="transparent")
        period_row.grid(row=3, column=1, columnspan=2, padx=(0, 16), pady=(4, 10), sticky="ew")

        self.dl_tahun_menu = ctk.CTkOptionMenu(
            period_row,
            values=["Otomatis (Aktif)"],
            variable=self.dl_tahun_var,
            width=175,
            height=30,
            font=self.font_body,
            command=self._dl_on_period_change,
        )
        self.dl_tahun_menu.pack(side="left", padx=(0, 20))

        ctk.CTkLabel(period_row, text="Semester:", font=self.font_body).pack(side="left", padx=(0, 8))
        self.dl_semester_menu = ctk.CTkOptionMenu(
            period_row,
            values=["Otomatis (Aktif)", "Ganjil", "Genap"],
            variable=self.dl_semester_var,
            width=145,
            height=30,
            font=self.font_body,
            command=self._dl_on_period_change,
        )
        self.dl_semester_menu.pack(side="left", padx=(0, 12))

        self.btn_dl_refresh_periods = ctk.CTkButton(
            period_row,
            text="↻ Muat Tahun",
            width=112,
            height=30,
            font=self.font_small,
            fg_color=("gray75", "gray28"),
            hover_color=("gray65", "gray36"),
            text_color=("gray10", "gray95"),
            command=lambda: self._dl_start_fetch_periods(silent=False),
        )
        self.btn_dl_refresh_periods.pack(side="left")

        # Card 2: Document Selection
        card_doc = ctk.CTkFrame(page, corner_radius=12)
        card_doc.grid(row=1, column=0, sticky="ew", pady=(0, 10))
        card_doc.grid_columnconfigure((0, 1, 2, 3), weight=1)

        doc_hdr = ctk.CTkFrame(card_doc, fg_color="transparent")
        doc_hdr.grid(row=0, column=0, columnspan=4, padx=16, pady=(10, 6), sticky="ew")
        ctk.CTkLabel(doc_hdr, text="2. Pilih Dokumen RDM (Cetak Rapor Proktor)", font=self.font_h2).pack(side="left")
        ctk.CTkButton(
            doc_hdr,
            text="Reset",
            width=64,
            height=26,
            font=self.font_small,
            fg_color="transparent",
            border_width=1,
            text_color=("gray20", "gray85"),
            command=lambda: self._dl_set_all_docs(False),
        ).pack(side="right", padx=(6, 0))
        ctk.CTkButton(
            doc_hdr,
            text="Pilih Semua",
            width=88,
            height=26,
            font=self.font_small,
            fg_color=("gray75", "gray28"),
            hover_color=("gray65", "gray36"),
            text_color=("gray10", "gray95"),
            command=lambda: self._dl_set_all_docs(True),
        ).pack(side="right")

        doc_items = [
            ("rapor", "📄 Rapor (Semua Rapor)"),
            ("nilai", "📊 Nilai (Semua Nilai)"),
            ("sampul", "📕 Sampul"),
            ("identitas", "🪪 Identitas"),
            ("legger_pdf", "📑 Legger PDF"),
            ("legger_excel", "📗 Legger Excel (.xlsx)"),
            ("legger_detail", "📊 Legger Detail Per Mapel (.xlsx)"),
            ("template_rdm", "📝 Template RDM (.xlsx)"),
            ("biodata_siswa", "👤 Biodata Siswa (.xlsx)"),
            ("data_guru_aktif", "👨‍🏫 Data Guru Aktif (.xlsx)"),
        ]
        total_doc_rows = (len(doc_items) + 3) // 4
        for idx, (key, text_lbl) in enumerate(doc_items):
            r_pos = 1 + (idx // 4)
            c_pos = idx % 4
            pad_b = (0, 10) if r_pos == total_doc_rows else (0, 4)
            ctk.CTkCheckBox(
                card_doc,
                text=text_lbl,
                variable=self.dl_doc_vars[key],
                font=self.font_body,
            ).grid(row=r_pos, column=c_pos, padx=16, pady=pad_b, sticky="w")

        # Card 3: Class Filter
        card_cls = ctk.CTkFrame(page, corner_radius=12)
        card_cls.grid(row=2, column=0, sticky="ew", pady=(0, 8))
        card_cls.grid_columnconfigure(0, weight=1)

        cls_hdr = ctk.CTkFrame(card_cls, fg_color="transparent")
        cls_hdr.grid(row=0, column=0, padx=16, pady=(10, 6), sticky="ew")

        ctk.CTkLabel(cls_hdr, text="3. Target Tingkat & Kelas", font=self.font_h2).pack(side="left", padx=(0, 16))
        ctk.CTkRadioButton(
            cls_hdr,
            text="Semua Kelas",
            variable=self.dl_scope_var,
            value="all",
            font=self.font_body,
            command=self._dl_on_scope_change,
        ).pack(side="left", padx=(0, 14))
        ctk.CTkRadioButton(
            cls_hdr,
            text="Pilih Kelas Tertentu",
            variable=self.dl_scope_var,
            value="selected",
            font=self.font_body,
            command=self._dl_on_scope_change,
        ).pack(side="left")

        self.btn_dl_fetch_classes = ctk.CTkButton(
            cls_hdr,
            text="↻ Ambil Daftar Kelas",
            width=146,
            height=30,
            font=self.font_body_bold,
            fg_color=("#1f4e78", "#1a3f63"),
            hover_color=("#163a59", "#132f4a"),
            command=self._dl_start_fetch_classes,
        )
        self.btn_dl_fetch_classes.pack(side="right")

        self.dl_cls_tools = ctk.CTkFrame(card_cls, fg_color="transparent")
        self.dl_cls_tools.grid(row=1, column=0, padx=16, pady=(0, 4), sticky="ew")
        ctk.CTkButton(
            self.dl_cls_tools,
            text="Centang Semua",
            width=105,
            height=24,
            font=self.font_small,
            fg_color=("gray75", "gray28"),
            hover_color=("gray65", "gray36"),
            text_color=("gray10", "gray95"),
            command=lambda: self._dl_set_all_classes(True),
        ).pack(side="left", padx=(0, 6))
        ctk.CTkButton(
            self.dl_cls_tools,
            text="Hapus Pilihan",
            width=98,
            height=24,
            font=self.font_small,
            fg_color="transparent",
            border_width=1,
            text_color=("gray20", "gray85"),
            command=lambda: self._dl_set_all_classes(False),
        ).pack(side="left")

        self.dl_classes_scroll = ctk.CTkScrollableFrame(card_cls, height=48, corner_radius=8)
        self.dl_classes_scroll.grid(row=2, column=0, padx=16, pady=(0, 8), sticky="ew")
        self.dl_classes_scroll.grid_columnconfigure((0, 1, 2, 3, 4, 5), weight=1)
        try:
            self.dl_classes_scroll._parent_canvas.configure(height=48)
        except Exception:
            pass

        ctk.CTkLabel(
            self.dl_classes_scroll,
            text="Mode 'Semua Kelas' aktif — klik 'Ambil Daftar Kelas' jika ingin memilih kelas tertentu.",
            font=self.font_small,
            text_color=("gray45", "gray60"),
        ).grid(row=0, column=0, columnspan=6, padx=8, pady=8, sticky="w")
        self.dl_cls_tools.grid_remove()

        # Card 4: Action & Log
        card_dl_log = ctk.CTkFrame(page, corner_radius=12)
        card_dl_log.grid(row=3, column=0, sticky="nsew")
        card_dl_log.grid_columnconfigure(0, weight=1)
        card_dl_log.grid_rowconfigure(3, weight=1)

        dl_act_row = ctk.CTkFrame(card_dl_log, fg_color="transparent")
        dl_act_row.grid(row=0, column=0, padx=16, pady=(10, 6), sticky="ew")

        self.btn_dl_start = ctk.CTkButton(
            dl_act_row,
            text="▶  Mulai Download",
            height=38,
            width=170,
            font=self.font_h2,
            fg_color="#1f6e43",
            hover_color="#175634",
            command=self._dl_start_download,
        )
        self.btn_dl_start.pack(side="left", padx=(0, 8))

        self.btn_dl_stop = ctk.CTkButton(
            dl_act_row,
            text="⏹  Hentikan",
            height=38,
            width=120,
            font=self.font_body_bold,
            fg_color="#b83b3b",
            hover_color="#962d2d",
            state="disabled",
            command=self._dl_stop_download,
        )
        self.btn_dl_stop.pack(side="left", padx=(0, 8))

        ctk.CTkButton(
            dl_act_row,
            text="Bersihkan Log",
            height=34,
            width=110,
            font=self.font_body,
            fg_color="transparent",
            border_width=1,
            text_color=("gray20", "gray85"),
            command=self._dl_clear_log,
        ).pack(side="right")

        ctk.CTkButton(
            dl_act_row,
            text="📋 Copy Log",
            height=34,
            width=105,
            font=self.font_body,
            fg_color=("gray75", "gray28"),
            hover_color=("gray65", "gray36"),
            text_color=("gray10", "gray95"),
            command=self._dl_copy_log,
        ).pack(side="right", padx=(0, 6))

        self.dl_progress = ctk.CTkProgressBar(card_dl_log, mode="indeterminate", height=6)
        self.dl_progress.grid(row=1, column=0, padx=16, pady=(0, 4), sticky="ew")
        self.dl_progress.set(0)

        ctk.CTkLabel(
            card_dl_log,
            textvariable=self.dl_status_var,
            font=self.font_small,
            text_color=("gray35", "gray70"),
            anchor="w",
        ).grid(row=2, column=0, padx=16, pady=(2, 6), sticky="w")

        self.dl_log_text = ctk.CTkTextbox(
            card_dl_log,
            height=150,
            font=self.font_mono,
            corner_radius=8,
            state="disabled",
        )
        self.dl_log_text.grid(row=3, column=0, padx=14, pady=(0, 12), sticky="nsew")
        self.dl_log_text.tag_config("ERROR", foreground="#ff6b6b")
        self.dl_log_text.tag_config("SUCCESS", foreground="#51cf66")
        self.dl_log_text.tag_config("WARNING", foreground="#fcc419")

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

        # Update check button
        self.btn_update_check = ctk.CTkButton(
            btn_box,
            text="🔄 Cek Update",
            height=36,
            font=self.font_body,
            fg_color=("#1f6aa5", "#1f6aa5"),
            hover_color=("#1a5a8a", "#1a5a8a"),
            command=self._start_update_check,
        )
        self.btn_update_check.pack(side="left", padx=(10, 0))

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
    # Page 3: Profile
    # ------------------------------------------------------------------
    def _build_profile_page(self):
        page = ctk.CTkFrame(self.content_area, fg_color="transparent")
        page.grid_columnconfigure(0, weight=1)
        page.grid_rowconfigure(1, weight=1)
        self.pages["profile"] = page

        # Header
        header = ctk.CTkFrame(page, fg_color="transparent")
        header.grid(row=0, column=0, sticky="ew", pady=(0, 12))
        header.grid_columnconfigure(1, weight=1)

        ctk.CTkLabel(
            header,
            text="👤  Profil Akun & Instansi",
            font=self.font_h1,
        ).grid(row=0, column=0, padx=20, pady=(12, 4), sticky="w")

        ctk.CTkLabel(
            header,
            text="Informasi akun RDM dan satuan kerja yang sedang digunakan.",
            font=self.font_small,
            text_color=("gray40", "gray65"),
        ).grid(row=1, column=0, padx=20, pady=(0, 8), sticky="w")

        # Refresh button
        self.btn_refresh_profile = ctk.CTkButton(
            header,
            text="↻  Perbarui",
            height=32,
            width=100,
            font=self.font_body,
            fg_color=("gray75", "gray28"),
            hover_color=("gray65", "gray36"),
            text_color=("gray10", "gray95"),
            command=self._refresh_profile,
        )
        self.btn_refresh_profile.grid(row=0, column=1, rowspan=2, padx=20, pady=4, sticky="e")

        # Content container (wraps tightly without empty bottom space)
        content = ctk.CTkFrame(page, corner_radius=12, fg_color=("gray92", "gray17"))
        content.grid(row=1, column=0, sticky="new", padx=20, pady=(0, 20))
        content.grid_columnconfigure(0, weight=1, uniform="profile_cols")
        content.grid_columnconfigure(1, weight=1, uniform="profile_cols")

        self.profile_name_var = tk.StringVar(value="Belum login")
        self.profile_username_var = tk.StringVar(value="-")
        self.profile_mapel_var = tk.StringVar(value="-")
        self.profile_walas_var = tk.StringVar(value="-")
        self.profile_kelas_var = tk.StringVar(value="-")

        self.instansi_nama_var = tk.StringVar(value="Belum terdeteksi")
        self.instansi_domain_var = tk.StringVar(value="-")
        self.instansi_npsn_var = tk.StringVar(value="-")
        self.instansi_status_var = tk.StringVar(value="-")
        self.instansi_jenjang_var = tk.StringVar(value="-")
        self.instansi_alamat_var = tk.StringVar(value="-")

        val_labels: List[ctk.CTkLabel] = []

        def _create_info_card(col: int, title: str, fields: List[Tuple[str, tk.StringVar, bool]], padx: Tuple[int, int]):
            card = ctk.CTkFrame(
                content,
                corner_radius=10,
                fg_color=("gray96", "gray13"),
                border_width=1,
                border_color=("gray82", "gray26"),
            )
            card.grid(row=0, column=col, sticky="nsew", padx=padx, pady=(12, 10))
            card.grid_columnconfigure(1, weight=1)

            ctk.CTkLabel(
                card,
                text=title,
                font=self.font_h2,
            ).grid(row=0, column=0, columnspan=2, padx=16, pady=(14, 8), sticky="w")

            ctk.CTkFrame(
                card,
                height=1,
                fg_color=("gray84", "gray24"),
            ).grid(row=1, column=0, columnspan=2, padx=16, pady=(0, 8), sticky="ew")

            last_idx = len(fields) - 1
            for idx, (label, var, is_mono) in enumerate(fields):
                row_idx = idx + 2
                pad_b = 14 if idx == last_idx else 6
                ctk.CTkLabel(
                    card,
                    text=label,
                    font=self.font_small,
                    text_color=("gray45", "gray60"),
                    anchor="w",
                    width=105,
                ).grid(row=row_idx, column=0, padx=(14, 8), pady=(5, pad_b), sticky="nw")
                val_lbl = ctk.CTkLabel(
                    card,
                    textvariable=var,
                    font=self.font_mono if is_mono else self.font_body_bold,
                    anchor="w",
                    justify="left",
                    wraplength=250,
                )
                val_lbl.grid(row=row_idx, column=1, padx=(0, 14), pady=(5, pad_b), sticky="ew")
                val_labels.append(val_lbl)

        _wrap_job = [None]
        _last_wrap = [250]

        def _apply_profile_wrap():
            _wrap_job[0] = None
            try:
                scale = self._get_window_scaling() or 1.0
            except Exception:
                scale = 1.0
            win_w = self.winfo_width()
            if win_w <= 200:
                return
            logical_w = win_w / scale
            target_wrap = max(220, int((logical_w - 340) / 2 - 180))
            if abs(target_wrap - _last_wrap[0]) >= 16:
                _last_wrap[0] = target_wrap
                for lbl in val_labels:
                    if lbl.winfo_exists():
                        lbl.configure(wraplength=target_wrap)

        def _on_win_resize(event):
            if event.widget is not self:
                return
            if _wrap_job[0] is not None:
                try:
                    self.after_cancel(_wrap_job[0])
                except Exception:
                    pass
            _wrap_job[0] = self.after(150, _apply_profile_wrap)

        self.bind("<Configure>", _on_win_resize, add="+")
        self.after(250, _apply_profile_wrap)

        # --- Column 1: Akun ---
        _create_info_card(
            col=0,
            title="🔐  Akun RDM",
            fields=[
                ("Nama Lengkap", self.profile_name_var, False),
                ("Username", self.profile_username_var, True),
                ("Mata Pelajaran", self.profile_mapel_var, False),
                ("Wali Kelas", self.profile_walas_var, False),
                ("Kelas Mengajar", self.profile_kelas_var, False),
            ],
            padx=(12, 6),
        )

        # --- Column 2: Instansi ---
        _create_info_card(
            col=1,
            title="🏫  Instansi / Satuan Kerja",
            fields=[
                ("Nama Sekolah", self.instansi_nama_var, False),
                ("Domain", self.instansi_domain_var, True),
                ("NPSN", self.instansi_npsn_var, True),
                ("Status", self.instansi_status_var, False),
                ("Jenjang", self.instansi_jenjang_var, False),
                ("Alamat", self.instansi_alamat_var, False),
            ],
            padx=(6, 12),
        )

        # --- Section 3: Aksi (full width below) ---
        card_aksi = ctk.CTkFrame(content, corner_radius=10, fg_color=("gray96", "gray13"), border_width=1, border_color=("gray82", "gray26"))
        card_aksi.grid(row=1, column=0, columnspan=2, sticky="ew", padx=12, pady=(0, 12))
        card_aksi.grid_columnconfigure(0, weight=1)

        ctk.CTkLabel(
            card_aksi,
            text="⚡  Aksi",
            font=self.font_h2,
        ).grid(row=0, column=0, padx=16, pady=(14, 10), sticky="w")

        btn_row = ctk.CTkFrame(card_aksi, fg_color="transparent")
        btn_row.grid(row=1, column=0, padx=16, pady=(0, 14), sticky="ew")
        btn_row.grid_columnconfigure(0, weight=1)
        btn_row.grid_columnconfigure(1, weight=1)
        btn_row.grid_columnconfigure(2, weight=1)

        self.btn_open_rdm = ctk.CTkButton(
            btn_row,
            text="🌐  Buka RDM",
            height=38,
            corner_radius=8,
            font=self.font_body_bold,
            fg_color=("#1f6aa5", "#1f6aa5"),
            hover_color=("#1a5a8a", "#1a5a8a"),
            command=self._open_rdm,
        )
        self.btn_open_rdm.grid(row=0, column=0, padx=(0, 6), sticky="ew")

        self.btn_logout = ctk.CTkButton(
            btn_row,
            text="🚪  Logout / Ganti Akun",
            height=38,
            corner_radius=8,
            font=self.font_body_bold,
            fg_color=("#d97706", "#b45309"),
            hover_color=("#b45309", "#92400e"),
            text_color="white",
            command=self._logout,
        )
        self.btn_logout.grid(row=0, column=1, padx=6, sticky="ew")

        self.btn_clear_session = ctk.CTkButton(
            btn_row,
            text="🗑️  Hapus Session Browser",
            height=38,
            corner_radius=8,
            font=self.font_body_bold,
            fg_color=("gray75", "gray28"),
            hover_color=("gray65", "gray36"),
            text_color=("gray10", "gray95"),
            command=self._clear_browser_session,
        )
        self.btn_clear_session.grid(row=0, column=2, padx=(6, 0), sticky="ew")

        # Initial load
        self._update_profile_display()

    # ------------------------------------------------------------------
    # Logic & Event Handlers
    # ------------------------------------------------------------------
    def _on_slow_mo_changed(self, value: float):
        ms = int(round(value))
        self.slow_mo_var.set(ms)
        self.slow_mo_label_var.set(f"{ms} ms")

    def _toggle_password_visibility(self):
        self.pass_entry.configure(show="" if self.show_password_var.get() else "*")

    def _is_valid_http_base(self, url: str):
        from urllib.parse import urlsplit

        parts = urlsplit((url or "").strip())
        if parts.scheme not in ("http", "https") or not parts.netloc:
            return None
        if "." not in parts.netloc and ":" not in parts.netloc and parts.netloc.lower() != "localhost":
            return None
        return parts

    def _sync_login_from_rdm(self):
        if self._syncing_urls:
            return
        parts = self._is_valid_http_base(self.env_rdm_url.get())
        if not parts:
            return
        from urllib.parse import urlsplit

        base = f"{parts.scheme}://{parts.netloc}"
        cur_login = self.env_login_url.get().strip()
        cur_path = urlsplit(cur_login).path if cur_login else ""
        login_path = cur_path if cur_path and cur_path != "/" else "/login"
        new_login = f"{base}{login_path}"

        self._syncing_urls = True
        try:
            if cur_login != new_login:
                self.env_login_url.set(new_login)
            if getattr(self, "forms_map", None):
                self._on_form_selected()
        finally:
            self._syncing_urls = False

    def _sync_rdm_from_login(self):
        if self._syncing_urls:
            return
        parts = self._is_valid_http_base(self.env_login_url.get())
        if not parts:
            return
        new_rdm = f"{parts.scheme}://{parts.netloc}"
        self._syncing_urls = True
        try:
            if self.env_rdm_url.get().strip().rstrip("/") != new_rdm:
                self.env_rdm_url.set(new_rdm)
            if getattr(self, "forms_map", None):
                self._on_form_selected()
        finally:
            self._syncing_urls = False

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

        if getattr(self, "forms_map", None):
            self._on_form_selected()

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
        if getattr(self, "forms_map", None):
            self._on_form_selected()

    def _has_saved_credentials(self) -> bool:
        """Return True if .env has non-placeholder RDM credentials."""
        login_url = self.env_login_url.get().strip()
        username = self.env_username.get().strip()
        password = self.env_password.get()
        if not login_url or not username or not password:
            return False
        if "rdm.sekolah.sch.id" in login_url.lower():
            return False
        if username == "admin_rdm_anda" or password == "password_anda":
            return False
        return True

    @staticmethod
    def _credential_cache_key(login_url: str, username: str, password: str) -> str:
        raw = f"{login_url.strip()}\n{username.strip()}\n{password}"
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()

    def _load_profile_cache(self, login_url: str, username: str, password: str) -> Optional[Dict[str, Any]]:
        if not PROFILE_CACHE_FILE.exists():
            return None
        try:
            data = json.loads(PROFILE_CACHE_FILE.read_text(encoding="utf-8"))
        except Exception:
            return None
        if not isinstance(data, dict):
            return None
        expected_key = self._credential_cache_key(login_url, username, password)
        if data.get("cred_hash") != expected_key:
            return None
        cached_at = float(data.get("cached_at", 0) or 0)
        is_stale = (time.time() - cached_at) > PROFILE_CACHE_TTL_SECONDS
        return {
            "name": data.get("name", username),
            "username": data.get("username", username),
            "subjects": data.get("subjects", []),
            "walas": data.get("walas"),
            "classes": data.get("classes", []),
            "instansi": data.get("instansi", {}),
            "is_stale": is_stale,
        }

    def _save_profile_cache(self, login_url: str, username: str, password: str, payload: Dict[str, Any]) -> None:
        try:
            cache_data = {
                "cred_hash": self._credential_cache_key(login_url, username, password),
                "cached_at": time.time(),
                "name": payload.get("name", username),
                "username": payload.get("username", username),
                "subjects": payload.get("subjects", []),
                "walas": payload.get("walas"),
                "classes": payload.get("classes", []),
                "instansi": payload.get("instansi", {}),
            }
            PROFILE_CACHE_FILE.write_text(json.dumps(cache_data, ensure_ascii=False, indent=2), encoding="utf-8")
        except Exception:
            pass

    @staticmethod
    def _clear_profile_cache() -> None:
        try:
            if PROFILE_CACHE_FILE.exists():
                PROFILE_CACHE_FILE.unlink()
        except Exception:
            pass

    def _apply_login_profile(self, payload: Dict[str, Any], from_cache: bool = False) -> None:
        name = payload.get("name", "")
        uname = payload.get("username", "")
        subjects = payload.get("subjects", [])
        walas = payload.get("walas")
        classes = payload.get("classes", [])
        instansi = payload.get("instansi", {})
        self._update_user_badges(name, uname, subjects, walas, instansi)
        self.profile_name = name
        self.profile_username = uname
        self.profile_subjects = subjects
        self.profile_walas = walas
        self.profile_classes = classes
        self._update_profile_display()
        mapel_info = f" | Mapel: {', '.join(subjects)}" if subjects else ""
        kelas_names = [c.get("kelas", "") for c in classes if c.get("kelas")]
        kelas_info = f" | {len(kelas_names)} Kelas Mengajar" if kelas_names else ""
        walas_info = f" | Wali Kelas: {walas}" if walas else ""
        instansi_info = f" | {instansi.get('nama_sekolah', instansi.get('domain', ''))}" if instansi else ""
        cache_note = " (dari cache)" if from_cache else ""
        self.login_status_var.set(
            f"✓ Login berhasil{cache_note}! Terhubung sebagai {name} ({uname}){instansi_info}{mapel_info}{kelas_info}{walas_info}."
        )
        self.login_status_label.configure(text_color=("#1f6e43", "#51cf66"))
        self.status_var.set(f"Terhubung sebagai {name}{cache_note}.")
        self.login_progress.set(1)
        if getattr(self, "security", None):
            self.security.create_credential_lock(uname)

    def _startup_auth_flow(self):
        """Auto-login from local profile cache if valid, otherwise verify silently or prompt."""
        if self._has_saved_credentials():
            login_url = self.env_login_url.get().strip()
            username = self.env_username.get().strip()
            password = self.env_password.get()
            cached = self._load_profile_cache(login_url, username, password)
            if cached:
                self._apply_login_profile(cached, from_cache=True)
                if cached.get("is_stale"):
                    self._start_login_check(silent=True)
                return
            self._start_login_check(silent=True)
        else:
            self._open_login_prompt()

    def _open_login_prompt(self):
        """Show the login prompt modal if not already open."""
        if self._login_prompt_dialog is not None and self._login_prompt_dialog.winfo_exists():
            self._login_prompt_dialog.lift()
            return
        self._login_prompt_dialog = LoginPromptDialog(self)

    def _start_login_check(self, silent: bool = False) -> bool:
        login_url = self.env_login_url.get().strip()
        username = self.env_username.get().strip()
        password = self.env_password.get()
        if not login_url or not username or not password:
            if not silent:
                messagebox.showerror("Data Belum Lengkap", "Isi Login URL, Username, dan Password terlebih dahulu.")
            return False

        self._sync_env_to_file()
        rdm_main.BROWSER_CHANNEL = self.browser_choice_var.get().strip().lower()

        # Check single-login enforcement (skip interactive prompt on silent startup)
        if not silent and getattr(self, "security", None):
            can_proceed, msg = self.security.check_credential_lock(username)
            if not can_proceed:
                if not messagebox.askyesno("Single Login Enforcement", msg):
                    self.status_var.set("Login dibatalkan: single login enforcement.")
                    return False

        self._silent_login_mode = silent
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
        return True

    def _start_update_check(self):
        """Start checking for application updates from GitHub."""
        self.btn_update_check.configure(state="disabled", text="⏳ Mengecek...")
        self.status_var.set("⏳ Mengecek update aplikasi...")
        self._append_log("[INFO] Mengecek versi terbaru dari GitHub...")

        threading.Thread(
            target=self._update_check_worker,
            daemon=True,
        ).start()

    def _update_check_worker(self):
        """Background worker to check for updates."""
        try:
            import urllib.request
            import urllib.error
            import json
            from dotenv import dotenv_values
            
            # Get repo from .env (with fallback)
            env_values = dotenv_values(ENV_FILE) if ENV_FILE.exists() else {}
            repo = (env_values.get("GITHUB_REPO") or "lutfifuadi/rdm-filler").strip()
            if not repo:
                repo = "lutfifuadi/rdm-filler"
            
            repo_url = f"https://api.github.com/repos/{repo}/releases/latest"
            
            # Optional: GitHub token for higher rate limit or private repos
            headers = {'User-Agent': 'RDM-Auto-Filler'}
            github_token = (env_values.get("GITHUB_TOKEN") or "").strip()
            if github_token:
                headers['Authorization'] = f'Bearer {github_token}'
            
            req = urllib.request.Request(repo_url, headers=headers)
            with urllib.request.urlopen(req, timeout=10) as response:
                data = json.load(response)
                latest_version = data.get('tag_name', '').lstrip('v')
                html_url = data.get('html_url', '')
                body = data.get('body', '')
                assets = data.get('assets', [])

            asset_url = ""
            asset_name = ""
            asset_size = 0
            for asset in assets:
                name = str(asset.get("name", ""))
                if name.lower().endswith(".zip"):
                    asset_url = asset.get("browser_download_url", "")
                    asset_name = name
                    asset_size = int(asset.get("size", 0) or 0)
                    break
                
            current_version = rdm_main.__version__
            
            if self._version_greater(latest_version, current_version):
                self.log_queue.put(("update_available", {
                    "current": current_version,
                    "latest": latest_version,
                    "url": html_url,
                    "changelog": body[:500] if body else "",
                    "asset_url": asset_url,
                    "asset_name": asset_name,
                    "asset_size": asset_size,
                }, None))
            else:
                self.log_queue.put(("update_none", f"Anda sudah menggunakan versi terbaru (v{current_version}).", None))
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                msg = (
                    "Gagal cek update (404 Not Found): Release belum tersedia atau "
                    "repository bersifat private (isi GITHUB_TOKEN di .env jika private)."
                )
            elif exc.code in (401, 403):
                msg = f"Gagal cek update (HTTP {exc.code}): Token tidak valid atau batas akses GitHub API tercapai."
            else:
                msg = f"Gagal cek update: HTTP Error {exc.code}: {exc.reason}"
            self.log_queue.put(("update_error", msg, None))
        except Exception as exc:
            self.log_queue.put(("update_error", f"Gagal cek update: {exc}", None))
        finally:
            self.log_queue.put(("update_check_done", None, None))

    def _version_greater(self, v1: str, v2: str) -> bool:
        """Compare semantic versions (simple)."""
        def parse(v):
            return [int(x) for x in v.split('.') if x.isdigit()]
        p1, p2 = parse(v1), parse(v2)
        for a, b in zip(p1, p2):
            if a != b:
                return a > b
        return len(p1) > len(p2)

    def _start_auto_update(self, payload: dict):
        """Download and apply release update in the background."""
        self.btn_update_check.configure(state="disabled", text="⏳ Mengunduh...")
        self.status_var.set(f"⏳ Mengunduh update v{payload.get('latest', '')}...")
        self._append_log(f"[INFO] Mengunduh {payload.get('asset_name', 'update.zip')}...")

        threading.Thread(
            target=self._auto_update_worker,
            args=(payload,),
            daemon=True,
        ).start()

    def _auto_update_worker(self, payload: dict):
        """Download zip release, extract to temp, and write Windows self-updater script."""
        import shutil
        import tempfile
        import urllib.request
        import zipfile

        temp_dir = Path(tempfile.mkdtemp(prefix="rdm_update_"))
        try:
            asset_url = payload["asset_url"]
            asset_name = payload.get("asset_name") or "RDM_Auto_Filler.zip"
            zip_path = temp_dir / asset_name
            extract_dir = temp_dir / "extracted"

            headers = {"User-Agent": "RDM-Auto-Filler"}
            env_values = dotenv_values(ENV_FILE) if ENV_FILE.exists() else {}
            github_token = (env_values.get("GITHUB_TOKEN") or "").strip()
            if github_token:
                headers["Authorization"] = f"Bearer {github_token}"

            req = urllib.request.Request(asset_url, headers=headers)
            with urllib.request.urlopen(req, timeout=60) as resp:
                total = int(resp.headers.get("Content-Length") or payload.get("asset_size") or 0)
                downloaded = 0
                last_pct = -5
                with open(zip_path, "wb") as f:
                    while True:
                        chunk = resp.read(65536)
                        if not chunk:
                            break
                        f.write(chunk)
                        downloaded += len(chunk)
                        if total > 0:
                            pct = int(downloaded * 100 / total)
                            if pct >= last_pct + 5 or pct == 100:
                                last_pct = pct
                                mb_done = downloaded / (1024 * 1024)
                                mb_total = total / (1024 * 1024)
                                self.log_queue.put((
                                    "update_progress",
                                    f"⏳ Mengunduh update... {pct}% ({mb_done:.1f}/{mb_total:.1f} MB)",
                                    pct,
                                ))

            self.log_queue.put(("update_progress", "📦 Mengekstrak file update...", None))
            with zipfile.ZipFile(zip_path, "r") as zf:
                zf.extractall(extract_dir)

            # Locate folder containing RDM_Auto_Filler.exe
            exe_name = Path(sys.executable).name
            source_dir = None
            if (extract_dir / exe_name).exists():
                source_dir = extract_dir
            else:
                for p in extract_dir.rglob(exe_name):
                    source_dir = p.parent
                    break

            if not source_dir or not source_dir.exists():
                raise FileNotFoundError(f"{exe_name} tidak ditemukan di dalam arsip update.")

            # Never overwrite local .env
            bundled_env = source_dir / ".env"
            if bundled_env.exists():
                bundled_env.unlink()

            bat_path = temp_dir / "apply_update.bat"
            bat_content = (
                "@echo off\n"
                "setlocal\n"
                f'set "PID={os.getpid()}"\n'
                f'set "SRC={source_dir}"\n'
                f'set "DST={BASE_DIR}"\n'
                f'set "EXE={sys.executable}"\n'
                ":wait_loop\n"
                'tasklist /FI "PID eq %PID%" 2>NUL | find "%PID%" >NUL\n'
                "if not errorlevel 1 (\n"
                "    timeout /t 1 /nobreak >NUL\n"
                "    goto wait_loop\n"
                ")\n"
                'robocopy "%SRC%" "%DST%" /E /IS /IT /R:5 /W:1 /XF .env >NUL\n'
                'start "" "%EXE%"\n'
                f'rmdir /S /Q "{temp_dir}" >NUL 2>&1\n'
            )
            bat_path.write_text(bat_content, encoding="utf-8")

            self.log_queue.put(("update_ready_to_apply", str(bat_path), None))
        except Exception as exc:
            shutil.rmtree(temp_dir, ignore_errors=True)
            self.log_queue.put(("update_error", f"Gagal mengunduh update: {exc}", None))
            self.log_queue.put(("update_check_done", None, None))

    def _login_check_worker(self, login_url: str, username: str, password: str):
        try:
            res = asyncio.run(rdm_main.verify_login(login_url, username, password))
            if isinstance(res, dict):
                name = res.get("name", username)
                subjects = res.get("subjects", [])
                walas = res.get("walas")
                classes = res.get("classes", [])
                instansi = res.get("instansi", {})
            else:
                name = str(res)
                subjects = []
                walas = None
                classes = []
                instansi = {}
            self.log_queue.put(
                (
                    "login_ok",
                    {
                        "name": name,
                        "username": username,
                        "subjects": subjects,
                        "walas": walas,
                        "classes": classes,
                        "instansi": instansi,
                    },
                    None,
                )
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
                        display = f"📋  {desc}  ({key})" if desc and desc != key else f"📋  {key}"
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

    def _get_active_rdm_base_url(self) -> str:
        """Return the active RDM base URL from RDM_URL or derived from LOGIN_URL."""
        from urllib.parse import urlsplit

        rdm_url = self.env_rdm_url.get().strip()
        if rdm_url and "rdm.sekolah.sch.id" not in rdm_url.lower():
            return rdm_url
        login_url = self.env_login_url.get().strip()
        if login_url and "rdm.sekolah.sch.id" not in login_url.lower():
            parts = urlsplit(login_url)
            if parts.scheme and parts.netloc:
                return f"{parts.scheme}://{parts.netloc}"
        return rdm_url or rdm_main.RDM_URL

    def _on_form_selected(self, _choice=None):
        key = self.form_display_to_key.get(self.selected_form_var.get())
        if not key or key not in self.forms_map:
            return
        data = self.forms_map[key]
        url = rdm_main.resolve_form_url(data.get("url", "-"), self._get_active_rdm_base_url())
        field_count = len(data.get("fields", {}))
        self.form_info_var.set(f"🔗 Target: {url}   •   🧩 Jumlah field: {field_count}")

        form_nilai_mode = (data.get("nilai_mode") or "").strip().lower()
        if form_nilai_mode == "sumatif":
            self.nilai_mode_var.set("Sumatif Saja")
        elif form_nilai_mode == "sas":
            self.nilai_mode_var.set("SAS / ASAS Saja")
        elif key == "nilai_multi_kelas":
            self.nilai_mode_var.set("Semua (Sumatif & SAS)")

        is_nilai_multi = (
            (data.get("mode") or "").strip().lower() == "guru_multi"
            or key == "nilai_multi_kelas"
            or bool(form_nilai_mode)
        )
        if hasattr(self, "bobot_row") and hasattr(self, "mode_row"):
            if is_nilai_multi:
                self.bobot_row.grid()
                self.mode_row.grid()
            else:
                self.bobot_row.grid_remove()
                self.mode_row.grid_remove()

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

    def _preview_data_file(self):
        filepath = self.data_file_var.get().strip()
        if not filepath or not Path(filepath).exists():
            messagebox.showwarning("File Tidak Ada", "Pilih file Excel/CSV terlebih dahulu.")
            return
        try:
            data = rdm_main.load_data(filepath)
        except Exception as exc:
            messagebox.showerror("Gagal Membaca File", f"Tidak dapat membaca file:\n{exc}")
            return

        if not data:
            messagebox.showinfo("Data Kosong", "File tidak berisi baris data.")
            return

        form_key = self.form_display_to_key.get(self.selected_form_var.get())
        form_def = None
        if form_key and form_key in self.forms_map:
            form_def = rdm_main.FormDefinition(form_key, self.forms_map[form_key])

        cols = list(data[0].keys())
        win = ctk.CTkToplevel(self)
        win.title(f"Preview Data — {Path(filepath).name}")
        win.geometry("860x520")
        win.transient(self)
        win.grab_set()

        summary_lines = [f"Total baris: {len(data)}   •   Total kolom: {len(cols)}"]
        if form_def:
            missing_req = [
                req for req in form_def.get_required_fields()
                if rdm_main.resolve_field_value(data[0], req) is None
            ]
            if missing_req:
                summary_lines.append(f"⚠ Kolom wajib belum terdeteksi di baris 1: {', '.join(missing_req)}")
            else:
                summary_lines.append("✓ Semua kolom wajib terdeteksi.")

        ctk.CTkLabel(
            win, text="\n".join(summary_lines), font=self.font_body_bold, justify="left"
        ).pack(anchor="w", padx=16, pady=(14, 8))

        box = ctk.CTkTextbox(win, font=self.font_mono, wrap="none")
        box.pack(fill="both", expand=True, padx=16, pady=(0, 12))

        show_cols = cols[:8]
        header_line = " | ".join(str(c)[:18].ljust(18) for c in show_cols)
        if len(cols) > 8:
            header_line += f" | (+{len(cols) - 8} kolom)"
        box.insert("end", header_line + "\n" + ("-" * len(header_line)) + "\n")
        for idx, row in enumerate(data[:15], start=1):
            vals = [str(row.get(c, "") if row.get(c, "") is not None else "")[:18].ljust(18) for c in show_cols]
            box.insert("end", f"{idx:02d}. " + " | ".join(vals) + "\n")
        if len(data) > 15:
            box.insert("end", f"\n... dan {len(data) - 15} baris lainnya.\n")
        box.configure(state="disabled")

        ctk.CTkButton(win, text="Tutup", width=100, command=win.destroy).pack(pady=(0, 12))

    def _save_log(self):
        content = self.log_text.get("1.0", "end").strip()
        if not content:
            messagebox.showinfo("Log Kosong", "Belum ada isi log untuk disimpan.")
            return
        filepath = filedialog.asksaveasfilename(
            title="Simpan Log & Laporan Eksekusi",
            defaultextension=".txt",
            initialfile=f"rdm_log_{datetime.now().strftime('%Y%m%d_%H%M%S')}.txt",
            filetypes=[("Text Log", "*.txt"), ("All Files", "*.*")],
        )
        if filepath:
            Path(filepath).write_text(content + "\n", encoding="utf-8")
            self.status_var.set(f"Log tersimpan ke {Path(filepath).name}")

    def _start_generate_template(self):
        if self.is_running:
            messagebox.showwarning("Sedang Berjalan", "Tunggu proses otomatisasi selesai terlebih dahulu.")
            return

        login_url = self.env_login_url.get().strip()
        username = self.env_username.get().strip()
        password = self.env_password.get().strip()
        if not login_url or not username or not password:
            messagebox.showerror(
                "Akun Belum Diisi",
                "Isi Login URL, Username, dan Password di menu 'Pengaturan Akun' terlebih dahulu.",
            )
            self._show_page("settings")
            return

        default_name = f"template_rdm_{username}.xlsx"
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        save_path = filedialog.asksaveasfilename(
            title="Simpan Template Nilai RDM",
            initialdir=str(DATA_DIR),
            initialfile=default_name,
            defaultextension=".xlsx",
            filetypes=[("Excel Workbook", "*.xlsx")],
        )
        if not save_path:
            return

        rdm_main.BROWSER_CHANNEL = self.browser_choice_var.get().strip().lower()
        self.btn_gen_template.configure(state="disabled", text="⏳ Mengambil...")
        self.progress.start()
        self.status_var.set("Login ke RDM dan mengambil daftar kelas & siswa...")
        self._append_log(f"[INFO] Membuat template dari RDM untuk akun {username}...")

        threading.Thread(
            target=self._generate_template_worker,
            args=(login_url, username, password, Path(save_path)),
            daemon=True,
        ).start()

    def _generate_template_worker(self, login_url: str, username: str, password: str, output_path: Path):
        def _on_prog(idx: int, total: int, kelas: str, mapel: str):
            label = f"{kelas} ({mapel})" if mapel else kelas
            self.log_queue.put(
                ("template_progress", f"Mengambil siswa kelas {idx}/{total}: {label}...", None)
            )

        try:
            res = asyncio.run(
                rdm_main.generate_template_from_rdm(
                    login_url=login_url,
                    username=username,
                    password=password,
                    output_path=output_path,
                    on_progress=_on_prog,
                )
            )
            self.log_queue.put(("template_ok", res, None))
        except Exception as exc:
            self.log_queue.put(("template_err", str(exc), None))

    def _start_download_legger(self):
        if self.is_running:
            messagebox.showwarning("Sedang Berjalan", "Tunggu proses otomatisasi selesai terlebih dahulu.")
            return

        login_url = self.env_login_url.get().strip()
        username = self.env_username.get().strip()
        password = self.env_password.get().strip()
        if not login_url or not username or not password:
            messagebox.showerror(
                "Akun Belum Diisi",
                "Isi Login URL, Username, dan Password di menu 'Pengaturan Akun' terlebih dahulu.",
            )
            self._show_page("settings")
            return

        DATA_DIR.mkdir(parents=True, exist_ok=True)
        save_dir = filedialog.askdirectory(
            title="Pilih Folder Simpan Legger Excel RDM",
            initialdir=str(DATA_DIR),
        )
        if not save_dir:
            return

        rdm_main.BROWSER_CHANNEL = self.browser_choice_var.get().strip().lower()
        self.btn_auto_legger.configure(state="disabled", text="⏳ Mengunduh...")
        self.progress.start()
        self.status_var.set("Login ke RDM dan mengunduh Legger Excel...")
        self._append_log(f"[INFO] Mengunduh Legger Excel dari RDM untuk akun {username}...")

        threading.Thread(
            target=self._download_legger_worker,
            args=(login_url, username, password, Path(save_dir)),
            daemon=True,
        ).start()

    def _download_legger_worker(self, login_url: str, username: str, password: str, output_dir: Path):
        def _on_prog(idx: int, total: int, msg: str):
            self.log_queue.put(("legger_progress", msg, None))

        try:
            res = asyncio.run(
                rdm_main.download_legger_from_rdm(
                    login_url=login_url,
                    username=username,
                    password=password,
                    output_dir=output_dir,
                    on_progress=_on_prog,
                )
            )
            self.log_queue.put(("legger_ok", res, None))
        except Exception as exc:
            self.log_queue.put(("legger_err", str(exc), None))

    # ------------------------------------------------------------------
    # Pusat Download Handlers & Workers
    # ------------------------------------------------------------------
    def _dl_browse_output_dir(self):
        current = self.dl_output_dir_var.get().strip() or str(DATA_DIR)
        chosen = filedialog.askdirectory(title="Pilih Folder Tujuan Simpan", initialdir=current)
        if chosen:
            self.dl_output_dir_var.set(chosen)

    def _dl_open_output_dir(self):
        target = Path(self.dl_output_dir_var.get().strip() or str(DATA_DIR))
        target.mkdir(parents=True, exist_ok=True)
        try:
            os.startfile(str(target))
        except Exception as exc:
            messagebox.showerror("Gagal Membuka Folder", str(exc))

    def _dl_set_all_docs(self, checked: bool):
        for var in self.dl_doc_vars.values():
            var.set(checked)

    def _dl_set_all_classes(self, checked: bool):
        for var in self.dl_class_vars.values():
            var.set(checked)

    def _dl_on_scope_change(self):
        scope = self.dl_scope_var.get()
        if scope == "selected":
            self.dl_cls_tools.grid()
            if not self.dl_classes_data:
                self._dl_render_classes()
        else:
            self.dl_cls_tools.grid_remove()
            self._dl_render_classes()

    def _dl_render_classes(self):
        for child in self.dl_classes_scroll.winfo_children():
            child.destroy()

        if self.dl_scope_var.get() == "all":
            self.dl_classes_scroll.configure(height=44)
            ctk.CTkLabel(
                self.dl_classes_scroll,
                text="Mode 'Semua Kelas' aktif — klik 'Ambil Daftar Kelas' jika ingin memilih kelas tertentu.",
                font=self.font_small,
                text_color=("gray45", "gray60"),
            ).grid(row=0, column=0, columnspan=6, padx=8, pady=8, sticky="w")
            return

        self.dl_classes_scroll.configure(height=90)
        if not self.dl_classes_data:
            ctk.CTkLabel(
                self.dl_classes_scroll,
                text="Belum ada daftar kelas. Klik '↻ Ambil Daftar Kelas' untuk memuat kelas dari RDM.",
                font=self.font_small,
                text_color=("gray45", "gray60"),
            ).grid(row=0, column=0, columnspan=6, padx=8, pady=8, sticky="w")
            return

        self.dl_class_vars.clear()
        for idx, cls_item in enumerate(self.dl_classes_data):
            kid = str(cls_item["kelas_id"])
            nama = cls_item.get("nama_kelas", f"Kelas {kid}")
            var = tk.BooleanVar(value=True)
            self.dl_class_vars[kid] = var
            r_idx = idx // 6
            c_idx = idx % 6
            ctk.CTkCheckBox(
                self.dl_classes_scroll,
                text=nama,
                variable=var,
                font=self.font_body,
            ).grid(row=r_idx, column=c_idx, padx=8, pady=4, sticky="w")

    def _dl_copy_log(self):
        content = self.dl_log_text.get("1.0", "end-1c").strip()
        if not content:
            messagebox.showinfo("Log Kosong", "Belum ada isi log untuk disalin.")
            return
        self.clipboard_clear()
        self.clipboard_append(content)
        self.update_idletasks()
        self.dl_status_var.set("Log berhasil disalin ke clipboard.")

    def _dl_clear_log(self):
        self.dl_log_text.configure(state="normal")
        self.dl_log_text.delete("1.0", "end")
        self.dl_log_text.configure(state="disabled")

    def _dl_append_log(self, message: str, tag: str = "INFO"):
        upper = message.upper()
        if "[ERROR]" in upper or "[FAILED]" in upper or "✗" in message or "GAGAL" in upper:
            tag = "ERROR"
        elif "[SUCCESS]" in upper or "✓" in message or "TERSIMPAN:" in upper:
            tag = "SUCCESS"
        elif "[WARNING]" in upper or "⚠" in message or "DILEWATI" in upper:
            tag = "WARNING"

        self.dl_log_text.configure(state="normal")
        if tag != "INFO":
            self.dl_log_text.insert("end", message + "\n", tag)
        else:
            self.dl_log_text.insert("end", message + "\n")
        self.dl_log_text.see("end")
        self.dl_log_text.configure(state="disabled")

    def _dl_on_period_change(self, _value=None):
        """Reset cached class list when Tahun Pelajaran or Semester changes."""
        if self.dl_classes_data:
            self.dl_classes_data = []
            self.dl_class_vars.clear()
            self._dl_render_classes()
            ta_lbl = self.dl_tahun_var.get()
            sem_lbl = self.dl_semester_var.get()
            self._dl_append_log(
                f"[INFO] Periode diubah ke {ta_lbl} / {sem_lbl}. Klik '↻ Ambil Daftar Kelas' jika ingin memilih kelas tertentu."
            )

    def _dl_start_fetch_periods(self, silent: bool = False):
        login_url = self.env_login_url.get().strip()
        if not login_url:
            if not silent:
                messagebox.showerror(
                    "URL RDM Kosong",
                    "Isi Login URL di menu 'Pengaturan Akun' terlebih dahulu.",
                )
                self._show_page("settings")
            return

        self.btn_dl_refresh_periods.configure(state="disabled", text="⏳ Memuat...")
        if not silent:
            self.dl_status_var.set("Mengambil daftar Tahun Pelajaran dari server RDM...")
            self._dl_append_log(f"[INFO] Mengambil daftar Tahun Pelajaran & Semester dari {login_url}...")

        threading.Thread(
            target=self._dl_fetch_periods_worker,
            args=(login_url, silent),
            daemon=True,
        ).start()

    def _dl_fetch_periods_worker(self, login_url: str, silent: bool):
        try:
            data = rdm_main.fetch_rdm_period_options(login_url)
            self.log_queue.put(("dl_periods_ok", data, silent))
        except Exception as exc:
            self.log_queue.put(("dl_periods_err", str(exc), silent))

    def _dl_start_fetch_classes(self):
        if self.is_running or self.dl_is_running:
            messagebox.showwarning("Sedang Berjalan", "Tunggu proses yang sedang berjalan selesai terlebih dahulu.")
            return

        login_url = self.env_login_url.get().strip()
        username = self.env_username.get().strip()
        password = self.env_password.get().strip()
        if not login_url or not username or not password:
            messagebox.showerror(
                "Akun Belum Diisi",
                "Isi Login URL, Username, dan Password di menu 'Pengaturan Akun' terlebih dahulu.",
            )
            self._show_page("settings")
            return

        tahun_ajaran = self.dl_tahun_var.get().strip()
        semester = self.dl_semester_var.get().strip()

        rdm_main.BROWSER_CHANNEL = self.browser_choice_var.get().strip().lower()
        self.btn_dl_fetch_classes.configure(state="disabled", text="⏳ Memuat...")
        self.dl_progress.start()
        self.dl_status_var.set(f"Login ke RDM ({tahun_ajaran} / {semester}) dan mengambil daftar kelas...")
        self._dl_append_log(
            f"[INFO] Mengambil daftar kelas dari RDM untuk akun {username} ({tahun_ajaran} | {semester})..."
        )

        threading.Thread(
            target=self._dl_fetch_classes_worker,
            args=(login_url, username, password, self.dl_headless_var.get(), tahun_ajaran, semester),
            daemon=True,
        ).start()

    def _dl_fetch_classes_worker(
        self,
        login_url: str,
        username: str,
        password: str,
        headless: bool,
        tahun_ajaran: str = "",
        semester: str = "",
    ):
        try:
            classes = asyncio.run(
                rdm_main.fetch_rdm_classes(
                    login_url=login_url,
                    username=username,
                    password=password,
                    headless=headless,
                    tahun_ajaran=tahun_ajaran,
                    semester=semester,
                )
            )
            self.log_queue.put(("dl_fetch_ok", classes, None))
        except Exception as exc:
            self.log_queue.put(("dl_fetch_err", str(exc), None))

    def _dl_start_download(self):
        if self.is_running or self.dl_is_running:
            messagebox.showwarning("Sedang Berjalan", "Tunggu proses yang sedang berjalan selesai terlebih dahulu.")
            return

        login_url = self.env_login_url.get().strip()
        username = self.env_username.get().strip()
        password = self.env_password.get().strip()
        if not login_url or not username or not password:
            messagebox.showerror(
                "Akun Belum Diisi",
                "Isi Login URL, Username, dan Password di menu 'Pengaturan Akun' terlebih dahulu.",
            )
            self._show_page("settings")
            return

        doc_types = [k for k, v in self.dl_doc_vars.items() if v.get()]
        if not doc_types:
            messagebox.showwarning("Dokumen Belum Dipilih", "Centang minimal satu jenis dokumen untuk diunduh.")
            return

        selected_classes: Optional[List[Dict[str, Any]]] = None
        needs_classes = any(dt != "data_guru_aktif" for dt in doc_types)
        if needs_classes and self.dl_scope_var.get() == "selected":
            if not self.dl_classes_data:
                messagebox.showwarning(
                    "Daftar Kelas Kosong",
                    "Klik '↻ Ambil Daftar Kelas' terlebih dahulu atau ubah ke mode 'Semua Kelas'.",
                )
                return
            chosen_ids = {kid for kid, var in self.dl_class_vars.items() if var.get()}
            if not chosen_ids:
                messagebox.showwarning("Kelas Belum Dipilih", "Centang minimal satu kelas yang akan diunduh.")
                return
            selected_classes = [c for c in self.dl_classes_data if str(c["kelas_id"]) in chosen_ids]

        out_dir_str = self.dl_output_dir_var.get().strip() or str(DATA_DIR / "Download_RDM")
        out_dir = Path(out_dir_str)
        folder_struct = "class" if self.dl_folder_struct_var.get() == "Per Kelas" else "doc_type"
        headless = self.dl_headless_var.get()
        tahun_ajaran = self.dl_tahun_var.get().strip()
        semester = self.dl_semester_var.get().strip()

        rdm_main.BROWSER_CHANNEL = self.browser_choice_var.get().strip().lower()
        self.dl_is_running = True
        self.dl_cancel_event.clear()
        self.btn_dl_start.configure(state="disabled", text="⏳ Mengunduh...")
        self.btn_dl_stop.configure(state="normal")
        self.btn_dl_fetch_classes.configure(state="disabled")
        self.dl_progress.start()
        self.dl_status_var.set(f"Memulai proses pengunduhan ({tahun_ajaran} / {semester})...")
        self._dl_append_log(
            f"[INFO] Memulai download ({', '.join(doc_types)}) | Periode: {tahun_ajaran} / {semester} -> {out_dir}"
        )

        threading.Thread(
            target=self._dl_download_worker,
            args=(
                login_url,
                username,
                password,
                out_dir,
                doc_types,
                selected_classes,
                folder_struct,
                headless,
                tahun_ajaran,
                semester,
            ),
            daemon=True,
        ).start()

    def _dl_stop_download(self):
        if not self.dl_is_running:
            return
        self.dl_cancel_event.set()
        self.btn_dl_stop.configure(state="disabled")
        self.dl_status_var.set("Membatalkan proses download...")
        self._dl_append_log("[WARNING] Permintaan pembatalan dikirim. Menunggu langkah saat ini berhenti...", "WARNING")

    def _dl_download_worker(
        self,
        login_url: str,
        username: str,
        password: str,
        output_dir: Path,
        doc_types: List[str],
        selected_classes: Optional[List[Dict[str, Any]]],
        folder_structure: str,
        headless: bool,
        tahun_ajaran: str = "",
        semester: str = "",
    ):
        def _on_prog(idx: int, total: int, msg: str):
            self.log_queue.put(("dl_progress", msg, None))

        try:
            res = asyncio.run(
                rdm_main.download_cetak_rapor_from_rdm(
                    login_url=login_url,
                    username=username,
                    password=password,
                    output_dir=output_dir,
                    doc_types=doc_types,
                    selected_classes=selected_classes,
                    folder_structure=folder_structure,
                    headless=headless,
                    cancel_event=self.dl_cancel_event,
                    on_progress=_on_prog,
                    tahun_ajaran=tahun_ajaran,
                    semester=semester,
                )
            )
            self.log_queue.put(("dl_ok", res, None))
        except Exception as exc:
            self.log_queue.put(("dl_err", str(exc), None))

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
        seen_keys = set()
        is_multi = getattr(form_def, "mode", "standard") == "guru_multi"

        for i, row in enumerate(data):
            for req in required:
                val = rdm_main.resolve_field_value(row, req)
                if val is None or str(val).strip() == "":
                    warnings.append(f"[WARNING] Baris {i + 1}: Kolom wajib '{req}' kosong atau tidak ditemukan")
                    missing_count += 1

            # Check numeric range rules defined in form fields
            for fname, fmeta in form_def.fields.items():
                vrules = fmeta.get("validation") if isinstance(fmeta, dict) else None
                if not isinstance(vrules, dict):
                    continue
                val = rdm_main.resolve_field_value(row, fname)
                if val is None or str(val).strip() == "":
                    continue
                try:
                    num = float(str(val).replace(",", ".").strip())
                    if "min" in vrules and num < float(vrules["min"]):
                        warnings.append(f"[WARNING] Baris {i + 1}: '{fname}' ({num}) di bawah batas minimum ({vrules['min']})")
                        missing_count += 1
                    if "max" in vrules and num > float(vrules["max"]):
                        warnings.append(f"[WARNING] Baris {i + 1}: '{fname}' ({num}) melebihi batas maksimum ({vrules['max']})")
                        missing_count += 1
                except ValueError:
                    warnings.append(f"[WARNING] Baris {i + 1}: '{fname}' ({val}) bukan angka valid")
                    missing_count += 1

            # Duplicate NISN check
            nisn_val = rdm_main.resolve_field_value(row, "nisn")
            if nisn_val is not None and str(nisn_val).strip() != "":
                nisn_key = rdm_main._clean_id(nisn_val)
                if is_multi:
                    kelas_v = str(rdm_main.resolve_field_value(row, "kelas") or "").strip().lower()
                    mapel_v = str(rdm_main.resolve_field_value(row, "mapel") or "").strip().lower()
                    tp_v = str(rdm_main.resolve_field_value(row, "tp_ke") or "").strip().lower()
                    dup_key = (nisn_key, kelas_v, mapel_v, tp_v)
                else:
                    dup_key = nisn_key
                if dup_key in seen_keys:
                    warnings.append(f"[WARNING] Baris {i + 1}: Duplikasi data NISN '{nisn_key}'")
                else:
                    seen_keys.add(dup_key)

        return missing_count, warnings

    def _toggle_bobot_inputs(self):
        state = "normal" if self.set_bobot_var.get() else "disabled"
        for entry in (self.bobot_jam_entry, self.bobot_sumatif_entry, self.bobot_sas_entry):
            entry.configure(state=state)
        self._update_bobot_preview()

    def _update_bobot_preview(self):
        try:
            s = float((self.bobot_sumatif_var.get() or "0").strip())
            a = float((self.bobot_sas_var.get() or "0").strip())
            total = s + a
            if s < 0 or a < 0 or total <= 0:
                self.bobot_preview_var.set("(Rasio tidak valid)")
            else:
                p_sum = round((s / total) * 100)
                p_sas = 100 - p_sum
                self.bobot_preview_var.set(f"(Bobot: {p_sum}% / {p_sas}%)")
        except ValueError:
            self.bobot_preview_var.set("(Isi angka rasio)")

    def _set_running_ui(self, running: bool):
        self.is_running = running
        state = "disabled" if running else "normal"
        self.btn_start.configure(state=state)
        self.btn_dry_run.configure(state=state)
        if running:
            self.btn_pause.configure(
                state="normal",
                text="||  Jeda",
                fg_color=("#d97706", "#b45309"),
                hover_color=("#b45309", "#92400e"),
            )
            self.btn_stop.configure(state="normal")
            self.progress.start()
        else:
            self.btn_pause.configure(
                state="disabled",
                text="||  Jeda",
                fg_color=("#d97706", "#b45309"),
                hover_color=("#b45309", "#92400e"),
            )
            self.btn_stop.configure(state="disabled")
            self.progress.stop()
            self.progress.set(0)
            self.btn_close_browser.configure(state="disabled")

    def _start_automation(self, dry_run: bool):
        if self.is_running or self.dl_is_running:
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

        mode_display = self.nilai_mode_var.get().strip()
        nilai_mode = (
            "sumatif"
            if "Sumatif Saja" in mode_display
            else "sas"
            if "SAS / ASAS Saja" in mode_display
            else "all"
        )
        try:
            delay_op = max(0.0, float((self.delay_op_var.get() or "2.0").replace(",", ".").strip()))
            delay_class = max(0.0, float((self.delay_class_var.get() or "3.0").replace(",", ".").strip()))
        except ValueError:
            messagebox.showerror(
                "Pengaturan Jeda Tidak Valid",
                "Jeda Operasi dan Jeda Kelas harus berupa angka (contoh: 0.5, 1, 2, 3).",
            )
            return

        bobot_cfg = {
            "enabled": bool(self.set_bobot_var.get()),
            "jam": self.bobot_jam_var.get().strip(),
            "sumatif": self.bobot_sumatif_var.get().strip(),
            "sas": self.bobot_sas_var.get().strip(),
            "nilai_mode": nilai_mode,
            "delay_op": delay_op,
            "delay_class": delay_class,
        }
        if bobot_cfg["enabled"]:
            try:
                jam_val = float(bobot_cfg["jam"])
                sum_val = float(bobot_cfg["sumatif"])
                sas_val = float(bobot_cfg["sas"])
                if jam_val < 0 or sum_val < 0 or sas_val < 0 or (sum_val + sas_val) <= 0:
                    raise ValueError("Nilai bobot harus >= 0 dan total Sumatif + SAS > 0.")
            except ValueError as exc:
                messagebox.showerror(
                    "Pengaturan Bobot Tidak Valid",
                    f"Periksa kembali input Jam/Minggu, Sumatif, dan SAS:\n{exc}",
                )
                return

        self.keep_open_stop_event = threading.Event()
        self.pause_event = threading.Event()
        self.stop_event = threading.Event()
        self.pause_started_at = None
        self.run_started_at = time.perf_counter()
        self.timer_active = True
        self.timer_var.set("⏱ 00:00")
        self.user_badge_var.set("👤 Menghubungkan...")
        self.user_badge.configure(fg_color=("gray82", "gray22"), text_color=("gray25", "gray80"))
        self._set_running_ui(True)
        self.status_var.set(f"Menjalankan otomatisasi '{form_def.name}'...")

        self.worker_thread = threading.Thread(
            target=self._run_worker,
            args=(form_def, data, keep_open, self.keep_open_stop_event, self.pause_event, self.stop_event, bobot_cfg),
            daemon=True,
        )
        self.worker_thread.start()

    def _run_worker(
        self,
        form_def: rdm_main.FormDefinition,
        data: List[Dict[str, Any]],
        keep_open: bool,
        keep_open_stop_event: threading.Event,
        pause_event: threading.Event,
        stop_event: threading.Event,
        bobot_cfg: Dict[str, Any],
    ):
        old_stdout, old_stderr = sys.stdout, sys.stderr
        stdout_writer = QueueWriter(self.log_queue, "INFO")
        stderr_writer = QueueWriter(self.log_queue, "ERROR")
        sys.stdout = stdout_writer
        sys.stderr = stderr_writer

        try:
            t0 = time.perf_counter()
            asyncio.run(
                self._async_execute(
                    form_def, data, keep_open, keep_open_stop_event, pause_event, stop_event, bobot_cfg, t0
                )
            )
            elapsed = time.perf_counter() - t0
            self.log_queue.put(("done", f"Selesai dalam {rdm_main.format_duration(elapsed)}.", None))
        except rdm_main.AutomationStopped:
            self.log_queue.put(("log", "[INFO] ⏹️  Otomatisasi dihentikan oleh pengguna.", "WARNING"))
            self.log_queue.put(("done", "Otomatisasi dihentikan oleh pengguna.", None))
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
        keep_open_stop_event: threading.Event,
        pause_event: threading.Event,
        stop_event: threading.Event,
        bobot_cfg: Dict[str, Any],
        t0: float,
    ):
        filler_cls = rdm_main.get_filler_class(form_def)
        async with filler_cls(form_def, data) as filler:
            filler.pause_event = pause_event
            filler.stop_event = stop_event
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
                    while not confirm_event.is_set() and not stop_event.is_set() and not keep_open_stop_event.is_set():
                        await asyncio.sleep(0.1)
                    if stop_event.is_set():
                        raise rdm_main.AutomationStopped("Otomatisasi dihentikan oleh pengguna.")
                    return result["ok"]

                filler.on_confirm_kirim = _confirm_kirim_cb
            try:
                if isinstance(filler, rdm_main.RDMGuruMultiFiller):
                    await filler.run(
                        keep_open=keep_open,
                        delay=float(bobot_cfg.get("delay_op", 2.0)),
                        delay_class=float(bobot_cfg.get("delay_class", 3.0)),
                        set_bobot=bool(bobot_cfg.get("enabled", False)),
                        jam_perminggu=bobot_cfg.get("jam", "2"),
                        bobot_sumatif=bobot_cfg.get("sumatif", "7"),
                        bobot_sas=bobot_cfg.get("sas", "3"),
                        nilai_mode=bobot_cfg.get("nilai_mode", "all"),
                    )
                else:
                    await filler.run(keep_open=keep_open)
            except rdm_main.AutomationStopped:
                filler.keep_open = False
                raise
            if keep_open and not stop_event.is_set():
                elapsed = time.perf_counter() - t0
                self.log_queue.put(("browser_kept_open", elapsed, None))
                while not keep_open_stop_event.is_set() and not stop_event.is_set():
                    await asyncio.sleep(0.25)
                await filler.close()

    def _toggle_pause(self):
        if not self.is_running or not self.pause_event:
            return
        if self.pause_event.is_set():
            self.pause_event.clear()
            if self.pause_started_at is not None and self.run_started_at is not None:
                self.run_started_at += time.perf_counter() - self.pause_started_at
                self.pause_started_at = None
            self.timer_active = True
            self.progress.start()
            self.btn_pause.configure(
                text="||  Jeda",
                fg_color=("#d97706", "#b45309"),
                hover_color=("#b45309", "#92400e"),
            )
            self.status_var.set("Melanjutkan otomatisasi...")
        else:
            self.pause_event.set()
            self.pause_started_at = time.perf_counter()
            self.timer_active = False
            self.progress.stop()
            self.btn_pause.configure(
                text="▶  Lanjut",
                fg_color=("#1f6e43", "#1e5631"),
                hover_color=("#175634", "#174225"),
            )
            self.status_var.set("Otomatisasi dijeda. Klik 'Lanjut' untuk meneruskan.")

    def _stop_automation(self):
        if not self.is_running:
            return
        self._append_log("[INFO] Menghentikan otomatisasi...", "WARNING")
        self.status_var.set("Menghentikan otomatisasi...")
        self.timer_active = False
        self.btn_pause.configure(state="disabled")
        self.btn_stop.configure(state="disabled")
        if self.stop_event:
            self.stop_event.set()
        if self.pause_event:
            self.pause_event.clear()
        if self.keep_open_stop_event:
            self.keep_open_stop_event.set()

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

    def _update_current_time(self):
        """Update current time display with day name (Indonesian)."""
        now = datetime.now()
        hari_list = [
            "Senin", "Selasa", "Rabu", "Kamis", "Jumat", "Sabtu", "Minggu"
        ]
        bulan_list = [
            "Januari", "Februari", "Maret", "April", "Mei", "Juni",
            "Juli", "Agustus", "September", "Oktober", "November", "Desember"
        ]
        hari = hari_list[now.weekday()]
        bulan = bulan_list[now.month - 1]
        self.current_time_var.set(f"🕐 {hari}, {now.day} {bulan} {now.year} {now.strftime('%H:%M:%S')}")
        self.after(1000, self._update_current_time)

    def _update_user_badges(
        self,
        name: str,
        uname: str,
        subjects: Optional[List[str]] = None,
        walas: Optional[str] = None,
        instansi: Optional[Dict[str, str]] = None,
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

        self.instansi_data = instansi or {}
        inst_label = (
            self.instansi_data.get("nama_sekolah")
            or self.instansi_data.get("domain")
            or self.instansi_data.get("npsn")
            or ""
        ).strip()
        if inst_label:
            if len(inst_label) > 28:
                inst_label = inst_label[:26] + "…"
            self.instansi_var.set(f"🏛 {inst_label}")
            self.instansi_badge.pack(side="left", padx=(8, 0))
        else:
            self.instansi_var.set("")
            self.instansi_badge.pack_forget()

    # ------------------------------------------------------------------
    # Profile Page Helpers
    # ------------------------------------------------------------------
    def _update_profile_display(self):
        """Update profile page fields with stored data."""
        # Akun
        self.profile_name_var.set(self.profile_name or "Belum login")
        self.profile_username_var.set(self.profile_username or "-")
        if self.profile_subjects:
            self.profile_mapel_var.set(", ".join(self.profile_subjects))
        else:
            self.profile_mapel_var.set("-")
        self.profile_walas_var.set(self.profile_walas or "-")
        if self.profile_classes:
            kelas_list = [c.get("kelas", "") for c in self.profile_classes if c.get("kelas")]
            if kelas_list:
                # Group by mapel if multiple
                grouped: Dict[str, List[str]] = {}
                for c in self.profile_classes:
                    k = c.get("kelas", "").strip()
                    m = c.get("mapel", "").strip()
                    if k:
                        grouped.setdefault(m or "Umum", []).append(k)
                if len(grouped) > 1:
                    text = "; ".join(f"{m}: {', '.join(ks)}" for m, ks in grouped.items())
                else:
                    text = ", ".join(kelas_list)
                self.profile_kelas_var.set(text)
            else:
                self.profile_kelas_var.set("-")
        else:
            self.profile_kelas_var.set("-")

        # Instansi
        inst = self.instansi_data or {}
        self.instansi_nama_var.set(inst.get("nama_sekolah") or "Belum terdeteksi")
        self.instansi_domain_var.set(inst.get("domain") or "-")
        self.instansi_npsn_var.set(inst.get("npsn") or "-")
        self.instansi_status_var.set(inst.get("status") or "-")
        self.instansi_jenjang_var.set(inst.get("jenjang") or "-")
        self.instansi_alamat_var.set(inst.get("alamat") or "-")

    def _refresh_profile(self):
        """Re-run login check to refresh profile data."""
        if self.is_running:
            messagebox.showwarning("Sedang Berjalan", "Tunggu proses otomatisasi selesai terlebih dahulu.")
            return
        self._start_login_check()

    def _open_rdm(self):
        """Open RDM URL in default browser."""
        url = self.env_rdm_url.get().strip() or rdm_main.RDM_URL
        if url:
            import webbrowser
            webbrowser.open(url)
            self.status_var.set(f"Membuka {url} di browser...")
        else:
            messagebox.showwarning("URL Tidak Ada", "RDM URL belum diatur di Pengaturan Akun.")

    def _logout(self):
        """Clear credential lock and reset profile (switch account)."""
        if messagebox.askyesno("Logout / Ganti Akun",
            "Ini akan menghapus session login saat ini.\n\n"
            "Anda perlu login ulang di menu 'Pengaturan Akun' atau klik 'Perbarui' di halaman ini.\n\n"
            "Lanjutkan?"):
            # Release security locks
            if getattr(self, "security", None):
                self.security.force_release_lock()
                self.security.release_mutex()
            # Reset profile data
            self.profile_name = ""
            self.profile_username = ""
            self.profile_subjects = []
            self.profile_walas = None
            self.profile_classes = []
            self.instansi_data = {}
            # Reset UI badges
            self.user_badge_var.set("👤 Akun: Belum Login")
            self.user_badge.configure(fg_color=("gray82", "gray22"), text_color=("gray25", "gray80"))
            self.teacher_subjects_var.set("")
            self.subjects_badge.pack_forget()
            self.walas_var.set("")
            self.walas_badge.pack_forget()
            self._update_profile_display()
            self.status_var.set("Logout berhasil. Silakan login ulang.")
            self._append_log("[INFO] User logout, credential lock dihapus.")
            self._open_login_prompt()

    def _clear_browser_session(self):
        """Delete persistent browser profile folder."""
        profile_dir = Path(rdm_main.PROFILE_DIR)
        if profile_dir.exists():
            if messagebox.askyesno("Hapus Session Browser",
                f"Ini akan menghapus folder profil browser:\n{profile_dir}\n\n"
                "Semua session login tersimpan (cookies, localStorage) akan hilang.\n"
                "RDM akan meminta login ulang saat dibuka.\n\n"
                "Lanjutkan?"):
                import shutil
                try:
                    shutil.rmtree(profile_dir)
                    self._append_log(f"[INFO] Browser profile dihapus: {profile_dir}", "SUCCESS")
                    self.status_var.set("Browser session dihapus.")
                    messagebox.showinfo("Berhasil", "Session browser telah dihapus.")
                except Exception as exc:
                    self._append_log(f"[ERROR] Gagal hapus browser profile: {exc}", "ERROR")
                    messagebox.showerror("Gagal", f"Gagal menghapus session:\n{exc}")
        else:
            messagebox.showinfo("Tidak Ada Session", "Folder profil browser tidak ditemukan.")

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
                    classes = payload.get("classes", self.profile_classes)
                    instansi = payload.get("instansi")
                    self._update_user_badges(name, uname, subjects, walas, instansi)
                    self.profile_name = name
                    self.profile_username = uname
                    self.profile_subjects = subjects
                    self.profile_walas = walas
                    self.profile_classes = classes
                    self._update_profile_display()
                elif kind == "confirm_kirim":
                    classes_list = payload.get("classes", [])
                    ans = False
                    try:
                        dlg = ConfirmKirimDialog(self, classes_list)
                        dlg.wait_window()
                        ans = dlg.result
                    finally:
                        payload["result"]["ok"] = bool(ans)
                        payload["event"].set()
                elif kind == "template_progress":
                    self.status_var.set(payload)
                    self._append_log(f"[INFO] {payload}")
                elif kind == "template_ok":
                    self.progress.stop()
                    self.progress.set(1)
                    self.btn_gen_template.configure(state="normal", text="📥 Template RDM")
                    out_path = payload.get("output_path", "")
                    total_cls = payload.get("total_classes", 0)
                    total_st = payload.get("total_students", 0)
                    summary_lines = payload.get("class_summary", [])
                    if out_path:
                        self.data_file_var.set(out_path)
                    for item in summary_lines:
                        lbl = f"{item['kelas']} ({item['mapel']})" if item.get("mapel") else item["kelas"]
                        self._append_log(f"  ✓ {lbl}: {item['count']} siswa", "SUCCESS")
                    self._append_log(
                        f"[SUCCESS] Template RDM selesai ({total_cls} kelas, {total_st} siswa): {out_path}",
                        "SUCCESS",
                    )
                    self.status_var.set(f"Template siap: {total_cls} kelas, {total_st} siswa.")
                    open_now = messagebox.askyesno(
                        "Template Berhasil Dibuat",
                        f"Template nilai berhasil dibuat dari RDM!\n\n"
                        f"• Jumlah Kelas: {total_cls}\n"
                        f"• Total Siswa: {total_st}\n"
                        f"• File: {out_path}\n\n"
                        "File sudah otomatis dipilih pada kolom 'File Data'.\n"
                        "Buka file Excel sekarang untuk mengisi nilai?",
                    )
                    if open_now and out_path:
                        try:
                            os.startfile(out_path)
                        except Exception:
                            pass
                elif kind == "template_err":
                    self.progress.stop()
                    self.progress.set(0)
                    self.btn_gen_template.configure(state="normal", text="📥 Template RDM")
                    self._append_log(f"[ERROR] Gagal membuat template RDM: {payload}", "ERROR")
                    self.status_var.set("Gagal membuat template RDM.")
                    messagebox.showerror("Gagal Membuat Template", str(payload))
                elif kind == "legger_progress":
                    self.status_var.set(payload)
                    self._append_log(f"[INFO] {payload}")
                elif kind == "legger_ok":
                    self.progress.stop()
                    self.progress.set(1)
                    self.btn_auto_legger.configure(state="normal", text="📊 Auto Legger")
                    files = payload.get("files", [])
                    cnt = payload.get("count", len(files))
                    out_dir = payload.get("output_dir", "")
                    for fp in files:
                        self._append_log(f"  ✓ Tersimpan: {fp}", "SUCCESS")
                    self._append_log(
                        f"[SUCCESS] Auto Legger selesai ({cnt} file) di: {out_dir}",
                        "SUCCESS",
                    )
                    self.status_var.set(f"Auto Legger selesai: {cnt} file tersimpan.")
                    open_target = files[0] if cnt == 1 and files else out_dir
                    open_now = messagebox.askyesno(
                        "Auto Legger Berhasil",
                        f"Berhasil mengunduh {cnt} file Legger Excel dari RDM!\n\n"
                        f"• Lokasi: {open_target}\n\n"
                        "Buka file/folder sekarang?",
                    )
                    if open_now and open_target:
                        try:
                            os.startfile(open_target)
                        except Exception:
                            pass
                elif kind == "legger_err":
                    self.progress.stop()
                    self.progress.set(0)
                    self.btn_auto_legger.configure(state="normal", text="📊 Auto Legger")
                    self._append_log(f"[ERROR] Gagal Auto Legger: {payload}", "ERROR")
                    self.status_var.set("Gagal mengunduh Legger RDM.")
                    messagebox.showerror("Gagal Auto Legger", str(payload))
                elif kind == "dl_periods_ok":
                    self.btn_dl_refresh_periods.configure(state="normal", text="↻ Muat Tahun")
                    self.dl_periods_loaded = True
                    ta_list = (payload or {}).get("tahun_ajaran") or []
                    sem_list = (payload or {}).get("semester") or []
                    ta_values = ["Otomatis (Aktif)"] + ta_list
                    sem_values = ["Otomatis (Aktif)"] + (sem_list or ["Ganjil", "Genap"])
                    self.dl_tahun_menu.configure(values=ta_values)
                    if self.dl_tahun_var.get() not in ta_values:
                        self.dl_tahun_var.set("Otomatis (Aktif)")
                    self.dl_semester_menu.configure(values=sem_values)
                    if self.dl_semester_var.get() not in sem_values:
                        self.dl_semester_var.set("Otomatis (Aktif)")
                    if not extra:
                        if ta_list:
                            self._dl_append_log(
                                f"[SUCCESS] Ditemukan {len(ta_list)} Tahun Pelajaran: {', '.join(ta_list)}.",
                                "SUCCESS",
                            )
                            self.dl_status_var.set(f"{len(ta_list)} Tahun Pelajaran siap dipilih.")
                        else:
                            self._dl_append_log(
                                "[WARNING] Dropdown Tahun Pelajaran tidak ditemukan di halaman login RDM.",
                                "WARNING",
                            )
                            self.dl_status_var.set("Tahun Pelajaran tidak tersedia di halaman login RDM.")
                elif kind == "dl_periods_err":
                    self.btn_dl_refresh_periods.configure(state="normal", text="↻ Muat Tahun")
                    if not extra:
                        self._dl_append_log(f"[ERROR] Gagal memuat Tahun Pelajaran: {payload}", "ERROR")
                        self.dl_status_var.set("Gagal memuat Tahun Pelajaran.")
                        messagebox.showerror("Gagal Memuat Tahun", str(payload))
                elif kind == "dl_fetch_ok":
                    self.dl_progress.stop()
                    self.dl_progress.set(1)
                    self.btn_dl_fetch_classes.configure(state="normal", text="↻ Ambil Daftar Kelas")
                    self.dl_classes_data = payload or []
                    self.dl_scope_var.set("selected")
                    self.dl_cls_tools.grid()
                    self._dl_render_classes()
                    cnt_cls = len(self.dl_classes_data)
                    self._dl_append_log(f"[SUCCESS] Berhasil memuat {cnt_cls} kelas dari RDM.", "SUCCESS")
                    self.dl_status_var.set(f"Siap: {cnt_cls} kelas ditemukan.")
                elif kind == "dl_fetch_err":
                    self.dl_progress.stop()
                    self.dl_progress.set(0)
                    self.btn_dl_fetch_classes.configure(state="normal", text="↻ Ambil Daftar Kelas")
                    self._dl_append_log(f"[ERROR] Gagal mengambil daftar kelas: {payload}", "ERROR")
                    self.dl_status_var.set("Gagal mengambil daftar kelas.")
                    messagebox.showerror("Gagal Memuat Kelas", str(payload))
                elif kind == "dl_progress":
                    self.dl_status_var.set(payload)
                    self._dl_append_log(f"[INFO] {payload}")
                elif kind == "dl_ok":
                    self.dl_is_running = False
                    self.dl_progress.stop()
                    self.dl_progress.set(1)
                    self.btn_dl_start.configure(state="normal", text="▶  Mulai Download")
                    self.btn_dl_stop.configure(state="disabled")
                    self.btn_dl_fetch_classes.configure(state="normal")
                    files = payload.get("files", [])
                    total_files = payload.get("total_files", len(files))
                    cls_done = payload.get("classes_processed", 0)
                    cancelled = payload.get("cancelled", False)
                    out_dir = payload.get("output_dir", "")
                    if cancelled:
                        self._dl_append_log(
                            f"[WARNING] Download dibatalkan. {total_files} file sempat tersimpan di {out_dir}.",
                            "WARNING",
                        )
                        self.dl_status_var.set(f"Dibatalkan ({total_files} file tersimpan).")
                    else:
                        guru_cnt = payload.get("guru_active_count")
                        if cls_done == 0 and guru_cnt is not None:
                            summary_msg = f"Berhasil mengunduh {total_files} file ({guru_cnt} guru aktif)!"
                            log_msg = f"[SUCCESS] Download selesai! {total_files} file ({guru_cnt} guru aktif) tersimpan di {out_dir}."
                        else:
                            summary_msg = f"Berhasil mengunduh {total_files} file dari {cls_done} kelas!"
                            log_msg = f"[SUCCESS] Download selesai! {total_files} file dari {cls_done} kelas tersimpan di {out_dir}."
                        self._dl_append_log(log_msg, "SUCCESS")
                        self.dl_status_var.set(f"Selesai: {total_files} file tersimpan.")
                        open_now = messagebox.askyesno(
                            "Download Selesai",
                            f"{summary_msg}\n\n"
                            f"Lokasi: {out_dir}\n\n"
                            "Buka folder hasil download sekarang?",
                        )
                        if open_now and out_dir:
                            try:
                                os.startfile(out_dir)
                            except Exception:
                                pass
                elif kind == "dl_err":
                    self.dl_is_running = False
                    self.dl_progress.stop()
                    self.dl_progress.set(0)
                    self.btn_dl_start.configure(state="normal", text="▶  Mulai Download")
                    self.btn_dl_stop.configure(state="disabled")
                    self.btn_dl_fetch_classes.configure(state="normal")
                    self._dl_append_log(f"[ERROR] Gagal Download: {payload}", "ERROR")
                    self.dl_status_var.set("Proses download gagal.")
                    messagebox.showerror("Gagal Download", str(payload))
                elif kind == "login_ok":
                    self.login_progress.stop()
                    self.btn_check_login.configure(state="normal", text="🔐 Login & Cek Akun")
                    self._apply_login_profile(payload, from_cache=False)
                    self._save_profile_cache(
                        self.env_login_url.get().strip(),
                        self.env_username.get().strip(),
                        self.env_password.get(),
                        payload,
                    )
                    name = payload.get("name", "")
                    uname = payload.get("username", "")
                    subjects = payload.get("subjects", [])
                    walas = payload.get("walas")
                    classes = payload.get("classes", [])
                    instansi = payload.get("instansi", {})
                    is_silent = self._silent_login_mode
                    self._silent_login_mode = False
                    if self._login_prompt_dialog is not None and self._login_prompt_dialog.winfo_exists():
                        self._login_prompt_dialog.on_login_success()
                    if not is_silent:
                        LoginSuccessDialog(
                            self,
                            name=name,
                            username=uname,
                            subjects=subjects,
                            walas=walas,
                            classes=classes,
                            instansi=instansi,
                        )
                elif kind == "login_err":
                    self._clear_profile_cache()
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
                    is_silent = self._silent_login_mode
                    self._silent_login_mode = False
                    if self._login_prompt_dialog is not None and self._login_prompt_dialog.winfo_exists():
                        self._login_prompt_dialog.on_login_error(str(payload))
                    elif is_silent:
                        self._open_login_prompt()
                        if self._login_prompt_dialog is not None and self._login_prompt_dialog.winfo_exists():
                            self._login_prompt_dialog.on_login_error(str(payload))
                    else:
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
                    self.btn_pause.configure(state="disabled")
                    self.btn_stop.configure(state="disabled")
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
                elif kind == "update_available":
                    self.status_var.set(f"🔄 Update tersedia: v{payload['latest']}")
                    self._append_log(f"[INFO] Versi baru tersedia: v{payload['latest']} (saat ini v{payload['current']})", "SUCCESS")
                    msg = f"Versi baru tersedia: v{payload['latest']}\nVersi saat ini: v{payload['current']}"
                    if payload.get('changelog'):
                        msg += f"\n\nPerubahan:\n{payload['changelog']}"
                    can_auto_update = (
                        getattr(sys, "frozen", False)
                        and sys.platform == "win32"
                        and bool(payload.get("asset_url"))
                    )
                    if can_auto_update:
                        msg += "\n\nDownload dan update otomatis sekarang?"
                        if messagebox.askyesno("Update Tersedia", msg):
                            self._start_auto_update(payload)
                    else:
                        msg += "\n\nBuka halaman release?"
                        if messagebox.askyesno("Update Tersedia", msg):
                            import webbrowser
                            webbrowser.open(payload['url'])
                elif kind == "update_progress":
                    self.status_var.set(payload)
                    if extra is not None:
                        self.btn_update_check.configure(state="disabled", text=f"⏳ {extra}%")
                    else:
                        self.btn_update_check.configure(state="disabled", text="⏳ Memasang...")
                elif kind == "update_ready_to_apply":
                    import subprocess
                    self.status_var.set("🚀 Memasang update & restart aplikasi...")
                    self._append_log("[INFO] Update siap dipasang. Aplikasi akan restart otomatis...", "SUCCESS")
                    creation_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
                    subprocess.Popen(["cmd", "/c", payload], creationflags=creation_flags)
                    self.after(200, self._on_close)
                elif kind == "update_none":
                    self.status_var.set(payload)
                    self._append_log(f"[INFO] {payload}", "SUCCESS")
                    messagebox.showinfo("Tidak Ada Update", payload)
                elif kind == "update_error":
                    self.status_var.set("Gagal cek update")
                    self._append_log(f"[ERROR] {payload}", "ERROR")
                    messagebox.showerror("Gagal Cek Update", payload)
                elif kind == "update_check_done":
                    self.btn_update_check.configure(state="normal", text="🔄 Cek Update")
        except queue.Empty:
            pass
        finally:
            self.after(100, self._poll_queue)

    def _security_heartbeat(self):
        """Periodic heartbeat to keep credential lock fresh."""
        if getattr(self, "security", None):
            self.security.update_heartbeat()
        self.after(30000, self._security_heartbeat)  # Every 30 seconds

    def _on_close(self):
        self._apply_prevent_sleep(False)
        if self.is_running:
            if self.stop_event and not self.stop_event.is_set():
                self.stop_event.set()
            if self.pause_event:
                self.pause_event.clear()
            if self.keep_open_stop_event and not self.keep_open_stop_event.is_set():
                self.keep_open_stop_event.set()
        # Release security locks
        if getattr(self, "security", None):
            self.security.release_credential_lock()
            self.security.release_mutex()
        self.destroy()


def main():
    app = RDMGuiApp()
    app.mainloop()


if __name__ == "__main__":
    main()
