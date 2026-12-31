import re
import shutil
from functools import lru_cache
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlparse

import yt_dlp

from .http_json import HttpError, request_json


@lru_cache(maxsize=1)
def _find_ffmpeg_dir() -> str | None:
    """Locate the directory that contains ffmpeg.exe so yt-dlp can postprocess.

    Tries PATH first, then common Windows install locations (WinGet, Program Files)."""
    exe = shutil.which("ffmpeg")
    if exe:
        return str(Path(exe).parent)

    candidates: list[Path] = []
    winget = Path.home() / "AppData" / "Local" / "Microsoft" / "WinGet" / "Packages"
    if winget.exists():
        candidates.extend(winget.glob("*FFmpeg*/ffmpeg-*-full_build/bin/ffmpeg.exe"))
        candidates.extend(winget.glob("*ffmpeg*/**/bin/ffmpeg.exe"))

    candidates.extend(
        [
            Path("C:/ffmpeg/bin/ffmpeg.exe"),
            Path("C:/Program Files/ffmpeg/bin/ffmpeg.exe"),
            Path("C:/Program Files (x86)/ffmpeg/bin/ffmpeg.exe"),
        ]
    )

    for c in candidates:
        if c.exists():
            return str(c.parent)
    return None


def download_audio(url: str, output_dir: str | Path) -> Path:
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    ydl_opts = {
        "format": "bestaudio/best",
        "outtmpl": str(output_dir / "%(id)s.%(ext)s"),
        "postprocessors": [
            {
                "key": "FFmpegExtractAudio",
                "preferredcodec": "mp3",
                "preferredquality": "192",
            }
        ],
        "quiet": False,
        "no_warnings": False,
        "noplaylist": True,
    }

    ffmpeg_dir = _find_ffmpeg_dir()
    if ffmpeg_dir:
        ydl_opts["ffmpeg_location"] = ffmpeg_dir

    with yt_dlp.YoutubeDL(ydl_opts) as ydl:
        info = ydl.extract_info(url, download=True)
        base = Path(ydl.prepare_filename(info))

    audio_path = base.with_suffix(".mp3")
    if not audio_path.exists():
        raise FileNotFoundError(f"Expected audio file not found: {audio_path}")

    return audio_path


def get_video_metadata(url: str) -> dict:
    ydl_opts = {"quiet": True, "no_warnings": True, "skip_download": True, "noplaylist": True}
    with yt_dlp.YoutubeDL(ydl_opts) as ydl:
        info = ydl.extract_info(url, download=False)
    return {
        "id": info.get("id"),
        "title": info.get("title"),
        "uploader": info.get("uploader"),
        "channel": info.get("channel"),
        "upload_date": info.get("upload_date"),
        "duration": info.get("duration"),
        "webpage_url": info.get("webpage_url"),
        "description": info.get("description"),
        "tags": info.get("tags") or [],
    }


# ------------------------------------------------------------------ free path (Gemini)

_YT_ID = re.compile(r"[A-Za-z0-9_-]{11}")
MAX_VIDEO_BYTES = 200 * 1024 * 1024


def youtube_id(url: str) -> str | None:
    """Video id of any YouTube link (watch, shorts, live, embed, youtu.be), or None."""
    p = urlparse(url if "://" in url else f"https://{url}")
    host = (p.hostname or "").lower().removeprefix("www.").removeprefix("m.").removeprefix("music.")
    partes = [x for x in p.path.split("/") if x]
    candidato = ""
    if host == "youtu.be":
        candidato = partes[0] if partes else ""
    elif host in ("youtube.com", "youtube-nocookie.com"):
        if partes[:1] == ["watch"]:
            candidato = (parse_qs(p.query).get("v") or [""])[0]
        elif len(partes) > 1 and partes[0] in ("shorts", "live", "embed", "v"):
            candidato = partes[1]
    return candidato if _YT_ID.fullmatch(candidato) else None


def metadata_youtube(video_id: str) -> dict:
    """Title and channel from YouTube's public oEmbed, with no download and no key.

    Raises ValueError when the video does not exist or is not public."""
    url = f"https://www.youtube.com/watch?v={video_id}"
    try:
        r = request_json(f"https://www.youtube.com/oembed?{urlencode({'url': url, 'format': 'json'})}", timeout=15)
    except HttpError as e:
        if e.status in (400, 401, 403, 404):
            raise ValueError("El video no existe o no es público.") from e
        r = {}
    except (OSError, ValueError):
        r = {}
    return {
        "id": video_id,
        "title": r.get("title") or "Video de YouTube",
        "channel": r.get("author_name"),
        "uploader": r.get("author_name"),
        "upload_date": None,
        "duration": None,
        "webpage_url": url,
        "description": None,
        "tags": [],
    }


def download_video(url: str, output_dir: str | Path) -> tuple[Path, str]:
    """Download a small video file (TikTok, Instagram, X...) as (path, mime type).

    Asks for formats that already carry sound, so ffmpeg is not needed."""
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    opts = {
        "format": "b[ext=mp4][height<=720]/b[ext=mp4]/b[height<=720]/b",
        "outtmpl": str(output_dir / "%(id)s.%(ext)s"),
        "max_filesize": MAX_VIDEO_BYTES,
        "quiet": True,
        "no_warnings": True,
        "noplaylist": True,
    }
    with yt_dlp.YoutubeDL(opts) as ydl:
        ruta = Path(ydl.prepare_filename(ydl.extract_info(url, download=True)))
    if not ruta.exists():
        raise ValueError("El video pesa demasiado o no se pudo descargar.")
    return ruta, {".mp4": "video/mp4", ".webm": "video/webm", ".mov": "video/quicktime"}.get(ruta.suffix, "video/mp4")
