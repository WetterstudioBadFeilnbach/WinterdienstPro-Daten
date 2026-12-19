import sys
import time
import traceback
import os

if os.name == "nt":
    import msvcrt
else:
    import fcntl

    class _Dateisperre:
        LK_NBLCK = 1
        LK_UNLCK = 2

        @staticmethod
        def locking(fd, mode, length):
            if mode == _Dateisperre.LK_NBLCK:
                fcntl.lockf(
                    fd,
                    fcntl.LOCK_EX | fcntl.LOCK_NB,
                    length
                )
            elif mode == _Dateisperre.LK_UNLCK:
                fcntl.lockf(
                    fd,
                    fcntl.LOCK_UN,
                    length
                )
            else:
                raise ValueError("Unbekannter Sperrmodus")

    msvcrt = _Dateisperre()


from pathlib import Path
from datetime import datetime
from contextlib import redirect_stdout, redirect_stderr

BASIS = Path(__file__).resolve().parents[2]
LOGS = BASIS / "logs/radar"
LOGS.mkdir(parents=True, exist_ok=True)

LOG = LOGS / (
    "radar_" + datetime.now().strftime("%Y-%m-%d") + ".log"
)

SPERRE = LOGS / "radar_dauerbetrieb.lock"


def dauerbetrieb():

    with SPERRE.open("a+b") as sperre:

        if sperre.tell() == 0:
            sperre.write(b"0")
            sperre.flush()

        sperre.seek(0)

        try:
            msvcrt.locking(
                sperre.fileno(),
                msvcrt.LK_NBLCK,
                1
            )
        except OSError:
            print("Radardienst bereits aktiv")
            return

        try:

            from radar_abruf import abrufen
            from radar_verarbeitung import alle_verarbeiten

            start = time.monotonic()

            print("=" * 50)
            print("START:", datetime.now().astimezone().isoformat())

            fehler = []

            try:
                abrufen()
            except Exception:
                traceback.print_exc()
                fehler.append("Radarabruf")

            try:
                alle_verarbeiten()
            except Exception:
                traceback.print_exc()
                fehler.append("Radarverarbeitung")

            if fehler:
                raise RuntimeError(
                    "Fehler in: " + ", ".join(fehler)
                )

            from radar_wartung import wartung

            wartung(test=False)

            print("DAUER:", round(time.monotonic() - start, 1))
            print("RADARDIENST ERFOLGREICH")
            print("ENDE:", datetime.now().astimezone().isoformat())

        finally:
            sperre.seek(0)
            msvcrt.locking(
                sperre.fileno(),
                msvcrt.LK_UNLCK,
                1
            )


if __name__ == "__main__":

    with LOG.open(
        "a", encoding="utf-8", buffering=1
    ) as protokoll:

        with redirect_stdout(protokoll), redirect_stderr(protokoll):

            try:
                dauerbetrieb()
            except Exception:
                traceback.print_exc()
                sys.exit(1)
