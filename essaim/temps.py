"""Heures et ouverture des marchés. Partout ailleurs, un instant est un entier : secondes UTC."""
from __future__ import annotations

import time
from datetime import datetime, time as heure, timedelta, timezone
from zoneinfo import ZoneInfo

from .config import MARCHES

UTC = timezone.utc
PARIS = ZoneInfo("Europe/Paris")
NEW_YORK = ZoneInfo("America/New_York")


def maintenant() -> int:
    return int(time.time())


def en_date(ts: int, zone=PARIS) -> datetime:
    return datetime.fromtimestamp(ts, zone)


def texte(ts: int | None, zone=PARIS, fmt="%d/%m %H:%M") -> str:
    return "" if ts is None else en_date(ts, zone).strftime(fmt)


def lire_heure(s: str) -> heure:
    h, m = s.split(":")
    return heure(int(h), int(m))


def debut_jour(ts: int) -> int:
    """Minuit à Paris du jour de ts."""
    d = en_date(ts)
    return int(datetime(d.year, d.month, d.day, tzinfo=PARIS).timestamp())


def debut_semaine(ts: int) -> int:
    d = en_date(ts)
    lundi = d.date() - timedelta(days=d.weekday())
    return int(datetime(lundi.year, lundi.month, lundi.day, tzinfo=PARIS).timestamp())


def a_l_heure(ts: int, h: heure) -> int:
    """Instant du même jour parisien que ts, à l'heure h."""
    d = en_date(ts)
    return int(datetime(d.year, d.month, d.day, h.hour, h.minute, tzinfo=PARIS).timestamp())


def est_ouvert(code: str, ts: int) -> bool:
    """Horaires habituels (heure de New York). Les jours fériés ne sont pas listés : ce sont les
    prix figés qui les signalent (voir prix.age_dernier_prix)."""
    famille = MARCHES[code].famille
    if famille == "crypto":
        return True
    d = datetime.fromtimestamp(ts, NEW_YORK)
    j, h = d.weekday(), d.time()
    if j == 5:
        return False
    if famille == "action":
        return j < 5 and heure(9, 30) <= h < heure(16, 0)
    if famille == "europe":
        p = en_date(ts)
        return p.weekday() < 5 and heure(9, 0) <= p.time() < heure(17, 30)
    ouverture = heure(17, 0) if famille == "forex" else heure(18, 0)
    if j == 6:
        return h >= ouverture
    if j == 4 and h >= heure(17, 0):
        return False
    if famille != "forex" and heure(17, 0) <= h < heure(18, 0):
        return False
    return True


def fin_de_seance(code: str, ts: int) -> int | None:
    """Fermeture du jour pour les marchés qui ferment vraiment (bourses, actions). None pour ceux qui tournent la nuit."""
    famille = MARCHES[code].famille
    if famille == "europe":
        return a_l_heure(ts, heure(17, 30))
    if famille == "action":
        d = datetime.fromtimestamp(ts, NEW_YORK)
        return int(datetime(d.year, d.month, d.day, 16, tzinfo=NEW_YORK).timestamp())
    return None


def nuits(entree: int, sortie: int) -> int:
    """Nombre de passages à 17h00 New York entre l'entrée et la sortie (nuits facturées, week-end
    compris)."""
    if sortie <= entree:
        return 0
    a = datetime.fromtimestamp(entree, NEW_YORK) - timedelta(hours=17)
    b = datetime.fromtimestamp(sortie, NEW_YORK) - timedelta(hours=17)
    return max(0, (b.date() - a.date()).days)
