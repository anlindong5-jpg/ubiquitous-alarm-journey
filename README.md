# Alarm Clock (Desktop)

A tiny local desktop alarm clock for Windows using Python + Tkinter, with:
- Rich terminal countdown dashboard
- Sleep prevention while an alarm is active

## Run

1. Install Python 3.11+ (3.10 works too).
2. Install dependencies:

```bash
python -m pip install -r requirements.txt
```

3. From this folder, run:

```bash
python alarm_clock.py
```

## Use

- Enter the alarm time in **HH:MM:SS** (24-hour format), then click **Start alarm**.
- The alarm is scheduled for the **next occurrence** (today or tomorrow).
- Click **Stop** to silence the alarm.
- Use **Snooze 5 min** on the ringing popup if you want a short delay.

### Change the alarm sound

1. In the app UI, use **“Alarm sound file (optional)”** and click **Browse**.
2. Select your audio file.

By default (no file selected), it uses a repeating Windows beep.

Notes:
- If you choose a `.wav` file, it should work with no extra setup.
- If you choose an `.mp3`, this app will try to use `ffplay` (from FFmpeg).
- If `ffplay` is not available, convert your MP3 to WAV and select the WAV file.
- Your selected sound file and loop setting are saved in `alarm_config.json`.
- While an alarm is active, the app requests a wake lock via `wakepy` to prevent sleep.
- A colorful Rich dashboard shows status + countdown in the terminal.

```powershell
where ffplay
```


