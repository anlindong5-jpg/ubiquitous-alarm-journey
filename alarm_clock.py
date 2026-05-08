import datetime as dt
import threading
import time
import tkinter as tk
from tkinter import filedialog, messagebox
import json
import os
import shutil
import subprocess
try:
    from rich.console import Console
    from rich.live import Live
    from rich.panel import Panel
    from rich.table import Table
    from rich.text import Text
except ImportError:
    Console = None
    Live = None
    Panel = None
    Table = None
    Text = None

try:
    from wakepy import keep
except ImportError:
    keep = None


try:
    import winsound  # Windows-only
except Exception:  # pragma: no cover
    winsound = None

def _get_ffplay_path() -> str | None:
    """
    Return `ffplay` path if FFmpeg is installed, else None.
    We use this to play MP3 without extra Python dependencies.
    """
    return shutil.which("ffplay") or shutil.which("ffplay.exe")


def _kill_process_tree(proc: subprocess.Popen) -> None:
    """
    Best-effort kill for Windows subprocesses (ffplay).
    Uses taskkill to terminate the process and any children.
    """
    try:
        if proc.poll() is not None:
            return
    except Exception:
        return

    if os.name == "nt":
        try:
            subprocess.run(
                ["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=False,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            return
        except Exception:
            pass

    # Fallback
    try:
        proc.kill()
    except Exception:
        pass


def _request_ffplay_quit(proc: subprocess.Popen) -> None:
    """
    Ask ffplay to quit gracefully by sending 'q' to stdin.
    This is usually the fastest/cleanest way to stop playback.
    """
    try:
        if proc.poll() is not None:
            return
    except Exception:
        return

    try:
        if proc.stdin:
            proc.stdin.write(b"q")
            proc.stdin.flush()
    except Exception:
        pass

def _supported_by_winsound(path: str) -> bool:
    """
    winsound.PlaySound is reliably supported for WAV and some MIDI formats.
    For MP3/other formats we fall back to ffplay (if installed).
    """
    ext = os.path.splitext(path)[1].lower()
    return ext in {".wav", ".wave", ".mid", ".midi", ".rmi"}


def _now_local() -> dt.datetime:
    return dt.datetime.now().astimezone()


def _parse_hhmmss(value: str) -> tuple[int, int, int]:
    s = value.strip()
    if not s:
        raise ValueError("Enter a time like 07:30:00.")
    parts = s.split(":")
    if len(parts) != 3:
        raise ValueError("Time must be in HH:MM:SS format.")
    h = int(parts[0])
    m = int(parts[1])
    sec = int(parts[2])
    if not (0 <= h <= 23 and 0 <= m <= 59 and 0 <= sec <= 59):
        raise ValueError("Hour must be 0-23, minute 0-59, and second 0-59.")
    return h, m, sec


def _next_occurrence(h: int, m: int, sec: int, now: dt.datetime) -> dt.datetime:
    candidate = now.replace(hour=h, minute=m, second=sec, microsecond=0)
    if candidate <= now:
        candidate = candidate + dt.timedelta(days=1)
    return candidate


class AlarmClockApp:
    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.root.title("Alarm Clock")
        self.root.resizable(False, False)

        self._alarm_thread: threading.Thread | None = None
        self._stop_event = threading.Event()
        self._ringing = False
        self._target: dt.datetime | None = None
        self._ring_popup: tk.Toplevel | None = None
        self._audio_mode: str | None = None  # "winsound" | "ffplay" | None
        self._beep_mode = False  # True only for the repeating default beep
        self._sound_process: subprocess.Popen | None = None
        self._loop_enabled = True
        self._ffplay_path = _get_ffplay_path()
        self._config_path = os.path.join(os.path.dirname(__file__), "alarm_config.json")
        self._dark_mode = True
        self._wake_lock_ctx = None
        self._dashboard_stop_event = threading.Event()
        self._dashboard_thread: threading.Thread | None = None

        self._build_ui()
        self._load_config()
        if bool(self.theme_var.get()) != self._dark_mode:
            self._rebuild_ui()
        if Console is None:
            self.root.after(
                150,
                lambda: messagebox.showwarning(
                    "rich not installed",
                    "Terminal dashboard is disabled.\n\nInstall dependency with:\npython -m pip install rich",
                ),
            )
        if keep is None:
            self.root.after(
                250,
                lambda: messagebox.showwarning(
                    "wakepy not installed",
                    "Sleep prevention is disabled.\n\nInstall dependency with:\npython -m pip install wakepy",
                ),
            )
        self._tick()

    def _build_ui(self) -> None:
        if self._dark_mode:
            bg_main = "#0b1f3a"
            bg_card = "#112b4a"
            fg_primary = "#eaf2ff"
            fg_muted = "#a9bdd8"
            accent = "#2f80ed"
            accent_hover = "#3f8fff"
            secondary_btn = "#1a3d66"
            entry_bg = "#0f2a46"
            card_border = "#1c3c63"
        else:
            bg_main = "#eaf1fb"
            bg_card = "#ffffff"
            fg_primary = "#0f2742"
            fg_muted = "#4e6a89"
            accent = "#2f80ed"
            accent_hover = "#3f8fff"
            secondary_btn = "#6b8db3"
            entry_bg = "#edf4ff"
            card_border = "#c4d7ee"

        self.root.configure(bg=bg_main)

        outer = tk.Frame(self.root, padx=16, pady=16, bg=bg_main)
        outer.pack(fill="both", expand=True)

        card = tk.Frame(outer, bg=bg_card, padx=18, pady=18, highlightthickness=1, highlightbackground=card_border)
        card.pack(fill="both", expand=True)

        title_row = tk.Frame(card, bg=bg_card)
        title_row.pack(fill="x")

        title = tk.Label(
            title_row,
            text="ALARM CLOCK",
            font=("Segoe UI", 9, "bold"),
            bg=bg_card,
            fg=fg_muted,
        )
        title.pack(side="left")

        self.theme_var = tk.BooleanVar(value=self._dark_mode)
        theme_toggle = tk.Checkbutton(
            title_row,
            text="Dark mode",
            variable=self.theme_var,
            command=self._on_theme_toggle,
            bg=bg_card,
            fg=fg_muted,
            selectcolor=entry_bg,
            activebackground=bg_card,
            activeforeground=fg_primary,
            font=("Segoe UI", 9),
        )
        theme_toggle.pack(side="right")

        self.now_label = tk.Label(card, text="", font=("Segoe UI", 26, "bold"), bg=bg_card, fg=fg_primary)
        self.now_label.pack(anchor="w")

        row = tk.Frame(card, pady=8, bg=bg_card)
        row.pack(fill="x")

        tk.Label(
            row,
            text="Alarm time (HH:MM:SS):",
            font=("Segoe UI", 10),
            bg=bg_card,
            fg=fg_primary,
        ).pack(side="left")
        self.time_var = tk.StringVar(value=_now_local().strftime("%H:%M:%S"))
        self.time_entry = tk.Entry(
            row,
            textvariable=self.time_var,
            width=11,
            font=("Consolas", 13),
            bg=entry_bg,
            fg=fg_primary,
            insertbackground=fg_primary,
            relief="flat",
            bd=0,
        )
        self.time_entry.pack(side="left", padx=(8, 10))

        self.status_label = tk.Label(
            card,
            text="No alarm set.",
            font=("Segoe UI", 10),
            bg=bg_card,
            fg=fg_muted,
        )
        self.status_label.pack(anchor="w", pady=(0, 12))

        sound_row = tk.Frame(card, pady=6, bg=bg_card)
        sound_row.pack(fill="x")
        tk.Label(
            sound_row,
            text="Alarm sound file (optional):",
            font=("Segoe UI", 10),
            bg=bg_card,
            fg=fg_primary,
        ).pack(side="left")
        self.sound_var = tk.StringVar(value="")
        self.sound_var.trace_add("write", lambda *_: self._save_config())
        self.sound_entry = tk.Entry(
            sound_row,
            textvariable=self.sound_var,
            font=("Segoe UI", 10),
            bg=entry_bg,
            fg=fg_primary,
            insertbackground=fg_primary,
            relief="flat",
            bd=0,
        )
        self.sound_entry.pack(side="left", fill="x", expand=True, padx=(8, 10))
        self.sound_browse_btn = tk.Button(
            sound_row,
            text="Browse",
            command=self.browse_sound_file,
            width=10,
            bg=secondary_btn,
            fg="white",
            activebackground=accent_hover,
            activeforeground="white",
            relief="flat",
            bd=0,
            cursor="hand2",
        )
        self.sound_browse_btn.pack(side="left")

        self.loop_var = tk.BooleanVar(value=True)
        loop_check = tk.Checkbutton(
            card,
            text="Loop sound while alarm is ringing",
            variable=self.loop_var,
            bg=bg_card,
            fg=fg_primary,
            selectcolor=entry_bg,
            activebackground=bg_card,
            activeforeground=fg_primary,
        )
        loop_check.pack(anchor="w")
        self.loop_var.trace_add("write", lambda *_: self._save_config())

        btns = tk.Frame(card, bg=bg_card, pady=4)
        btns.pack(fill="x")

        self.start_btn = tk.Button(
            btns,
            text="Start alarm",
            command=self.start_alarm,
            width=15,
            bg=accent,
            fg="white",
            activebackground=accent_hover,
            activeforeground="white",
            relief="flat",
            bd=0,
            cursor="hand2",
            font=("Segoe UI", 10, "bold"),
        )
        self.start_btn.pack(side="left")

        self.stop_btn = tk.Button(
            btns,
            text="Stop",
            command=self.stop_alarm,
            width=11,
            state="disabled",
            bg=secondary_btn,
            fg="white",
            activebackground=accent_hover,
            activeforeground="white",
            relief="flat",
            bd=0,
            cursor="hand2",
            font=("Segoe UI", 10),
        )
        self.stop_btn.pack(side="left", padx=10)

        self.test_btn = tk.Button(
            btns,
            text="Test sound",
            command=self.test_sound,
            width=13,
            bg=secondary_btn,
            fg="white",
            activebackground=accent_hover,
            activeforeground="white",
            relief="flat",
            bd=0,
            cursor="hand2",
            font=("Segoe UI", 10),
        )
        self.test_btn.pack(side="left")

        tip = tk.Label(
            card,
            text="Tip: Start sets the next occurrence (today or tomorrow).",
            font=("Segoe UI", 9),
            fg=fg_muted,
            bg=bg_card,
        )
        tip.pack(anchor="w", pady=(12, 0))

    def _rebuild_ui(self) -> None:
        old_time = self.time_var.get() if hasattr(self, "time_var") else _now_local().strftime("%H:%M:%S")
        old_sound = self.sound_var.get() if hasattr(self, "sound_var") else ""
        old_loop = bool(self.loop_var.get()) if hasattr(self, "loop_var") else True
        old_status = self.status_label.cget("text") if hasattr(self, "status_label") else "No alarm set."
        old_start_state = self.start_btn.cget("state") if hasattr(self, "start_btn") else "normal"
        old_stop_state = self.stop_btn.cget("state") if hasattr(self, "stop_btn") else "disabled"

        for child in self.root.winfo_children():
            child.destroy()

        self._build_ui()
        self.time_var.set(old_time)
        self.sound_var.set(old_sound)
        self.loop_var.set(old_loop)
        self.status_label.configure(text=old_status)
        self.start_btn.configure(state=old_start_state)
        self.stop_btn.configure(state=old_stop_state)

    def _on_theme_toggle(self) -> None:
        self._dark_mode = bool(self.theme_var.get())
        self._save_config()
        self._rebuild_ui()

    def browse_sound_file(self) -> None:
        path = filedialog.askopenfilename(
            title="Choose an alarm sound",
            filetypes=[
                ("Audio files", "*.wav *.wave *.mp3 *.m4a *.ogg *.wma *.mid *.midi *.rmi"),
                ("All files", "*.*"),
            ],
        )
        if path:
            self.sound_var.set(path)
            self._save_config()

    def _load_config(self) -> None:
        if not os.path.exists(self._config_path):
            return
        try:
            with open(self._config_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            sound_file = str(data.get("sound_file", "")).strip()
            loop_sound = bool(data.get("loop_sound", True))
            dark_mode = bool(data.get("dark_mode", True))
            self._dark_mode = dark_mode
            self.sound_var.set(sound_file)
            self.loop_var.set(loop_sound)
        except Exception:
            # Ignore malformed config and keep defaults.
            pass

    def _save_config(self) -> None:
        data = {
            "sound_file": self.sound_var.get().strip(),
            "loop_sound": bool(self.loop_var.get()),
            "dark_mode": bool(self._dark_mode),
        }
        try:
            with open(self._config_path, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=2)
        except Exception:
            pass

    def _tick(self) -> None:
        now = _now_local()
        self.now_label.configure(text=now.strftime("%a %b %d  %H:%M:%S"))
        self.root.after(250, self._tick)

    def _set_status(self, text: str) -> None:
        self.status_label.configure(text=text)

    def _format_countdown(self, seconds: int) -> str:
        seconds = max(0, seconds)
        h = seconds // 3600
        m = (seconds % 3600) // 60
        s = seconds % 60
        return f"{h:02d}:{m:02d}:{s:02d}"

    def _render_dashboard(self):
        if Table is None or Text is None or Panel is None:
            return None
        now = _now_local()
        target = self._target
        if self._ringing:
            status = Text("RINGING", style="bold red")
            countdown = Text("00:00:00", style="bold red")
        elif target is not None and not self._stop_event.is_set():
            remaining = int((target - now).total_seconds())
            status = Text("ARMED", style="bold green")
            countdown = Text(self._format_countdown(remaining), style="bold cyan")
        else:
            status = Text("IDLE", style="bold yellow")
            countdown = Text("--:--:--", style="dim")

        table = Table.grid(padding=(0, 2))
        table.add_row("Now", Text(now.strftime("%Y-%m-%d %H:%M:%S"), style="white"))
        table.add_row("Status", status)
        table.add_row("Countdown", countdown)
        table.add_row("Sound", Text(self.sound_var.get().strip() or "Default beep", style="magenta"))
        table.add_row("Loop", Text("On" if self.loop_var.get() else "Off", style="blue"))
        return Panel(table, title="Alarm Dashboard", border_style="bright_blue")

    def _dashboard_worker(self) -> None:
        if Console is None or Live is None:
            return
        console = Console()
        with Live(self._render_dashboard(), console=console, refresh_per_second=4, transient=True) as live:
            while not self._dashboard_stop_event.wait(0.25):
                live.update(self._render_dashboard())

    def _start_dashboard(self) -> None:
        if Console is None or Live is None:
            return
        if self._dashboard_thread and self._dashboard_thread.is_alive():
            return
        self._dashboard_stop_event.clear()
        self._dashboard_thread = threading.Thread(target=self._dashboard_worker, daemon=True)
        self._dashboard_thread.start()

    def _stop_dashboard(self) -> None:
        self._dashboard_stop_event.set()

    def _start_wake_lock(self) -> None:
        if keep is None or self._wake_lock_ctx is not None:
            return
        try:
            self._wake_lock_ctx = keep.running()
            self._wake_lock_ctx.__enter__()
        except Exception:
            self._wake_lock_ctx = None

    def _stop_wake_lock(self) -> None:
        if self._wake_lock_ctx is None:
            return
        try:
            self._wake_lock_ctx.__exit__(None, None, None)
        except Exception:
            pass
        self._wake_lock_ctx = None

    def _arm_alarm(self, target: dt.datetime, status_text: str) -> None:
        self._target = target
        self._stop_event.clear()
        self._ringing = False
        self._alarm_thread = threading.Thread(target=self._alarm_worker, daemon=True)
        self._alarm_thread.start()
        self.start_btn.configure(state="disabled")
        self.stop_btn.configure(state="normal")
        self._set_status(status_text)
        self._start_wake_lock()
        self._start_dashboard()

    def start_alarm(self) -> None:
        if self._alarm_thread and self._alarm_thread.is_alive():
            messagebox.showinfo("Alarm", "An alarm is already running.")
            return

        try:
            h, m, sec = _parse_hhmmss(self.time_var.get())
        except Exception as e:
            messagebox.showerror("Invalid time", str(e))
            return

        now = _now_local()
        target = _next_occurrence(h, m, sec, now)
        self._arm_alarm(target, f"Alarm set for {target.strftime('%Y-%m-%d %H:%M:%S')} (local).")
        self._save_config()

    def stop_alarm(self) -> None:
        self._ringing = False
        self._stop_event.set()
        self._target = None
        self.start_btn.configure(state="normal")
        self.stop_btn.configure(state="disabled")
        self._set_status("Alarm stopped.")
        self._dismiss_ring_popup()
        # Stop audio after UI updates, so the popup closes immediately.
        self._stop_sound()
        self._stop_dashboard()
        self._stop_wake_lock()

    def _dismiss_ring_popup(self) -> None:
        if self._ring_popup is not None:
            try:
                self._ring_popup.destroy()
            except Exception:
                pass
            self._ring_popup = None

    def _show_ring_popup(self) -> None:
        if self._ring_popup is not None:
            return

        popup = tk.Toplevel(self.root)
        popup.title("Alarm ringing")
        popup.attributes("-topmost", True)
        popup.protocol("WM_DELETE_WINDOW", lambda: None)  # keep it open until Stop
        popup.configure(bg="#0b1f3a")

        weekday = _now_local().weekday()
        weekday_texts = [
            "Monday: New week, new wins. Start strong.",
            "Tuesday: Small steps still move you forward.",
            "Wednesday: You are halfway there. Keep going.",
            "Thursday: Stay consistent. Your future self will thank you.",
            "Friday: Finish proud. End the week with momentum.",
        ]

        tk.Label(
            popup,
            text=weekday_texts[weekday] if weekday < 5 else "Weekend reset: rest well and get ready to shine.",
            font=("Segoe UI", 28, "bold"),
            padx=50,
            pady=32,
            bg="#0b1f3a",
            fg="#eaf2ff",
        ).pack()

        stop = tk.Button(
            popup,
            text="Stop alarm",
            command=self.stop_alarm,
            width=14,
            bg="#2f80ed",
            fg="white",
            activebackground="#3f8fff",
            activeforeground="white",
            relief="flat",
        )
        stop.pack(padx=16, pady=(0, 8))

        snooze = tk.Button(
            popup,
            text="Snooze 5 min",
            command=self.snooze_alarm,
            width=14,
            bg="#204a7a",
            fg="white",
            activebackground="#3f8fff",
            activeforeground="white",
            relief="flat",
        )
        snooze.pack(padx=16, pady=(0, 14))

        self._ring_popup = popup

    def _start_sound(self, do_loop_override: bool | None = None) -> None:
        """
        Start playing the selected sound.

        This runs in the alarm thread.
        """
        sound_path = self.sound_var.get().strip()
        do_loop = bool(self.loop_var.get()) if do_loop_override is None else do_loop_override
        self._loop_enabled = do_loop

        # Default: repeating beep.
        if not sound_path:
            if winsound is None:
                return
            self._audio_mode = "winsound"
            self._beep_mode = True
            # Loop is handled by our while-loop in _ring().
            return

        if not os.path.exists(sound_path):
            self._audio_mode = None
            self._beep_mode = False
            return

        self._beep_mode = False

        # Stop any previous ffplay process (defensive: should not happen).
        if self._sound_process is not None:
            try:
                if self._sound_process.poll() is None:
                    self._sound_process.terminate()
            except Exception:
                pass
            self._sound_process = None

        # If the format is supported by winsound, use it (WAV/MIDI/RMI).
        if winsound is not None and _supported_by_winsound(sound_path):
            # SND_LOOP must be combined with SND_ASYNC, otherwise playback may
            # block and ignore stop requests until process exit.
            flags = winsound.SND_FILENAME | winsound.SND_ASYNC
            if do_loop:
                flags |= winsound.SND_LOOP
            try:
                winsound.PlaySound(sound_path, flags)
                self._audio_mode = "winsound_file"
                return
            except Exception:
                self._audio_mode = None

        # Otherwise, try ffplay for MP3 and other formats.
        ffplay_path = self._ffplay_path
        if ffplay_path is not None:
            args = [ffplay_path, "-nodisp", "-autoexit", "-loglevel", "quiet"]
            if do_loop:
                args += ["-loop", "-1"]
            args.append(sound_path)
            try:
                # ffplay runs as a separate process; stopping is just killing it.
                creationflags = 0
                if os.name == "nt":
                    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
                self._sound_process = subprocess.Popen(
                    args,
                    stdin=subprocess.PIPE,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    creationflags=creationflags,
                )
                self._audio_mode = "ffplay"
                return
            except Exception:
                self._sound_process = None

        # No ffplay, or couldn't start it: fall back to default beep.
        def _warn() -> None:
            messagebox.showwarning(
                "MP3 playback needs ffplay (or WAV)",
                "You selected an MP3/audio file, but this app can't play it.\n\n"
                "Fix options:\n"
                "1) Convert your MP3 to WAV and select the WAV file, OR\n"
                "2) Install FFmpeg so `ffplay` is available.\n\n"
                "For now, the alarm will fall back to the default repeating beep.",
            )

        self.root.after(0, _warn)
        self._audio_mode = "winsound"
        self._beep_mode = True

    def _stop_sound(self) -> None:
        # This is safe to call from the main thread.
        try:
            if self._audio_mode in {"winsound", "winsound_file"} and winsound is not None:
                winsound.PlaySound(None, winsound.SND_PURGE)
            elif self._audio_mode == "ffplay" and self._sound_process is not None:
                proc = self._sound_process
                self._sound_process = None
                _request_ffplay_quit(proc)
                try:
                    proc.wait(timeout=0.2)
                    return
                except Exception:
                    pass
                _kill_process_tree(proc)
        except Exception:
            pass
        finally:
            self._audio_mode = None
            self._beep_mode = False

    def _ring(self) -> None:
        self._ringing = True
        self.root.after(0, self._show_ring_popup)

        self._start_sound()
        auto_finished = False

        # If we're using the default beep, the repeating behavior comes from here.
        # For selected audio files we usually let the audio loop handle repetition.
        while self._ringing and not self._stop_event.is_set():
            if self._beep_mode and self._audio_mode == "winsound":
                if winsound is not None:
                    try:
                        winsound.Beep(1200, 350)
                    except Exception:
                        pass
            elif self._audio_mode == "ffplay" and not self._loop_enabled:
                # If we're not looping, stop the alarm once the audio finishes.
                if self._sound_process is not None and self._sound_process.poll() is not None:
                    auto_finished = True
                    break

            # Keep this thread responsive to Stop.
            time.sleep(0.05)

        self._stop_sound()
        if auto_finished:
            # Ensure the main UI resets even when user didn't click Stop.
            self._stop_event.set()
            self._ringing = False
            self.root.after(0, self._on_alarm_finished)

    def _on_alarm_finished(self) -> None:
        self._target = None
        self.start_btn.configure(state="normal")
        self.stop_btn.configure(state="disabled")
        self._set_status("Alarm finished.")
        self._dismiss_ring_popup()
        self._stop_dashboard()
        self._stop_wake_lock()

    def snooze_alarm(self) -> None:
        if not self._ringing and self._target is None:
            return
        self._stop_sound()
        self._ringing = False
        self._stop_event.set()
        self._dismiss_ring_popup()

        now = _now_local()
        target = now + dt.timedelta(minutes=5)
        self._arm_alarm(target, f"Snoozed to {target.strftime('%H:%M:%S')}.")

    def _alarm_worker(self) -> None:
        assert self._target is not None
        while not self._stop_event.is_set():
            now = _now_local()
            remaining = (self._target - now).total_seconds()
            if remaining <= 0:
                break
            time.sleep(min(0.25, max(0.05, remaining)))

        if self._stop_event.is_set():
            return

        self.root.after(0, lambda: self._set_status("Alarm ringing! Press Stop to silence."))
        self._ring()

    def test_sound(self) -> None:
        sound_path = self.sound_var.get().strip()
        if not sound_path:
            if winsound is None:
                messagebox.showinfo("Sound", "winsound is unavailable on this system.")
                return
            try:
                winsound.Beep(900, 200)
                winsound.Beep(1200, 200)
            except Exception:
                messagebox.showinfo("Sound", "Could not play a beep on this system.")
            return

        if not os.path.exists(sound_path):
            messagebox.showerror("Sound", "That sound file doesn't exist.")
            return

        # Try the same logic as alarm playback, but stop immediately.
        prev_mode = self._audio_mode
        prev_beep_mode = self._beep_mode
        self._audio_mode = None
        self._beep_mode = False
        self._start_sound(do_loop_override=False)

        def finish_test() -> None:
            self._stop_sound()
            self._audio_mode = prev_mode
            self._beep_mode = prev_beep_mode

        self.root.after(1000, finish_test)


def main() -> None:
    root = tk.Tk()
    app = AlarmClockApp(root)
    def _on_close() -> None:
        try:
            app.stop_alarm()
        finally:
            root.destroy()

    root.protocol("WM_DELETE_WINDOW", _on_close)
    root.mainloop()


if __name__ == "__main__":
    main()

