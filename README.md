# ReelFetch — Local YouTube Video Downloader

A clean local web app built with Python (Flask) and `yt-dlp` for downloading YouTube videos in your preferred resolution (4K, 2K, 1080p, 720p, 480p, 360p, and more).

> **Note:** Only download videos that you own, have permission to download, or that are licensed for offline use.

## Requirements

- Python 3.10+
- `ffmpeg` (recommended — enables merging separate high-definition video + audio streams for 1080p, 1440p, and 4K MP4 output)
- Node.js or Deno (recommended — `app.py` auto-detects it for `yt-dlp`'s YouTube JS challenge solver so all HD formats are available)

Install `ffmpeg`:
- **Ubuntu / Debian:** `sudo apt-get install -y ffmpeg`
- **macOS (Homebrew):** `brew install ffmpeg`
- **Windows (Winget):** `winget install Gyan.FFmpeg`

## Quick Start

```bash
cd youtube-downloader
python3 -m venv .venv
source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -r requirements.txt
python app.py
```

Open `http://127.0.0.1:5000` in your browser, paste a YouTube URL, pick a video quality, and click **Download**.

## Features

- Fetches video thumbnail, title, creator, duration, and view count
- Deduplicates available qualities (2160p, 1440p, 1080p, 720p, 480p, 360p, etc.) with FPS badges and approximate file sizes
- Background downloads with live progress bar, speed, ETA, and cancel button
- Automatic MP4 merging via `ffmpeg` when installed (gracefully falls back to progressive streams if missing)
- Persistent local download history in `downloads/` with one-click Save and Delete controls
- Safe URL validation (YouTube domains only) and path-traversal protection

## Deploy Live (Free on Render)

This repo includes a `Dockerfile` (with `ffmpeg`, Node.js, and `gunicorn`) and a `render.yaml` Blueprint for Render's free Docker web service tier:

1. Push this folder (without `.venv/` or `downloads/`) to a GitHub repository.
2. Sign in at https://render.com, click **New → Blueprint** (or **New → Web Service → Docker**), and select your GitHub repository.
3. Choose the **Free** plan and deploy.
4. Once built, your site will be live at `https://<your-service-name>.onrender.com`.

> **Heads-up:** Free Render services sleep after 15 minutes of inactivity (30–60s cold start), wipe downloaded files on restart, and automatically purge jobs older than `MAX_JOB_AGE_SECONDS` (default `3600` seconds). YouTube also blocks some datacenter IPs with HTTP 403 / bot checks, so live downloads may fail depending on the assigned server IP.

## Environment Variables

| Variable | Default | Description |
| --- | --- | --- |
| `HOST` | `127.0.0.1` | Bind address (local dev server) |
| `PORT` | `5000` (`10000` in Docker) | Server port |
| `DOWNLOAD_DIR` | `./downloads` | Directory for downloaded files |
| `MAX_JOB_AGE_SECONDS` | `3600` | Auto-delete finished jobs after this many seconds (`0` disables) |
| `DEBUG` | `0` | Set to `1` for Flask debug mode |
