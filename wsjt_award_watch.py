"""Compact, local WSJT-X award watcher.

Reads the observer copy of WSJT-X UDP traffic (default: 127.0.0.1:2239).
It does not send commands to WSJT-X, Log4OM, or the radio. QRZ and LoTW
requests are made only for lookup and synchronization features.
"""

from __future__ import annotations

import json
import base64
import ctypes
import html
import os
import queue
import re
import socket
import struct
import threading
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path
import tkinter as tk
from tkinter import ttk, filedialog, messagebox, scrolledtext

from qso_paths import DATA_DIR, RESOURCE_DIR
from qso_update import VERSION, check_latest, download_installer
from cq_zone_view import CQZoneView
from callsign_view import CallsignView

APP_DIR = DATA_DIR
CONFIG_PATH = APP_DIR / "award_watch_config.json"
SECRETS_PATH = APP_DIR / "award_watch_secrets.json"
SYNC_ADIF_PATH = APP_DIR / "qrz-logbook-sync.adi"
LOTW_ADIF_PATH = APP_DIR / "lotw-confirmed.adi"
DXCC_CONTINENTS_PATH = RESOURCE_DIR / "dxcc.json"
CALLSIGN_CACHE_PATH = APP_DIR / "qrz_callsign_cache.json"
MAGIC = 0xADBCCBDA
STATUS = 1
DECODE = 2
CALL_RE = re.compile(r"(?<![A-Z0-9/])(?:[A-Z0-9]{1,3}/)?[A-Z0-9]{1,4}\d[A-Z0-9]{0,4}(?:/[A-Z0-9]+)?(?![A-Z0-9/])")
GRID_RE = re.compile(r"\b([A-R]{2}\d{2}(?:[A-X]{2})?)\b")

DEFAULT_CONFIG = {
    "udp_port": 2239,
    "needed_callsigns": [],
    "needed_grid_squares": [],
    "needed_callsign_prefixes": [],
    "adif_path": "qrz-logbook-sync.adi",
    "home_grid": "",
    "check_updates": True,
    "show_only_cq": True,
    "alert_cooldown_seconds": 900,
}

MRC_TARGETS = {"AF": 76, "AS": 54, "EU": 66, "NA": 49, "OC": 60, "SA": 30}
CONTINENT_NAMES = {"AF": "Africa", "AN": "Antarctica", "AS": "Asia", "EU": "Europe", "NA": "North America", "OC": "Oceania", "SA": "South America"}
US_STATE_DXCC = {"6", "110", "291"}  # Alaska, Hawaii, continental United States
ENTITY_STATE = {"6": "AK", "110": "HI"}


def load_config() -> dict:
    if not CONFIG_PATH.exists():
        CONFIG_PATH.write_text(json.dumps(DEFAULT_CONFIG, indent=2) + "\n", encoding="utf-8")
        return DEFAULT_CONFIG.copy()
    values = DEFAULT_CONFIG.copy()
    values.update(json.loads(CONFIG_PATH.read_text(encoding="utf-8")))
    return values


class DataBlob(ctypes.Structure):
    _fields_ = [("cbData", ctypes.c_uint32), ("pbData", ctypes.POINTER(ctypes.c_byte))]


def _protect(value: str) -> str:
    """Encrypt for the current Windows user with DPAPI."""
    data = value.encode("utf-8")
    source_buffer = ctypes.create_string_buffer(data)
    source = DataBlob(len(data), ctypes.cast(source_buffer, ctypes.POINTER(ctypes.c_byte)))
    protected = DataBlob()
    if not ctypes.windll.crypt32.CryptProtectData(ctypes.byref(source), None, None, None, None, 0, ctypes.byref(protected)):
        raise OSError("Windows could not protect the QRZ key")
    try:
        return base64.b64encode(ctypes.string_at(protected.pbData, protected.cbData)).decode("ascii")
    finally:
        ctypes.windll.kernel32.LocalFree(protected.pbData)


def _unprotect(value: str) -> str:
    encrypted = base64.b64decode(value)
    source_buffer = ctypes.create_string_buffer(encrypted)
    source = DataBlob(len(encrypted), ctypes.cast(source_buffer, ctypes.POINTER(ctypes.c_byte)))
    clear = DataBlob()
    if not ctypes.windll.crypt32.CryptUnprotectData(ctypes.byref(source), None, None, None, None, 0, ctypes.byref(clear)):
        raise OSError("Windows could not read the saved QRZ key")
    try:
        return ctypes.string_at(clear.pbData, clear.cbData).decode("utf-8")
    finally:
        ctypes.windll.kernel32.LocalFree(clear.pbData)


def saved_qrz_key() -> str:
    return saved_secret("qrz_logbook_api_key")


def save_qrz_key(value: str) -> None:
    save_secret("qrz_logbook_api_key", value)


def saved_lotw_username() -> str:
    return saved_secret("lotw_username")


def saved_lotw_password() -> str:
    return saved_secret("lotw_password")


def saved_secret(name: str) -> str:
    if not SECRETS_PATH.exists():
        return ""
    value = json.loads(SECRETS_PATH.read_text(encoding="utf-8")).get(name, "")
    return _unprotect(value) if value else ""


def save_secret(name: str, value: str) -> None:
    data = json.loads(SECRETS_PATH.read_text(encoding="utf-8")) if SECRETS_PATH.exists() else {}
    data[name] = _protect(value)
    SECRETS_PATH.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")


def load_callsign_cache() -> dict[str, dict[str, str | float]]:
    if not CALLSIGN_CACHE_PATH.exists():
        return {}
    try:
        value = json.loads(CALLSIGN_CACHE_PATH.read_text(encoding="utf-8"))
        return value if isinstance(value, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def confirmed_qso_count(adif_path: Path) -> tuple[int, int]:
    if not adif_path.exists():
        return 0, 0
    text = adif_path.read_text(encoding="utf-8", errors="replace")
    body = re.split(r"(?i)<eoh>", text, maxsplit=1)[-1]
    records = [record for record in re.split(r"(?i)<eor>", body) if record.strip()]
    return len(records), sum(bool(re.search(r"(?i)<app_qrzlog_status:1>C", record)) for record in records)


def lotw_confirmed_qso_count(adif_path: Path) -> tuple[int, int]:
    """Count records returned by LoTW and records carrying a LoTW QSL."""
    if not adif_path.exists():
        return 0, 0
    text = adif_path.read_text(encoding="utf-8", errors="replace")
    body = re.split(r"(?i)<eoh>", text, maxsplit=1)[-1]
    records = [record for record in re.split(r"(?i)<eor>", body) if record.strip()]
    confirmed = 0
    for record in records:
        if re.search(r"(?i)<(?:lotw_qsl_rcvd|qsl_rcvd)(?::\d+)?[^>]*>\s*[Yy1]", record):
            confirmed += 1
    return len(records), confirmed


def load_lotw_confirmed_records(adif_path: Path) -> list[dict[str, str]]:
    """Read LoTW-confirmed ADIF records into display-friendly dictionaries."""
    if not adif_path.exists():
        return []
    text = adif_path.read_text(encoding="utf-8", errors="replace")
    body = re.split(r"(?i)<eoh>", text, maxsplit=1)[-1]
    records: list[dict[str, str]] = []
    field_re = re.compile(r"<([A-Za-z0-9_]+):(\d+)(?::[^>]*)?>", re.I)
    for raw in re.split(r"(?i)<eor>", body):
        if not re.search(r"(?i)<(?:lotw_qsl_rcvd|qsl_rcvd)(?::\d+)?[^>]*>\s*[Yy1]", raw):
            continue
        fields: dict[str, str] = {}
        for match in field_re.finditer(raw):
            start = match.end()
            length = int(match.group(2))
            fields[match.group(1).upper()] = raw[start:start + length].strip()
        if fields:
            records.append(fields)
    return records


def confirmed_grid_squares(adif_path: Path) -> set[str]:
    """Return QRZ-confirmed 4-character Maidenhead squares."""
    if not adif_path.exists():
        return set()
    text = adif_path.read_text(encoding="utf-8", errors="replace")
    body = re.split(r"(?i)<eoh>", text, maxsplit=1)[-1]
    grids: set[str] = set()
    for record in re.split(r"(?i)<eor>", body):
        if not re.search(r"(?i)<app_qrzlog_status:1>C", record):
            continue
        match = re.search(r"(?i)<gridsquare:(\d+)>\s*([^<\s]+)", record)
        if match:
            grids.add(match.group(2)[:4].upper())
    return grids


def confirmed_dxcc_entities(adif_path: Path) -> set[str]:
    if not adif_path.exists():
        return set()
    text = adif_path.read_text(encoding="utf-8", errors="replace")
    return {m.group(1) for record in re.split(r"(?i)<eor>", text) if re.search(r"(?i)<app_qrzlog_status:1>C", record) for m in [re.search(r"(?i)<dxcc:\d+>\s*(\d+)", record)] if m}


def confirmed_counties(adif_path: Path) -> set[str]:
    if not adif_path.exists(): return set()
    text = adif_path.read_text(encoding="utf-8", errors="replace")
    return {m.group(1).strip().upper() for record in re.split(r"(?i)<eor>", text) if re.search(r"(?i)<app_qrzlog_status:1>C", record) for m in [re.search(r"(?i)<cnty:\d+>\s*([^<\r\n]+)", record)] if m}


def confirmed_us_states(adif_path: Path) -> set[str]:
    if not adif_path.exists():
        return set()
    states: set[str] = set()
    for record in re.split(r"(?i)<eor>", adif_path.read_text(encoding="utf-8", errors="replace")):
        if not re.search(r"(?i)<app_qrzlog_status:1>C", record):
            continue
        dxcc = re.search(r"(?i)<dxcc:\d+>\s*(\d+)", record)
        state = re.search(r"(?i)<state:\d+>\s*([^<\s]+)", record)
        if dxcc:
            entity = str(int(dxcc.group(1)))
            if entity in ENTITY_STATE:
                states.add(ENTITY_STATE[entity])
            elif entity == "291" and state:
                states.add(state.group(1).upper())
    return states


def confirmed_dxcc_bands(adif_path: Path) -> set[tuple[str, str]]:
    if not adif_path.exists():
        return set()
    credits: set[tuple[str, str]] = set()
    for record in re.split(r"(?i)<eor>", adif_path.read_text(encoding="utf-8", errors="replace")):
        if not re.search(r"(?i)<app_qrzlog_status:1>C", record):
            continue
        dxcc = re.search(r"(?i)<dxcc:\d+>\s*(\d+)", record)
        band = re.search(r"(?i)<band:\d+>\s*([^<\s]+)", record)
        if dxcc and band:
            credits.add((str(int(dxcc.group(1))), band.group(1).lower()))
    return credits


def load_current_dxcc_entities(path: Path, include_deleted: bool = False) -> dict[str, tuple[str, tuple[str, ...]]]:
    """Read DXCC entities from the bundled Apache-licensed reference."""
    if not path.exists():
        return {}
    data = json.loads(path.read_text(encoding="utf-8"))
    return {str(item["entityCode"]): (item["name"], tuple(item.get("continent", [])))
            for item in data["dxcc"] if include_deleted or not item.get("deleted", False)}


def load_dxcc_continents(path: Path) -> dict[str, tuple[str, ...]]:
    return {key: item[1] for key, item in load_current_dxcc_entities(path, include_deleted=True).items()}


def confirmed_mrc_credits(adif_path: Path, continents: dict[str, tuple[str, ...]]) -> set[tuple[str, str, str]]:
    """Return confirmed (continent, DXCC entity, band) MRC credits."""
    if not adif_path.exists():
        return set()
    credits: set[tuple[str, str, str]] = set()
    for record in re.split(r"(?i)<eor>", adif_path.read_text(encoding="utf-8", errors="replace")):
        if not re.search(r"(?i)<app_qrzlog_status:1>C", record):
            continue
        dxcc = re.search(r"(?i)<dxcc:\d+>\s*(\d+)", record)
        band = re.search(r"(?i)<band:\d+>\s*([^<\s]+)", record)
        if dxcc and band:
            entity, band_name = str(int(dxcc.group(1))), band.group(1).lower()
            for continent in continents.get(entity, ()):
                credits.add((continent, entity, band_name))
    return credits


def mrc_progress(credits: set[tuple[str, str, str]]) -> str:
    return "  ".join(f"{CONTINENT_NAMES[code]} {sum(c[0] == code for c in credits)}/{target}" for code, target in MRC_TARGETS.items())


def band_from_frequency(frequency_hz: int) -> str:
    for low, high, band in ((1_800_000, 2_000_000, "160m"), (3_500_000, 4_000_000, "80m"), (5_000_000, 5_500_000, "60m"), (7_000_000, 7_300_000, "40m"), (10_100_000, 10_150_000, "30m"), (14_000_000, 14_350_000, "20m"), (18_068_000, 18_168_000, "17m"), (21_000_000, 21_450_000, "15m"), (24_890_000, 24_990_000, "12m"), (28_000_000, 29_700_000, "10m"), (50_000_000, 54_000_000, "6m")):
        if low <= frequency_hz <= high:
            return band
    return ""


class PacketReader:
    def __init__(self, data: bytes):
        self.data, self.offset = data, 0

    def take(self, count: int) -> bytes:
        if self.offset + count > len(self.data):
            raise ValueError("truncated WSJT-X UDP packet")
        result = self.data[self.offset : self.offset + count]
        self.offset += count
        return result

    def u32(self) -> int:
        return struct.unpack(">I", self.take(4))[0]

    def i32(self) -> int:
        return struct.unpack(">i", self.take(4))[0]

    def f64(self) -> float:
        return struct.unpack(">d", self.take(8))[0]

    def u64(self) -> int:
        return struct.unpack(">Q", self.take(8))[0]

    def boolean(self) -> bool:
        return self.take(1) != b"\x00"

    def byte_array(self) -> str:
        length = self.u32()
        if length == 0xFFFFFFFF:
            return ""
        return self.take(length).decode("utf-8", errors="replace")


@dataclass(frozen=True)
class Decode:
    timestamp: str
    snr: int
    delta_hz: int
    mode: str
    message: str
    callsign: str
    grid: str


def parse_decode(packet: bytes) -> Decode | None:
    reader = PacketReader(packet)
    if reader.u32() != MAGIC or reader.u32() > 3 or reader.u32() != DECODE:
        return None
    reader.byte_array()  # WSJT-X instance ID
    is_new = reader.boolean()
    milliseconds = reader.i32()  # Qt QTime: milliseconds since midnight
    snr = reader.i32()
    reader.f64()  # delta time
    delta_hz = reader.u32()
    mode = reader.byte_array()
    message = reader.byte_array().upper().strip()
    reader.boolean()  # low confidence
    reader.boolean()  # off air
    if not is_new:
        return None

    grids = GRID_RE.findall(message)
    calls = [
        call for call in CALL_RE.findall(message)
        if call not in {"CQ", "RRR", "RR73"} and not GRID_RE.fullmatch(call)
    ]
    total_seconds = max(0, milliseconds // 1000)
    timestamp = f"{total_seconds // 3600:02d}:{(total_seconds % 3600) // 60:02d}:{total_seconds % 60:02d}"
    return Decode(timestamp, snr, delta_hz, mode, message, calls[-1] if calls else "—", grids[-1] if grids else "")


def parse_status_frequency(packet: bytes) -> int | None:
    reader = PacketReader(packet)
    if reader.u32() != MAGIC or reader.u32() > 3 or reader.u32() != STATUS:
        return None
    reader.byte_array()  # WSJT-X instance ID
    return reader.u64()  # dial frequency in Hz


def parse_status(packet: bytes) -> tuple[int, str | None] | None:
    """Read dial frequency and DX call from a WSJT-X status message."""
    reader = PacketReader(packet)
    if reader.u32() != MAGIC or reader.u32() > 3 or reader.u32() != STATUS:
        return None
    reader.byte_array()  # WSJT-X instance ID
    frequency = reader.u64()
    try:
        reader.byte_array()  # mode
        dx_call = reader.byte_array().strip().upper()
    except (ValueError, UnicodeError, struct.error):
        dx_call = None  # A short status must not clear a previously known call.
    return frequency, dx_call


class UdpReceiver(threading.Thread):
    def __init__(self, port: int, output: queue.Queue):
        super().__init__(daemon=True)
        self.port, self.output = port, output

    def run(self) -> None:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            try:
                sock.bind(("127.0.0.1", self.port))
            except OSError as exc:
                self.output.put(("udp-error", f"Cannot listen on UDP {self.port}: {exc}. Check whether another app uses the port."))
                return
            while True:
                packet, _ = sock.recvfrom(65535)
                try:
                    decoded = parse_decode(packet)
                    if decoded:
                        self.output.put(decoded)
                        continue
                    status = parse_status(packet)
                    if status is not None:
                        self.output.put(("wsjt-status", *status))
                except (UnicodeError, ValueError, struct.error):
                    continue


class AwardWatch(tk.Tk):
    def __init__(self) -> None:
        super().__init__()
        first_run = not CONFIG_PATH.exists()
        self.config_data = load_config()
        self.confirmed_grids = confirmed_grid_squares(APP_DIR / self.config_data["adif_path"])
        self.confirmed_dxcc = confirmed_dxcc_entities(APP_DIR / self.config_data["adif_path"])
        self.confirmed_counties = confirmed_counties(APP_DIR / self.config_data["adif_path"])
        self.confirmed_states = confirmed_us_states(APP_DIR / self.config_data["adif_path"])
        self.confirmed_dxcc_bands = confirmed_dxcc_bands(APP_DIR / self.config_data["adif_path"])
        self.dxcc_continents = load_dxcc_continents(DXCC_CONTINENTS_PATH)
        self.current_dxcc_entities = load_current_dxcc_entities(DXCC_CONTINENTS_PATH)
        self.mrc_dxcc_entities = load_current_dxcc_entities(DXCC_CONTINENTS_PATH, include_deleted=True)
        self.mrc_credits = confirmed_mrc_credits(APP_DIR / self.config_data["adif_path"], self.dxcc_continents)
        self.cq_map_view = None
        self.update_in_progress = False
        self.available_update = None
        self.current_band = ""
        self.looked_up = set()
        self.callsign_cache = load_callsign_cache()
        self.cache_lock = threading.Lock()
        self.last_alerts: dict[str, float] = {}
        self.events: queue.Queue = queue.Queue()
        self.title("QSO Watch")
        self.geometry("900x560")
        self.minsize(700, 420)
        self.attributes("-topmost", True)
        self.configure(bg="#1f2933")
        self.protocol("WM_DELETE_WINDOW", self.destroy)

        total, confirmed = confirmed_qso_count(APP_DIR / self.config_data["adif_path"])
        self.lotw_total, self.lotw_confirmed = lotw_confirmed_qso_count(LOTW_ADIF_PATH)
        log_summary = f" • QRZ log: {confirmed}/{total} confirmed" if total else ""
        lotw_summary = f" | LoTW: {self.lotw_confirmed}/{self.lotw_total} confirmed" if self.lotw_total else ""
        self.status = tk.StringVar(value=f"Listening on UDP {self.config_data['udp_port']}{log_summary}{lotw_summary}")
        self.alert = tk.StringVar(value="No award target detected")
        title_bar = tk.Frame(self, bg="#1f2933")
        title_bar.pack(fill="x")
        tk.Label(title_bar, textvariable=self.status, anchor="w", fg="#d9e2ec", bg="#1f2933", padx=10, pady=8).pack(side="left", fill="x", expand=True)
        help_button = ttk.Menubutton(title_bar, text="Help")
        help_menu = tk.Menu(help_button, tearoff=False)
        help_menu.add_command(label="Release Notes", command=lambda: self.open_help_document("Release Notes", "RELEASE-NOTES.md"))
        help_menu.add_command(label="User Guide", command=lambda: self.open_help_document("User Guide", "USER-GUIDE.md"))
        help_menu.add_command(label="Check for updates", command=self.check_for_updates)
        help_menu.add_separator()
        help_menu.add_command(label="About", command=self.open_about)
        help_button.configure(menu=help_menu)
        help_button.pack(side="right", padx=(0, 8), pady=5)
        ttk.Button(title_bar, text="Settings", command=self.open_settings).pack(side="right", padx=(0, 8), pady=5)
        ttk.Button(title_bar, text="Sync LoTW", command=self.sync_lotw_from_main).pack(side="right", padx=(0, 6), pady=5)
        ttk.Button(title_bar, text="LoTW", command=self.open_lotw).pack(side="right", padx=(0, 6), pady=5)
        ttk.Button(title_bar, text="Progress", command=self.open_progress).pack(side="right", padx=(0, 6), pady=5)
        ttk.Button(title_bar, text="CQ Zone Map", command=self.open_cq_map).pack(side="right", padx=(0, 6), pady=5)
        self.main_pages = ttk.Notebook(self)
        self.main_pages.pack(fill="both", expand=True, padx=4, pady=(0, 4))
        self.live_page = tk.Frame(self.main_pages, bg="#1f2933")
        self.progress_page = ttk.Frame(self.main_pages)
        self.main_pages.add(self.live_page, text="Live Watch")
        self.main_pages.add(self.progress_page, text="Award Progress")
        self.callsign_page = CallsignView(self.main_pages, lambda: APP_DIR / self.config_data["adif_path"], saved_secret, lambda: self.config_data.get("home_grid", ""))
        self.main_pages.add(self.callsign_page, text="Callsign Lookup")
        self.alert_label = tk.Label(self.live_page, textvariable=self.alert, anchor="w", fg="#ffffff", bg="#374151", font=("Segoe UI", 10, "bold"), padx=10, pady=7)
        self.alert_label.pack(fill="x")
        self.mrc = tk.StringVar(value=f"MRC confirmed credits: {mrc_progress(self.mrc_credits)}")
        tk.Label(self.live_page, textvariable=self.mrc, anchor="w", fg="#b8f2e6", bg="#1f2933", padx=10, pady=3).pack(fill="x")

        columns = ("time", "band", "call", "grid", "snr", "kind", "message")
        self.table = ttk.Treeview(self.live_page, columns=columns, show="headings", height=9)
        for name, label, width in [
            ("time", "UTC", 58), ("band", "Band", 52), ("call", "Call", 86), ("grid", "Grid", 60),
            ("snr", "SNR", 48), ("kind", "Alert", 72), ("message", "Decode", 270),
        ]:
            self.table.heading(name, text=label)
            self.table.column(name, width=width, stretch=name == "message")
        self.table.tag_configure("alert", background="#b91c1c", foreground="white")
        self.table.pack(fill="both", expand=True, padx=8, pady=8)
        self._build_progress_page(self.progress_page)
        footer = tk.Frame(self, bg="#1f2933")
        footer.pack(fill="x")
        self.update_message = tk.StringVar(value=f"QSO Watch {VERSION}")
        tk.Label(footer, textvariable=self.update_message, anchor="w", fg="#9fb3c8", bg="#1f2933", padx=10, pady=4).pack(side="left", fill="x", expand=True)
        self.update_button = ttk.Button(footer, text="Check for updates", command=self.check_for_updates)
        self.update_button.pack(side="right", padx=8, pady=3)

        UdpReceiver(int(self.config_data["udp_port"]), self.events).start()
        self.after(150, self.consume_events)
        if first_run:
            self.after(700, self.open_settings)
        if self.config_data.get("check_updates", True):
            self.after(4000, lambda: self.check_for_updates(manual=False) if self.config_data.get("check_updates", True) else None)

    def open_help_document(self, title: str, filename: str) -> None:
        """Show the installed guide or release notes without an internet connection."""
        try:
            text = (RESOURCE_DIR / "docs" / filename).read_text(encoding="utf-8-sig")
        except OSError as exc:
            messagebox.showerror(title, f"Could not open the document:\n{exc}", parent=self)
            return
        dialog = tk.Toplevel(self)
        dialog.title(f"QSO Watch — {title}")
        dialog.geometry("780x600")
        dialog.minsize(500, 350)
        dialog.transient(self)
        dialog.attributes("-topmost", True)
        body = scrolledtext.ScrolledText(dialog, wrap="word", font=("Segoe UI", 10), padx=12, pady=10)
        body.pack(fill="both", expand=True, padx=8, pady=8)
        body.insert("1.0", text)
        body.configure(state="disabled")
        ttk.Button(dialog, text="Close", command=dialog.destroy).pack(pady=(0, 8))

    def open_about(self) -> None:
        """Display app identity, version, author, and the QSO Watch logo."""
        dialog = tk.Toplevel(self)
        dialog.title("About QSO Watch")
        dialog.transient(self)
        dialog.attributes("-topmost", True)
        dialog.resizable(False, False)
        body = ttk.Frame(dialog, padding=22)
        body.pack(fill="both", expand=True)
        ttk.Label(body, text=f"QSO Watch v{VERSION}", font=("Segoe UI", 16, "bold")).pack(pady=(0, 7))
        ttk.Label(body, text="Amateur radio contact lookup, maps, and award progress", wraplength=420, justify="center").pack(pady=(0, 10))
        try:
            original = tk.PhotoImage(master=dialog, file=str(RESOURCE_DIR / "waw-icon.png"))
            divisor = max(1, (max(original.width(), original.height()) + 159) // 160)
            dialog.logo_image = original.subsample(divisor, divisor)
            ttk.Label(body, image=dialog.logo_image).pack(pady=(0, 10))
        except tk.TclError:
            pass
        ttk.Label(body, text="© 2026 By Duan Tomlinson\nduan.tomlinson@googlemail.com", justify="center", font=("Segoe UI", 10, "bold")).pack(pady=(0, 8))
        ttk.Label(body, text="Licensed under the GNU General Public License, version 3.", wraplength=420, justify="center").pack(pady=(0, 12))
        ttk.Button(body, text="Close", command=dialog.destroy).pack()

    def check_for_updates(self, manual: bool = True) -> None:
        """Check the official public GitHub release without blocking the GUI."""
        if manual and self.available_update:
            self.offer_update(self.available_update)
            return
        if self.update_in_progress:
            return
        self.update_in_progress = True
        self.update_message.set("Checking GitHub for updates...")
        def work():
            try:
                self.events.put(("update-check", check_latest(), "", manual))
            except Exception as exc:
                self.events.put(("update-check", None, str(exc), manual))
        threading.Thread(target=work, daemon=True).start()

    def offer_update(self, release: dict) -> None:
        if self.update_in_progress:
            return
        if not messagebox.askyesno("QSO Watch update", f"QSO Watch {release['version']} is available on GitHub.\n\nDownload the Windows installer? Your settings, credentials, and logs are kept in your user data folder. You will be asked before the installer runs.\n\nThe installer is currently unsigned.", parent=self):
            return
        self.update_in_progress = True
        self.update_message.set("Downloading and checking the installer...")
        def work():
            try:
                path = download_installer(release, DATA_DIR / "updates")
                self.events.put(("update-download", path, ""))
            except Exception as exc:
                self.events.put(("update-download", None, str(exc)))
        threading.Thread(target=work, daemon=True).start()

    def complete_update_check(self, release, error, manual):
        self.update_in_progress = False
        if error:
            self.update_message.set(f"QSO Watch {VERSION} • Update check unavailable")
            if manual:
                messagebox.showerror("Update check", f"Could not check GitHub for an update:\n{error}", parent=self)
        elif release:
            self.available_update = release
            self.update_button.configure(text="Update available")
            self.update_message.set(f"QSO Watch {release['version']} is available on GitHub")
            if manual:
                self.offer_update(release)
        else:
            self.available_update = None
            self.update_button.configure(text="Check for updates")
            self.update_message.set(f"QSO Watch {VERSION} • Up to date")
            if manual:
                messagebox.showinfo("QSO Watch", "You have the latest published version.", parent=self)

    def open_cq_map(self) -> None:
        """Show the live CQ zone map inside the QSO Watch window."""
        if self.cq_map_view is None:
            self.cq_map_view = CQZoneView(
                self.main_pages, lambda: APP_DIR / self.config_data["adif_path"])
            self.main_pages.add(self.cq_map_view, text="CQ Zone Map")
        self.main_pages.select(self.cq_map_view)

    @staticmethod
    def _progress_table(parent: tk.Widget, columns: list[tuple[str, str, int]]) -> ttk.Treeview:
        table = ttk.Treeview(parent, columns=[column[0] for column in columns], show="headings")
        for name, label, width in columns:
            table.heading(name, text=label)
            table.column(name, width=width, stretch=name == columns[-1][0])
        table.pack(fill="both", expand=True, padx=8, pady=8)
        return table

    def open_lotw(self) -> None:
        """Display the locally cached LoTW-confirmed contacts."""
        self.open_progress(initial_tab="lotw")
        return
        dialog = tk.Toplevel(self)
        dialog.title("LoTW Confirmed Contacts")
        dialog.geometry("900x520")
        dialog.minsize(700, 360)
        dialog.transient(self)
        dialog.attributes("-topmost", True)
        records = load_lotw_confirmed_records(LOTW_ADIF_PATH)
        header = ttk.Frame(dialog, padding=(10, 8, 10, 2))
        header.pack(fill="x")
        ttk.Label(header, text=f"{len(records)} confirmed contacts in the local LoTW cache", font=("Segoe UI", 11, "bold")).pack(anchor="w")
        ttk.Label(header, text="Use Settings → Sync LoTW to refresh this list.", foreground="#52606d").pack(anchor="w", pady=(2, 0))
        columns = [("date", "Date", 88), ("time", "UTC", 70), ("call", "Callsign", 105), ("band", "Band", 62),
                   ("mode", "Mode", 72), ("grid", "Grid", 70), ("dxcc", "DXCC", 62), ("qsl", "LoTW QSL", 100)]
        table = self._progress_table(dialog, columns)
        for record in sorted(records, key=lambda item: (item.get("QSO_DATE", ""), item.get("TIME_ON", "")), reverse=True):
            table.insert("", "end", values=(
                record.get("QSO_DATE", ""), record.get("TIME_ON", "")[:6], record.get("CALL", ""),
                record.get("BAND", ""), record.get("MODE", ""), record.get("GRIDSQUARE", ""),
                record.get("DXCC", ""), record.get("QSLRDATE", "") or record.get("LOTW_QSLRDATE", ""),
            ))

    def _build_progress_page(self, container: tk.Widget) -> None:
        """Build the embedded award-progress view used by the main window."""
        total, confirmed = confirmed_qso_count(APP_DIR / self.config_data["adif_path"])
        current_confirmed = self.confirmed_dxcc & set(self.current_dxcc_entities)
        next_county = next((target for target in (500, 1000, 1500, 2000, 2500, 3000) if len(self.confirmed_counties) < target), 3000)
        summary = ttk.Frame(container, padding=(12, 10, 12, 4))
        summary.pack(fill="x")
        ttk.Label(summary, text="Confirmed QRZ Logbook progress", font=("Segoe UI", 11, "bold")).pack(anchor="w")
        ttk.Label(summary, text=(f"QSOs {confirmed}/{total} confirmed   •   DX World {len(current_confirmed)}/100   •   "
                                 f"US States {len(self.confirmed_states)}/50   •   Grid Squared {len(self.confirmed_grids)}/100   •   Counties {len(self.confirmed_counties)}/{next_county}"), wraplength=860).pack(anchor="w", pady=(3, 0))
        ttk.Label(summary, text=mrc_progress(self.mrc_credits), wraplength=860).pack(anchor="w", pady=(3, 0))
        pages = ttk.Notebook(container)
        pages.pack(fill="both", expand=True, padx=8, pady=(4, 8))

        dxcc_page = ttk.Frame(pages)
        pages.add(dxcc_page, text=f"DXCC needed ({340 - len(current_confirmed)})")
        dxcc_table = self._progress_table(dxcc_page, [("code", "DXCC", 60), ("name", "Entity", 300), ("continent", "Continent", 180)])
        for code, (name, continents) in sorted(self.current_dxcc_entities.items(), key=lambda item: item[1][0]):
            if code not in current_confirmed:
                dxcc_table.insert("", "end", values=(code, name, ", ".join(CONTINENT_NAMES[c] for c in continents)))

        mrc_page = ttk.Frame(pages)
        pages.add(mrc_page, text="MRC opportunities")
        band_note = f"Unconfirmed entity credits on the currently tuned {self.current_band} band." if self.current_band else "Tune WSJT-X to a band; this list will then show its unconfirmed MRC entity credits."
        ttk.Label(mrc_page, text=band_note, padding=(8, 7, 8, 0), wraplength=850).pack(anchor="w")
        mrc_table = self._progress_table(mrc_page, [("continent", "MRC", 125), ("code", "DXCC", 60), ("name", "Entity", 300), ("band", "Band", 70)])
        if self.current_band:
            for code, (name, continents) in sorted(self.mrc_dxcc_entities.items(), key=lambda item: item[1][0]):
                for continent in continents:
                    if continent in MRC_TARGETS and (continent, code, self.current_band) not in self.mrc_credits:
                        mrc_table.insert("", "end", values=(CONTINENT_NAMES[continent], code, name, self.current_band))

        tracked_page = ttk.Frame(pages)
        pages.add(tracked_page, text="Tracker notes")
        ttk.Label(tracked_page, justify="left", padding=14, wraplength=850, text=(
            "DXCC needed lists the current ARRL entities not yet confirmed in your synced QRZ log.\n\n"
            "MRC opportunities is band-specific because QRZ awards one credit for each confirmed entity on each band.\n\n"
            "Grid and county awards use QRZ confirmation totals; their full required master lists are not distributed by QRZ."
        )).pack(anchor="nw")

        lotw_page = ttk.Frame(pages)
        pages.add(lotw_page, text=f"LoTW confirmed ({self.lotw_confirmed})")
        ttk.Label(lotw_page, text=f"{self.lotw_confirmed} confirmed contacts in the local LoTW cache", font=("Segoe UI", 11, "bold"), padding=(8, 8, 8, 0)).pack(anchor="w")
        ttk.Label(lotw_page, text="Use Settings -> Sync LoTW to refresh this list.", foreground="#52606d", padding=(8, 2, 8, 0)).pack(anchor="w")
        lotw_table = self._progress_table(lotw_page, [("date", "Date", 88), ("time", "UTC", 70), ("call", "Callsign", 105), ("band", "Band", 62), ("mode", "Mode", 72), ("grid", "Grid", 70), ("dxcc", "DXCC", 62), ("qsl", "LoTW QSL", 100)])
        for record in sorted(load_lotw_confirmed_records(LOTW_ADIF_PATH), key=lambda item: (item.get("QSO_DATE", ""), item.get("TIME_ON", "")), reverse=True):
            lotw_table.insert("", "end", values=(record.get("QSO_DATE", ""), record.get("TIME_ON", "")[:6], record.get("CALL", ""), record.get("BAND", ""), record.get("MODE", ""), record.get("GRIDSQUARE", ""), record.get("DXCC", ""), record.get("QSLRDATE", "") or record.get("LOTW_QSLRDATE", "")))

        self.progress_pages = pages
        self.progress_lotw_page = lotw_page

    def open_progress(self, initial_tab: str = "") -> None:
        """Select the embedded Award Progress tab in the single main window."""
        self.main_pages.select(self.progress_page)
        if initial_tab == "lotw":
            self.progress_pages.select(self.progress_lotw_page)

    def _legacy_open_progress(self, initial_tab: str = "") -> None:
        """Show local award progress and practical lists of unworked credits."""
        dialog = tk.Toplevel(self)
        dialog.title("Award Progress & Needed Credits")
        dialog.geometry("900x560")
        dialog.minsize(700, 420)
        dialog.transient(self)
        dialog.attributes("-topmost", True)
        total, confirmed = confirmed_qso_count(APP_DIR / self.config_data["adif_path"])
        current_confirmed = self.confirmed_dxcc & set(self.current_dxcc_entities)
        next_county = next((target for target in (500, 1000, 1500, 2000, 2500, 3000) if len(self.confirmed_counties) < target), 3000)
        summary = ttk.Frame(dialog, padding=(12, 10, 12, 4))
        summary.pack(fill="x")
        ttk.Label(summary, text="Confirmed QRZ Logbook progress", font=("Segoe UI", 11, "bold")).pack(anchor="w")
        ttk.Label(summary, text=(
            f"QSOs {confirmed}/{total} confirmed   •   DX World {len(current_confirmed)}/100   •   "
            f"US States {len(self.confirmed_states)}/50   •   Grid Squared {len(self.confirmed_grids)}/100   •   Counties {len(self.confirmed_counties)}/{next_county}"
        ), wraplength=660).pack(anchor="w", pady=(3, 0))
        ttk.Label(summary, text=mrc_progress(self.mrc_credits), wraplength=660).pack(anchor="w", pady=(3, 0))

        pages = ttk.Notebook(dialog)
        pages.pack(fill="both", expand=True, padx=8, pady=(4, 8))

        dxcc_page = ttk.Frame(pages)
        pages.add(dxcc_page, text=f"DXCC needed ({340 - len(current_confirmed)})")
        dxcc_table = self._progress_table(dxcc_page, [("code", "DXCC", 60), ("name", "Entity", 300), ("continent", "Continent", 180)])
        for code, (name, continents) in sorted(self.current_dxcc_entities.items(), key=lambda item: item[1][0]):
            if code not in current_confirmed:
                dxcc_table.insert("", "end", values=(code, name, ", ".join(CONTINENT_NAMES[c] for c in continents)))

        mrc_page = ttk.Frame(pages)
        pages.add(mrc_page, text="MRC opportunities")
        if self.current_band:
            band_note = f"Unconfirmed entity credits on the currently tuned {self.current_band} band."
        else:
            band_note = "Tune WSJT-X to a band; this list will then show its unconfirmed MRC entity credits."
        ttk.Label(mrc_page, text=band_note, padding=(8, 7, 8, 0), wraplength=650).pack(anchor="w")
        mrc_table = self._progress_table(mrc_page, [("continent", "MRC", 125), ("code", "DXCC", 60), ("name", "Entity", 300), ("band", "Band", 70)])
        if self.current_band:
            for code, (name, continents) in sorted(self.mrc_dxcc_entities.items(), key=lambda item: item[1][0]):
                for continent in continents:
                    if continent in MRC_TARGETS and (continent, code, self.current_band) not in self.mrc_credits:
                        mrc_table.insert("", "end", values=(CONTINENT_NAMES[continent], code, name, self.current_band))

        tracked_page = ttk.Frame(pages)
        pages.add(tracked_page, text="Tracker notes")
        ttk.Label(tracked_page, justify="left", padding=14, wraplength=650, text=(
            "DXCC needed lists the current ARRL entities not yet confirmed in your synced QRZ log.\n\n"
            "MRC opportunities is band-specific because QRZ awards one credit for each confirmed entity on each band. "
            "It uses the active WSJT-X dial frequency and refreshes whenever you reopen this window.\n\n"
            "Grid and county awards use QRZ confirmation totals; their full required master lists are not distributed by QRZ, so this dashboard shows the next endorsement target rather than an inaccurate missing-entity list."
        )).pack(anchor="nw")

        lotw_page = ttk.Frame(pages)
        pages.add(lotw_page, text=f"LoTW confirmed ({self.lotw_confirmed})")
        lotw_header = ttk.Frame(lotw_page, padding=(8, 8, 8, 0))
        lotw_header.pack(fill="x")
        ttk.Label(lotw_header, text=f"{self.lotw_confirmed} confirmed contacts in the local LoTW cache", font=("Segoe UI", 11, "bold")).pack(anchor="w")
        ttk.Label(lotw_header, text="Use Settings -> Sync LoTW to refresh this list.", foreground="#52606d").pack(anchor="w", pady=(2, 0))
        lotw_table = self._progress_table(lotw_page, [("date", "Date", 88), ("time", "UTC", 70), ("call", "Callsign", 105), ("band", "Band", 62),
                                                       ("mode", "Mode", 72), ("grid", "Grid", 70), ("dxcc", "DXCC", 62), ("qsl", "LoTW QSL", 100)])
        for record in sorted(load_lotw_confirmed_records(LOTW_ADIF_PATH), key=lambda item: (item.get("QSO_DATE", ""), item.get("TIME_ON", "")), reverse=True):
            lotw_table.insert("", "end", values=(record.get("QSO_DATE", ""), record.get("TIME_ON", "")[:6], record.get("CALL", ""),
                                                   record.get("BAND", ""), record.get("MODE", ""), record.get("GRIDSQUARE", ""),
                                                   record.get("DXCC", ""), record.get("QSLRDATE", "") or record.get("LOTW_QSLRDATE", "")))
        if initial_tab == "lotw":
            pages.select(lotw_page)

    def open_settings(self) -> None:
        dialog = tk.Toplevel(self)
        dialog.title("QSO Watch Settings")
        dialog.transient(self)
        dialog.attributes("-topmost", True)
        dialog.resizable(False, False)
        body = ttk.Frame(dialog, padding=14)
        body.grid()
        ttk.Label(body, text="QRZ Logbook API key").grid(row=0, column=0, sticky="w")
        key = tk.StringVar()
        entry = ttk.Entry(body, textvariable=key, show="•", width=42)
        entry.grid(row=1, column=0, sticky="ew", pady=(3, 4))
        has_key = bool(saved_qrz_key())
        hint = "A key is saved securely; leave this blank to keep it." if has_key else "Used only for QRZ Logbook synchronization."
        ttk.Label(body, text=hint, foreground="#52606d", wraplength=330).grid(row=2, column=0, sticky="w")
        result = tk.StringVar(value="The key is protected with Windows DPAPI for this Windows user.")
        ttk.Label(body, textvariable=result, foreground="#52606d", wraplength=330).grid(row=3, column=0, sticky="w", pady=(8, 8))

        ttk.Separator(body).grid(row=4, column=0, sticky="ew", pady=(2, 10))
        ttk.Label(body, text="QRZ XML callsign lookup (for live DXCC/county checks)").grid(row=5, column=0, sticky="w")
        xml_user = tk.StringVar()
        xml_password = tk.StringVar()
        ttk.Entry(body, textvariable=xml_user, width=42).grid(row=6, column=0, sticky="ew", pady=(3, 3))
        ttk.Entry(body, textvariable=xml_password, show="•", width=42).grid(row=7, column=0, sticky="ew", pady=(0, 4))
        xml_hint = "XML credentials are saved; leave both fields blank to keep them." if saved_secret("qrz_xml_username") else "Enter your QRZ XML subscription username, then password."
        ttk.Label(body, text=xml_hint, foreground="#52606d", wraplength=330).grid(row=8, column=0, sticky="w")

        ttk.Separator(body).grid(row=9, column=0, sticky="ew", pady=(10, 10))
        ttk.Label(body, text="LoTW confirmed-contact synchronization").grid(row=10, column=0, sticky="w")
        lotw_user = tk.StringVar()
        lotw_password = tk.StringVar()
        ttk.Entry(body, textvariable=lotw_user, width=42).grid(row=11, column=0, sticky="ew", pady=(3, 3))
        ttk.Entry(body, textvariable=lotw_password, show="â€¢", width=42).grid(row=12, column=0, sticky="ew", pady=(0, 4))
        lotw_hint = "LoTW credentials are saved securely; leave both blank to keep them." if saved_lotw_username() else "Enter the LoTW login username and password from ARRL."
        ttk.Label(body, text=lotw_hint, foreground="#52606d", wraplength=330).grid(row=13, column=0, sticky="w")

        ttk.Separator(body).grid(row=14, column=0, sticky="ew", pady=(8, 4))
        ttk.Label(body, text="Your home grid (optional, e.g. FN31 or FN31pr)").grid(row=15, column=0, sticky="w")
        home_grid = tk.StringVar(value=self.config_data.get("home_grid", ""))
        ttk.Entry(body, textvariable=home_grid, width=42).grid(row=16, column=0, sticky="ew")
        ttk.Label(body, text="Existing ADIF log (optional; QRZ sync can supply one)").grid(row=17, column=0, sticky="w", pady=(5,0))
        adif_path = tk.StringVar(value=self.config_data.get("adif_path", "qrz-logbook-sync.adi"))
        path_row = ttk.Frame(body); path_row.grid(row=18, column=0, sticky="ew")
        ttk.Entry(path_row, textvariable=adif_path, width=33).pack(side="left", fill="x", expand=True)
        def choose_log():
            name = filedialog.askopenfilename(parent=dialog, title="Choose ADIF log", filetypes=[("ADIF logs", "*.adi *.adif"), ("All files", "*.*")])
            if name: adif_path.set(name)
        ttk.Button(path_row, text="Browse", command=choose_log).pack(side="left", padx=(5,0))
        ttk.Label(body, text="UDP port (restart QSO Watch after changing)").grid(row=19, column=0, sticky="w", pady=(5,0))
        udp_port = tk.StringVar(value=str(self.config_data.get("udp_port", 2239)))
        ttk.Entry(body, textvariable=udp_port, width=10).grid(row=20, column=0, sticky="w")
        auto_updates = tk.BooleanVar(value=self.config_data.get("check_updates", True))
        ttk.Checkbutton(body, text="Check GitHub for updates when QSO Watch starts", variable=auto_updates).grid(row=21, column=0, sticky="w", pady=(6, 0))

        def save_only() -> bool:
            grid = home_grid.get().strip().upper()
            if grid and not re.fullmatch(r"[A-R]{2}[0-9]{2}(?:[A-X]{2})?", grid):
                result.set("Enter a 4- or 6-character Maidenhead home grid.")
                return False
            try:
                port = int(udp_port.get())
                if not 1 <= port <= 65535: raise ValueError()
            except ValueError:
                result.set("UDP port must be between 1 and 65535.")
                return False
            self.config_data.update(home_grid=grid, adif_path=adif_path.get().strip() or "qrz-logbook-sync.adi", udp_port=port, check_updates=auto_updates.get())
            CONFIG_PATH.write_text(json.dumps(self.config_data, indent=2) + "\n", encoding="utf-8")
            result.set("Settings saved. Restart to apply a new log path or UDP port.")
            if key.get().strip():
                save_qrz_key(key.get().strip())
                key.set("")
                result.set("QRZ API key saved securely.")
            if xml_user.get().strip() or xml_password.get():
                if not (xml_user.get().strip() and xml_password.get()):
                    result.set("Enter both QRZ XML username and password.")
                    return False
                save_secret("qrz_xml_username", xml_user.get().strip())
                save_secret("qrz_xml_password", xml_password.get())
                xml_user.set("")
                xml_password.set("")
                result.set("QRZ XML lookup credentials saved securely.")
            if lotw_user.get().strip() or lotw_password.get():
                if not (lotw_user.get().strip() and lotw_password.get()):
                    result.set("Enter both LoTW username and password.")
                    return False
                save_secret("lotw_username", lotw_user.get().strip())
                save_secret("lotw_password", lotw_password.get())
                lotw_user.set("")
                lotw_password.set("")
                result.set("LoTW credentials saved securely.")
            return True

        def save_and_sync() -> None:
            if not save_only():
                return
            if not saved_qrz_key():
                result.set("Enter a QRZ Logbook API key before syncing.")
                return
            result.set("Syncing QRZ logbook…")
            self.sync_qrz_logbook(result)

        def sync_lotw() -> None:
            if not save_only():
                return
            if not (saved_lotw_username() and saved_lotw_password()):
                result.set("Enter LoTW username and password before syncing.")
                return
            result.set("Syncing LoTW confirmed contacts...")
            self.sync_lotw(result)

        buttons = ttk.Frame(body)
        buttons.grid(row=22, column=0, sticky="e", pady=(10, 0))
        ttk.Button(buttons, text="Save", command=save_only).pack(side="left", padx=(0, 6))
        ttk.Button(buttons, text="Save & Sync Logbook", command=save_and_sync).pack(side="left", padx=(0, 6))
        ttk.Button(buttons, text="Sync LoTW", command=sync_lotw).pack(side="left", padx=(0, 6))
        ttk.Button(buttons, text="Close", command=dialog.destroy).pack(side="left")
        entry.focus_set()

    def sync_lotw_from_main(self) -> None:
        """Start a guarded LoTW sync from the main-window button."""
        if not (saved_lotw_username() and saved_lotw_password()):
            self.alert.set("LoTW sync unavailable: credentials are not saved. Open Settings to add them.")
            self.alert_label.configure(bg="#dc2626")
            return
        self.status.set("Syncing LoTW confirmed contacts...")
        self.sync_lotw(self.status)

    def sync_lotw(self, result: tk.StringVar) -> None:
        """Download LoTW's confirmed QSO ADIF report without exposing credentials."""
        def work() -> None:
            try:
                params = urllib.parse.urlencode({
                    "login": saved_lotw_username(),
                    "password": saved_lotw_password(),
                    "qso_query": "1",
                    "qso_qsl": "1",
                    "qso_qsldetail": "1",
                })
                request = urllib.request.Request(
                    "https://lotw.arrl.org/lotwuser/lotwreport.adi?" + params,
                    headers={"User-Agent": "WSJT-Award-Watch/1.0"},
                )
                adif = urllib.request.urlopen(request, timeout=60).read().decode("utf-8", errors="replace")
                if "<eoh>" not in adif.lower() or "<eor>" not in adif.lower():
                    raise RuntimeError("LoTW returned an error or no confirmed ADIF records")
                LOTW_ADIF_PATH.write_text(adif, encoding="utf-8")
                self.lotw_total, self.lotw_confirmed = lotw_confirmed_qso_count(LOTW_ADIF_PATH)
                self.events.put(("sync", f"LoTW sync complete: {self.lotw_confirmed}/{self.lotw_total} confirmed QSOs", result))
            except Exception as exc:
                self.events.put(("sync-error", f"LoTW sync failed: {exc}", result))
        threading.Thread(target=work, daemon=True).start()

    def sync_qrz_logbook(self, result: tk.StringVar) -> None:
        def work() -> None:
            try:
                payload = urllib.parse.urlencode({
                    "KEY": saved_qrz_key(), "ACTION": "FETCH", "OPTION": "ALL,TYPE:ADIF"
                }).encode("ascii")
                request = urllib.request.Request("https://logbook.qrz.com/api", data=payload, method="POST")
                response = urllib.request.urlopen(request, timeout=45).read().decode("utf-8", errors="replace")
                result = re.search(r"(?:^|&)RESULT=([^&]+)", response)
                if not result or result.group(1) != "OK":
                    reason = re.search(r"(?:^|&)REASON=([^&]+)", response)
                    raise RuntimeError(urllib.parse.unquote_plus(reason.group(1)) if reason else "QRZ rejected the request")
                # QRZ returns ADIF HTML-escaped and un-URL-encoded; parse_qs() would
                # mistake every '&lt;' sequence in the ADIF for another query field.
                adif = html.unescape(response.split("&ADIF=", 1)[1]) if "&ADIF=" in response else ""
                if "<eor>" not in adif.lower():
                    raise RuntimeError("QRZ returned no ADIF records")
                SYNC_ADIF_PATH.write_text(adif, encoding="utf-8")
                self.config_data["adif_path"] = SYNC_ADIF_PATH.name
                CONFIG_PATH.write_text(json.dumps(self.config_data, indent=2) + "\n", encoding="utf-8")
                total, confirmed = confirmed_qso_count(SYNC_ADIF_PATH)
                self.confirmed_grids = confirmed_grid_squares(SYNC_ADIF_PATH)
                self.confirmed_dxcc = confirmed_dxcc_entities(SYNC_ADIF_PATH)
                self.confirmed_counties = confirmed_counties(SYNC_ADIF_PATH)
                self.confirmed_states = confirmed_us_states(SYNC_ADIF_PATH)
                self.confirmed_dxcc_bands = confirmed_dxcc_bands(SYNC_ADIF_PATH)
                self.mrc_credits = confirmed_mrc_credits(SYNC_ADIF_PATH, self.dxcc_continents)
                self.events.put(("sync", f"QRZ sync complete: {confirmed}/{total} confirmed QSOs", result))
            except Exception as exc:
                self.events.put(("sync-error", f"QRZ sync failed: {exc}", result))
        threading.Thread(target=work, daemon=True).start()

    def is_target(self, item: Decode) -> str:
        call = item.callsign.upper()
        grid = item.grid.upper()
        if call and call in {value.upper() for value in self.config_data["needed_callsigns"]}:
            return "CALL"
        if grid and any(grid.startswith(value.upper()) for value in self.config_data["needed_grid_squares"]):
            return "GRID"
        if call and any(call.startswith(value.upper()) for value in self.config_data["needed_callsign_prefixes"]):
            return "PREFIX"
        if len(grid) >= 4 and grid[:4] not in self.confirmed_grids:
            return "NEW GRID"
        return ""

    def may_alert(self, key: str) -> bool:
        """Allow one audible/banner alert per target during the configured cooldown."""
        now = time.time()
        cooldown = max(0, int(self.config_data.get("alert_cooldown_seconds", 900)))
        previous = self.last_alerts.get(key, 0)
        if now - previous < cooldown:
            return False
        self.last_alerts[key] = now
        return True

    def save_callsign_cache(self) -> None:
        with self.cache_lock:
            CALLSIGN_CACHE_PATH.write_text(json.dumps(self.callsign_cache, indent=2, sort_keys=True) + "\n", encoding="utf-8")

    def evaluate_lookup(self, call: str, result: dict[str, str | float], band: str, row_id: str) -> None:
        dxcc, state, county = str(result.get("dxcc", "")), str(result.get("state", "")), str(result.get("county", ""))
        if dxcc and dxcc not in self.confirmed_dxcc:
            self.events.put(("dxcc", call, dxcc, row_id))
        if dxcc:
            entity = str(int(dxcc))
            candidate_state = ENTITY_STATE.get(entity, state.upper() if entity == "291" and state else "")
            if candidate_state and candidate_state not in self.confirmed_states:
                self.events.put(("state", call, candidate_state, row_id))
        if dxcc and band and (str(int(dxcc)), band) not in self.confirmed_dxcc_bands:
            self.events.put(("dxcc-band", call, str(int(dxcc)), band, row_id))
        county_id = f"{state},{county}".upper() if state and county else ""
        if county_id and county_id not in self.confirmed_counties:
            self.events.put(("county", call, county_id, row_id))
        if dxcc and band:
            entity = str(int(dxcc))
            for continent in self.dxcc_continents.get(entity, ()):
                if (continent, entity, band) not in self.mrc_credits:
                    self.events.put(("mrc", call, continent, entity, band, row_id))

    def lookup_dxcc(self, call: str, band: str, row_id: str) -> None:
        def work() -> None:
            try:
                with self.cache_lock:
                    cached = self.callsign_cache.get(call, {})
                if cached and time.time() - float(cached.get("updated", 0)) < 30 * 24 * 3600:
                    self.evaluate_lookup(call, cached, band, row_id)
                    return
                username = saved_secret("qrz_xml_username")
                password = saved_secret("qrz_xml_password")
                if not username or not password:
                    return
                query = urllib.parse.urlencode({"username": username, "password": password, "agent": "QSOWatch1.0"})
                root = ET.fromstring(urllib.request.urlopen("https://xmldata.qrz.com/xml/current/?" + query, timeout=30).read())
                key = next((n.text for n in root.iter() if n.tag.endswith("Key")), "")
                root = ET.fromstring(urllib.request.urlopen("https://xmldata.qrz.com/xml/current/?" + urllib.parse.urlencode({"s": key, "callsign": call}), timeout=30).read())
                dxcc = next((n.text for n in root.iter() if n.tag.endswith("dxcc")), "")
                state = next((n.text for n in root.iter() if n.tag.endswith("state")), "")
                county = next((n.text for n in root.iter() if n.tag.endswith("county")), "")
                result: dict[str, str | float] = {"dxcc": dxcc or "", "state": state or "", "county": county or "", "updated": time.time()}
                with self.cache_lock:
                    self.callsign_cache[call] = result
                self.save_callsign_cache()
                self.evaluate_lookup(call, result, band, row_id)
            except Exception: pass
        threading.Thread(target=work, daemon=True).start()

    def mark_row(self, row_id: str, label: str) -> None:
        """Add a completed lookup result to the originating live-decode row."""
        if not row_id or not self.table.exists(row_id):
            return
        values = list(self.table.item(row_id, "values"))
        if len(values) < 6:
            return
        current = values[5]
        labels = [] if current in {"", "—"} else current.split(" | ")
        if label not in labels:
            labels.append(label)
        values[5] = " | ".join(labels)
        self.table.item(row_id, values=values, tags=("alert",))

    def consume_events(self) -> None:
        while True:
            try:
                item = self.events.get_nowait()
            except queue.Empty:
                break
            if isinstance(item, tuple):
                if item[0] == "update-check":
                    self.complete_update_check(item[1], item[2], item[3])
                    continue
                if item[0] == "update-download":
                    self.update_in_progress = False
                    if item[2]:
                        self.update_message.set("Update download failed")
                        messagebox.showerror("QSO Watch update", f"Could not download or verify the installer:\n{item[2]}", parent=self)
                    else:
                        self.update_message.set("Update downloaded and checksum verified")
                        if messagebox.askyesno("QSO Watch update", "The installer was downloaded and its checksum verified. It is not digitally signed.\n\nRun it now? Close QSO Watch if the installer asks. Your settings, credentials, and logs are kept separately.", parent=self):
                            try:
                                os.startfile(str(item[1]))
                            except OSError as exc:
                                messagebox.showerror("QSO Watch update", f"Could not start the installer:\n{exc}", parent=self)
                    continue
                if item[0] == "udp-error":
                    self.status.set(item[1])
                    self.alert.set(item[1])
                    continue
                if item[0] == "wsjt-status":
                    if item[1]:
                        self.current_band = band_from_frequency(item[1])
                    if item[2] is not None:
                        self.callsign_page.update_dx_call(item[2])
                    continue
                if item[0] == "frequency":
                    self.current_band = band_from_frequency(item[1])
                    continue
                if item[0] == "dxcc":
                    self.mark_row(item[3], "NEW DXCC")
                    if self.may_alert(f"dxcc:{item[2]}"):
                        self.alert.set(f"POTENTIAL NEW DXCC: {item[1]} (entity {item[2]})")
                        self.alert_label.configure(bg="#dc2626")
                    continue
                if item[0] == "county":
                    self.mark_row(item[3], "NEW COUNTY")
                    if self.may_alert(f"county:{item[2]}"):
                        self.alert.set(f"POTENTIAL NEW COUNTY: {item[1]} ({item[2]})")
                        self.alert_label.configure(bg="#dc2626")
                    continue
                if item[0] == "state":
                    self.mark_row(item[3], "NEW STATE")
                    if self.may_alert(f"state:{item[2]}"):
                        self.alert.set(f"POTENTIAL NEW US STATE: {item[1]} ({item[2]})")
                        self.alert_label.configure(bg="#dc2626")
                    continue
                if item[0] == "dxcc-band":
                    self.mark_row(item[4], "DXCC-BAND")
                    if self.may_alert(f"dxcc-band:{item[2]}:{item[3]}"):
                        self.alert.set(f"POTENTIAL NEW DXCC-BAND: {item[1]} (entity {item[2]} on {item[3]})")
                        self.alert_label.configure(bg="#dc2626")
                    continue
                if item[0] == "mrc":
                    self.mark_row(item[5], "MRC")
                    if self.may_alert(f"mrc:{item[3]}:{item[4]}"):
                        continent = CONTINENT_NAMES[item[2]]
                        self.alert.set(f"POTENTIAL MRC CREDIT: {item[1]} â€¢ {continent} entity {item[3]} on {item[4]}")
                        self.alert_label.configure(bg="#dc2626")
                    continue
                if item[0] == "sync":
                    self.status.set(item[1])
                    self.mrc.set(f"MRC confirmed credits: {mrc_progress(self.mrc_credits)}")
                else:
                    self.alert.set(item[1])
                    self.alert_label.configure(bg="#dc2626")
                if len(item) > 2:
                    item[2].set(item[1])
                continue
            if self.config_data.get("show_only_cq", True) and not item.message.startswith("CQ "):
                continue
            kind = self.is_target(item)
            lookup_call = ""
            if item.callsign != "—" and item.callsign not in self.looked_up:
                self.looked_up.add(item.callsign)
                lookup_call = item.callsign
            alert_key = f"{kind}:{item.grid if kind == 'NEW GRID' else item.callsign}"
            notify = bool(kind) and self.may_alert(alert_key)
            values = (item.timestamp, self.current_band or "—", item.callsign, item.grid or "—", f"{item.snr} dB", kind or "—", item.message)
            row_id = self.table.insert("", 0, values=values, tags=("alert",) if notify else ())
            if lookup_call:
                self.lookup_dxcc(lookup_call, self.current_band, row_id)
            for child in self.table.get_children()[30:]:
                self.table.delete(child)
            self.status.set(f"Listening on UDP {self.config_data['udp_port']} • last decode {item.mode} at {item.timestamp} UTC")
            if notify:
                self.alert.set(f"POTENTIAL {kind}: {item.callsign} {item.grid}".strip())
                self.alert_label.configure(bg="#dc2626")
        self.after(150, self.consume_events)


if __name__ == "__main__":
    import sys
    if "--self-test" in sys.argv:
        from selfcheck import run
        run()
    else:
        AwardWatch().mainloop()
