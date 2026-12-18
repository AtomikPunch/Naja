"""Télécharge le long historique du laboratoire (gratuit, sans compte). Ce qui est déjà là n'est jamais redemandé.

HistData.com : bougies d'une minute, un fichier par an, un par mois pour l'année en cours.
NSXUSD (Nasdaq) : à partir de 2019 seulement. Avant, ce fichier suit des contrats à terme, avec un saut à chaque échéance.
Binance : bougies de 5 minutes des cryptos depuis août 2017.
Usage : python recherche/telecharger_histdata.py EURUSD GBPUSD USDJPY XAUUSD XAGUSD NSXUSD BTCUSDT ETHUSDT
"""
import re
import sys
import time
import zipfile
from pathlib import Path

import requests

BRUT = Path(__file__).resolve().parent.parent / "donnees" / "historique" / "brut"
PAGE = "https://www.histdata.com/download-free-forex-historical-data/?/ascii/1-minute-bar-quotes/{p}/{y}{m}"
UA = {"User-Agent": "Mozilla/5.0"}
CHAMPS = {"tk", "date", "datemonth", "platform", "timeframe", "fxpair"}


def un(session, paire, an, mois, sortie):
    page = PAGE.format(p=paire.lower(), y=an, m=f"/{mois}" if mois else "")
    for essai in range(4):
        try:
            html = session.get(page, headers=UA, timeout=60).text
            f = dict(re.findall(r'<input type="hidden" name="(\w+)" id="\w+" value="([^"]*)"', html))
            voulu = f"{an}{mois:02d}" if mois else str(an)
            if not CHAMPS <= set(f) or f["fxpair"] != paire or f["datemonth"] != voulu or f["timeframe"] != "M1":
                raise RuntimeError(f"formulaire inattendu pour {paire} {voulu}")
            r = session.post("https://www.histdata.com/get.php", data={k: f[k] for k in CHAMPS},
                             headers={**UA, "Referer": page}, timeout=180)
            r.raise_for_status()
            tmp = sortie.with_suffix(".tmp")
            tmp.write_bytes(r.content)
            with zipfile.ZipFile(tmp) as z:
                if not any(n.lower().endswith(".csv") for n in z.namelist()):
                    raise RuntimeError("archive sans csv")
            tmp.replace(sortie)
            return True
        except Exception as e:  # noqa: BLE001
            print(f"  nouvel essai {paire} {an} {mois or ''} : {e}", flush=True)
            time.sleep(8 * (essai + 1))
    return False


def binance(session, symbole):
    f = BRUT / f"{symbole}_5m.csv"
    debut, fin = 1502928000000, int(time.time() // 300 * 300 * 1000)
    if f.exists():
        debut = int(f.read_text(encoding="ascii").rstrip().rsplit("\n", 1)[-1].split(",")[0]) + 1
    with open(f, "a", encoding="ascii", newline="\n") as sortie:
        while debut < fin:
            r = session.get("https://data-api.binance.vision/api/v3/klines", timeout=30,
                            params={"symbol": symbole, "interval": "5m", "startTime": debut, "endTime": fin - 1, "limit": 1000})
            r.raise_for_status()
            lot = [x for x in r.json() if x[6] < fin]
            if not lot:
                break
            sortie.write("".join(",".join(map(str, x[:5])) + "\n" for x in lot))
            debut = lot[-1][0] + 1
            time.sleep(0.15)
    print(symbole, "ok", flush=True)


if __name__ == "__main__":
    s = requests.Session()
    BRUT.mkdir(parents=True, exist_ok=True)
    for paire in sys.argv[1:]:
        if paire.endswith("USDT"):
            binance(s, paire)
            continue
        d = BRUT / paire
        d.mkdir(parents=True, exist_ok=True)
        for an, mois in [(a, None) for a in range(2019 if paire == "NSXUSD" else 2010, 2026)] + [(2026, m) for m in range(1, 12)]:
            f = d / f"{paire}_{an}{f'{mois:02d}' if mois else ''}.zip"
            if not f.exists():
                ok = un(s, paire, an, mois, f)
                print(f.name, "ok" if ok else "ABANDON", flush=True)
                time.sleep(1)
