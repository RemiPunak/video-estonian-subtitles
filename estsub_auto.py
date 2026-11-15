"""qBittorrenti "torrent lõpetas" kutse: kategooria filter, tõlgete järjekord (lukk) ja logi.

Kasutus: estsub_auto.py <tee> [kategooria]
Töötleb ainult kategooriat Video; muud jäetakse vahele. Väljund läheb logs/estsub_auto.log faili.
Lukk (msvcrt.locking) vabaneb ka siis, kui protsess sureb. Keskkonda ei logita.
"""
from __future__ import annotations

import msvcrt
import os
import subprocess
import sys
import time
import traceback
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
# Env muutujad on mõeldud ainult testidele.
LOG_DIR = Path(os.environ.get("ESTSUB_AUTO_LOG_DIR") or HERE / "logs")
TARGET = Path(os.environ.get("ESTSUB_AUTO_TARGET") or HERE / "estsub.py")
WAIT_SECONDS = float(os.environ.get("ESTSUB_AUTO_WAIT") or 15)
MAX_WAIT = 6 * 3600


def _log(line: str) -> None:
    with open(LOG_DIR / "estsub_auto.log", "a", encoding="utf-8") as f:
        f.write(line + "\n")


def _acquire(fd: int) -> bool:
    """Võtab luku; False, kui keegi teine hoiab seda."""
    try:
        os.lseek(fd, 0, os.SEEK_SET)
        msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
        return True
    except OSError:
        return False


def _release(fd: int) -> None:
    try:
        os.lseek(fd, 0, os.SEEK_SET)
        msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
    except OSError:
        pass


def run(path: str, category: str = "") -> int:
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    _log(f"===== {datetime.now():%Y-%m-%d %H:%M:%S}  {path}  [{category}]")
    try:
        if category.strip().casefold() != "video":
            _log(f"skip (kategooria '{category}')")
            return 0
        fd = os.open(LOG_DIR / "estsub_auto.lock", os.O_RDWR | os.O_CREAT)
        try:
            waited = 0.0
            announced = False
            while not _acquire(fd):
                if not announced:
                    _log("ootan, teine tõlge käib...")
                    announced = True
                if waited >= MAX_WAIT:
                    _log(f"loobun: lukku ei saanud {MAX_WAIT} s jooksul")
                    return 1
                time.sleep(WAIT_SECONDS)
                waited += WAIT_SECONDS
            try:
                env = dict(os.environ, PYTHONIOENCODING="utf-8")
                # Logifaili alamprotsessile ei anta: väljund loetakse torust ja kirjutatakse ridahaaval.
                proc = subprocess.Popen(
                    [sys.executable, "-u", str(TARGET), path],
                    stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                    text=True, encoding="utf-8", errors="replace", env=env)
                for line in proc.stdout:
                    _log(line.rstrip("\r\n"))
                code = proc.wait()
                _log(f"----- exit {code}")
                return code
            finally:
                _release(fd)
        finally:
            os.close(fd)
    except Exception:
        _log(traceback.format_exc())
        return 1


def main(argv: list[str]) -> int:
    if len(argv) < 2:
        print("Kasutus: estsub_auto.py <tee> [kategooria]", file=sys.stderr)
        return 2
    return run(argv[1], argv[2] if len(argv) > 2 else "")


if __name__ == "__main__":
    sys.exit(main(sys.argv))
