# YouTube 正體中文字幕產生器

A web app that takes YouTube videos, transcribes the audio, translates subtitles into Traditional Chinese (正體中文), and burns them directly onto the video.

## How It Works

1. **Download** — Fetches the YouTube video using `yt-dlp`
2. **Transcribe** — Extracts speech using OpenAI Whisper (runs locally)
3. **Translate** — Translates subtitles to 正體中文 via Google Translate
4. **Burn** — Hardcodes subtitles onto the video using `ffmpeg`

## Requirements

- Python 3.10+
- ffmpeg (with libass for subtitle rendering)
- ~1–10 GB disk for Whisper models (depends on model size)

## Quick Start

### Option 1: Docker (recommended)

```bash
docker build -t yt-zh-subs .
docker run -p 5000:5000 yt-zh-subs
```

Open http://localhost:5000

### Option 2: Local Setup

```bash
# Install ffmpeg
# macOS: brew install ffmpeg
# Ubuntu: sudo apt install ffmpeg

# Install Python dependencies
pip install -r requirements.txt

# Run the app
python app.py
```

Open http://localhost:5000

## Whisper Model Sizes

| Model  | Size   | Speed   | Accuracy |
|--------|--------|---------|----------|
| tiny   | ~75 MB | Fastest | Basic    |
| base   | ~140 MB| Fast    | Good     |
| small  | ~460 MB| Medium  | Better   |
| medium | ~1.5 GB| Slow    | High     |
| large  | ~3 GB  | Slowest | Best     |

## API Endpoints

- `POST /api/submit` — Start a new job (`{ "url": "...", "model": "base" }`)
- `GET /api/status/<job_id>` — Poll job status
- `GET /api/download/<job_id>` — Download the subtitled video
- `GET /api/download_srt/<job_id>` — Download the SRT file
