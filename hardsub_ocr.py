"""Pilti sisse põletatud (hardcoded) ingliskeelsete subtiitrite lugemine: ffmpeg -> alumine riba -> Tesseract OCR -> SRT."""
from __future__ import annotations

import os
import re
import subprocess
import tempfile
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from difflib import SequenceMatcher
from pathlib import Path

import numpy as np
import srt
from PIL import Image

BAND_FRAC = 0.22          # alumine osa kaadri kõrgusest, kus subtiiter asub (must letterbox jääb sisse)
TEXT_THRESHOLD = 190      # heledus (0-255), millest alates piksel loetakse tekstiks
MIN_BRIGHT_FRAC = 0.002   # riba heledate pikslite miinimum, et seal üldse teksti võiks olla
MAX_BRIGHT_FRAC = 0.30    # üle selle on riba heledat tausta täis, mitte teksti
OCR_PAD = 20              # valge äärejoon OCR-pildi ümber (Tesseract vajab seda)
DETECT_FRAMES = 30
DETECT_SKIP = 0.05        # esimene ja viimane 5 % jäetakse vahele (tiitrid, logod)
DETECT_MIN_SHARE = 0.20   # nii suures osas proovikaadritest peab olema usutav tekst
DETECT_SCALE = 2
EXTRACT_FPS = 4
CHANGE_FRAC = 0.0008      # binariseeritud riba pikslite osa, mis peab muutuma, et kaader loetaks uueks
SIMILAR_RATIO = 0.85
MIN_CUE_SECONDS = 0.4
MERGE_GAP_SECONDS = 0.5   # sama teksti kahe lõigu vahe (nt OCR-i vahelejäänud kaader), mille üle liidetakse

_WORD_RE = re.compile(r"[A-Za-z]{2,}")
_ANY_WORD_RE = re.compile(r"[A-Za-z]+")
# Lühikesed (<= 3 tähte) tavalised inglise sõnad: need ei ole OCR-i müra
_SHORT_WORDS = frozenset(
    "a an as at be by do go he hi if in is it me my no of oh ok on or so to up us we yes you the and but for "
    "not are was who why how she his her our out can did get got had has him its let may now off one see two "
    "way yet all any too say new who you's don".split()
)
_JUNK_PREFIX_RE = re.compile(r"^([a-z]{1,3}|[|l]) (?=[A-Z])")
_I_PREFIX_RE = re.compile(r"^I (?=(?:Is|Yes|No|The|What|Why|How|You|We|He|She|It|They|This|That|There|And|But|So)\b)")
# Lühikesed päris vastused, mida tavaline "hea sõna" reegel ei päästa ("Okay.", "Thanks.", "Brothers!")
_PHRASE_WORDS = frozenset("okay thanks thank sorry please sure right fine well hello hey bye brothers sister brother "
                          "welcome good great wow what really maybe exactly".split())
_SHORT_PHRASE_RE = re.compile(r"^[A-Z][A-Za-z']*(?: [A-Za-z']+){0,2}[.!?]$")
MIN_GOOD_RATIO = 0.4      # usutavate sõnade (pikad või tavalised lühisõnad) osa, mille all tekst on müra


def _clean_line(line: str) -> str:
    """Viskab rea servadelt OCR-i müra: üksikud kirjavahemärgid ja üksikud tähed (v.a. a, I)."""
    toks = line.split()
    ok = lambda t: t == "-" or (bool(re.search(r"[A-Za-z0-9]", t)) and (len(t) > 1 or t in {"a", "A", "I"} or t.isdigit()))
    while toks and not ok(toks[0]):
        toks.pop(0)
    while toks and not ok(toks[-1]):
        toks.pop()
    if len(toks) >= 3 and sum(1 for t in toks if len(t) == 1 and t not in {"a", "A", "I"} or not re.search(r"[A-Za-z0-9]", t)) / len(toks) >= 0.25:
        return ""  # liiga palju üksikuid märke: pole tavaline tekst
    line = " ".join(toks)
    flat = re.sub(r"\s", "", line)
    letters = sum(c.isalpha() for c in flat)
    return line if letters >= 2 and letters / max(len(flat), 1) >= 0.7 else ""


def _strip_prefix(line: str) -> str:
    """Viskab rea algusest müra-katke enne suurtähega sõna ("wr You feel" -> "You feel", "I Yes." -> "Yes.")."""
    line = _I_PREFIX_RE.sub("", line)
    if not line.startswith("a "):  # "a Gazan ..." on päris tekst
        line = _JUNK_PREFIX_RE.sub("", line)
    return line


def _clean(text: str) -> str:
    text = text.replace("|", "I")
    lines = [c for c in (_clean_line(ln.strip()) for ln in text.splitlines()) if c]
    if len(lines) > 1 and any(_short_phrase(ln) for ln in lines):
        lines = [ln for ln in lines if not _text_junk(ln) or _short_phrase(ln)]  # müra-rida välja, päris lühivastus alles
    if lines:
        lines[0] = _strip_prefix(lines[0])
    return "\n".join(c for c in lines if c)


def is_junk(text: str) -> bool:
    """Tõene, kui tekst ei näe välja nagu inglise subtiiter (liiga vähe tähti või sõnu).

    Mitmerealisest tekstist päästab päris lause (>= 2 usutavat sõna) ka siis, kui teine rida on müra."""
    if not _text_junk(text):
        return False
    lines = [ln for ln in text.splitlines() if ln.strip()]
    return not (len(lines) > 1 and any(_short_phrase(ln) or (_good_words(ln) >= 2 and not _text_junk(ln)) for ln in lines))


def _short_phrase(line: str) -> bool:
    """Lühike, suurtähega algav ja kirjavahemärgiga lõppev tavasõna/fraas ("Yes.", "Okay.", "Brothers!")."""
    line = line.strip()
    if not _SHORT_PHRASE_RE.match(line):
        return False
    words = [w.lower() for w in _ANY_WORD_RE.findall(line)]
    return bool(words) and all(w in _SHORT_WORDS or w in _PHRASE_WORDS for w in words)


def _good_words(text: str) -> int:
    return sum(1 for w in _ANY_WORD_RE.findall(text) if len(w) > 3 or w.lower() in _SHORT_WORDS and w not in {"a", "A", "I"})


def _text_junk(text: str) -> bool:
    flat = re.sub(r"[\s.,!?'’\"\-:;]", "", text)  # tavaline kirjavahemärk ei ole müra
    if not flat:
        return True
    letters = sum(c.isalpha() for c in flat)
    if letters < 2 or letters / len(flat) < 0.7:
        return True
    words = [w for w in _ANY_WORD_RE.findall(text) if w not in {"a", "A", "I"}]  # üksik a/I ei tõenda midagi
    if letters <= 3:
        # väga lühike: ainult suurtähega algav tavaline sõna ("Yes.", "No.", "Oh.")
        return not (len(words) == 1 and words[0][0].isupper() and len(words[0]) >= 2 and words[0].lower() in _SHORT_WORDS)
    good = [w for w in words if len(w) > 3 or w.lower() in _SHORT_WORDS]
    return not good or len(good) / len(words) < MIN_GOOD_RATIO


def plausible_english(text: str) -> bool:
    """Tuvastuse kriteerium: vähemalt 2 tähtedest sõna, enamasti tähed."""
    return not is_junk(text) and len(_WORD_RE.findall(text)) >= 2


def similar(a: str, b: str) -> bool:
    na, nb = _norm(a), _norm(b)
    if na == nb:
        return True
    return SequenceMatcher(None, na, nb).ratio() >= SIMILAR_RATIO


def _norm(text: str) -> str:
    return re.sub(r"[^a-z0-9 ]", "", re.sub(r"\s+", " ", text.lower())).strip()


def build_cues(results: list[tuple[float, str]], end_time: float,
               frame_dt: float = 1 / EXTRACT_FPS) -> list[tuple[float, float, str]]:
    """OCR-tulemuste jada (aeg, tekst; '' = teksti pole) -> repliigid (algus, lõpp, tekst).

    Järjestikused sarnased tekstid liidetakse; lõpp on hetk, mil tekst kadus või muutus.
    Liiga lühikesed ja prügiteksti repliigid visatakse ära."""
    groups: list[list] = []  # [algus, lõpp, [tekstid]]
    for i, (t, text) in enumerate(results):
        nxt = results[i + 1][0] if i + 1 < len(results) else min(end_time, t + frame_dt)
        if not text or is_junk(text):
            continue
        if groups and abs(groups[-1][1] - t) < 1e-6 and similar(groups[-1][2][0], text):
            groups[-1][1] = nxt
            groups[-1][2].append(text)
        else:
            groups.append([t, nxt, [text]])

    def best(texts: list[str]) -> str:
        counts = Counter(texts)
        return max(counts, key=lambda s: (counts[s], len(s)))

    # lühike vahe sama teksti sees (üksik valesti loetud kaader) liidetakse kokku
    merged: list[list] = []
    for g in groups:
        if merged and g[0] - merged[-1][1] <= MERGE_GAP_SECONDS and similar(best(merged[-1][2]), best(g[2])):
            merged[-1][1] = g[1]
            merged[-1][2] += g[2]
        else:
            merged.append(g)
    return [(s, e, best(txts)) for s, e, txts in merged if e - s >= MIN_CUE_SECONDS]


def _probe(video: Path) -> tuple[int, int, float]:
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height:format=duration",
         "-of", "json", str(video)],
        capture_output=True, text=True, encoding="utf-8", check=True,
    )
    import json
    info = json.loads(out.stdout)
    st = info["streams"][0]
    return int(st["width"]), int(st["height"]), float(info["format"]["duration"])


def _band_geometry(width: int, height: int) -> tuple[int, int, int]:
    """(riba kõrgus, y algus, laius) paarisarvudena."""
    bh = int(height * BAND_FRAC) // 2 * 2
    return bh, height - bh, width


def _binarize(gray: np.ndarray) -> np.ndarray:
    return gray >= TEXT_THRESHOLD


def _bright_ok(mask: np.ndarray) -> bool:
    frac = float(mask.mean())
    return MIN_BRIGHT_FRAC <= frac <= MAX_BRIGHT_FRAC


def _ocr_image(mask: np.ndarray, scale: int) -> Image.Image:
    """Heledad pikslid mustaks tekstiks valgel taustal."""
    img = Image.fromarray(np.where(mask, 0, 255).astype(np.uint8), "L")
    if scale != 1:
        img = img.resize((img.width * scale, img.height * scale), Image.LANCZOS)
    pad = Image.new("L", (img.width + 2 * OCR_PAD, img.height + 2 * OCR_PAD), 255)
    pad.paste(img, (OCR_PAD, OCR_PAD))
    return pad


def _tesseract():
    import pgs_ocr
    exe = pgs_ocr.find_tesseract()
    pgs_ocr.ensure_language("eng")
    return exe, pgs_ocr.TESSDATA_DIR


def _ocr(exe: str, tessdata: Path, img: Image.Image, tmp: Path, key: str, psm: int = 6) -> str:
    import pgs_ocr
    png = tmp / f"{key}.png"
    img.save(png)
    out = pgs_ocr.run_tesseract(exe, png, tessdata, "eng", psm)
    png.unlink(missing_ok=True)
    return _clean(out)


def _grab_band(video: Path, t: float, geom: tuple[int, int, int]) -> np.ndarray | None:
    bh, y0, w = geom
    r = subprocess.run(
        ["ffmpeg", "-v", "error", "-ss", f"{t:.2f}", "-i", str(video), "-frames:v", "1",
         "-vf", f"crop={w}:{bh}:0:{y0},format=gray", "-f", "rawvideo", "-"],
        capture_output=True,
    )
    if len(r.stdout) != bh * w:
        return None
    return np.frombuffer(r.stdout, dtype=np.uint8).reshape(bh, w)


def detect(video: Path) -> bool:
    """Kas videos on pildisse põletatud ingliskeelsed subtiitrid? Proovib ~30 kaadrit mööda filmi."""
    try:
        width, height, dur = _probe(video)
        exe, tessdata = _tesseract()
    except Exception as e:  # puuduv ffprobe/Tesseract/videorada: lihtsalt ei leidnud
        print(f"  Põletatud subtiitrite tuvastus jäi vahele ({type(e).__name__}).")
        return False
    if dur <= 0:
        return False
    geom = _band_geometry(width, height)
    lo, hi = dur * DETECT_SKIP, dur * (1 - DETECT_SKIP)
    times = [lo + (hi - lo) * (i + 0.5) / DETECT_FRAMES for i in range(DETECT_FRAMES)]

    def check(args: tuple[int, float]) -> bool:
        i, t = args
        try:
            gray = _grab_band(video, t, geom)
            if gray is None:
                return False
            mask = _binarize(gray)
            if not _bright_ok(mask):
                return False
            return plausible_english(_ocr(exe, tessdata, _ocr_image(mask, DETECT_SCALE), tmp, f"d{i}"))
        except Exception as e:  # üks vigane kaader ei tohi tuvastust kukutada
            print(f"  Hoiatus: kaadri {t:.0f} s OCR ebaõnnestus ({type(e).__name__}).")
            return False

    with tempfile.TemporaryDirectory(prefix="estsub_hs_") as d, ThreadPoolExecutor(max_workers=os.cpu_count() or 4) as ex:
        tmp = Path(d)
        hits = sum(ex.map(check, enumerate(times)))
    print(f"  Põletatud subtiitrite tuvastus: {hits}/{DETECT_FRAMES} kaadris on ingliskeelne tekst.")
    return hits / DETECT_FRAMES >= DETECT_MIN_SHARE


def extract(video: Path, work: Path, max_seconds: float | None = None) -> Path:
    """Loeb põletatud subtiitrid OCR-iga ja kirjutab SRT; tagastab SRT tee."""
    width, height, dur = _probe(video)
    if max_seconds:
        dur = min(dur, max_seconds)
    exe, tessdata = _tesseract()
    bh, y0, w = _band_geometry(width, height)
    frame_bytes = bh * w
    cmd = ["ffmpeg", "-v", "error", "-i", str(video)]
    if max_seconds:
        cmd += ["-t", f"{max_seconds}"]
    cmd += ["-vf", f"fps={EXTRACT_FPS},crop={w}:{bh}:0:{y0},format=gray", "-f", "rawvideo", "-"]
    print(f"  Loen põletatud subtiitreid OCR-iga ({EXTRACT_FPS} kaadrit/s)...")

    total = int(dur * EXTRACT_FPS)
    results: list[tuple[float, str]] = []   # (aeg, tekst) või (aeg, None), kui OCR alles käib
    pending: list[tuple[int, object]] = []  # (indeks results-is, future)
    prev = None
    last_idx = None                          # viimase OCR-itud/tühja kaadri indeks results-is
    done_pct = 0

    with tempfile.TemporaryDirectory(prefix="estsub_hs_") as d, \
            ThreadPoolExecutor(max_workers=os.cpu_count() or 4) as ex:
        tmp = Path(d)
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, bufsize=frame_bytes * 8)
        n = 0
        try:
            while True:
                buf = proc.stdout.read(frame_bytes)
                if len(buf) < frame_bytes:
                    break
                t = n / EXTRACT_FPS
                mask = _binarize(np.frombuffer(buf, dtype=np.uint8).reshape(bh, w))
                changed = prev is None or float(np.logical_xor(mask, prev).mean()) > CHANGE_FRAC
                prev = mask
                results.append((t, ""))
                if changed:
                    if _bright_ok(mask):
                        fut = ex.submit(_ocr, exe, tessdata, _ocr_image(mask, 1), tmp, f"f{n}")
                        pending.append((len(results) - 1, fut))
                        last_idx = ("f", len(results) - 1)
                    else:
                        last_idx = None
                elif last_idx is not None:
                    results[-1] = (t, last_idx)  # ajutiselt viide eelmisele tulemusele
                n += 1
                pct = int(n * 100 / max(total, 1))
                if pct >= done_pct + 10:
                    done_pct = pct // 10 * 10
                    print(f"    {done_pct} % ({timedelta(seconds=int(t))} / {timedelta(seconds=int(dur))})")
        finally:
            proc.stdout.close()
            proc.kill()
            proc.wait()
        texts = {i: f.result() for i, f in pending}

    # viited lahti: muutumata kaader pärib viimase OCR-itud kaadri teksti
    resolved: list[tuple[float, str]] = []
    cur = ""
    for i, (t, ref) in enumerate(results):
        if i in texts:
            cur = texts[i]
        elif isinstance(ref, tuple):
            pass  # muutumata: cur jääb
        else:
            cur = ""  # muutus, aga riba ilma tekstita
        resolved.append((t, cur))

    cues = build_cues(resolved, end_time=dur)
    subs = [srt.Subtitle(i, timedelta(seconds=s), timedelta(seconds=e), text) for i, (s, e, text) in enumerate(cues, 1)]
    out = work / f"{video.stem}.hardsub.en.srt"
    out.write_text(srt.compose(subs), encoding="utf-8")
    print(f"  Põletatud subtiitrid: {len(subs)} repliiki.")
    return out
