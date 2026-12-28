"""Contrats à terme (métaux, énergie, indices, obligation) : lequel suivre, et quand passer au suivant.

Un contrat à terme a une date de fin. Le suivant vaut environ 1 % de plus, sans que le marché ait bougé.
La série « continue » de Yahoo (NQ=F, GC=F, SI=F) saute de l'un à l'autre en pleine séance, sans prévenir
(vérifié : +1,05 % le 14/12/2026 à 16 h 30 UTC). Un pari tenu ce jour-là gagnerait ou perdrait pour rien.
On suit donc chaque contrat par son nom, on change à une heure calme fixée par le calendrier, et on mesure
l'écart entre les deux contrats pour l'effacer (voir prix.bougies).
"""
from __future__ import annotations

from datetime import date, datetime, timedelta

from .temps import NEW_YORK, en_date

LETTRES = "FGHJKMNQUVXZ"          # janvier à décembre
INDICES = {"NQ": 14, "ES": 14, "RTY": 14, "NKD": 7}       # jours entre le premier vendredi du mois et l'échéance


def depart_de(racine: str, an: int, mois: int) -> int:
    """Instant où l'on quitte le contrat (an, mois) : 17 h à New York, pendant la pause quotidienne."""
    if racine in INDICES:         # le lundi de la semaine d'échéance (troisième vendredi du mois, deuxième au Japon)
        premier = date(an, mois, 1)
        jour = premier + timedelta(days=(4 - premier.weekday()) % 7 + INDICES[racine] - 4)
    else:                         # le mois précédent : avant les livraisons (métaux, obligation) ou l'échéance (énergie)
        jour = date(an - (mois == 1), 12 if mois == 1 else mois - 1, {"CL": 12, "NG": 18}.get(racine, 24))
        jour -= timedelta(days=max(0, jour.weekday() - 4))
    return int(datetime(jour.year, jour.month, jour.day, 17, tzinfo=NEW_YORK).timestamp())


def segments(contrat: tuple[str, str, str], debut: int, fin: int) -> list[tuple[str, int, int]]:
    """Les contrats à suivre entre debut et fin : (ticker Yahoo, début, fin exclue), dans l'ordre."""
    racine, place, mois_permis = contrat
    lot, d = [], en_date(debut, NEW_YORK)
    an, mois, depuis = d.year, d.month, debut
    while depuis < fin:
        if LETTRES[mois - 1] in mois_permis:
            sortie = depart_de(racine, an, mois)
            if sortie > depuis:
                lot.append((f"{racine}{LETTRES[mois - 1]}{an % 100:02d}.{place}", depuis, min(sortie, fin)))
                depuis = sortie
        an, mois = an + mois // 12, mois % 12 + 1
    return lot
