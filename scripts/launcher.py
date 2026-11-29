#!/usr/bin/env python3
"""Launcher and disc picker for the ports in games/.

Start it with `python3 scripts/launcher.py`, or double-click
`scripts/launcher.cmd` on Windows. It lists the ports already in games/, takes
a new disc image through scripts/port.sh (or port-windows.cmd's environment),
and starts the native runner or the browser build.

No extra packages: it uses the tkinter that ships with Python.
"""

from __future__ import annotations

import argparse
import json
import os
import queue
import re
import socket
import subprocess
import sys
import threading
import time
import webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
GAMES = ROOT / "games"
BUILDS = ROOT / "build"
IS_WINDOWS = os.name == "nt"
EXE = ".exe" if IS_WINDOWS else ""

DISC_TYPES = [
    ("Disc images", "*.iso *.chd *.cue *.bin *.img *.zip *.7z"),
    ("ISO", "*.iso"),
    ("CHD", "*.chd"),
    ("BIN and CUE", "*.cue *.bin"),
    ("Archives", "*.zip *.7z"),
    ("All files", "*.*"),
]

PATCH_TYPES = [
    ("Patch add-ons", "*.pnach *.txt"),
    ("PCSX2 patches", "*.pnach"),
    ("Runtime patch lists", "*.txt"),
    ("All files", "*.*"),
]

DEFAULT_PORT = 8620
STATE_FILE = GAMES / ".launcher.json"
WINDOW_GEOMETRY = re.compile(r"^\d+x\d+([+-]\d+[+-]\d+)?$")

DEFAULT_SETTINGS = {
    "fullscreen": False,
    "widescreen": False,
    "software_renderer": False,
    "mute": False,
    "single_thread": False,
    "quick_build": False,
    "scale": 1,
    "window_scale": 0,
    "aa": False,
    "server_port": DEFAULT_PORT,
    "open_browser": True,
}


def load_state() -> dict:
    try:
        raw = json.loads(STATE_FILE.read_text())
    except (OSError, ValueError):
        raw = {}
    if not isinstance(raw, dict):
        raw = {}
    settings = dict(DEFAULT_SETTINGS)
    saved = raw.get("settings")
    if isinstance(saved, dict):
        for key, value in saved.items():
            if key in settings and isinstance(value, type(settings[key])):
                settings[key] = value
    last_dir = raw.get("last_dir")
    last_patch_dir = raw.get("last_patch_dir")
    window = raw.get("window")
    game_patches = raw.get("game_patches")
    return {
        "last_dir": last_dir if isinstance(last_dir, str) else "",
        "last_patch_dir": last_patch_dir if isinstance(last_patch_dir, str) else "",
        "settings": settings,
        "window": window if isinstance(window, str) else "",
        "game_patches": game_patches if isinstance(game_patches, dict) else {},
    }


def save_state(state: dict) -> None:
    try:
        GAMES.mkdir(parents=True, exist_ok=True)
        STATE_FILE.write_text(json.dumps(state, indent=2))
    except OSError:
        pass


# ---------------------------------------------------------------- repository


def clean_name(text: str) -> str:
    """A folder name under games/: lowercase, no spaces."""
    return re.sub(r"[^a-z0-9._-]+", "-", text.strip().lower()).strip("-._")


def suggested_name(disc: Path) -> str:
    """A short port name from a disc file name."""
    try:
        parts = disc.resolve().relative_to(GAMES.resolve()).parts
        if len(parts) >= 2:
            return clean_name(parts[0])
    except (ValueError, OSError):
        pass
    stem = disc.stem
    for marker in (" (", " ["):
        if marker in stem:
            stem = stem.split(marker, 1)[0]
    return clean_name(stem)[:40] or "game"


def boot_program(game: Path) -> str | None:
    """The BOOT2 program named in the game's SYSTEM.CNF, if it was extracted."""
    try:
        text = (game / "disc" / "SYSTEM.CNF").read_text(errors="replace")
    except OSError:
        return None
    for line in text.splitlines():
        if not line.strip().upper().startswith("BOOT2") or "=" not in line:
            continue
        value = line.split("=", 1)[1].strip().split("\\")[-1]
        program = value.split(";")[0].strip()
        if program:
            return program
    return None


def elf_for(name: str) -> Path | None:
    """The executable the native runner was translated from."""
    game = GAMES / name
    patched = game / "patched"
    if patched.is_dir():
        files = sorted(path for path in patched.iterdir() if path.is_file())
        if files:
            return files[0]
    core = game / "core.elf"
    if core.exists():
        return core
    program = boot_program(game)
    if program:
        candidate = game / "disc" / program
        if candidate.exists():
            return candidate
    return None


def native_runner(name: str) -> Path:
    return BUILDS / f"native-{name}" / f"ps2run{EXE}"


def web_page(name: str) -> Path:
    return BUILDS / f"web-{name}" / "ps2web.html"


def disc_image(name: str) -> Path:
    return GAMES / name / "disc.iso"


def scan_games() -> list[dict]:
    found = []
    if not GAMES.is_dir():
        return found
    for entry in sorted(GAMES.iterdir()):
        if not entry.is_dir() or entry.name.startswith("."):
            continue
        disc = disc_image(entry.name)
        boot = boot_program(entry)
        if not disc.exists() and boot is None:
            continue
        found.append(
            {
                "name": entry.name,
                "disc": disc,
                "boot": boot,
                "native": native_runner(entry.name).exists(),
                "web": web_page(entry.name).exists(),
            }
        )
    return found


# ---------------------------------------------------------------- shell bits


def sh_quote(text: str) -> str:
    return "'" + str(text).replace("'", "'\\''") + "'"


def posix_path(path: Path) -> str:
    text = path.resolve().as_posix()
    if IS_WINDOWS and re.match(r"^[A-Za-z]:/", text):
        text = "/" + text[0].lower() + text[2:]
    return text


def msys_root() -> Path | None:
    """The MSYS2 a Windows build should use, in the order port-windows.cmd tries."""
    for candidate in (ROOT / "tools" / "msys64", ROOT.parent / "tools" / "msys64", Path("C:/msys64")):
        if (candidate / "usr" / "bin" / "bash.exe").exists():
            return candidate
    return None


def format_bytes(size: int) -> str:
    if size >= 1 << 30:
        return f"{size / (1 << 30):.2f} GB"
    if size >= 1 << 20:
        return f"{size / (1 << 20):.1f} MB"
    if size >= 1 << 10:
        return f"{size / (1 << 10):.1f} KB"
    return f"{size} B"


def inspect_disc_info(disc: Path) -> str:
    """Return a concise summary (size, format, and BOOT2 ID when readable) for a disc image."""
    if not disc.exists():
        return "file not found"
    ext = disc.suffix.lstrip(".").upper() or "FILE"
    try:
        size_text = format_bytes(disc.stat().st_size)
    except OSError:
        size_text = "?"
    boot = None
    if disc.suffix.lower() == ".iso":
        try:
            scripts_dir = str(ROOT / "scripts")
            if scripts_dir not in sys.path:
                sys.path.insert(0, scripts_dir)
            import disc as disc_mod

            img = disc_mod.Image(str(disc))
            try:
                entry = img.find("SYSTEM.CNF")
                if entry:
                    img.file.seek(entry[2] * disc_mod.SECTOR)
                    text = img.file.read(min(entry[3], 4096)).decode("ascii", errors="replace")
                    for line in text.splitlines():
                        if line.strip().upper().startswith("BOOT2") and "=" in line:
                            val = line.split("=", 1)[1].strip().split("\\")[-1].split(";")[0].strip()
                            if val:
                                boot = val
                                break
            finally:
                img.file.close()
        except Exception:
            pass
    parts = [f"{size_text} ({ext})"]
    if boot:
        parts.append(f"BOOT2: {boot}")
    return "  ·  ".join(parts)


def pnach_sections(path: Path) -> list[str]:
    """Return [Section] headers declared in a .pnach file."""
    if not path.is_file() or path.suffix.lower() != ".pnach":
        return []
    found: list[str] = []
    try:
        for raw in path.read_text(encoding="utf-8", errors="replace").splitlines():
            line = raw.split("//", 1)[0].strip()
            if line.startswith("[") and line.endswith("]"):
                name = line[1:-1].strip()
                if name and name not in found:
                    found.append(name)
    except OSError:
        pass
    return found


def compile_runtime_patches(path: Path, sections: list[str], out_path: Path) -> int:
    """Convert a .pnach file (or copy a .txt runtime patch list) into out_path; returns patch count."""
    if path.suffix.lower() != ".pnach":
        lines = [ln.strip() for ln in path.read_text(encoding="utf-8", errors="replace").splitlines() if ln.strip() and not ln.strip().startswith("#")]
        out_path.write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")
        return len(lines)
    scripts_dir = str(ROOT / "scripts")
    if scripts_dir not in sys.path:
        sys.path.insert(0, scripts_dir)
    import pnach as pnach_mod

    wanted = {s.strip() for s in sections if s.strip()}
    sec_info: dict = {}
    skipped: list[str] = []
    patches = pnach_mod.parse(str(path), wanted, sec_info, skipped)
    with open(out_path, "w", encoding="utf-8") as out:
        for place, address, size, value in patches:
            out.write(f"{place} {address:08X} {size} {value:X}\n")
    return len(patches)


def port_command(
    name: str,
    disc: Path,
    build_web: bool,
    quick: bool = False,
    pnach: Path | None = None,
    sections: list[str] | None = None,
) -> tuple[list[str] | None, dict]:
    """How to run scripts/port.sh here, or (None, {}) when it cannot be found."""
    flags = [] if build_web else ["--native-only"]
    if quick:
        flags.append("--quick")
    if pnach is not None and pnach.suffix.lower() == ".pnach":
        flags.extend(["--pnach", posix_path(pnach) if IS_WINDOWS else str(pnach)])
        for sec in sections or []:
            sec = sec.strip()
            if sec:
                flags.extend(["--pnach-section", sec])
    if not IS_WINDOWS:
        return (["bash", str(ROOT / "scripts" / "port.sh"), name, str(disc), *flags], dict(os.environ))
    msys = msys_root()
    if msys is None:
        return None, {}
    script = f"cd {sh_quote(posix_path(ROOT))} && scripts/port.sh {sh_quote(name)} {sh_quote(posix_path(disc))}"
    if flags:
        script += " " + " ".join(sh_quote(f) for f in flags)
    env = dict(os.environ, MSYSTEM="CLANG64")
    return ([str(msys / "usr" / "bin" / "bash.exe"), "-lc", script], env)


def native_args(
    name: str,
    settings: dict,
    extra_patches: Path | None = None,
    use_patches: bool = True,
) -> list[str]:
    """The ps2run command line for a game, or an empty list when it is not built."""
    runner = native_runner(name)
    elf = elf_for(name)
    if not runner.exists() or elf is None:
        return []
    args = [
        str(runner),
        elf.relative_to(ROOT).as_posix(),
        "--disc",
        disc_image(name).relative_to(ROOT).as_posix(),
        "--memcard",
        (GAMES / name / "card.ps2").relative_to(ROOT).as_posix(),
        "--fullscreen" if settings.get("fullscreen") else "--window",
    ]
    if settings.get("widescreen"):
        args.append("--widescreen")
    if int(settings.get("scale") or 1) > 1:
        args += ["--scale", str(int(settings["scale"]))]
    if int(settings.get("window_scale") or 0):
        args += ["--window-scale", str(int(settings["window_scale"]))]
    if settings.get("aa"):
        args.append("--aa")
    if use_patches:
        patches = extra_patches if (extra_patches and extra_patches.exists()) else (GAMES / name / "patches.txt")
        if patches.exists():
            try:
                rel = patches.resolve().relative_to(ROOT.resolve()).as_posix()
            except ValueError:
                rel = str(patches)
            args += ["--patches", rel]
    return args


def web_launch_url(port: int, settings: dict, path: str = "/") -> str:
    """Build the browser player URL with the launcher's display settings forwarded."""
    query = []
    scale = int(settings.get("scale") or 1)
    if scale > 1:
        query.append(f"PS2_SCALE={scale}")
    query.append("aspect=16:9" if settings.get("widescreen") else "aspect=4:3")
    if settings.get("software_renderer"):
        query.append("copy=1")
    qs = ("?" + "&".join(query)) if query else ""
    return f"http://localhost:{port}{path}{qs}"


def native_env(settings: dict) -> dict:
    env = dict(os.environ)
    if settings.get("software_renderer"):
        env["PS2_SDL_RENDERER"] = "1"
    if settings.get("mute"):
        env["PS2_SPU2_MUTE"] = "1"
    if settings.get("single_thread"):
        env["PS2_ONE_THREAD"] = "1"
    return env


def free_port(preferred: int = DEFAULT_PORT) -> int:
    for port in (preferred, 0):
        try:
            with socket.socket() as sock:
                sock.bind(("127.0.0.1", port))
                return sock.getsockname()[1]
        except OSError:
            continue
    return 0


def no_window() -> int:
    return subprocess.CREATE_NO_WINDOW if IS_WINDOWS else 0


# ---------------------------------------------------------------------- GUI


def run_gui(open_settings: bool = False) -> int:
    import tkinter as tk
    from tkinter import filedialog, messagebox, ttk

    if IS_WINDOWS:
        try:
            import ctypes

            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            pass

    class Launcher(tk.Tk):
        def __init__(self) -> None:
            super().__init__()
            self.title("PS2 Web Recomp - launcher")
            self.minsize(860, 540)
            if IS_WINDOWS:
                self.option_add("*Font", "{Segoe UI} 10")

            self.games: list[dict] = []
            self.current: str | None = None
            self.build_proc: subprocess.Popen | None = None
            self.server_proc: subprocess.Popen | None = None
            self.server_port: int | None = None
            self.server_game: str | None = None
            self.native_proc: subprocess.Popen | None = None
            self.build_stopping = False
            self.server_stopping = False
            self.progress_running = False
            self.events: queue.Queue = queue.Queue()
            self.state = load_state()
            self.settings = self.state["settings"]

            saved_geometry = self.state.get("window")
            if isinstance(saved_geometry, str) and WINDOW_GEOMETRY.match(saved_geometry):
                self.geometry(saved_geometry)
            else:
                self.geometry("1020x660")

            self._style(ttk)
            self._build(tk, ttk, filedialog, messagebox)
            self.refresh()
            self.after(100, self._poll)
            self.protocol("WM_DELETE_WINDOW", self._close)

        # -- layout ----------------------------------------------------

        def _style(self, ttk) -> None:
            style = ttk.Style(self)
            try:
                style.theme_use("vista" if IS_WINDOWS else "clam")
            except tk.TclError:
                pass
            style.configure("Title.TLabel", font=("Segoe UI", 13, "bold") if IS_WINDOWS else ("TkDefaultFont", 13, "bold"))
            style.configure("Hint.TLabel", foreground="#666666")
            style.configure("Play.TButton", font=("Segoe UI", 10, "bold") if IS_WINDOWS else ("TkDefaultFont", 10, "bold"))

        def _build(self, tk, ttk, filedialog, messagebox) -> None:
            self.filedialog = filedialog
            self.messagebox = messagebox
            self._menu(tk)

            top = ttk.Frame(self, padding=(14, 12, 14, 6))
            top.pack(fill="x")
            ttk.Label(top, text="PS2 Web Recomp", style="Title.TLabel").pack(side="left")
            ttk.Label(top, text="launcher, ISO picker & patch add-ons", style="Hint.TLabel").pack(side="left", padx=(12, 0))
            ttk.Button(top, text="Add disc...", command=self.add_disc).pack(side="right")
            ttk.Button(top, text="Web Hub", command=self.open_web_hub).pack(side="right", padx=(0, 6))
            ttk.Button(top, text="Refresh", command=self.refresh).pack(side="right", padx=(0, 6))
            ttk.Button(top, text="Open folder", command=lambda: self.open_path(ROOT)).pack(side="right", padx=(0, 6))

            # packed before the expanding body so the packer leaves room for it
            self.status = ttk.Label(self, text="Select a game, or add a disc image to port. Double-click a game to play.",
                                    anchor="w", padding=(14, 6))
            self.status.pack(fill="x", side="bottom")

            body = ttk.Frame(self, padding=(14, 0, 14, 6))
            body.pack(fill="both", expand=True)

            left = ttk.Frame(body)
            left.pack(side="left", fill="y")
            ttk.Label(left, text="Games").pack(anchor="w")
            self.tree = ttk.Treeview(left, columns=("native", "web"), show="tree headings", selectmode="browse", height=14)
            self.tree.heading("#0", text="Name")
            self.tree.heading("native", text="Native")
            self.tree.heading("web", text="Web")
            self.tree.column("#0", width=190, stretch=True)
            self.tree.column("native", width=64, anchor="center", stretch=False)
            self.tree.column("web", width=64, anchor="center", stretch=False)
            self.tree.pack(fill="both", expand=True)
            self.tree.bind("<<TreeviewSelect>>", self._selected)
            self.tree.bind("<Double-1>", lambda _event: self.play_native())
            self.tree.bind("<Return>", lambda _event: self.play_native())

            right = ttk.Frame(body, padding=(18, 0, 0, 0))
            right.pack(side="left", fill="both", expand=True)
            right.columnconfigure(1, weight=1)

            ttk.Label(right, text="Disc image").grid(row=0, column=0, sticky="w", pady=(4, 2))
            self.disc_var = tk.StringVar()
            disc_row = ttk.Frame(right)
            disc_row.grid(row=1, column=0, columnspan=2, sticky="we")
            disc_row.columnconfigure(0, weight=1)
            self.disc_entry = ttk.Entry(disc_row, textvariable=self.disc_var)
            self.disc_entry.grid(row=0, column=0, sticky="we")
            ttk.Button(disc_row, text="Browse...", command=self.browse_disc).grid(row=0, column=1, padx=(6, 0))

            ttk.Label(right, text="Boot program").grid(row=2, column=0, sticky="w", pady=(10, 2))
            self.boot_var = tk.StringVar(value="not ported yet")
            ttk.Label(right, textvariable=self.boot_var, style="Hint.TLabel").grid(row=3, column=0, columnspan=2, sticky="w")

            ttk.Label(right, text="Port name").grid(row=4, column=0, sticky="w", pady=(10, 2))
            self.name_var = tk.StringVar()
            ttk.Entry(right, textvariable=self.name_var, width=28).grid(row=5, column=0, sticky="w")

            # Optional patch add-on (.pnach / runtime .txt)
            patch_frame = ttk.LabelFrame(right, text="Optional patch add-on (.pnach / .txt)", padding=(8, 6))
            patch_frame.grid(row=6, column=0, columnspan=2, sticky="we", pady=(10, 0))
            patch_frame.columnconfigure(0, weight=1)

            self.patch_enabled_var = tk.BooleanVar(value=True)
            ttk.Checkbutton(
                patch_frame,
                text="Apply optional patch when building or playing",
                variable=self.patch_enabled_var,
                command=self._save_game_patch,
            ).grid(row=0, column=0, columnspan=3, sticky="w", pady=(0, 4))

            self.patch_var = tk.StringVar()
            self.patch_entry = ttk.Entry(patch_frame, textvariable=self.patch_var)
            self.patch_entry.grid(row=1, column=0, sticky="we")
            ttk.Button(patch_frame, text="Browse...", command=self.browse_patch).grid(row=1, column=1, padx=(6, 0))
            ttk.Button(patch_frame, text="Clear", command=self.clear_patch).grid(row=1, column=2, padx=(6, 0))

            sec_row = ttk.Frame(patch_frame)
            sec_row.grid(row=2, column=0, columnspan=3, sticky="we", pady=(6, 0))
            sec_row.columnconfigure(1, weight=1)
            ttk.Label(sec_row, text="Sections (optional):").grid(row=0, column=0, sticky="w")
            self.patch_sections_var = tk.StringVar()
            ttk.Entry(sec_row, textvariable=self.patch_sections_var).grid(row=0, column=1, sticky="we", padx=(8, 0))
            self.patch_hint_var = tk.StringVar(value="Leave blank for unsectioned lines, or comma-separate [Section] names.")
            ttk.Label(patch_frame, textvariable=self.patch_hint_var, style="Hint.TLabel").grid(
                row=3, column=0, columnspan=3, sticky="w", pady=(4, 0)
            )

            self.web_var = tk.BooleanVar(value=True)
            ttk.Checkbutton(right, text="Also build the browser page", variable=self.web_var).grid(
                row=7, column=0, columnspan=2, sticky="w", pady=(10, 0)
            )

            actions = ttk.Frame(right)
            actions.grid(row=8, column=0, columnspan=2, sticky="we", pady=(12, 0))
            self.port_button = ttk.Button(actions, text="Port / Build", command=self.start_build)
            self.port_button.pack(side="left")
            self.cancel_button = ttk.Button(actions, text="Cancel", command=self.cancel_build, state="disabled")
            self.cancel_button.pack(side="left", padx=(6, 0))
            self.native_button = ttk.Button(actions, text="Play native", style="Play.TButton", command=self.play_native)
            self.native_button.pack(side="left", padx=(8, 0))
            self.web_button = ttk.Button(actions, text="Play in browser", command=self.play_web)
            self.web_button.pack(side="left", padx=(8, 0))
            self.stop_button = ttk.Button(actions, text="Stop server", command=self.stop_server, state="disabled")
            self.stop_button.pack(side="left", padx=(8, 0))
            self.progress = ttk.Progressbar(actions, mode="indeterminate", length=120)

            ttk.Label(right, text="Progress").grid(row=9, column=0, sticky="w", pady=(14, 2))
            self.log = tk.Text(right, height=10, wrap="word", state="disabled", relief="solid", borderwidth=1)
            self.log.grid(row=10, column=0, columnspan=2, sticky="nsew")
            scroll = ttk.Scrollbar(right, orient="vertical", command=self.log.yview)
            scroll.grid(row=10, column=2, sticky="ns")
            self.log.configure(yscrollcommand=scroll.set)
            right.rowconfigure(10, weight=1)

        # -- data ------------------------------------------------------

        def refresh(self) -> None:
            selected = self.current
            self.games = scan_games()
            self.tree.delete(*self.tree.get_children())
            for game in self.games:
                self.tree.insert(
                    "",
                    "end",
                    iid=game["name"],
                    text=game["name"],
                    values=("yes" if game["native"] else "-", "yes" if game["web"] else "-"),
                )
            if selected and self.tree.exists(selected):
                self.tree.selection_set(selected)
                self.tree.see(selected)
            elif self.games:
                self.tree.selection_set(self.games[0]["name"])
            self._set_buttons()

        def _find(self, name: str) -> dict | None:
            return next((game for game in self.games if game["name"] == name), None)

        def _selected(self, _event=None) -> None:
            selection = self.tree.selection()
            if not selection:
                return
            name = selection[0]
            game = self._find(name)
            if not game:
                return
            self.current = name
            self._set_disc(game["disc"] if game["disc"].exists() else None)
            self.name_var.set(name)
            info = game["boot"] or "unknown"
            if game["disc"].exists():
                try:
                    info = f"{info}  ·  {format_bytes(game['disc'].stat().st_size)}"
                except OSError:
                    pass
            self.boot_var.set(info)
            self._load_game_patch(name)
            self._set_buttons()
            ready = [label for label in ("native", "web") if game[label]]
            if ready:
                self._say(f"{name}: " + " and ".join(ready) + " build ready.")
            else:
                self._say(f"{name}: no build yet. Press Port / Build.")

        def _set_buttons(self) -> None:
            name = self.current
            game = self._find(name) if name else None
            busy = self.build_proc is not None
            self.port_button.configure(state="disabled" if busy else "normal")
            self.cancel_button.configure(state="normal" if busy else "disabled")
            self.native_button.configure(state="normal" if game and game["native"] and not busy else "disabled")
            self.web_button.configure(state="normal" if game and game["web"] and not busy else "disabled")
            self.stop_button.configure(state="normal" if self.server_proc else "disabled")
            if busy:
                if not self.progress_running:
                    self.progress.pack(side="right")
                    self.progress.start(60)
                    self.progress_running = True
            elif self.progress_running:
                self.progress.stop()
                self.progress.pack_forget()
                self.progress_running = False

        # -- optional patch add-on ------------------------------------

        def _set_patch_display(self, path: Path | None) -> None:
            text = ""
            if path is not None:
                try:
                    text = str(path.resolve().relative_to(ROOT.resolve()))
                except ValueError:
                    text = str(path)
            self.patch_var.set(text)
            self.patch_entry.xview_moveto(1.0)
            if path is not None and path.is_file():
                secs = pnach_sections(path)
                if secs:
                    self.patch_hint_var.set("Detected sections: " + ", ".join(secs[:8]) + (" ..." if len(secs) > 8 else ""))
                else:
                    self.patch_hint_var.set(f"{path.name}: unsectioned patch lines (applies automatically when enabled).")
            else:
                self.patch_hint_var.set("Leave blank for unsectioned lines, or comma-separate [Section] names.")

        def _load_game_patch(self, name: str) -> None:
            saved = self.state.get("game_patches", {}).get(name, {})
            if isinstance(saved, dict) and saved:
                self.patch_enabled_var.set(bool(saved.get("enabled", True)))
                self.patch_sections_var.set(str(saved.get("sections", "")))
                p = str(saved.get("file", "")).strip()
                if p:
                    path = Path(p)
                    if not path.is_absolute():
                        path = ROOT / path
                    self._set_patch_display(path)
                    return
            # Auto-detect an existing .pnach or patches.txt in games/<name>/
            game_dir = GAMES / name
            auto = None
            if game_dir.is_dir():
                pnachs = sorted(game_dir.glob("*.pnach"))
                if pnachs:
                    auto = pnachs[0]
                elif (game_dir / "patches.txt").is_file():
                    auto = game_dir / "patches.txt"
            self.patch_enabled_var.set(True)
            self.patch_sections_var.set("")
            self._set_patch_display(auto)

        def _save_game_patch(self) -> None:
            name = clean_name(self.name_var.get()) or self.current
            if not name:
                return
            gp = self.state.setdefault("game_patches", {})
            gp[name] = {
                "enabled": bool(self.patch_enabled_var.get()),
                "file": self.patch_var.get().strip(),
                "sections": self.patch_sections_var.get().strip(),
            }
            save_state(self.state)

        def _resolve_patch_file(self) -> tuple[Path | None, list[str]]:
            if not self.patch_enabled_var.get():
                return None, []
            text = self.patch_var.get().strip()
            if not text:
                return None, []
            path = Path(text).expanduser()
            if not path.is_absolute():
                path = ROOT / path
            sections = [s.strip() for s in self.patch_sections_var.get().split(",") if s.strip()]
            return (path if path.is_file() else None), sections

        def browse_patch(self) -> None:
            start = self.state.get("last_patch_dir") or (str(GAMES / self.current) if self.current else str(ROOT))
            path = self.filedialog.askopenfilename(
                title="Choose an optional patch file (.pnach or .txt)",
                filetypes=PATCH_TYPES,
                initialdir=start,
            )
            if path:
                p = Path(path)
                self.state["last_patch_dir"] = str(p.parent)
                self.patch_enabled_var.set(True)
                self._set_patch_display(p)
                self._save_game_patch()
                self._say(f"Attached optional patch {p.name}.")

        def clear_patch(self) -> None:
            self._set_patch_display(None)
            self.patch_sections_var.set("")
            self._save_game_patch()
            self._say("Cleared optional patch add-on.")

        # -- actions ---------------------------------------------------

        def browse_disc(self) -> None:
            start = self.state.get("last_dir") or str(ROOT.parent)
            path = self.filedialog.askopenfilename(
                title="Choose a disc image", filetypes=DISC_TYPES, initialdir=start
            )
            if path:
                self.state["last_dir"] = str(Path(path).parent)
                save_state(self.state)
                self._use_disc(Path(path))

        def add_disc(self) -> None:
            self.browse_disc()

        def _menu(self, tk) -> None:
            bar = tk.Menu(self)
            file_menu = tk.Menu(bar, tearoff=False)
            file_menu.add_command(label="Add disc...", accelerator="Ctrl+O", command=self.add_disc)
            file_menu.add_separator()
            file_menu.add_command(label="Open games folder", command=lambda: self.open_path(GAMES))
            file_menu.add_command(label="Open build folder", command=lambda: self.open_path(BUILDS))
            file_menu.add_separator()
            file_menu.add_command(label="Quit", command=self._close)
            bar.add_cascade(label="File", menu=file_menu)

            tools_menu = tk.Menu(bar, tearoff=False)
            tools_menu.add_command(label="Settings...", accelerator="Ctrl+,", command=self.open_settings)
            tools_menu.add_command(label="Open Web Launcher Hub", command=self.open_web_hub)
            if (ROOT / "scripts" / "nxc_en" / "apply_patch.py").is_file():
                tools_menu.add_separator()
                tools_menu.add_command(label="NxC ISO & PPF Patch Builder...", command=self.open_nxc_patch_builder)
                tools_menu.add_command(label="Apply Full English patch (NxC)", command=lambda: self.run_nxc_en_patch(False))
                tools_menu.add_command(label="Restore original ISO (NxC)", command=lambda: self.run_nxc_en_patch(True))
            tools_menu.add_separator()
            tools_menu.add_command(label="Open game log", command=self.open_game_log)
            tools_menu.add_command(label="Refresh", command=self.refresh)
            bar.add_cascade(label="Tools", menu=tools_menu)

            help_menu = tk.Menu(bar, tearoff=False)
            help_menu.add_command(label="About", command=self.about)
            bar.add_cascade(label="Help", menu=help_menu)

            self.config(menu=bar)
            self.bind("<Control-o>", lambda _event: self.add_disc())
            self.bind("<Control-comma>", lambda _event: self.open_settings())

        def about(self) -> None:
            self.messagebox.showinfo(
                "About",
                "PS2 Web Recomp launcher\n\n"
                "Lists the ports in games/, builds one from a disc image, and starts the "
                "native runner or the browser page.\n\n"
                f"Repository: {ROOT}",
            )

        def open_game_log(self) -> None:
            if not self.current:
                self._say("Select a game first.")
                return
            self.open_path(GAMES / self.current / "native.log")

        def run_nxc_en_patch(self, restore: bool = False) -> None:
            if not self.current:
                self.messagebox.showinfo("No game selected", "Select your Namco x Capcom port first.")
                return
            name = self.current
            iso = disc_image(name)
            if not iso.exists():
                self.messagebox.showerror("Disc missing", f"Cannot find {iso}.")
                return
            script = ROOT / "scripts" / "nxc_en" / "apply_patch.py"
            cmd = [
                sys.executable,
                str(script),
                "--iso",
                str(iso),
                "--backup",
                str(GAMES / name / "nxc_en_backup.json"),
            ]
            elf = GAMES / name / "disc" / "SLPS_255.05"
            if elf.is_file():
                cmd += ["--elf", str(elf)]
            if restore:
                cmd.append("--restore")
            action = "Restoring original ISO" if restore else "Applying Full English patch"
            self._append(f"\n=== {action} ({name}) ===\n")
            try:
                res = subprocess.run(cmd, cwd=str(ROOT), capture_output=True, text=True, creationflags=no_window())
            except OSError as err:
                self.messagebox.showerror("Patch failed", str(err))
                return
            if res.stdout:
                self._append(res.stdout)
            if res.stderr:
                self._append(res.stderr)
            if res.returncode == 0:
                self._say(f"{action} finished.")
            else:
                self._say(f"{action} failed (exit {res.returncode}). See Progress above.")

        def open_nxc_patch_builder(self) -> None:
            existing = getattr(self, "nxc_patch_dialog", None)
            if existing is not None and existing.winfo_exists():
                existing.lift()
                existing.focus_set()
                return
            dialog = tk.Toplevel(self)
            self.nxc_patch_dialog = dialog
            dialog.bind("<Destroy>", lambda e: setattr(self, "nxc_patch_dialog", None) if e.widget is dialog else None)
            dialog.title("Namco x Capcom — ISO & PPF Patch Builder")
            dialog.transient(self)
            dialog.resizable(False, False)

            box = ttk.Frame(dialog, padding=14)
            box.pack(fill="both", expand=True)
            box.columnconfigure(0, weight=1)

            ttk.Label(box, text="Source ISO (OG Japanese or TransGen Final-A)").grid(row=0, column=0, sticky="w")
            default_iso = str(disc_image(self.current)) if (self.current and disc_image(self.current).exists()) else ""
            iso_var = tk.StringVar(value=default_iso)
            iso_row = ttk.Frame(box)
            iso_row.grid(row=1, column=0, sticky="we", pady=(2, 4))
            iso_row.columnconfigure(0, weight=1)
            ttk.Entry(iso_row, textvariable=iso_var, width=56).grid(row=0, column=0, sticky="we")

            edition_var = tk.StringVar(value="Pick an ISO to detect edition (OG Japanese vs TransGen Final-A).")
            base_ppf_var = tk.StringVar()
            opt_base = tk.BooleanVar(value=False)
            opt_battle = tk.BooleanVar(value=True)
            opt_hud = tk.BooleanVar(value=True)
            opt_polish = tk.BooleanVar(value=True)
            opt_wide = tk.BooleanVar(value=False)

            def detect_iso() -> None:
                p = Path(iso_var.get().strip())
                if not p.is_file():
                    edition_var.set("File not found.")
                    return
                try:
                    nxc_dir = str(ROOT / "scripts" / "nxc_en")
                    if nxc_dir not in sys.path:
                        sys.path.insert(0, nxc_dir)
                    import patch_iso as pi

                    info = pi.inspect_iso(p)
                    if info["edition"] == "og_jp":
                        edition_var.set(f"Detected: OG Japanese ISO (SLPS_255.05 CRC {info['elf_crc']})")
                        opt_base.set(True)
                        # Auto-locate TransGen Final-A .ppf near the OG JP ISO if present
                        if not base_ppf_var.get().strip():
                            for cand in p.parent.rglob("*.ppf"):
                                base_ppf_var.set(str(cand))
                                break
                    else:
                        edition_var.set(f"Detected: TransGen Final-A ISO (SLPS_255.05 CRC {info['elf_crc']})")
                        opt_base.set(False)
                except Exception as err:
                    edition_var.set(f"Not a recognized Namco x Capcom ISO: {err}")

            def pick_src_iso() -> None:
                start = self.state.get("last_dir") or str(ROOT.parent)
                path = self.filedialog.askopenfilename(
                    title="Choose Namco x Capcom ISO (OG Japanese or TransGen)",
                    filetypes=[("ISO images", "*.iso"), ("All files", "*.*")],
                    initialdir=start,
                    parent=dialog,
                )
                if path:
                    iso_var.set(path)
                    detect_iso()

            ttk.Button(iso_row, text="Browse...", command=pick_src_iso).grid(row=0, column=1, padx=(6, 0))
            ttk.Label(box, textvariable=edition_var, style="Hint.TLabel").grid(row=2, column=0, sticky="w", pady=(0, 8))

            ttk.Label(box, text="Base English PPF3 (optional — required for OG Japanese ISO -> English)").grid(row=3, column=0, sticky="w")
            ppf_row = ttk.Frame(box)
            ppf_row.grid(row=4, column=0, sticky="we", pady=(2, 8))
            ppf_row.columnconfigure(0, weight=1)
            ttk.Entry(ppf_row, textvariable=base_ppf_var, width=56).grid(row=0, column=0, sticky="we")

            def pick_base_ppf() -> None:
                start = str(Path(iso_var.get()).parent) if iso_var.get().strip() else str(ROOT.parent)
                path = self.filedialog.askopenfilename(
                    title="Choose TransGen Final-A PPF 3.0 file",
                    filetypes=[("PPF patches", "*.ppf"), ("All files", "*.*")],
                    initialdir=start,
                    parent=dialog,
                )
                if path:
                    base_ppf_var.set(path)
                    opt_base.set(True)

            ttk.Button(ppf_row, text="Browse...", command=pick_base_ppf).grid(row=0, column=1, padx=(6, 0))

            opts = ttk.LabelFrame(box, text="Patch Options (mix & match)", padding=10)
            opts.grid(row=5, column=0, sticky="we", pady=(2, 10))
            ttk.Checkbutton(opts, text="Base English Translation (TransGen Final-A .ppf — story, menus, font, subtitles)", variable=opt_base).pack(anchor="w", pady=2)
            ttk.Checkbutton(opts, text="2D Battle Text English (935 unique / 2,641 VS nameplates, attacks & Special Moves)", variable=opt_battle).pack(anchor="w", pady=2)
            ttk.Checkbutton(opts, text="English HUD Graphics (7 P2IG textures: SP, STUN, ORD, ACT, ORDER, HP/MP HEAL)", variable=opt_hud).pack(anchor="w", pady=2)
            ttk.Checkbutton(opts, text="Dialogue, Menu & Bio Polish (81 typo/grammar fixes + Gold Steal ELF fix)", variable=opt_polish).pack(anchor="w", pady=2)
            ttk.Checkbutton(opts, text="Export companion 16:9 Widescreen .pnach alongside output", variable=opt_wide).pack(anchor="w", pady=2)

            def run_builder(mode: str) -> None:
                src = Path(iso_var.get().strip())
                if not src.is_file():
                    self.messagebox.showerror("Missing ISO", "Choose a valid source ISO first.", parent=dialog)
                    return
                cmd = [sys.executable, str(ROOT / "scripts" / "nxc_en" / "patch_iso.py"), str(src)]
                if opt_base.get():
                    bp = Path(base_ppf_var.get().strip())
                    if not bp.is_file():
                        self.messagebox.showerror("Missing Base PPF", "Choose Nxc_Eng_TransGen_Final_A.ppf or uncheck Base English.", parent=dialog)
                        return
                    cmd += ["--base-ppf", str(bp)]
                if opt_battle.get():
                    cmd.append("--battle-en")
                if opt_hud.get():
                    cmd.append("--hud-en")
                if opt_polish.get():
                    cmd.append("--polish-en")
                if opt_wide.get():
                    cmd.append("--widescreen")
                if mode == "ppf":
                    out = self.filedialog.asksaveasfilename(
                        title="Export standalone PPF 3.0 patch",
                        defaultextension=".ppf",
                        filetypes=[("PPF 3.0 patch", "*.ppf")],
                        initialfile="nxc_custom_en.ppf",
                        parent=dialog,
                    )
                    if not out:
                        return
                    cmd += ["--export-ppf", out]
                else:
                    out = self.filedialog.asksaveasfilename(
                        title="Save patched ISO (source ISO is left untouched)",
                        defaultextension=".iso",
                        filetypes=[("ISO image", "*.iso")],
                        initialfile="Namco x Capcom (Complete EN).iso",
                        parent=dialog,
                    )
                    if not out:
                        return
                    cmd += ["--out-iso", out]

                self._append(f"\n=== NxC Patch Builder ({mode}) ===\n")
                self._say("Running NxC Patch Builder (this may take a moment for a full ISO copy)...")
                dialog.destroy()

                def _worker() -> None:
                    res = subprocess.run(cmd, cwd=str(ROOT), capture_output=True, text=True, creationflags=no_window())
                    if res.stdout:
                        self.events.put(("line", res.stdout))
                    if res.stderr:
                        self.events.put(("line", res.stderr))
                    self.events.put(("line", "=== NxC Patch Builder finished ===\n" if res.returncode == 0 else f"=== NxC Patch Builder failed (exit {res.returncode}) ===\n"))

                threading.Thread(target=_worker, daemon=True).start()

            btns = ttk.Frame(box)
            btns.grid(row=6, column=0, sticky="we")
            ttk.Button(btns, text="Export Standalone .PPF...", command=lambda: run_builder("ppf")).pack(side="left")
            ttk.Button(btns, text="Build Patched ISO...", style="Play.TButton", command=lambda: run_builder("iso")).pack(side="left", padx=(8, 0))
            ttk.Button(btns, text="Close", command=dialog.destroy).pack(side="right")

            if default_iso:
                detect_iso()
            dialog.update_idletasks()
            x = self.winfo_rootx() + max(0, (self.winfo_width() - dialog.winfo_width()) // 2)
            y = self.winfo_rooty() + max(0, (self.winfo_height() - dialog.winfo_height()) // 3)
            dialog.geometry(f"+{x}+{y}")

        def open_path(self, path: Path) -> None:
            if not path.exists():
                self.messagebox.showinfo("Not there yet", f"{path} does not exist yet.")
                return
            try:
                if IS_WINDOWS:
                    os.startfile(str(path))
                elif sys.platform == "darwin":
                    subprocess.Popen(["open", str(path)])
                else:
                    subprocess.Popen(["xdg-open", str(path)])
            except OSError as error:
                self.messagebox.showerror("Cannot open it", str(error))

        def open_settings(self) -> None:
            existing = getattr(self, "settings_dialog", None)
            if existing is not None and existing.winfo_exists():
                existing.lift()
                existing.focus_set()
                return
            dialog = tk.Toplevel(self)
            self.settings_dialog = dialog
            dialog.bind("<Destroy>", lambda event: setattr(self, "settings_dialog", None) if event.widget is dialog else None)
            dialog.title("PS2 Web Recomp - settings")
            dialog.transient(self)
            dialog.resizable(False, False)
            dialog.grab_set()

            native = ttk.LabelFrame(dialog, text="Native player", padding=10)
            native.pack(fill="x", padx=12, pady=(12, 6))
            toggles = [
                ("fullscreen", "Start fullscreen"),
                ("widescreen", "Widescreen 16:9 (applies patches.txt when the port has one)"),
                ("software_renderer", "Software renderer (PS2_SDL_RENDERER=1)"),
                ("aa", "Edge smoothing (anti-aliasing)"),
                ("mute", "Mute audio"),
                ("single_thread", "Single-threaded (slow, for debugging)"),
            ]
            native_vars: dict[str, tk.BooleanVar] = {}
            for key, label in toggles:
                var = tk.BooleanVar(value=bool(self.settings[key]))
                native_vars[key] = var
                ttk.Checkbutton(native, text=label, variable=var).pack(anchor="w", pady=2)

            quality = ttk.Frame(native)
            quality.pack(anchor="w", pady=(10, 0))
            ttk.Label(quality, text="Internal resolution").pack(side="left")
            scale_var = tk.StringVar(value=f"{max(1, int(self.settings.get('scale', 1)))}x")
            ttk.Combobox(quality, textvariable=scale_var, values=("1x", "2x", "3x"), width=5,
                         state="readonly").pack(side="left", padx=(8, 0))
            ttk.Label(quality, text="Window").pack(side="left", padx=(18, 0))
            saved_window = int(self.settings.get("window_scale", 0))
            window_var = tk.StringVar(value="Auto" if saved_window == 0 else f"{saved_window}x")
            ttk.Combobox(quality, textvariable=window_var, values=("Auto", "1x", "2x", "3x"), width=5,
                         state="readonly").pack(side="left", padx=(8, 0))
            ttk.Label(native, text="Window Auto picks 2x and shrinks it to fit the screen.",
                      style="Hint.TLabel").pack(anchor="w", pady=(4, 0))

            browser = ttk.LabelFrame(dialog, text="Browser player", padding=10)
            browser.pack(fill="x", padx=12, pady=6)
            port_row = ttk.Frame(browser)
            port_row.pack(anchor="w", pady=2)
            ttk.Label(port_row, text="Port").pack(side="left")
            port_var = tk.StringVar(value=str(self.settings["server_port"]))
            ttk.Spinbox(port_row, from_=1024, to=65535, textvariable=port_var, width=8).pack(side="left", padx=(8, 0))
            browser_var = tk.BooleanVar(value=bool(self.settings["open_browser"]))
            ttk.Checkbutton(browser, text="Open the browser automatically", variable=browser_var).pack(anchor="w", pady=2)

            builds = ttk.LabelFrame(dialog, text="Builds", padding=10)
            builds.pack(fill="x", padx=12, pady=6)
            quick_var = tk.BooleanVar(value=bool(self.settings["quick_build"]))
            ttk.Checkbutton(builds, text="Quick build: -O1 game code (builds sooner, runs slower)",
                            variable=quick_var).pack(anchor="w", pady=2)

            def save() -> None:
                try:
                    port = int(port_var.get())
                    if not 1024 <= port <= 65535:
                        raise ValueError
                except ValueError:
                    self.messagebox.showerror("Port", "Choose a port between 1024 and 65535.", parent=dialog)
                    return
                for key, var in native_vars.items():
                    self.settings[key] = var.get()
                self.settings["server_port"] = port
                self.settings["scale"] = int(scale_var.get().rstrip("x"))
                self.settings["window_scale"] = 0 if window_var.get() == "Auto" else int(window_var.get().rstrip("x"))
                self.settings["open_browser"] = browser_var.get()
                self.settings["quick_build"] = quick_var.get()
                save_state(self.state)
                dialog.destroy()
                self._say("Settings saved.")

            buttons = ttk.Frame(dialog)
            buttons.pack(fill="x", padx=12, pady=(6, 12))
            ttk.Button(buttons, text="Cancel", command=dialog.destroy).pack(side="right")
            ttk.Button(buttons, text="Save", command=save).pack(side="right", padx=(0, 8))

            dialog.bind("<Escape>", lambda _event: dialog.destroy())
            dialog.bind("<Return>", lambda _event: save())
            dialog.update_idletasks()
            x = self.winfo_rootx() + max(0, (self.winfo_width() - dialog.winfo_width()) // 2)
            y = self.winfo_rooty() + max(0, (self.winfo_height() - dialog.winfo_height()) // 3)
            dialog.geometry(f"+{x}+{y}")

        def _set_disc(self, path: Path | None) -> None:
            """Show a disc path, shortened to the repository when it is inside it."""
            text = ""
            if path is not None:
                try:
                    text = str(path.relative_to(ROOT))
                except ValueError:
                    text = str(path)
            self.disc_var.set(text)
            self.disc_entry.xview_moveto(1.0)

        def _use_disc(self, disc: Path) -> None:
            if self.build_proc is not None:
                self._say("A build is running. Wait for it to finish before picking another disc.")
                return
            self._set_disc(disc)
            guess = suggested_name(disc)
            self.name_var.set(guess)
            self.boot_var.set(inspect_disc_info(disc))
            existing = self._find(guess)
            if existing and existing["disc"].exists() and existing["disc"].resolve() == disc.resolve():
                self.current = guess
                if self.tree.exists(guess):
                    self.tree.selection_set(guess)
                self._load_game_patch(guess)
                self._set_buttons()
                self._say(f"Selected existing port {guess}.")
            else:
                self.current = None
                self.tree.selection_remove(*self.tree.selection())
                self._set_buttons()
                self._say(f"Picked {disc.name}. Name the port, optionally attach a patch, and press Port / Build.")

        def start_build(self) -> None:
            if self.build_proc is not None:
                return
            raw_name = self.name_var.get().strip()
            name = clean_name(raw_name)
            if not name:
                self.messagebox.showerror("No port name", "Give the port a name, for example nxc.")
                return
            if name != raw_name:
                self.name_var.set(name)
            disc_text = self.disc_var.get().strip()
            if not disc_text:
                self.messagebox.showerror("No disc", "Choose a disc image first.")
                return
            disc = Path(disc_text).expanduser()
            if not disc.is_absolute():
                disc = ROOT / disc
            if not disc.exists():
                self.messagebox.showerror("Disc not found", f"{disc} does not exist.")
                return
            target = disc_image(name)
            if target.exists() and target.resolve() != disc.resolve():
                if not self.messagebox.askyesno(
                    "Port already built",
                    f"{name} already has a port that uses {target}.\n\n"
                    "Porting again reuses that ISO and ignores the disc you picked. "
                    "Choose a different port name to port this disc.\n\nContinue anyway?",
                ):
                    return
            self._save_game_patch()
            patch_path, sections = self._resolve_patch_file()
            command, env = port_command(
                name,
                disc,
                self.web_var.get(),
                self.settings["quick_build"],
                pnach=patch_path,
                sections=sections,
            )
            if command is None:
                self.messagebox.showerror(
                    "MSYS2 not found",
                    "A Windows build needs MSYS2 CLANG64.\n\n"
                    "Install it, or extract a portable one into tools\\msys64, then try again.",
                )
                return
            self.build_stopping = False
            patch_note = f" (with {patch_path.name})" if patch_path else ""
            self._append(f"\n=== port {name}{patch_note} ===\n")
            self._say(f"Porting {name}{patch_note} ... this takes a few minutes.")
            self._start_process(command, env, "build")

        def cancel_build(self) -> None:
            if self.build_proc is None:
                return
            self.build_stopping = True
            try:
                self.build_proc.terminate()
            except OSError:
                pass
            self._append("=== cancelling build ===\n")
            self._say("Cancelling build...")

        def play_native(self) -> None:
            if not self.current:
                self.messagebox.showinfo("No game selected", "Select a game in the list first.")
                return
            name = self.current
            runner = native_runner(name)
            if not runner.exists():
                self.messagebox.showinfo("Not built", f"{name} has no native build yet. Press Port / Build first.")
                return
            if not disc_image(name).exists():
                self.messagebox.showerror("Disc missing", f"Cannot find {disc_image(name)}. Re-add or restore the disc image.")
                return
            elf = elf_for(name)
            if elf is None:
                self.messagebox.showerror("No executable", f"Cannot find the game executable for {name}.")
                return
            self._save_game_patch()
            patch_path, sections = self._resolve_patch_file()
            extra_patches = None
            if patch_path is not None:
                try:
                    compiled = GAMES / name / "optional_patches.txt"
                    count = compile_runtime_patches(patch_path, sections, compiled)
                    if count > 0:
                        extra_patches = compiled
                        self._append(f"=== optional patch {patch_path.name}: {count} runtime entries ===\n")
                except Exception as err:
                    self.messagebox.showerror("Patch error", f"Could not read {patch_path.name}: {err}")
                    return
            log_path = GAMES / name / "native.log"
            args = native_args(
                name,
                self.settings,
                extra_patches=extra_patches,
                use_patches=bool(self.patch_enabled_var.get()),
            )
            env = native_env(self.settings)
            try:
                with open(log_path, "wb") as out:
                    out.write(f"{' '.join(args)}\n\n".encode())
                    self.native_proc = subprocess.Popen(
                        args, cwd=str(ROOT), stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT,
                        env=env, creationflags=no_window(),
                    )
            except OSError as error:
                self.messagebox.showerror("Cannot start", str(error))
                return
            self._append(f"=== {name} native: {' '.join(args)} ===\n")
            self._say(f"{name} is starting. Log: games/{name}/native.log")

        def play_web(self) -> None:
            if not self.current:
                self.messagebox.showinfo("No game selected", "Select a game in the list first.")
                return
            name = self.current
            if self.server_proc is not None:
                if self.server_game == name and self.server_port:
                    url = web_launch_url(self.server_port, self.settings)
                    webbrowser.open(url)
                    self._say(f"Opened {url}")
                else:
                    self._say("A server is already running. Press Stop server first.")
                return
            page = web_page(name)
            if not page.exists():
                self.messagebox.showinfo("No web build", f"{name} has no browser build. Rebuild it with Port / Build.")
                return
            disc = disc_image(name)
            if not disc.exists():
                self.messagebox.showerror("Disc missing", f"Cannot find {disc}. You can also open Web Hub and pick a local ISO in the browser.")
                return
            port = free_port(int(self.settings["server_port"]))
            command = [
                sys.executable,
                str(ROOT / "scripts" / "serve.py"),
                str(page.parent.relative_to(ROOT)),
                str(disc.relative_to(ROOT)),
                "--game",
                f"games/{name}",
                str(port),
            ]
            env = dict(os.environ, PYTHONUNBUFFERED="1")
            self.server_port = port
            self.server_game = name
            url = web_launch_url(port, self.settings)
            self._append(f"\n=== serving {name} on {url} ===\n")
            self._say(f"Serving {name} on {url} ...")
            self._start_process(command, env, "server")
            if self.settings["open_browser"]:
                threading.Thread(target=self._open_when_ready, args=(port, url), daemon=True).start()
            else:
                self._say(f"Serving {name} on {url}")

        def open_web_hub(self) -> None:
            if self.server_proc is not None:
                if self.server_game == "__hub__" and self.server_port:
                    url = f"http://localhost:{self.server_port}/"
                    webbrowser.open(url)
                    self._say(f"Opened Web Launcher Hub at {url}")
                else:
                    self._say("A server is already running. Press Stop server first.")
                return
            port = free_port(int(self.settings["server_port"]))
            command = [
                sys.executable,
                str(ROOT / "scripts" / "serve.py"),
                "--launcher",
                str(port),
            ]
            env = dict(os.environ, PYTHONUNBUFFERED="1")
            self.server_port = port
            self.server_game = "__hub__"
            url = f"http://localhost:{port}/"
            self._append(f"\n=== serving Web Launcher Hub on {url} ===\n")
            self._say(f"Serving Web Launcher Hub on {url} ...")
            self._start_process(command, env, "server")
            if self.settings["open_browser"]:
                threading.Thread(target=self._open_when_ready, args=(port, url), daemon=True).start()

        def _open_when_ready(self, port: int, url: str | None = None) -> None:
            deadline = time.monotonic() + 8.0
            target = url or f"http://localhost:{port}/"
            while time.monotonic() < deadline:
                try:
                    with socket.create_connection(("127.0.0.1", port), timeout=0.25):
                        webbrowser.open(target)
                        return
                except OSError:
                    time.sleep(0.15)
            self.events.put(("line", "the server did not answer in time; open the address by hand\n"))

        def stop_server(self) -> None:
            if self.server_proc is None:
                return
            self.server_stopping = True
            try:
                self.server_proc.terminate()
            except OSError:
                pass
            self._append("=== stopping the server ===\n")
            self._say("Stopping the server...")

        # -- process plumbing -----------------------------------------

        def _start_process(self, command: list[str], env: dict, tag: str) -> None:
            try:
                proc = subprocess.Popen(
                    command,
                    cwd=str(ROOT),
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    bufsize=1,
                    env=env,
                    creationflags=no_window(),
                )
            except OSError as error:
                self.events.put(("line", f"cannot start process: {error}\n"))
                if tag == "build":
                    self.build_proc = None
                else:
                    self.server_proc = None
                self._set_buttons()
                return
            if tag == "build":
                self.build_proc = proc
            else:
                self.server_proc = proc
            self._set_buttons()
            threading.Thread(target=self._pump, args=(proc, tag), daemon=True).start()

        def _pump(self, proc: subprocess.Popen, tag: str) -> None:
            assert proc.stdout is not None
            for line in proc.stdout:
                self.events.put(("line", line))
            self.events.put((f"{tag}-done", (proc, proc.wait())))

        def _poll(self) -> None:
            try:
                while True:
                    kind, value = self.events.get_nowait()
                    if kind == "line":
                        self._append(value)
                    elif kind == "build-done":
                        proc, code = value
                        if proc is not self.build_proc:
                            continue
                        self.build_proc = None
                        self._set_buttons()
                        if code == 0:
                            self._say("Build finished.")
                            name = clean_name(self.name_var.get())
                            self.current = name if name else self.current
                            self.refresh()
                            if self.current and self.tree.exists(self.current):
                                self.tree.selection_set(self.current)
                                self._selected()
                        elif self.build_stopping:
                            self._say("Build cancelled.")
                        else:
                            self._say(f"Build stopped with exit code {code}. See Progress above.")
                        self.build_stopping = False
                    elif kind == "server-done":
                        proc, code = value
                        if proc is not self.server_proc:
                            continue
                        self.server_proc = None
                        self.server_port = None
                        self.server_game = None
                        self._set_buttons()
                        if self.server_stopping or code == 0:
                            self._say("Server stopped.")
                        else:
                            self._say(f"Server failed with exit code {code}. See Progress above.")
                        self.server_stopping = False
            except queue.Empty:
                pass
            except tk.TclError:
                return
            try:
                self.after(100, self._poll)
            except tk.TclError:
                pass

        # -- log and status --------------------------------------------

        def _append(self, text: str) -> None:
            self.log.configure(state="normal")
            self.log.insert("end", text)
            lines = int(self.log.index("end-1c").split(".")[0])
            if lines > 5000:
                self.log.delete("1.0", f"{lines - 4000}.0")
            self.log.see("end")
            self.log.configure(state="disabled")

        def _say(self, text: str) -> None:
            self.status.configure(text=text)

        def _close(self) -> None:
            if self.build_proc is not None:
                if not self.messagebox.askyesno("Build running", "A build is still running. Stop it and quit?"):
                    return
                try:
                    self.build_proc.terminate()
                except OSError:
                    pass
            self.stop_server()
            try:
                self.state["window"] = self.geometry()
                save_state(self.state)
            except tk.TclError:
                pass
            self.destroy()

    launcher = Launcher()
    if open_settings:
        launcher.after(250, launcher.open_settings)
    launcher.mainloop()
    return 0


# --------------------------------------------------------------- headless


def main() -> int:
    parser = argparse.ArgumentParser(description="Launcher and disc picker for this kit's ports.")
    parser.add_argument("--list", action="store_true", help="print the ports in games/ and exit")
    parser.add_argument("--settings", action="store_true", help="open the settings dialog on start")
    parser.add_argument("--smoke", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()

    if args.list:
        games = scan_games()
        if not games:
            print("no ports in games/ yet")
        for game in games:
            marks = ("native" if game["native"] else "-") + "/" + ("web" if game["web"] else "-")
            print(f"{game['name']:<24} {marks:<12} {game['boot'] or 'unknown'}")
        return 0

    if args.smoke:
        # build the window, exercise the scan, and quit without showing it
        import tkinter as tk

        original_mainloop = tk.Tk.mainloop
        tk.Tk.mainloop = lambda self, *a, **k: self.after(700, self.destroy)
        try:
            run_gui(open_settings=True)
        finally:
            tk.Tk.mainloop = original_mainloop
        print("smoke ok")
        return 0

    try:
        return run_gui(open_settings=args.settings)
    except Exception as error:  # keep a double-click failure visible
        try:
            import tkinter as tk
            from tkinter import messagebox

            root = tk.Tk()
            root.withdraw()
            messagebox.showerror("Launcher failed", f"{type(error).__name__}: {error}")
            root.destroy()
        except Exception:
            print(f"launcher failed: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())