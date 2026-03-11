import os
import uuid
import subprocess
import threading
import logging
from pathlib import Path

from flask import Flask, request, jsonify, send_file, render_template

app = Flask(__name__)
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

DOWNLOAD_DIR = Path("downloads")
OUTPUT_DIR = Path("outputs")
DOWNLOAD_DIR.mkdir(exist_ok=True)
OUTPUT_DIR.mkdir(exist_ok=True)

# Track job status: job_id -> {status, progress, error, output_file}
jobs: dict[str, dict] = {}


def _fetch_youtube_captions(youtube_url: str, job_dir: Path) -> list[dict] | None:
    """Try to download existing YouTube captions and parse into segments.

    Returns a list of segments [{"start": float, "end": float, "text": str}]
    or None if no captions are available.
    """
    import re

    sub_path = job_dir / "captions"
    result = subprocess.run(
        [
            "yt-dlp",
            "--write-sub",
            "--write-auto-sub",
            "--convert-subs", "srt",
            "--skip-download",
            "--sub-format", "best",
            "-o", str(sub_path),
            "--no-playlist",
            youtube_url,
        ],
        capture_output=True,
        text=True,
        timeout=120,
    )

    if result.returncode != 0:
        return None

    # Find any downloaded .srt files
    srt_files = list(job_dir.glob("captions*.srt"))
    if not srt_files:
        return None

    # Prefer manually uploaded subs over auto-generated ones
    chosen = srt_files[0]
    for f in srt_files:
        if ".auto." not in f.name:
            chosen = f
            break

    srt_content = chosen.read_text(encoding="utf-8", errors="replace")

    # Parse SRT into segments
    segments = []
    blocks = re.split(r"\n\s*\n", srt_content.strip())
    for block in blocks:
        lines = block.strip().split("\n")
        if len(lines) < 3:
            continue
        # Line 1: index, Line 2: timestamps, Line 3+: text
        time_match = re.match(
            r"(\d{2}:\d{2}:\d{2}[,\.]\d{3})\s*-->\s*(\d{2}:\d{2}:\d{2}[,\.]\d{3})",
            lines[1],
        )
        if not time_match:
            continue
        start = _parse_srt_timestamp(time_match.group(1))
        end = _parse_srt_timestamp(time_match.group(2))
        text = " ".join(lines[2:]).strip()
        # Skip empty or whitespace-only subtitles
        if not text:
            continue
        segments.append({"start": start, "end": end, "text": text})

    return segments if segments else None


def _parse_srt_timestamp(ts: str) -> float:
    """Parse SRT timestamp (HH:MM:SS,mmm or HH:MM:SS.mmm) to seconds."""
    ts = ts.replace(",", ".")
    parts = ts.split(":")
    return int(parts[0]) * 3600 + int(parts[1]) * 60 + float(parts[2])


def process_video(job_id: str, youtube_url: str, whisper_model: str):
    """Background task: download → transcribe → translate → burn subtitles."""
    job = jobs[job_id]
    job_dir = DOWNLOAD_DIR / job_id
    job_dir.mkdir(exist_ok=True)

    try:
        # --- Step 1: Download video ---
        job["status"] = "downloading"
        job["progress"] = "Downloading video from YouTube..."
        logger.info(f"[{job_id}] Downloading: {youtube_url}")

        # Fetch video title for download filenames
        title_result = subprocess.run(
            ["yt-dlp", "--get-title", "--no-playlist", youtube_url],
            capture_output=True, text=True, timeout=30,
        )
        video_title = title_result.stdout.strip() if title_result.returncode == 0 else ""
        # Sanitize title for use as a filename
        safe_title = "".join(c for c in video_title if c not in r'<>:"/\|?*').strip()
        if not safe_title:
            safe_title = f"video_{job_id}"
        job["video_title"] = safe_title

        video_path = job_dir / "video.mp4"
        result = subprocess.run(
            [
                "yt-dlp",
                "-f", "bestvideo[ext=mp4]+bestaudio[ext=m4a]/best[ext=mp4]/best",
                "--merge-output-format", "mp4",
                "-o", str(video_path),
                "--no-playlist",
                youtube_url,
            ],
            capture_output=True,
            text=True,
            timeout=600,
        )
        if result.returncode != 0:
            raise RuntimeError(f"yt-dlp failed: {result.stderr[:500]}")
        if not video_path.exists():
            # yt-dlp may append extensions; find the actual file
            candidates = list(job_dir.glob("video.*"))
            if candidates:
                video_path = candidates[0]
            else:
                raise RuntimeError("Downloaded video file not found")

        # --- Step 2: Get captions (YouTube first, Whisper as fallback) ---
        job["status"] = "transcribing"
        job["progress"] = "Checking for existing YouTube captions..."
        logger.info(f"[{job_id}] Trying YouTube captions first")

        segments = _fetch_youtube_captions(youtube_url, job_dir)

        if segments:
            logger.info(f"[{job_id}] Found YouTube captions: {len(segments)} segments")
            job["progress"] = f"Found YouTube captions ({len(segments)} segments). Skipping Whisper!"
        else:
            # Fall back to Whisper transcription
            job["progress"] = f"No captions found. Transcribing with Whisper ({whisper_model} model)..."
            logger.info(f"[{job_id}] No YouTube captions. Falling back to Whisper ({whisper_model})")

            import whisper

            model = whisper.load_model(whisper_model)
            transcription = model.transcribe(str(video_path), verbose=False)
            segments = transcription.get("segments", [])

            if not segments:
                raise RuntimeError("Whisper produced no transcription segments")

        logger.info(f"[{job_id}] Got {len(segments)} segments")

        # --- Step 3: Translate to Traditional Chinese ---
        job["status"] = "translating"
        job["progress"] = "Translating subtitles to 正體中文..."
        logger.info(f"[{job_id}] Translating to Traditional Chinese")

        from deep_translator import GoogleTranslator

        translator = GoogleTranslator(source="auto", target="zh-TW")

        srt_lines = []
        for i, seg in enumerate(segments, 1):
            start = _format_timestamp(seg["start"])
            end = _format_timestamp(seg["end"])
            original_text = seg["text"].strip()

            # Translate in batches — single segment at a time for accuracy
            try:
                translated = translator.translate(original_text)
            except Exception:
                translated = original_text  # fallback to original on error

            srt_lines.append(f"{i}")
            srt_lines.append(f"{start} --> {end}")
            srt_lines.append(translated)
            srt_lines.append("")

        srt_path = job_dir / "subtitles.srt"
        srt_path.write_text("\n".join(srt_lines), encoding="utf-8")
        logger.info(f"[{job_id}] SRT saved: {srt_path}")

        # --- Step 4: Burn subtitles onto video with ffmpeg ---
        job["status"] = "burning"
        job["progress"] = "Burning 正體中文 subtitles onto video..."
        logger.info(f"[{job_id}] Burning subtitles with ffmpeg")

        output_path = OUTPUT_DIR / f"{job_id}.mp4"

        # Escape special characters in path for ffmpeg subtitles filter
        srt_escaped = str(srt_path).replace("\\", "\\\\").replace(":", "\\:").replace("'", "\\'")

        result = subprocess.run(
            [
                "ffmpeg",
                "-i", str(video_path),
                "-vf", f"subtitles='{srt_escaped}':fontsdir=/usr/share/fonts/opentype/noto:force_style='FontName=Noto Sans CJK TC,FontSize=24,PrimaryColour=&H00FFFFFF,OutlineColour=&H00000000,Outline=2,MarginV=30'",
                "-c:a", "copy",
                "-y",
                str(output_path),
            ],
            capture_output=True,
            text=True,
            timeout=1800,
        )
        if result.returncode != 0:
            raise RuntimeError(f"ffmpeg failed: {result.stderr[:500]}")

        job["status"] = "done"
        job["progress"] = "Complete! Your video is ready for download."
        job["output_file"] = str(output_path)
        logger.info(f"[{job_id}] Done: {output_path}")

    except Exception as e:
        logger.error(f"[{job_id}] Error: {e}")
        job["status"] = "error"
        job["progress"] = str(e)
        job["error"] = str(e)


def _format_timestamp(seconds: float) -> str:
    """Convert seconds to SRT timestamp format HH:MM:SS,mmm."""
    hrs = int(seconds // 3600)
    mins = int((seconds % 3600) // 60)
    secs = int(seconds % 60)
    millis = int((seconds % 1) * 1000)
    return f"{hrs:02d}:{mins:02d}:{secs:02d},{millis:03d}"


# ─── Routes ───────────────────────────────────────────────────────────

@app.route("/")
def index():
    return render_template("index.html")


@app.route("/api/submit", methods=["POST"])
def submit():
    data = request.get_json()
    url = data.get("url", "").strip()
    whisper_model = data.get("model", "base")

    if not url:
        return jsonify({"error": "No URL provided"}), 400

    if whisper_model not in ("tiny", "base", "small", "medium", "large"):
        whisper_model = "base"

    job_id = uuid.uuid4().hex[:12]
    jobs[job_id] = {
        "status": "queued",
        "progress": "Job queued...",
        "error": None,
        "output_file": None,
    }

    thread = threading.Thread(target=process_video, args=(job_id, url, whisper_model), daemon=True)
    thread.start()

    return jsonify({"job_id": job_id})


@app.route("/api/status/<job_id>")
def status(job_id):
    job = jobs.get(job_id)
    if not job:
        return jsonify({"error": "Job not found"}), 404
    return jsonify(job)


@app.route("/api/download/<job_id>")
def download(job_id):
    job = jobs.get(job_id)
    if not job or job["status"] != "done":
        return jsonify({"error": "File not ready"}), 404

    output_file = job.get("output_file")
    if not output_file or not Path(output_file).exists():
        return jsonify({"error": "Output file not found"}), 404

    video_title = job.get("video_title", "translated_video")
    return send_file(output_file, as_attachment=True, download_name=f"{video_title}_zh-TW.mp4")


@app.route("/api/download_srt/<job_id>")
def download_srt(job_id):
    srt_path = DOWNLOAD_DIR / job_id / "subtitles.srt"
    if not srt_path.exists():
        return jsonify({"error": "SRT file not found"}), 404
    job = jobs.get(job_id)
    video_title = job.get("video_title", "subtitles") if job else "subtitles"
    return send_file(str(srt_path), as_attachment=True, download_name=f"{video_title}_zh-TW.srt")


if __name__ == "__main__":
    app.run(debug=True, host="0.0.0.0", port=5000)
