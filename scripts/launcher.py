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
    window = raw.get("window")
    return {
        "last_dir": last_dir if isinstance(last_dir, str) else "",
        "settings": settings,
        "window": window if isinstance(window, str) else "",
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


def port_command(name: str, disc: Path, build_web: bool, quick: bool = False) -> tuple[list[str] | None, dict]:
    """How to run scripts/port.sh here, or (None, {}) when it cannot be found."""
    flags = [] if build_web else ["--native-only"]
    if quick:
        flags.append("--quick")
    if not IS_WINDOWS:
        return (["bash", str(ROOT / "scripts" / "port.sh"), name, str(disc), *flags], dict(os.environ))
    msys = msys_root()
    if msys is None:
        return None, {}
    script = f"cd {sh_quote(posix_path(ROOT))} && scripts/port.sh {sh_quote(name)} {sh_quote(posix_path(disc))}"
    if flags:
        script += " " + " ".join(flags)
    env = dict(os.environ, MSYSTEM="CLANG64")
    return ([str(msys / "usr" / "bin" / "bash.exe"), "-lc", script], env)


def native_args(name: str, settings: dict) -> list[str]:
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
    patches = GAMES / name / "patches.txt"
    if patches.exists():
        args += ["--patches", patches.relative_to(ROOT).as_posix()]
    return args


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
            self.native_proc: subprocess.Popen | None = None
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
            ttk.Label(top, text="launcher and disc picker", style="Hint.TLabel").pack(side="left", padx=(12, 0))
            ttk.Button(top, text="Add disc...", command=self.add_disc).pack(side="right")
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

            self.web_var = tk.BooleanVar(value=True)
            ttk.Checkbutton(right, text="Also build the browser page", variable=self.web_var).grid(
                row=6, column=0, columnspan=2, sticky="w", pady=(10, 0)
            )

            actions = ttk.Frame(right)
            actions.grid(row=7, column=0, columnspan=2, sticky="we", pady=(14, 0))
            self.port_button = ttk.Button(actions, text="Port / Build", command=self.start_build)
            self.port_button.pack(side="left")
            self.native_button = ttk.Button(actions, text="Play native", style="Play.TButton", command=self.play_native)
            self.native_button.pack(side="left", padx=(8, 0))
            self.web_button = ttk.Button(actions, text="Play in browser", command=self.play_web)
            self.web_button.pack(side="left", padx=(8, 0))
            self.stop_button = ttk.Button(actions, text="Stop server", command=self.stop_server, state="disabled")
            self.stop_button.pack(side="left", padx=(8, 0))
            self.progress = ttk.Progressbar(actions, mode="indeterminate", length=140)

            ttk.Label(right, text="Progress").grid(row=8, column=0, sticky="w", pady=(16, 2))
            self.log = tk.Text(right, height=12, wrap="word", state="disabled", relief="solid", borderwidth=1)
            self.log.grid(row=9, column=0, columnspan=2, sticky="nsew")
            scroll = ttk.Scrollbar(right, orient="vertical", command=self.log.yview)
            scroll.grid(row=9, column=2, sticky="ns")
            self.log.configure(yscrollcommand=scroll.set)
            right.rowconfigure(9, weight=1)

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
            self.boot_var.set(game["boot"] or "unknown")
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
            self.name_var.set(suggested_name(disc))
            self.boot_var.set("not ported yet")
            self.current = None
            self.tree.selection_remove(*self.tree.selection())
            self._set_buttons()
            self._say(f"Picked {disc.name}. Name the port and press Port / Build.")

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
            command, env = port_command(name, disc, self.web_var.get(), self.settings["quick_build"])
            if command is None:
                self.messagebox.showerror(
                    "MSYS2 not found",
                    "A Windows build needs MSYS2 CLANG64.\n\n"
                    "Install it, or extract a portable one into tools\\msys64, then try again.",
                )
                return
            self._append(f"\n=== port {name} ===\n")
            self._say(f"Porting {name} ... this takes a few minutes.")
            self._start_process(command, env, "build")

        def play_native(self) -> None:
            if not self.current:
                self.messagebox.showinfo("No game selected", "Select a game in the list first.")
                return
            name = self.current
            runner = native_runner(name)
            if not runner.exists():
                self.messagebox.showinfo("Not built", f"{name} has no native build yet. Press Port / Build first.")
                return
            elf = elf_for(name)
            if elf is None:
                self.messagebox.showerror("No executable", f"Cannot find the game executable for {name}.")
                return
            log_path = GAMES / name / "native.log"
            args = native_args(name, self.settings)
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
            if self.server_proc is not None:
                self._say("A server is already running. Press Stop server first.")
                return
            name = self.current
            page = web_page(name)
            if not page.exists():
                self.messagebox.showinfo("No web build", f"{name} has no browser build. Rebuild it with Port / Build.")
                return
            port = free_port(int(self.settings["server_port"]))
            command = [
                sys.executable,
                str(ROOT / "scripts" / "serve.py"),
                str(page.parent.relative_to(ROOT)),
                str(disc_image(name).relative_to(ROOT)),
                "--game",
                f"games/{name}",
                str(port),
            ]
            env = dict(os.environ, PYTHONUNBUFFERED="1")
            self.server_port = port
            self._append(f"\n=== serving {name} on http://localhost:{port}/ ===\n")
            self._say(f"Serving {name} on http://localhost:{port}/ ...")
            self._start_process(command, env, "server")
            if self.settings["open_browser"]:
                threading.Thread(target=self._open_when_ready, args=(port,), daemon=True).start()
            else:
                self._say(f"Serving {name} on http://localhost:{port}/")

        def _open_when_ready(self, port: int) -> None:
            deadline = time.monotonic() + 8.0
            while time.monotonic() < deadline:
                try:
                    with socket.create_connection(("127.0.0.1", port), timeout=0.25):
                        webbrowser.open(f"http://localhost:{port}/")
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
                        else:
                            self._say(f"Build stopped with exit code {code}. See Progress above.")
                    elif kind == "server-done":
                        proc, code = value
                        if proc is not self.server_proc:
                            continue
                        self.server_proc = None
                        self.server_port = None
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