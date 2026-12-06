#!/usr/bin/env python3
"""
Security Module for RDM Auto Filler
Single-login enforcement: App mutex + Credential fingerprint binding
"""

import hashlib
import json
import os
import platform
import sys
import ctypes
import time
from pathlib import Path
from typing import Optional, Dict, Any


class SecurityManager:
    """Manages single-login enforcement: mutex + credential fingerprint."""

    def __init__(self, app_name: str = "RDM_Auto_Filler", config: Optional[Dict] = None):
        self.app_name = app_name
        self.config = config or {}
        self.enforce_single_login = self.config.get("ENFORCE_SINGLE_LOGIN", "true").lower() == "true"
        self.mutex_handle = None
        self.lock_file_path = self._get_lock_file_path()
        self.current_cred_hash = None
        self.machine_id = self._get_machine_id()

    def _get_machine_id(self) -> str:
        """Get unique machine identifier (Windows MachineGuid / Linux machine-id / fallback)."""
        try:
            if platform.system() == "Windows":
                import winreg
                with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Cryptography") as key:
                    return winreg.QueryValueEx(key, "MachineGuid")[0]
            else:
                # Linux/macOS
                machine_id_paths = [
                    Path("/etc/machine-id"),
                    Path("/var/lib/dbus/machine-id"),
                ]
                for p in machine_id_paths:
                    if p.exists():
                        return p.read_text().strip()
        except Exception:
            pass
        # Fallback: hash of hostname + username
        fallback = f"{platform.node()}-{os.getlogin()}"
        return hashlib.sha256(fallback.encode()).hexdigest()[:32]

    def _get_lock_file_path(self) -> Path:
        """Get platform-appropriate lock file path."""
        if platform.system() == "Windows":
            base = Path(os.getenv("APPDATA", Path.home() / "AppData" / "Roaming"))
        else:
            base = Path(os.getenv("XDG_CONFIG_HOME", Path.home() / ".config"))
        lock_dir = base / self.app_name
        lock_dir.mkdir(parents=True, exist_ok=True)
        return lock_dir / "session.lock"

    def compute_cred_hash(self, username: str) -> str:
        """Compute SHA256 hash of username + machine_id."""
        data = f"{username.strip().lower()}{self.machine_id}"
        return hashlib.sha256(data.encode()).hexdigest()

    def acquire_mutex(self) -> bool:
        """Acquire global mutex to prevent multiple instances on same machine."""
        if not self.enforce_single_login:
            return True
        try:
            mutex_name = f"Global\\{self.app_name}_Singleton"
            self.mutex_handle = ctypes.windll.kernel32.CreateMutexW(None, False, mutex_name)
            last_error = ctypes.GetLastError()
            if last_error == 183:  # ERROR_ALREADY_EXISTS
                if self.mutex_handle:
                    ctypes.windll.kernel32.CloseHandle(self.mutex_handle)
                    self.mutex_handle = None
                return False
            return True
        except Exception:
            # If mutex fails (e.g., no permission), continue anyway
            return True

    def release_mutex(self):
        """Release the mutex."""
        if self.mutex_handle:
            try:
                ctypes.windll.kernel32.ReleaseMutex(self.mutex_handle)
                ctypes.windll.kernel32.CloseHandle(self.mutex_handle)
            except Exception:
                pass
            self.mutex_handle = None

    def check_credential_lock(self, username: str) -> tuple[bool, Optional[str]]:
        """
        Check if credential is already bound to another machine.
        Returns: (can_proceed, message_if_blocked)
        """
        if not self.enforce_single_login:
            return True, None

        self.current_cred_hash = self.compute_cred_hash(username)

        if not self.lock_file_path.exists():
            return True, None

        try:
            with open(self.lock_file_path, "r", encoding="utf-8") as f:
                lock_data = json.load(f)

            # Check if lock is stale (older than 24h or process dead)
            if self._is_lock_stale(lock_data):
                self._remove_lock()
                return True, None

            stored_hash = lock_data.get("cred_hash", "")
            stored_machine = lock_data.get("machine_id", "")
            stored_user = lock_data.get("username", "")

            if stored_user.strip().lower() == username.strip().lower():
                # Same credential + same machine = OK (re-entry)
                if stored_machine == self.machine_id:
                    return True, None
                else:
                    # Same credential, DIFFERENT machine
                    msg = (
                        f"⚠️ Akun '{stored_user}' sedang digunakan di perangkat lain.\n\n"
                        f"Perangkat saat ini: {platform.node()}\n"
                        f"Perangkat sebelumnya: {stored_machine}\n\n"
                        f"Yakin ingin lanjutkan? (Sesi login sebelumnya akan terputus)"
                    )
                    return False, msg

            # Different credential on same machine = OK (multi-user PC)
            return True, None

        except Exception:
            # Corrupt lock file, remove and continue
            self._remove_lock()
            return True, None

    def create_credential_lock(self, username: str):
        """Create/update credential lock file."""
        if not self.enforce_single_login:
            return

        lock_data = {
            "cred_hash": self.current_cred_hash or self.compute_cred_hash(username),
            "username": username.strip(),
            "machine_id": self.machine_id,
            "machine_name": platform.node(),
            "created_at": time.time(),
            "updated_at": time.time(),
            "pid": os.getpid(),
            "version": "1.0"
        }

        try:
            with open(self.lock_file_path, "w", encoding="utf-8") as f:
                json.dump(lock_data, f, indent=2)
        except Exception:
            pass

    def update_heartbeat(self):
        """Update lock file timestamp (call periodically)."""
        if not self.enforce_single_login or not self.lock_file_path.exists():
            return
        try:
            with open(self.lock_file_path, "r", encoding="utf-8") as f:
                lock_data = json.load(f)
            lock_data["updated_at"] = time.time()
            lock_data["pid"] = os.getpid()
            with open(self.lock_file_path, "w", encoding="utf-8") as f:
                json.dump(lock_data, f, indent=2)
        except Exception:
            pass

    def _is_lock_stale(self, lock_data: Dict) -> bool:
        """Check if lock file is stale (abandoned)."""
        updated_at = lock_data.get("updated_at", 0)
        pid = lock_data.get("pid", 0)

        # Older than 24 hours
        if time.time() - updated_at > 86400:
            return True

        # Process no longer exists (best effort)
        if pid > 0:
            if not self._is_pid_running(pid):
                return True

        return False

    def _is_pid_running(self, pid: int) -> bool:
        """Check if a process ID is currently running without sending signals."""
        if platform.system() == "Windows":
            try:
                PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
                STILL_ACTIVE = 259
                handle = ctypes.windll.kernel32.OpenProcess(
                    PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid)
                )
                if not handle:
                    return False
                try:
                    exit_code = ctypes.c_ulong()
                    if ctypes.windll.kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code)):
                        return exit_code.value == STILL_ACTIVE
                    return False
                finally:
                    ctypes.windll.kernel32.CloseHandle(handle)
            except Exception:
                return False
        else:
            try:
                os.kill(pid, 0)
                return True
            except OSError:
                return False

    def _remove_lock(self):
        """Remove lock file."""
        try:
            if self.lock_file_path.exists():
                self.lock_file_path.unlink()
        except Exception:
            pass

    def release_credential_lock(self):
        """Release credential lock on clean exit."""
        if not self.enforce_single_login:
            return
        # Only remove if it's our lock
        if self.lock_file_path.exists():
            try:
                with open(self.lock_file_path, "r", encoding="utf-8") as f:
                    lock_data = json.load(f)
                if lock_data.get("cred_hash") == self.current_cred_hash:
                    self._remove_lock()
            except Exception:
                pass

    def force_release_lock(self):
        """Force remove lock (for 'logout everywhere' feature)."""
        self._remove_lock()


def check_single_instance(app_name: str = "RDM_Auto_Filler") -> bool:
    """Quick standalone check for mutex. Returns True if this is the first instance."""
    try:
        mutex_name = f"Global\\{app_name}_Singleton"
        handle = ctypes.windll.kernel32.CreateMutexW(None, False, mutex_name)
        return ctypes.GetLastError() != 183
    except Exception:
        return True