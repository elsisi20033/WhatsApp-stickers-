"""Download TikTok videos and turn them into WhatsApp-ready stickers.

WhatsApp animated stickers are WebP files that must be 512x512, under 500 KB
and at most 10 seconds long. They cannot carry sound, so next to every sticker
we also export a square MP4 with the original audio and an MP3 of the same clip.
"""
from __future__ import annotations

import json
import shutil
import subprocess
import time
from pathlib import Path

import yt_dlp

STICKER_SIZE = 512
MAX_STICKER_BYTES = 500 * 1024
MAX_DURATION = 10.0
TRAY_SIZE = 96
# WhatsApp's own sticker maker (beta since Nov 2026) turns a gallery video into a
# "sound sticker" and keeps up to 5 s of its original audio. Sticker packs from
# other apps can't carry sound, so we hand the user a ready-made video for it.
SOUND_STICKER_MAX = 5.0
DOWNLOAD_ATTEMPTS = 3

# (fps, quality) pairs tried in order until the sticker fits under 500 KB.
ENCODE_STEPS = [(15, 75), (15, 60), (12, 50), (12, 40), (10, 35), (10, 25), (8, 20)]


class ConversionError(Exception):
    pass


def _run(cmd: list[str]) -> None:
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0:
        tail = proc.stderr.strip().splitlines()[-3:]
        raise ConversionError("ffmpeg فشل: " + " | ".join(tail))


def download(url: str, workdir: Path) -> tuple[Path, str]:
    """Download one TikTok video. Returns (file path, title)."""
    opts = {
        "format": "mp4/bestvideo*+bestaudio/best",
        "outtmpl": str(workdir / "source.%(ext)s"),
        "noplaylist": True,
        "quiet": True,
        "no_warnings": True,
        "merge_output_format": "mp4",
    }
    # TikTok blocks bursts of requests now and then (common with whole channels):
    # wait a little and try again before giving up.
    for attempt in range(DOWNLOAD_ATTEMPTS):
        try:
            with yt_dlp.YoutubeDL(opts) as ydl:
                info = ydl.extract_info(url, download=True)
            break
        except yt_dlp.utils.DownloadError as exc:
            if attempt == DOWNLOAD_ATTEMPTS - 1:
                raise ConversionError("مقدرناش ننزّل الفيديو. اتأكد إن اللينك صحيح والفيديو عام.") from exc
            for leftover in workdir.glob("source.*"):
                leftover.unlink(missing_ok=True)
            time.sleep(4 * (attempt + 1))
    files = sorted(workdir.glob("source.*"))
    if not files:
        raise ConversionError("الفيديو اتنزّل بس الملف مش موجود.")
    title = (info or {}).get("title") or (info or {}).get("description") or "TikTok"
    return files[0], title[:80]


def list_channel(url: str, limit: int) -> list[str]:
    """Links of a TikTok account's latest videos (newest first), up to `limit`.

    Photo slideshows are skipped: they have no video to turn into a sticker.
    """
    opts = {
        "extract_flat": "in_playlist",
        "playlistend": limit,
        "quiet": True,
        "no_warnings": True,
        "skip_download": True,
    }
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(url, download=False)
    except yt_dlp.utils.DownloadError as exc:
        raise ConversionError("مقدرناش نجيب فيديوهات القناة. اتأكد إن الاسم صحيح والحساب عام.") from exc
    urls = []
    for entry in (info or {}).get("entries") or []:
        link = (entry or {}).get("url") or (entry or {}).get("webpage_url") or ""
        if "/video/" in link and link not in urls:
            urls.append(link)
    if not urls:
        raise ConversionError("القناة دي مفيهاش فيديوهات عامة.")
    return urls[:limit]


def probe(src: Path) -> tuple[float, bool]:
    """Return (duration in seconds, has_audio)."""
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration:stream=codec_type",
         "-of", "json", str(src)],
        capture_output=True, text=True,
    )
    data = json.loads(out.stdout or "{}")
    duration = float(data.get("format", {}).get("duration") or 0)
    has_audio = any(s.get("codec_type") == "audio" for s in data.get("streams", []))
    return duration, has_audio


def _frame_filter(mode: str, fps: int | None, transparent: bool) -> str:
    s = STICKER_SIZE
    if mode == "fill":
        geo = f"scale={s}:{s}:force_original_aspect_ratio=increase,crop={s}:{s}"
    else:
        pad = "0x00000000" if transparent else "white"
        geo = (f"scale={s}:{s}:force_original_aspect_ratio=decrease,"
               f"pad={s}:{s}:(ow-iw)/2:(oh-ih)/2:color={pad}")
    parts = []
    if fps:
        parts.append(f"fps={fps}")
    parts.append(geo)
    parts.append("format=yuva420p" if transparent else "format=yuv420p")
    return ",".join(parts)


def make_sticker(src: Path, out: Path, start: float, duration: float, mode: str) -> dict:
    """Encode an animated WebP sticker that fits WhatsApp's limits."""
    duration = min(duration, MAX_DURATION)
    dur = duration
    while dur >= 1.0:
        step = 0
        while step < len(ENCODE_STEPS):
            fps, quality = ENCODE_STEPS[step]
            _run([
                "ffmpeg", "-y", "-v", "error", "-ss", f"{start:.2f}", "-t", f"{dur:.2f}",
                "-i", str(src), "-vf", _frame_filter(mode, fps, transparent=True),
                "-c:v", "libwebp_anim", "-lossless", "0", "-q:v", str(quality),
                "-compression_level", "4", "-loop", "0", "-an", str(out),
            ])
            size = out.stat().st_size
            if size <= MAX_STICKER_BYTES:
                return {"bytes": size, "fps": fps, "quality": quality, "duration": round(dur, 2)}
            # far over the limit: skip the gentler settings instead of trying each one
            step += 3 if size > 2 * MAX_STICKER_BYTES else 2 if size > 1.4 * MAX_STICKER_BYTES else 1
        dur = round(dur * 0.7, 2)  # still too big: shorten the clip and retry
    raise ConversionError("الفيديو تفاصيله كتير ومقدرناش نخلّي الملصق أقل من 500 كيلوبايت.")


def make_video(src: Path, out: Path, start: float, duration: float, mode: str, has_audio: bool) -> None:
    """Square 512x512 MP4 with the original sound (the 'sticker with sound')."""
    cmd = ["ffmpeg", "-y", "-v", "error", "-ss", f"{start:.2f}", "-t", f"{duration:.2f}",
           "-i", str(src), "-vf", _frame_filter(mode, None, transparent=False),
           "-c:v", "libx264", "-preset", "veryfast", "-crf", "26", "-pix_fmt", "yuv420p",
           "-movflags", "+faststart"]
    cmd += ["-c:a", "aac", "-b:a", "128k"] if has_audio else ["-an"]
    _run(cmd + [str(out)])


def make_sound_sticker(src: Path, out: Path, start: float, duration: float, mode: str) -> float:
    """Small square MP4 (H.264 + AAC, <= 5 s) to pick in WhatsApp's "Create sticker" editor.

    Transparent "fit" padding can't survive H.264, so it is padded white like the video.
    Returns the clip length.
    """
    dur = min(duration, SOUND_STICKER_MAX)
    _run(["ffmpeg", "-y", "-v", "error", "-ss", f"{start:.2f}", "-t", f"{dur:.2f}",
          "-i", str(src), "-vf", _frame_filter(mode, 15, transparent=False),
          "-c:v", "libx264", "-preset", "veryfast", "-crf", "30", "-pix_fmt", "yuv420p",
          "-c:a", "aac", "-b:a", "96k", "-ac", "2", "-movflags", "+faststart", str(out)])
    return round(dur, 2)


def make_audio(src: Path, out: Path, start: float, duration: float) -> None:
    _run(["ffmpeg", "-y", "-v", "error", "-ss", f"{start:.2f}", "-t", f"{duration:.2f}",
          "-i", str(src), "-vn", "-c:a", "libmp3lame", "-b:a", "128k", str(out)])


def make_tray(src: Path, out: Path, at: float) -> None:
    """96x96 PNG used as the pack icon (WhatsApp requires one per pack)."""
    _run(["ffmpeg", "-y", "-v", "error", "-ss", f"{at:.2f}", "-i", str(src), "-frames:v", "1",
          "-vf", f"scale={TRAY_SIZE}:{TRAY_SIZE}:force_original_aspect_ratio=increase,"
                 f"crop={TRAY_SIZE}:{TRAY_SIZE}", str(out)])


def convert(url: str, workdir: Path, index: int, start: float, duration: float, mode: str) -> dict:
    """Full pipeline for one link. Returns file names (relative to workdir) and metadata."""
    tmp = workdir / f"tmp_{index}"
    tmp.mkdir(parents=True, exist_ok=True)
    try:
        src, title = download(url, tmp)
        return convert_file(src, workdir, index, start, duration, mode, title)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def convert_file(src: Path, workdir: Path, index: int, start: float, duration: float,
                 mode: str, title: str = "") -> dict:
    length, has_audio = probe(src)
    if length and start >= length:
        start = 0.0
    if length:
        duration = min(duration, max(length - start, 0.5))
    duration = min(duration, MAX_DURATION)

    name = f"sticker_{index:02d}"
    sticker = workdir / f"{name}.webp"
    info = make_sticker(src, sticker, start, duration, mode)
    clip_len = info["duration"]

    video = workdir / f"{name}.mp4"
    make_video(src, video, start, clip_len, mode, has_audio)

    audio_name = sound_name = None
    if has_audio:
        make_audio(src, workdir / f"{name}.mp3", start, clip_len)
        audio_name = f"{name}.mp3"
        sound_name = f"{name}_sound.mp4"
        make_sound_sticker(src, workdir / sound_name, start, clip_len, mode)

    if index == 1 or not (workdir / "tray.png").exists():
        make_tray(src, workdir / "tray.png", start + min(0.5, clip_len / 2))

    return {
        "title": title,
        "sticker": sticker.name,
        "video": video.name,
        "audio": audio_name,
        "sound_sticker": sound_name,
        "sticker_kb": round(info["bytes"] / 1024),
        "duration": clip_len,
        "fps": info["fps"],
    }
