(() => {
  const fetchForm = document.getElementById("fetch-form");
  const urlInput = document.getElementById("video-url-input");
  const pasteBtn = document.getElementById("paste-btn");
  const fetchBtn = document.getElementById("fetch-btn");
  const fetchSpinner = document.getElementById("fetch-spinner");
  const fetchBtnLabel = document.getElementById("fetch-btn-label");
  const fetchError = document.getElementById("fetch-error");

  const previewDivider = document.getElementById("preview-divider");
  const previewSkeleton = document.getElementById("preview-skeleton");
  const previewSection = document.getElementById("preview-section");
  const previewThumb = document.getElementById("preview-thumb");
  const previewDuration = document.getElementById("preview-duration");
  const previewTitle = document.getElementById("preview-title");
  const previewByline = document.getElementById("preview-byline");
  const qualityHint = document.getElementById("quality-hint");
  const qualityGrid = document.getElementById("quality-grid");
  const ffmpegNote = document.getElementById("ffmpeg-note");
  const selectionSummary = document.getElementById("selection-summary");
  const downloadBtn = document.getElementById("download-btn");
  const downloadBtnLabel = document.getElementById("download-btn-label");

  const downloadsSection = document.getElementById("downloads-section");
  const downloadsCount = document.getElementById("downloads-count");
  const jobsList = document.getElementById("jobs-list");

  let currentVideo = null;
  let selectedQuality = null;
  let pollTimer = null;
  const activeJobIds = new Set();

  function formatBytes(bytes) {
    if (!Number.isFinite(bytes) || bytes <= 0) return "";
    const units = ["B", "KB", "MB", "GB"];
    let value = bytes;
    let idx = 0;
    while (value >= 1024 && idx < units.length - 1) {
      value /= 1024;
      idx += 1;
    }
    return `${value >= 100 || idx === 0 ? Math.round(value) : value.toFixed(1)} ${units[idx]}`;
  }

  function formatSpeed(bps) {
    if (!Number.isFinite(bps) || bps <= 0) return "";
    return `${formatBytes(bps)}/s`;
  }

  function formatEta(seconds) {
    if (!Number.isFinite(seconds) || seconds < 0) return "";
    const s = Math.round(seconds);
    if (s < 60) return `${s}s left`;
    const m = Math.floor(s / 60);
    const rem = s % 60;
    return `${m}m ${rem}s left`;
  }

  function showError(message) {
    fetchError.textContent = message;
    fetchError.hidden = false;
  }

  function clearError() {
    fetchError.textContent = "";
    fetchError.hidden = true;
  }

  function setFetching(loading) {
    fetchBtn.disabled = loading;
    fetchSpinner.hidden = !loading;
    fetchBtnLabel.textContent = loading ? "Fetching…" : "Fetch video";
    if (loading) {
      previewDivider.hidden = false;
      previewSkeleton.hidden = false;
      previewSection.hidden = true;
    } else {
      previewSkeleton.hidden = true;
    }
  }

  function pickDefaultQuality(qualities) {
    if (!qualities.length) return null;
    const preferred = qualities.find((q) => q.height === 1080);
    if (preferred) return preferred;
    const hd = qualities.find((q) => q.height === 720);
    return hd || qualities[0];
  }

  function updateSelectionUI() {
    const buttons = qualityGrid.querySelectorAll(".quality-btn");
    buttons.forEach((btn) => {
      const isSelected = selectedQuality && btn.dataset.qualityId === selectedQuality.id;
      btn.setAttribute("aria-pressed", isSelected ? "true" : "false");
    });

    if (!selectedQuality) {
      downloadBtn.disabled = true;
      selectionSummary.textContent = "";
      downloadBtnLabel.textContent = "Download video";
      return;
    }

    downloadBtn.disabled = false;
    const sizeText = selectedQuality.approx_bytes
      ? ` · approx. ${formatBytes(selectedQuality.approx_bytes)}`
      : "";
    const fpsText = selectedQuality.fps ? ` ${selectedQuality.fps}fps` : "";
    const ext = (selectedQuality.ext || "mp4").toUpperCase();

    selectionSummary.replaceChildren();
    const strong = document.createElement("strong");
    strong.textContent = `${selectedQuality.label}${fpsText} ${ext}`;
    selectionSummary.append("Ready: ", strong, `${sizeText}`);
    downloadBtnLabel.textContent = `Download ${selectedQuality.label}`;
  }

  function renderPreview(video) {
    currentVideo = video;
    selectedQuality = pickDefaultQuality(video.qualities || []);

    previewThumb.src = video.thumbnail || "";
    previewThumb.alt = video.title ? `Thumbnail for ${video.title}` : "Video thumbnail";
    previewDuration.textContent = video.duration_str || "";
    previewDuration.hidden = !video.duration_str;

    previewTitle.textContent = video.title || "Untitled video";

    previewByline.replaceChildren();
    previewByline.append(video.channel || "Unknown creator");
    if (video.views_str) {
      const sep = document.createElement("span");
      sep.className = "meta-sep";
      sep.textContent = "·";
      previewByline.append(" ", sep, " ", video.views_str);
    }

    qualityHint.textContent = `${video.qualities.length} ${
      video.qualities.length === 1 ? "option" : "options"
    }`;

    qualityGrid.replaceChildren();
    video.qualities.forEach((q) => {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "quality-btn";
      btn.dataset.qualityId = q.id;
      btn.setAttribute("aria-pressed", "false");

      const top = document.createElement("span");
      top.className = "q-top";

      const res = document.createElement("span");
      res.className = "q-res";
      res.textContent = q.label;

      const badge = document.createElement("span");
      badge.className = "q-badge";
      badge.textContent = q.fps ? `${q.fps}fps` : q.badge;

      top.append(res, badge);

      const sub = document.createElement("span");
      sub.className = "q-sub";
      const ext = (q.ext || "mp4").toUpperCase();
      const size = q.approx_bytes ? `~${formatBytes(q.approx_bytes)}` : "Size varies";
      sub.textContent = `${ext} · ${size}`;

      btn.append(top, sub);
      btn.addEventListener("click", () => {
        selectedQuality = q;
        updateSelectionUI();
      });

      qualityGrid.append(btn);
    });

    ffmpegNote.hidden = !video.hd_requires_ffmpeg;
    updateSelectionUI();

    previewDivider.hidden = false;
    previewSection.hidden = false;
  }

  async function handleFetch(e) {
    if (e) e.preventDefault();
    clearError();

    const url = urlInput.value.trim();
    if (!url) {
      showError("Please paste a YouTube video link first.");
      urlInput.focus();
      return;
    }

    setFetching(true);
    try {
      const resp = await fetch("/api/info", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ url }),
      });
      const data = await resp.json().catch(() => null);
      if (!resp.ok) {
        previewDivider.hidden = true;
        previewSection.hidden = true;
        showError(
          (data && data.error) || `Request failed (HTTP ${resp.status}).`
        );
        return;
      }
      if (!data) {
        previewDivider.hidden = true;
        previewSection.hidden = true;
        showError("Received an unexpected response from the server.");
        return;
      }
      renderPreview(data);
    } catch {
      previewDivider.hidden = true;
      previewSection.hidden = true;
      showError("Could not reach the local server. Make sure app.py is running.");
    } finally {
      setFetching(false);
    }
  }

  async function handlePaste() {
    clearError();
    if (!navigator.clipboard || !navigator.clipboard.readText) {
      urlInput.focus();
      showError("Clipboard access is unavailable in this browser. Press Ctrl+V / Cmd+V to paste.");
      return;
    }
    try {
      const text = (await navigator.clipboard.readText()).trim();
      if (text) {
        urlInput.value = text;
        handleFetch();
      } else {
        urlInput.focus();
      }
    } catch {
      urlInput.focus();
      showError("Clipboard permission was denied. Press Ctrl+V / Cmd+V to paste.");
    }
  }

  async function startDownload() {
    if (!currentVideo || !selectedQuality) return;
    clearError();

    downloadBtn.disabled = true;
    const prevText = downloadBtnLabel.textContent;
    downloadBtnLabel.textContent = "Starting…";

    try {
      const resp = await fetch("/api/download", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          url: currentVideo.url,
          height: selectedQuality.height,
          title: currentVideo.title,
          thumbnail: currentVideo.thumbnail,
        }),
      });
      const job = await resp.json().catch(() => null);
      if (!resp.ok) {
        showError((job && job.error) || `Could not start download (HTTP ${resp.status}).`);
        return;
      }
      if (job && job.id) {
        activeJobIds.add(job.id);
      }
      await refreshJobs();
      ensurePolling();
    } catch {
      showError("Failed to start download. Check that the local server is running.");
    } finally {
      downloadBtn.disabled = false;
      downloadBtnLabel.textContent = prevText;
    }
  }

  function createJobElement(job) {
    const li = document.createElement("li");
    li.className = "job-item";
    li.dataset.jobId = job.id;

    const thumb = document.createElement("img");
    thumb.className = "job-thumb";
    thumb.alt = "";
    thumb.src = job.thumbnail || "";
    if (!job.thumbnail) {
      thumb.style.visibility = "hidden";
    }

    const body = document.createElement("div");
    body.className = "job-body";

    const title = document.createElement("div");
    title.className = "job-title";
    title.textContent = job.title || "YouTube video";

    const meta = document.createElement("div");
    meta.className = "job-meta";

    const pill = document.createElement("span");
    pill.className = "job-pill";
    pill.textContent = job.quality_label || "Video";
    meta.append(pill);

    if (job.status === "completed") {
      const status = document.createElement("span");
      status.className = "job-status-ok";
      status.textContent = "Saved";
      meta.append(status);
      if (job.file_size) {
        meta.append(formatBytes(job.file_size));
      }
    } else if (job.status === "downloading") {
      const pct = `${Math.round(job.percent || 0)}%`;
      meta.append(pct);
      if (job.total_bytes) {
        meta.append(`${formatBytes(job.downloaded_bytes)} / ${formatBytes(job.total_bytes)}`);
      }
      const speed = formatSpeed(job.speed);
      if (speed) meta.append(speed);
      const eta = formatEta(job.eta);
      if (eta) meta.append(eta);
    } else if (job.status === "merging" || job.status === "finalizing") {
      const status = document.createElement("span");
      status.className = "job-status-warn";
      status.textContent = job.status === "merging" ? "Merging video & audio…" : "Finalizing…";
      meta.append(status);
    } else if (job.status === "queued") {
      meta.append("Preparing download…");
    } else if (job.status === "cancelled") {
      const status = document.createElement("span");
      status.className = "job-status-warn";
      status.textContent = "Cancelled";
      meta.append(status);
    } else if (job.status === "error") {
      const status = document.createElement("span");
      status.className = "job-status-err";
      status.textContent = job.error || "Download failed";
      meta.append(status);
    }

    body.append(title, meta);

    if (["queued", "downloading", "merging", "finalizing"].includes(job.status)) {
      const track = document.createElement("div");
      track.className = "progress-track";
      const fill = document.createElement("div");
      fill.className = "progress-fill";
      if (job.status === "queued" || job.status === "merging" || job.status === "finalizing") {
        fill.classList.add("progress-fill--indeterminate");
      } else {
        fill.style.width = `${Math.max(2, Math.min(100, job.percent || 0))}%`;
      }
      track.append(fill);
      body.append(track);
    }

    const actions = document.createElement("div");
    actions.className = "job-actions";

    if (job.status === "completed") {
      const link = document.createElement("a");
      link.className = "btn-download-link";
      link.href = `/api/file/${encodeURIComponent(job.id)}`;
      link.textContent = "Save MP4";
      link.setAttribute("download", job.filename || "");
      actions.append(link);
    } else if (job.status === "queued" || job.status === "downloading") {
      const cancelBtn = document.createElement("button");
      cancelBtn.type = "button";
      cancelBtn.className = "btn btn-ghost";
      cancelBtn.textContent = "Cancel";
      cancelBtn.addEventListener("click", async () => {
        cancelBtn.disabled = true;
        cancelBtn.textContent = "Stopping…";
        await fetch(`/api/jobs/${encodeURIComponent(job.id)}/cancel`, { method: "POST" });
        await refreshJobs();
      });
      actions.append(cancelBtn);
    }

    if (["completed", "error", "cancelled"].includes(job.status)) {
      const delBtn = document.createElement("button");
      delBtn.type = "button";
      delBtn.className = "icon-btn";
      delBtn.title = "Remove from list and delete file";
      delBtn.setAttribute("aria-label", `Remove ${job.title || "download"}`);
      delBtn.innerHTML =
        '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M3 6h18"/><path d="M8 6V4h8v2"/><path d="M19 6l-1 14H6L5 6"/></svg>';
      delBtn.addEventListener("click", async () => {
        await fetch(`/api/jobs/${encodeURIComponent(job.id)}`, { method: "DELETE" });
        await refreshJobs();
      });
      actions.append(delBtn);
    }

    li.append(thumb, body, actions);
    return li;
  }

  function renderJobs(list) {
    if (!list.length) {
      downloadsSection.hidden = true;
      jobsList.replaceChildren();
      downloadsCount.textContent = "0";
      return;
    }

    downloadsSection.hidden = false;
    downloadsCount.textContent = String(list.length);
    jobsList.replaceChildren(...list.map(createJobElement));
  }

  async function refreshJobs() {
    try {
      const resp = await fetch("/api/jobs");
      if (!resp.ok) return;
      const data = await resp.json();
      const list = Array.isArray(data.jobs) ? data.jobs : [];
      renderJobs(list);

      activeJobIds.clear();
      list.forEach((job) => {
        if (["queued", "downloading", "merging", "finalizing"].includes(job.status)) {
          activeJobIds.add(job.id);
        }
      });

      if (!activeJobIds.size && pollTimer) {
        clearInterval(pollTimer);
        pollTimer = null;
      }
    } catch {
      // Transient polling errors are ignored silently until next tick
    }
  }

  function ensurePolling() {
    if (pollTimer) return;
    pollTimer = setInterval(refreshJobs, 650);
  }

  fetchForm.addEventListener("submit", handleFetch);
  pasteBtn.addEventListener("click", handlePaste);
  downloadBtn.addEventListener("click", startDownload);

  refreshJobs().then(() => {
    if (activeJobIds.size) ensurePolling();
  });
})();
