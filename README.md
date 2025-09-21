# Vlog Auto-Editor (Captions + Filters + Music)

This project is a simple **Python + FFmpeg** pipeline that turns a folder of short clips into a single, polished vlog:

- Transcribes speech and **auto-translates to English if needed** (via `faster-whisper`).
- **Burns subtitles** with a clean vlog style.
- Applies **video filter presets** (e.g., vibrant, cinematic, B/W intro→vibrant).
- **Concatenates** all normalized clips (size, fps, audio).
- **Mixes original audio (65%) + background music (35%)** with 2s fade in/out.
- Outputs a final MP4 ready for YouTube/Instagram/TikTok.

## Quick Start

### 1) Install FFmpeg
- macOS: `brew install ffmpeg`
- Ubuntu: `sudo apt-get update && sudo apt-get install ffmpeg`

### 2) Create & activate a virtual environment
```bash
python3 -m venv venv
source venv/bin/activate   # macOS / Linux
# .\venv\Scripts\activate  # Windows PowerShell
```

### 3) Install Python packages
```bash
pip install --upgrade pip wheel setuptools
pip install faster-whisper
```

### 4) Project layout
```
your-project/
├─ generate_vlog.py
├─ Vlog_Auto_Editor_Tutorial.ipynb
├─ samples/
│  ├─ v1.mov
│  ├─ v2.mov
│  ├─ v3.mov
│  └─ bgm.mp3
└─ final_vlog.mp4 (created after running)
```

### 5) Run
```bash
python generate_vlog.py
```

## Troubleshooting Q&A (common issues)

- **Only the first clip appears** → Streams mismatched. This pipeline re-encodes at concat, injects silent stereo when needed, and normalizes canvas/fps/audio.
- **Music slows/warps after a few seconds** → Timestamp/codec mismatch; fixed by CFR concat then adding BGM.
- **Pad smaller than input error** → The script uses scale-to-fit (decrease) + pad; keep TARGET_WIDTH/HEIGHT reasonable (e.g., 1920×1080).
- **Captions too large** → Edit `CAPTION_STYLE` in the script.
- **Closing VS Code deactivates venv** → Re-run `source venv/bin/activate` when you open a new terminal.

License: MIT
