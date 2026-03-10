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

        # --- Step 2: Transcribe with Whisper ---
        job["status"] = "transcribing"
        job["progress"] = f"Transcribing audio with Whisper ({whisper_model} model)..."
        logger.info(f"[{job_id}] Transcribing with model: {whisper_model}")

        import whisper

        model = whisper.load_model(whisper_model)
        transcription = model.transcribe(str(video_path), verbose=False)
        segments = transcription.get("segments", [])

        if not segments:
            raise RuntimeError("Whisper produced no transcription segments")

        logger.info(f"[{job_id}] Transcribed {len(segments)} segments")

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

    return send_file(output_file, as_attachment=True, download_name="translated_video.mp4")


@app.route("/api/download_srt/<job_id>")
def download_srt(job_id):
    srt_path = DOWNLOAD_DIR / job_id / "subtitles.srt"
    if not srt_path.exists():
        return jsonify({"error": "SRT file not found"}), 404
    return send_file(str(srt_path), as_attachment=True, download_name="subtitles_zh-TW.srt")


if __name__ == "__main__":
    app.run(debug=True, host="0.0.0.0", port=5000)
