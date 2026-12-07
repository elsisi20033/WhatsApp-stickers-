"""Web app: paste TikTok links, get WhatsApp stickers (plus their sound)."""
from __future__ import annotations

import io
import os
import re
import shutil
import threading
import time
import uuid
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import urlparse

from flask import Flask, abort, jsonify, render_template, request, send_file, send_from_directory

import converter

BASE_DIR = Path(__file__).resolve().parent
JOBS_DIR = Path(os.environ.get("JOBS_DIR", BASE_DIR / "data" / "jobs"))
JOBS_DIR.mkdir(parents=True, exist_ok=True)

MAX_LINKS = 30          # links pasted by hand
PACK_SIZE = 30          # WhatsApp packs hold up to 30 stickers
CHANNEL_MAX = 150       # videos taken from one channel; split into packs of PACK_SIZE
JOB_TTL_SECONDS = 2 * 60 * 60
ALLOWED_HOSTS = ("tiktok.com",)

app = Flask(__name__)
executor = ThreadPoolExecutor(max_workers=int(os.environ.get("WORKERS", "2")))
jobs: dict[str, dict] = {}
lock = threading.Lock()


def is_tiktok(url: str) -> bool:
    try:
        parsed = urlparse(url)
    except ValueError:
        return False
    host = (parsed.hostname or "").lower()
    return parsed.scheme in ("http", "https") and any(
        host == h or host.endswith("." + h) for h in ALLOWED_HOSTS
    )


CHANNEL_RE = re.compile(
    r"^(?:https?://(?:www\.|m\.)?tiktok\.com/)?@([\w.\-]+)/?(?:[?#].*)?$", re.IGNORECASE)


def channel_url(text: str) -> str | None:
    """Normalise "@name", "name" or a profile link to https://www.tiktok.com/@name."""
    text = text.strip()
    if re.fullmatch(r"[\w.\-]+", text):
        text = "@" + text
    match = CHANNEL_RE.match(text)
    return f"https://www.tiktok.com/@{match.group(1)}" if match else None


def cleanup_old_jobs() -> None:
    now = time.time()
    with lock:
        for job_id in [j for j, d in jobs.items() if now - d["created"] > JOB_TTL_SECONDS]:
            jobs.pop(job_id, None)
            shutil.rmtree(JOBS_DIR / job_id, ignore_errors=True)


def run_item(job_id: str, item: dict, opts: dict) -> None:
    workdir = JOBS_DIR / job_id
    item["status"] = "working"
    try:
        result = converter.convert(item["url"], workdir, item["index"],
                                   opts["start"], opts["duration"], opts["mode"])
        item.update(result, status="done")
    except converter.ConversionError as exc:
        item.update(status="error", error=str(exc))
    except Exception:  # noqa: BLE001 - report any failure to the user, keep the job alive
        app.logger.exception("conversion failed")
        item.update(status="error", error="حصلت مشكلة غير متوقعة أثناء التحويل.")


@app.get("/")
def index():
    return render_template("index.html")


def expand_channel(job: dict, url: str, limit: int, opts: dict) -> None:
    """Background step for channel jobs: list the videos, then queue them."""
    try:
        urls = converter.list_channel(url, limit)
    except converter.ConversionError as exc:
        job.update(error=str(exc), expanding=False)
        return
    except Exception:  # noqa: BLE001
        app.logger.exception("channel listing failed")
        job.update(error="حصلت مشكلة وإحنا بنجيب فيديوهات القناة.", expanding=False)
        return
    items = [{"index": i, "url": u, "status": "queued"} for i, u in enumerate(urls, 1)]
    job["items"] = items
    job["expanding"] = False
    for item in items:
        executor.submit(run_item, job["id"], item, opts)


@app.post("/api/jobs")
def create_job():
    cleanup_old_jobs()
    data = request.get_json(silent=True) or {}
    channel = None
    urls: list[str] = []
    if data.get("channel"):
        channel = channel_url(str(data["channel"]))
        if not channel:
            return jsonify(error="ده مش لينك قناة تيك توك. اكتبه كده: tiktok.com/@name أو ‎@name"), 400
        try:
            limit = min(CHANNEL_MAX, max(1, int(data.get("limit", PACK_SIZE))))
        except (TypeError, ValueError):
            return jsonify(error="عدد الفيديوهات لازم يكون رقم."), 400
    else:
        raw = data.get("urls", "")
        urls = [u for u in re.split(r"\s+", raw if isinstance(raw, str) else " ".join(raw)) if u]
        urls = list(dict.fromkeys(urls))  # drop duplicates, keep order
        if not urls:
            return jsonify(error="حط لينك فيديو واحد على الأقل من تيك توك."), 400
        bad = [u for u in urls if not is_tiktok(u)]
        if bad:
            return jsonify(error="اللينكات دي مش من تيك توك: " + "، ".join(bad[:3])), 400
        # a profile link here would make yt-dlp download the whole account as one "video"
        profiles = [u for u in urls if CHANNEL_RE.match(u)]
        if profiles:
            return jsonify(error="ده لينك قناة مش فيديو: " + profiles[0]
                           + " — اختار «قناة كاملة» فوق."), 400
        if len(urls) > MAX_LINKS:
            return jsonify(error=f"أقصى عدد {MAX_LINKS} لينك في المرة."), 400

    try:
        start = max(0.0, float(data.get("start", 0)))
        duration = min(converter.MAX_DURATION, max(1.0, float(data.get("duration", 6))))
    except (TypeError, ValueError):
        return jsonify(error="البداية والمدة لازم يكونوا أرقام."), 400
    mode = "fit" if data.get("mode") == "fit" else "fill"
    opts = {"start": start, "duration": duration, "mode": mode}

    job_id = uuid.uuid4().hex[:12]
    (JOBS_DIR / job_id).mkdir(parents=True)
    default_pack = "@" + channel.rsplit("@", 1)[1] if channel else "ملصقاتي"
    job = {
        "id": job_id,
        "created": time.time(),
        "pack": (str(data.get("pack") or default_pack).strip())[:120],
        "author": (str(data.get("author") or "TikTok").strip())[:128],
        "channel": channel,
        "expanding": bool(channel),
        "error": None,
        "items": [{"index": i, "url": u, "status": "queued"} for i, u in enumerate(urls, 1)],
    }
    with lock:
        jobs[job_id] = job
    if channel:
        threading.Thread(target=expand_channel, args=(job, channel, limit, opts), daemon=True).start()
    for item in job["items"]:
        executor.submit(run_item, job_id, item, opts)
    return jsonify(public(job)), 201


def public(job: dict) -> dict:
    done_count = len(done_items(job))
    return {
        "id": job["id"],
        "pack": job["pack"],
        "author": job["author"],
        "channel": job["channel"],
        "expanding": job["expanding"],
        "error": job["error"],
        "items": job["items"],
        "packs": -(-done_count // PACK_SIZE),  # ceil
        "done": not job["expanding"] and all(i["status"] in ("done", "error") for i in job["items"]),
    }


def get_job(job_id: str) -> dict:
    job = jobs.get(job_id)
    if not job:
        abort(404)
    return job


@app.get("/api/jobs/<job_id>")
def job_status(job_id: str):
    return jsonify(public(get_job(job_id)))


@app.get("/files/<job_id>/<path:name>")
def job_file(job_id: str, name: str):
    get_job(job_id)
    return send_from_directory(JOBS_DIR / job_id, name,
                               as_attachment=request.args.get("dl") == "1")


def done_items(job: dict) -> list[dict]:
    return [i for i in job["items"] if i["status"] == "done"]


@app.get("/api/jobs/<job_id>/pack.wastickers")
def pack_file(job_id: str):
    """Sticker pack in the .wastickers format read by sticker-maker apps.

    More than PACK_SIZE stickers are split into packs: ?part=1, ?part=2, ...
    """
    job = get_job(job_id)
    all_items = done_items(job)
    parts = -(-len(all_items) // PACK_SIZE)
    part = request.args.get("part", 1, type=int)
    if not all_items or not 1 <= part <= parts:
        abort(404)
    items = all_items[(part - 1) * PACK_SIZE: part * PACK_SIZE]
    title = job["pack"] if parts == 1 else f"{job['pack']} {part}"
    workdir = JOBS_DIR / job_id
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("title.txt", title)
        zf.writestr("author.txt", job["author"])
        if (workdir / "tray.png").exists():
            zf.write(workdir / "tray.png", "tray.png")
        for it in items:
            zf.write(workdir / it["sticker"], it["sticker"])
    buf.seek(0)
    return send_file(buf, mimetype="application/octet-stream", as_attachment=True,
                     download_name=f"{safe_name(title)}.wastickers")


@app.get("/api/jobs/<job_id>/all.zip")
def all_zip(job_id: str):
    """Everything: stickers, videos with sound and MP3s."""
    job = get_job(job_id)
    items = done_items(job)
    if not items:
        abort(404)
    workdir = JOBS_DIR / job_id
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for it in items:
            zf.write(workdir / it["sticker"], f"stickers/{it['sticker']}")
            zf.write(workdir / it["video"], f"videos_with_sound/{it['video']}")
            if it.get("audio"):
                zf.write(workdir / it["audio"], f"sounds/{it['audio']}")
            if it.get("sound_sticker"):
                zf.write(workdir / it["sound_sticker"], f"sound_stickers/{it['sound_sticker']}")
    buf.seek(0)
    return send_file(buf, mimetype="application/zip", as_attachment=True,
                     download_name=f"{safe_name(job['pack'])}.zip")


def safe_name(name: str) -> str:
    return re.sub(r"[^\w\-]+", "_", name, flags=re.UNICODE).strip("_") or "stickers"


@app.get("/health")
def health():
    return "ok"


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", "8000")), debug=False)
