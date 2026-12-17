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


_LABEL_RE = re.compile(r"^(\s*-?\s*)[A-Z][A-Z0-9 .'&-]*[A-Z0-9](?:\s*\([^)\n]*\))?:[ \t]*")  # WAAD: / HAMZA (chuckling):


_NOT_LABEL = frozenset(
    "OK OKAY NO YES NOTE I SAID SO BUT WAIT STOP NOW HEY WELL OH PLEASE SORRY THANKS RIGHT FINE "
    "WARNING SIGN TIME DATE PS NB IF WHAT WHY HOW WHO WHEN WHERE YOU WE HE SHE IT THEY NOT DONT".split())


def _drop_label(m: re.Match) -> str:
    label = re.sub(r"\s*\(.*", "", m.group(0)[len(m.group(1)):]).rstrip(": \t")
    if any(w in _NOT_LABEL for w in label.replace("'", "").split()):
        return m.group(0)  # tavaline inglise sõna ("OK:", "I SAID:"), mitte kõneleja nimi
    return m.group(1)


def strip_speaker_labels(subs: list[srt.Subtitle]) -> list[srt.Subtitle]:
    """Eemaldab SDH-i kõnelejasildid ridade algusest; tühjaks jäänud read ja repliigid kustutatakse."""
    out = []
    for s in subs:
        lines = [_LABEL_RE.sub(_drop_label, line) for line in s.content.splitlines()]
        lines = [line for line in lines if line.strip("- ♪ \t")]
        if lines:
            out.append(srt.Subtitle(s.index, s.start, s.end, "\n".join(lines)))
    return out


def merge_hardsub(base: list[srt.Subtitle], ocr: list[srt.Subtitle], min_share: float = 0.5) -> list[srt.Subtitle]:
    """Liidab OCR-repliigid (eelistatud) ja SRT-repliigid ajatelje alusel.

    SRT-repliik jääb ära, kui OCR-repliik katab vähemalt `min_share` selle kestusest või kattub temaga
    ja tekst on sarnane (duplikaat). Muidu jääb SRT-repliik alles."""
    from hardsub_ocr import similar

    kept = []
    for b in base:
        dur = (b.end - b.start).total_seconds() or 1e-6
        drop = False
        for o in ocr:
            ov = (min(b.end, o.end) - max(b.start, o.start)).total_seconds()
            if ov <= 0:
                continue
            if ov / dur >= min_share or similar(clean(b.content), clean(o.content)):
                drop = True
                break
        if not drop:
            kept.append(b)
    merged = sorted([*ocr, *kept], key=lambda s: (s.start, s.end))
    return [srt.Subtitle(i, s.start, s.end, s.content) for i, s in enumerate(merged, 1)]
