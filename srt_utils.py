"""SRT lugemine, kirjutamine ja teksti puhastus."""
from __future__ import annotations

import re
from pathlib import Path

import srt

import adclean

MAX_LINE = 42

_TAG_RE = re.compile(r"</?(?:i|b|u|font)[^>]*>|\{\\[^}]*\}", re.IGNORECASE)


def decode(raw: bytes) -> str:
    for enc in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("latin-1")


def read_srt(path: Path) -> list[srt.Subtitle]:
    subs = list(srt.parse(decode(path.read_bytes()), ignore_errors=True))
    for i, s in enumerate(subs, start=1):
        s.index = i
    return [s for s in subs if s.content.strip()]


def write_srt(path: Path, subs: list[srt.Subtitle]) -> None:
    path.write_text(srt.compose(adclean.strip_ad_cues(subs), reindex=True), encoding="utf-8")


_SOUND_RE = re.compile(r"\[[^\]]*\]|\([A-Z][A-Z0-9 ,.'!?-]*\)")  # [MUSIC PLAYING], (GASPS)
_SPEAKER_RE = re.compile(r"^(-?\s*)[A-Z][A-Z0-9 .'&-]*[A-Z0-9]:\s*")  # JOHN: / - MR. SMITH:


def clean(text: str) -> str:
    """Eemaldab vormindustagid ja SDH-märgendid ning liidab read üheks lauseks tõlkimiseks."""
    text = _SOUND_RE.sub("", _TAG_RE.sub("", text))
    lines = [_SPEAKER_RE.sub(r"\1", line).strip() for line in text.splitlines()]
    lines = [line for line in lines if line.strip("- ♪")]
    if len(lines) == 1:
        lines[0] = lines[0].lstrip("- ")  # dialoogi teine pool oli ainult helikirjeldus
    return re.sub(r"\s+", " ", " ".join(lines)).strip()


_DASH_RE = re.compile(r"^[-–—]\s*")


def _balanced_split(text: str) -> str:
    """Jagab teksti kaheks tasakaalus reaks (üks rida, kui pole tühikuid)."""
    spaces = [i for i, c in enumerate(text) if c == " "]
    if not spaces:
        return text
    mid = len(text) / 2
    cut = min(spaces, key=lambda i: abs(i - mid))
    return f"{text[:cut]}\n{text[cut + 1:]}"


def wrap(text: str, width: int = MAX_LINE) -> str:
    """Murrab teksti alati kuni kaheks reaks; kaks kõnelejat (kriipsud) jäävad eraldi ridadele.

    Kaks olemasolevat rida, mis mahuvad `width` sisse, jäävad muutmata. Üle kahe rea puhul
    valitakse tasakaalukaim murdekoht algsete reapiiride seast; sõnapõhine jagamine alles
    siis, kui algseid piire pole. Kui tekst ei mahu kahele reale laiusega `width`, jäävad
    read pikemaks (3 rida ei tehta kunagi)."""
    lines = [l.strip() for l in text.splitlines() if l.strip()]
    # Kaks kõnelejat: mõlemal real kriips
    if len(lines) == 2 and all(_DASH_RE.match(l) for l in lines):
        return "\n".join(lines)
    if len(lines) == 2 and all(len(l) <= width for l in lines):
        return "\n".join(lines)
    text = re.sub(r"\s+", " ", " ".join(lines))
    # Dialoog ühel real: "- Tere. - Tšau." -> kaks rida
    m = re.match(r"^([-–—]\s*.+?[.?!…\"”])\s+([-–—]\s*.+)$", text)
    if m:
        return f"{m.group(1)}\n{m.group(2)}"
    if len(text) <= width:
        return text
    if len(lines) > 2:
        cuts = []
        for k in range(1, len(lines)):
            left, right = " ".join(lines[:k]), " ".join(lines[k:])
            cuts.append((abs(len(left) - len(right)), left, right))
        _, left, right = min(cuts, key=lambda c: c[0])
        return f"{left}\n{right}"
    return _balanced_split(text)
