"""ASS-subtiitrite kirjutamine läbipaistmatu taustakastiga (katab videosse põletatud teksti)."""
from __future__ import annotations

from datetime import timedelta
from pathlib import Path

import srt

BOX_COLOUR = "&H00181818"  # tume hall, täielikult läbipaistmatu (ASS: AABBGGRR)


def ass_time(td: timedelta) -> str:
    cs = round(td.total_seconds() * 100)
    h, rem = divmod(cs, 360000)
    m, rem = divmod(rem, 6000)
    s, c = divmod(rem, 100)
    return f"{h}:{m:02d}:{s:02d}.{c:02d}"


STRIP_TOP = 0.865   # kattev riba algab sellelt kaadri kõrguse osalt (kaherealine põletatud tekst algab ~0,885)
STRIP_X = 0.10      # riba vasak/parem veeris kaadri laiusest


def write_ass(path: Path, subs: list[srt.Subtitle], width: int, height: int) -> None:
    """Iga repliigi alla joonistatakse läbipaistmatu riba (y 86,5-100 % kaadrist, x 10-90 %), mis katab
    põletatud inglise subtiitrid ka kaherealise teksti korral; ET tekst on riba sees (BorderStyle=3 kast)."""
    size = round(height * 0.045)
    pad = round(height * 0.015)
    margin_v = round(height * 0.025)
    top = round(height * STRIP_TOP)
    x0 = round(width * STRIP_X)
    sw, sh = width - 2 * x0, height - top
    rect = f"{{\\an7\\pos({x0},{top})\\bord0\\shad0\\1c&H181818&\\p1}}m 0 0 l {sw} 0 l {sw} {sh} l 0 {sh}{{\\p0}}"
    lines = [
        "[Script Info]", "ScriptType: v4.00+", f"PlayResX: {width}", f"PlayResY: {height}", "WrapStyle: 0", "",
        "[V4+ Styles]",
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, "
        "Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, "
        "MarginL, MarginR, MarginV, Encoding",
        f"Style: Default,Arial,{size},&H00FFFFFF,&H00FFFFFF,{BOX_COLOUR},{BOX_COLOUR},0,0,0,0,100,100,0,0,3,{pad},0,2,"
        f"{round(width * 0.12)},{round(width * 0.12)},{margin_v},1",
        "", "[Events]", "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
    ]
    for s in subs:
        text = s.content.replace("\\", "").replace("{", "(").replace("}", ")").replace("\r", "")
        text = r"\N".join(l.strip() for l in text.splitlines() if l.strip())
        t0, t1 = ass_time(s.start), ass_time(s.end)
        lines.append(f"Dialogue: 0,{t0},{t1},Default,,0,0,0,,{rect}")
        lines.append(f"Dialogue: 1,{t0},{t1},Default,,0,0,0,,{text}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8-sig")
