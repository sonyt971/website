"""Local YouTube Video Downloader web application backed by yt-dlp."""

from __future__ import annotations

import json
import os
import re
import shutil
import threading
import time
import uuid
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from flask import Flask, jsonify, render_template, request, send_file
import yt_dlp

BASE_DIR = Path(__file__).resolve().parent
DOWNLOAD_DIR = Path(
    os.environ.get("DOWNLOAD_DIR", str(BASE_DIR / "downloads"))
).resolve()
HISTORY_FILE = DOWNLOAD_DIR / "history.json"
MAX_JOB_AGE_SECONDS = int(os.environ.get("MAX_JOB_AGE_SECONDS", "3600"))
DOWNLOAD_DIR.mkdir(parents=True, exist_ok=True)

ALLOWED_YOUTUBE_HOSTS = {
    "youtube.com",
    "www.youtube.com",
    "m.youtube.com",
    "music.youtube.com",
    "youtu.be",
    "www.youtu.be",
    "youtube-nocookie.com",
    "www.youtube-nocookie.com",
}

QUALITY_LABELS = {
    4320: "8K",
    2160: "4K",
    1440: "2K QHD",
    1080: "Full HD",
    720: "HD",
    480: "SD",
    360: "SD",
    240: "Low",
    144: "Low",
}

ANSI_ESCAPE_RE = re.compile(r"\x1b\[[0-9;]*m")

app = Flask(__name__)
app.config["JSON_SORT_KEYS"] = False

jobs_lock = threading.Lock()
jobs: dict[str, dict[str, Any]] = {}


class DownloadCancelled(Exception):
    """Raised inside yt-dlp progress hook when a user cancels a job."""


def has_ffmpeg() -> bool:
    return shutil.which("ffmpeg") is not None


def detect_js_runtimes() -> dict[str, dict[str, str]]:
    runtimes: dict[str, dict[str, str]] = {}
    for name in ("deno", "node", "bun", "qjs"):
        path = shutil.which(name)
        if path:
            key = "quickjs" if name == "qjs" else name
            runtimes[key] = {"path": path}
            break
    return runtimes


def base_ydl_opts() -> dict[str, Any]:
    opts: dict[str, Any] = {
        "noplaylist": True,
        "quiet": True,
        "no_warnings": True,
    }
    js_runtimes = detect_js_runtimes()
    if js_runtimes:
        opts["js_runtimes"] = js_runtimes
    return opts


def strip_ansi(text: str) -> str:
    return ANSI_ESCAPE_RE.sub("", text or "").strip()


def validate_youtube_url(raw_url: str) -> str:
    url = (raw_url or "").strip()
    if not url:
        raise ValueError("Please paste a YouTube video URL.")
    if len(url) > 2048:
        raise ValueError("URL is too long.")

    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"}:
        raise ValueError("URL must start with http:// or https://.")

    host = (parsed.hostname or "").lower()
    if host not in ALLOWED_YOUTUBE_HOSTS:
        raise ValueError(
            "Please enter a valid YouTube link (youtube.com or youtu.be)."
        )

    if host in {"youtu.be", "www.youtu.be"} and not parsed.path.strip("/"):
        raise ValueError("This youtu.be link is missing a video ID.")

    return url


def format_duration(seconds: int | float | None) -> str:
    if seconds is None or seconds < 0:
        return "Live"
    total = int(round(seconds))
    hours, rem = divmod(total, 3600)
    minutes, secs = divmod(rem, 60)
    if hours > 0:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes}:{secs:02d}"


def format_views(count: int | None) -> str | None:
    if count is None:
        return None
    if count >= 1_000_000_000:
        return f"{count / 1_000_000_000:.1f}B views"
    if count >= 1_000_000:
        return f"{count / 1_000_000:.1f}M views"
    if count >= 1_000:
        return f"{count / 1_000:.1f}K views"
    return f"{count} views"


def estimate_bytes(fmt: dict[str, Any], duration: float | None) -> int | None:
    size = fmt.get("filesize") or fmt.get("filesize_approx")
    if size:
        return int(size)
    tbr = fmt.get("tbr")
    if tbr and duration:
        # tbr is reported in kbps
        return int((tbr * 1000 / 8) * duration)
    return None


def safe_thumbnail_url(url: Any) -> str:
    if not isinstance(url, str):
        return ""
    parsed = urlparse(url)
    if parsed.scheme in {"http", "https"} and parsed.hostname:
        return url
    return ""


def safe_job_dir(job_id: str) -> Path:
    try:
        parsed_uuid = uuid.UUID(job_id)
    except (ValueError, TypeError) as exc:
        raise ValueError("Invalid job ID.") from exc
    candidate = (DOWNLOAD_DIR / str(parsed_uuid)).resolve()
    if candidate.parent != DOWNLOAD_DIR.resolve():
        raise ValueError("Invalid job path.")
    return candidate


def load_history() -> None:
    if not HISTORY_FILE.exists():
        return
    try:
        data = json.loads(HISTORY_FILE.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return
    if not isinstance(data, list):
        return

    with jobs_lock:
        for item in data:
            if not isinstance(item, dict):
                continue
            job_id = item.get("id")
            if not isinstance(job_id, str):
                continue
            try:
                job_dir = safe_job_dir(job_id)
            except ValueError:
                continue
            filename = item.get("filename")
            if item.get("status") == "completed" and isinstance(filename, str):
                file_path = (job_dir / Path(filename).name).resolve()
                if file_path.parent == job_dir and file_path.is_file():
                    item["file_size"] = file_path.stat().st_size
                    jobs[job_id] = item


def save_history() -> None:
    with jobs_lock:
        completed = [
            serialize_job(job)
            for job in sorted(
                jobs.values(),
                key=lambda item: item.get("created_at", 0),
                reverse=True,
            )
            if job.get("status") == "completed"
        ][:40]
    tmp_path = HISTORY_FILE.with_suffix(".json.tmp")
    try:
        tmp_path.write_text(json.dumps(completed, indent=2), encoding="utf-8")
        tmp_path.replace(HISTORY_FILE)
    except OSError:
        pass


def cleanup_old_jobs() -> None:
    if MAX_JOB_AGE_SECONDS <= 0:
        return
    cutoff = time.time() - MAX_JOB_AGE_SECONDS
    expired_ids: list[str] = []
    with jobs_lock:
        for job_id, job in list(jobs.items()):
            if job.get("status") in {"completed", "error", "cancelled"} and job.get("created_at", 0) < cutoff:
                jobs.pop(job_id, None)
                expired_ids.append(job_id)
    for job_id in expired_ids:
        try:
            shutil.rmtree(safe_job_dir(job_id), ignore_errors=True)
        except ValueError:
            pass
    if expired_ids:
        save_history()


def serialize_job(job: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": job["id"],
        "url": job["url"],
        "title": job["title"],
        "thumbnail": job.get("thumbnail", ""),
        "quality_label": job["quality_label"],
        "height": job.get("height"),
        "status": job["status"],
        "percent": round(float(job.get("percent", 0.0)), 1),
        "downloaded_bytes": job.get("downloaded_bytes", 0),
        "total_bytes": job.get("total_bytes"),
        "speed": job.get("speed"),
        "eta": job.get("eta"),
        "filename": job.get("filename"),
        "file_size": job.get("file_size"),
        "error": job.get("error"),
        "created_at": job["created_at"],
    }


def build_quality_options(
    formats: list[dict[str, Any]],
    duration: float | None,
    ffmpeg_ok: bool,
) -> tuple[list[dict[str, Any]], int]:
    """Return deduplicated video quality choices and count of hidden HD-only streams."""
    best_audio: dict[str, Any] | None = None
    for fmt in formats:
        if fmt.get("vcodec") == "none" and fmt.get("acodec") not in (None, "none"):
            is_m4a = fmt.get("ext") == "m4a"
            score = (
                1 if is_m4a else 0,
                fmt.get("abr") or fmt.get("tbr") or 0,
            )
            if best_audio is None or score > (
                1 if best_audio.get("ext") == "m4a" else 0,
                best_audio.get("abr") or best_audio.get("tbr") or 0,
            ):
                best_audio = fmt

    audio_bytes = estimate_bytes(best_audio, duration) if best_audio else None

    progressive_by_height: dict[int, dict[str, Any]] = {}
    video_only_by_height: dict[int, dict[str, Any]] = {}

    for fmt in formats:
        height = fmt.get("height")
        vcodec = fmt.get("vcodec")
        acodec = fmt.get("acodec")
        if not height or vcodec in (None, "none"):
            continue
        height = int(height)
        is_progressive = acodec not in (None, "none")
        is_mp4 = fmt.get("ext") == "mp4"
        fps = fmt.get("fps") or 0
        # Prefer standard MP4/H.264 compatibility when scores tie
        codec_pref = 2 if (vcodec or "").startswith("avc1") else (1 if is_mp4 else 0)
        score = (codec_pref, 1 if is_mp4 else 0, fps, fmt.get("tbr") or 0)

        target = progressive_by_height if is_progressive else video_only_by_height
        prev = target.get(height)
        if prev is None or score > prev["_score"]:
            entry = dict(fmt)
            entry["_score"] = score
            target[height] = entry

    all_heights = sorted(
        set(progressive_by_height.keys()) | set(video_only_by_height.keys()),
        reverse=True,
    )

    options: list[dict[str, Any]] = []
    skipped_adaptive_count = 0

    for height in all_heights:
        prog = progressive_by_height.get(height)
        adaptive = video_only_by_height.get(height)

        if ffmpeg_ok:
            # Prefer progressive at same height only if fps matches; otherwise adaptive+merge
            if adaptive and (not prog or (adaptive.get("fps") or 0) >= (prog.get("fps") or 0)):
                chosen = adaptive
                needs_merge = True
                v_bytes = estimate_bytes(chosen, duration)
                total_bytes = (
                    v_bytes + (audio_bytes or 0) if v_bytes is not None else None
                )
            elif prog:
                chosen = prog
                needs_merge = False
                total_bytes = estimate_bytes(chosen, duration)
            else:
                continue
        else:
            if prog:
                chosen = prog
                needs_merge = False
                total_bytes = estimate_bytes(chosen, duration)
            else:
                skipped_adaptive_count += 1
                continue

        fps = int(round(chosen.get("fps") or 0))
        badge = QUALITY_LABELS.get(height)
        if not badge:
            badge = "Ultra HD" if height >= 2160 else ("HD" if height >= 720 else "SD")

        options.append(
            {
                "id": f"h-{height}",
                "height": height,
                "label": f"{height}p",
                "badge": badge,
                "fps": fps if fps > 30 else None,
                "ext": "mp4" if (needs_merge or chosen.get("ext") == "mp4") else chosen.get("ext", "mp4"),
                "approx_bytes": total_bytes,
                "needs_merge": needs_merge,
            }
        )

    return options, skipped_adaptive_count


def pick_format_spec(height: int | None, ffmpeg_ok: bool) -> str:
    if ffmpeg_ok:
        if height is None:
            return (
                "bestvideo[ext=mp4]+bestaudio[ext=m4a]/"
                "bestvideo+bestaudio/"
                "best[ext=mp4]/best"
            )
        return (
            f"bestvideo[height={height}][ext=mp4]+bestaudio[ext=m4a]/"
            f"bestvideo[height={height}]+bestaudio/"
            f"best[height={height}][ext=mp4]/"
            f"best[height={height}]/"
            f"bestvideo[height<={height}]+bestaudio/"
            f"best[height<={height}]"
        )

    if height is None:
        return "best[ext=mp4]/best"
    return (
        f"best[height={height}][ext=mp4]/"
        f"best[height={height}]/"
        f"best[height<={height}][ext=mp4]/"
        f"best[height<={height}]"
    )


def update_job(job_id: str, **updates: Any) -> None:
    with jobs_lock:
        job = jobs.get(job_id)
        if job is not None:
            job.update(updates)


def locate_output_file(job_dir: Path, info: dict[str, Any] | None) -> Path | None:
    if info:
        requested = info.get("requested_downloads") or []
        for item in requested:
            filepath = item.get("filepath")
            if filepath:
                candidate = Path(filepath).resolve()
                if candidate.parent == job_dir.resolve() and candidate.is_file():
                    return candidate

    candidates = [
        p
        for p in job_dir.iterdir()
        if p.is_file()
        and not p.name.endswith((".part", ".ytdl", ".temp"))
        and not p.name.startswith(".")
    ]
    if not candidates:
        return None
    candidates.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    return candidates[0]


def run_download(job_id: str, url: str, height: int | None, ffmpeg_ok: bool) -> None:
    job_dir = safe_job_dir(job_id)
    job_dir.mkdir(parents=True, exist_ok=True)
    quality_tag = f"{height}p" if height else "best"

    def progress_hook(d: dict[str, Any]) -> None:
        with jobs_lock:
            job = jobs.get(job_id)
            if job is None or job.get("cancel_requested"):
                raise DownloadCancelled("Download cancelled by user.")

        status = d.get("status")
        if status == "downloading":
            downloaded = int(d.get("downloaded_bytes") or 0)
            total = d.get("total_bytes") or d.get("total_bytes_estimate")
            total_int = int(total) if total else None
            percent = (downloaded / total_int * 100.0) if total_int else 0.0
            update_job(
                job_id,
                status="downloading",
                downloaded_bytes=downloaded,
                total_bytes=total_int,
                percent=min(percent, 99.9),
                speed=d.get("speed"),
                eta=d.get("eta"),
            )
        elif status == "finished":
            update_job(
                job_id,
                status="merging" if ffmpeg_ok else "finalizing",
                percent=99.9,
                speed=None,
                eta=None,
            )

    def postprocessor_hook(d: dict[str, Any]) -> None:
        if d.get("status") == "started":
            update_job(job_id, status="merging", percent=99.9, speed=None, eta=None)

    ydl_opts: dict[str, Any] = {
        **base_ydl_opts(),
        "format": pick_format_spec(height, ffmpeg_ok),
        "outtmpl": str(job_dir / f"%(title).110B [{quality_tag}].%(ext)s"),
        "noprogress": True,
        "progress_hooks": [progress_hook],
        "postprocessor_hooks": [postprocessor_hook],
        "retries": 3,
        "fragment_retries": 3,
        "concurrent_fragment_downloads": 4,
    }
    if ffmpeg_ok:
        ydl_opts["merge_output_format"] = "mp4"

    try:
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(url, download=True)

        output_file = locate_output_file(job_dir, info)
        if output_file is None:
            raise RuntimeError("Download finished, but the output file was not found.")

        update_job(
            job_id,
            status="completed",
            percent=100.0,
            filename=output_file.name,
            file_size=output_file.stat().st_size,
            speed=None,
            eta=None,
            error=None,
        )
        save_history()
    except DownloadCancelled:
        update_job(
            job_id,
            status="cancelled",
            speed=None,
            eta=None,
            error="Download cancelled.",
        )
        shutil.rmtree(job_dir, ignore_errors=True)
    except yt_dlp.utils.DownloadError as exc:
        update_job(
            job_id,
            status="error",
            speed=None,
            eta=None,
            error=strip_ansi(str(exc)).removeprefix("ERROR:").strip()
            or "Failed to download this video.",
        )
        shutil.rmtree(job_dir, ignore_errors=True)
    except Exception as exc:  # noqa: BLE001
        update_job(
            job_id,
            status="error",
            speed=None,
            eta=None,
            error=strip_ansi(str(exc)) or "Unexpected error while downloading.",
        )
        shutil.rmtree(job_dir, ignore_errors=True)


@app.get("/")
def index() -> str:
    return render_template("index.html", ffmpeg_available=has_ffmpeg())


@app.get("/favicon.ico")
def favicon() -> tuple[str, int]:
    return "", 204


@app.get("/api/health")
def api_health() -> Any:
    js_runtimes = detect_js_runtimes()
    return jsonify(
        {
            "status": "ok",
            "ffmpeg": has_ffmpeg(),
            "js_runtime": next(iter(js_runtimes.keys()), None),
            "yt_dlp_version": yt_dlp.version.__version__,
        }
    )


@app.post("/api/info")
def api_info() -> Any:
    payload = request.get_json(silent=True) or {}
    try:
        url = validate_youtube_url(payload.get("url", ""))
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400

    ydl_opts = {
        **base_ydl_opts(),
        "skip_download": True,
    }
    try:
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(url, download=False)
    except yt_dlp.utils.DownloadError as exc:
        message = strip_ansi(str(exc)).removeprefix("ERROR:").strip()
        return jsonify({"error": message or "Could not fetch video information."}), 400
    except Exception:  # noqa: BLE001
        return jsonify({"error": "Failed to fetch video metadata. Please try again."}), 500

    if not info:
        return jsonify({"error": "No metadata found for this URL."}), 404

    if info.get("_type") == "playlist" and info.get("entries"):
        info = info["entries"][0]

    ffmpeg_ok = has_ffmpeg()
    duration = info.get("duration")
    formats = info.get("formats") or []
    qualities, skipped_adaptive = build_quality_options(formats, duration, ffmpeg_ok)

    if not qualities:
        return jsonify({"error": "No downloadable video streams were found for this link."}), 404

    return jsonify(
        {
            "id": info.get("id", ""),
            "url": info.get("webpage_url") or url,
            "title": info.get("title") or "Untitled video",
            "channel": info.get("uploader") or info.get("channel") or "Unknown creator",
            "duration": duration,
            "duration_str": format_duration(duration),
            "views_str": format_views(info.get("view_count")),
            "thumbnail": safe_thumbnail_url(info.get("thumbnail")),
            "qualities": qualities,
            "ffmpeg_available": ffmpeg_ok,
            "hd_requires_ffmpeg": skipped_adaptive > 0 and not ffmpeg_ok,
        }
    )


@app.post("/api/download")
def api_download() -> Any:
    cleanup_old_jobs()
    payload = request.get_json(silent=True) or {}
    try:
        url = validate_youtube_url(payload.get("url", ""))
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400

    raw_height = payload.get("height")
    height: int | None = None
    if raw_height is not None:
        if not isinstance(raw_height, int) or raw_height < 100 or raw_height > 8640:
            return jsonify({"error": "Invalid video quality selected."}), 400
        height = raw_height

    title = str(payload.get("title") or "YouTube video").strip()[:200] or "YouTube video"
    thumbnail = safe_thumbnail_url(payload.get("thumbnail", ""))
    quality_label = f"{height}p" if height else "Best available"

    job_id = str(uuid.uuid4())
    ffmpeg_ok = has_ffmpeg()
    job = {
        "id": job_id,
        "url": url,
        "title": title,
        "thumbnail": thumbnail,
        "quality_label": quality_label,
        "height": height,
        "status": "queued",
        "percent": 0.0,
        "downloaded_bytes": 0,
        "total_bytes": None,
        "speed": None,
        "eta": None,
        "filename": None,
        "file_size": None,
        "error": None,
        "cancel_requested": False,
        "created_at": time.time(),
    }

    with jobs_lock:
        jobs[job_id] = job

    worker = threading.Thread(
        target=run_download,
        args=(job_id, url, height, ffmpeg_ok),
        daemon=True,
    )
    worker.start()

    return jsonify(serialize_job(job)), 202


@app.get("/api/jobs")
def api_list_jobs() -> Any:
    cleanup_old_jobs()
    with jobs_lock:
        ordered = sorted(
            jobs.values(),
            key=lambda item: item.get("created_at", 0),
            reverse=True,
        )
        return jsonify({"jobs": [serialize_job(item) for item in ordered[:40]]})


@app.get("/api/jobs/<job_id>")
def api_get_job(job_id: str) -> Any:
    with jobs_lock:
        job = jobs.get(job_id)
        if job is None:
            return jsonify({"error": "Download job not found."}), 404
        return jsonify(serialize_job(job))


@app.post("/api/jobs/<job_id>/cancel")
def api_cancel_job(job_id: str) -> Any:
    with jobs_lock:
        job = jobs.get(job_id)
        if job is None:
            return jsonify({"error": "Download job not found."}), 404
        if job["status"] in {"queued", "downloading"}:
            job["cancel_requested"] = True
            return jsonify({"status": "cancelling"})
        return jsonify({"status": job["status"]})


@app.delete("/api/jobs/<job_id>")
def api_delete_job(job_id: str) -> Any:
    with jobs_lock:
        job = jobs.pop(job_id, None)
    if job is None:
        return jsonify({"error": "Download job not found."}), 404
    try:
        shutil.rmtree(safe_job_dir(job_id), ignore_errors=True)
    except ValueError:
        pass
    save_history()
    return jsonify({"deleted": True})


@app.get("/api/file/<job_id>")
def api_file(job_id: str) -> Any:
    with jobs_lock:
        job = jobs.get(job_id)
        if job is None:
            return jsonify({"error": "Download not found."}), 404
        if job["status"] != "completed" or not job.get("filename"):
            return jsonify({"error": "File is not ready for download."}), 409
        filename = job["filename"]

    try:
        job_dir = safe_job_dir(job_id)
    except ValueError:
        return jsonify({"error": "Invalid job ID."}), 400

    file_path = (job_dir / Path(filename).name).resolve()
    if file_path.parent != job_dir or not file_path.is_file():
        return jsonify({"error": "File no longer exists on disk."}), 404

    return send_file(
        file_path,
        as_attachment=True,
        download_name=file_path.name,
    )


load_history()
cleanup_old_jobs()


if __name__ == "__main__":
    host = os.environ.get("HOST", "127.0.0.1")
    port = int(os.environ.get("PORT", "5000"))
    debug = os.environ.get("DEBUG", "0") == "1"
    app.run(host=host, port=port, debug=debug, threaded=True)
