"""Ühised meedia-abifunktsioonid: videofailide tuvastus, `.et.srt` tee, ffmpeg-heli."""
from __future__ import annotations

import re
import subprocess
from pathlib import Path

VIDEO_EXT = {".mkv", ".mp4", ".avi", ".m4v", ".mov", ".wmv", ".ts"}


def is_video(path: Path) -> bool:
    """Laiend on videolaiend (tõstutundetu); faili olemasolu ei kontrolli."""
    return path.suffix.lower() in VIDEO_EXT


def is_sample(path: Path) -> bool:
    return "sample" in path.stem.lower()


def parse_title(video: Path) -> tuple[str, str | None]:
    """Movie title and year (or None) from a video path.

    The parent folder name is used only when it contains "(YYYY)" (Plex layout), otherwise the
    file stem. Leading "[tag] -" prefixes are dropped, the title is cut at the year and, when it
    has " - " parts (e.g. "Performer - Scene"), only the last part is kept."""
    name = video.parent.name if re.search(r"\(\d{4}\)", video.parent.name) else video.stem
    year_m = re.search(r"\b(19|20)\d{2}\b", name)
    year = year_m.group(0) if year_m else None
    name = re.sub(r"^\s*(\[[^\]]*\]\s*[-–]?\s*)+", "", name)
    if m := re.search(r"\b(19|20)\d{2}\b", name):
        if m.start() > 0:  # a title that is only a year (e.g. "2012") stays as is
            name = name[:m.start()]
    name = re.sub(r"[._]", " ", name)
    name = re.sub(r"[\s(\[-]+$", "", name)
    title = re.split(r"\s+[-–]\s+", name)[-1].strip()
    return title, year


def et_srt_path(video: Path) -> Path:
    return video.with_name(video.stem + ".et.srt")


def audio_f32le_cmd(video: Path) -> list[str]:
    """ffmpeg-käsk: mono 16 kHz f32le PCM stdout'i (Whisperi ja VAD sisend)."""
    return ["ffmpeg", "-v", "error", "-i", str(video), "-vn", "-ac", "1", "-ar", "16000", "-f", "f32le", "-"]


def extract_audio_pcm(video: Path) -> bytes:
    """Tagastab video heli toorbaitidena; ffmpeg'i veaga tõstab CalledProcessError."""
    return subprocess.run(audio_f32le_cmd(video), capture_output=True, check=True).stdout
