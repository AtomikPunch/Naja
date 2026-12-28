"""Moteur de backtest du laboratoire.

Mêmes conventions que le courtier fictif (courtier.py), toutes choisies contre nous : entrée à l'ouverture de la
bougie qui suit la décision, spread et glissement, financement de nuit, et si stop et objectif tombent dans la même
bougie, c'est le stop qui compte. Les tests vérifient que les deux moteurs donnent le même résultat, pari par pari.

L'histoire est coupée en deux. On cherche avant 2023. Les années d'après restent dans le COFFRE : on ne les ouvre que
pour l'examen d'une stratégie déjà choisie.
"""
from __future__ import annotations

import hashlib
import json
import math
from statistics import NormalDist

import numpy as np

from . import historique as H
from . import strategies as S
from .arene import statistiques
from .config import CODES_LABO, MARCHES

COFFRE = 1672531200                 # 1er janvier 2023, 0 h UTC
UTS = {"15m": 900, "30m": 1800, "1h": 3600, "4h": 14400, "1j": 86400}
NOMS_UT = {"15m": "15 minutes", "30m": "30 minutes", "1h": "1 heure", "4h": "4 heures", "1j": "1 jour"}
MOTIFS = ["", "stop", "objectif", "durée", "signal inverse", "fin de journée"]
PREPARATION = 60                    # bougies nécessaires avant le premier pari
LOI = NormalDist()

SORTIE = [
    S.C("stop_type", "Type de stop", "atr", {"atr": "Distance en ATR (amplitude habituelle d'une bougie)", "pct": "Distance en % du prix",
                                             "creux": "Derrière le dernier creux ou sommet"}),
    S.N("stop", "Distance du stop (ATR ou %)", 2, .1, 20, .1), S.N("creux", "Dernier creux : sur N bougies", 10, 2, 200),
    S.N("objectif", "Objectif, en fois le risque (0 = aucun)", 2, 0, 20, .25),
    S.N("suiveur", "Stop suiveur en ATR (0 = aucun)", 0, 0, 20, .25, "Le stop suit le prix quand il va dans ton sens"),
    S.N("equilibre", "Stop remonté à l'entrée après un gain de X fois le risque (0 = jamais)", 0, 0, 10, .25),
    S.N("duree", "Durée maximum en bougies", 48, 1, 1000),
    S.C("inverse", "Sortir si le signal s'inverse", "oui", {"oui": "Oui", "non": "Non"}),
    S.C("soir", "Tout fermer avant la nuit", "non", {"non": "Non", "oui": "Oui, à 16 h 45 de New York (22 h 45 à Paris)"}),
]
GENERAL = [
    S.N("debut", "Depuis l'année", 2010, 2010, 2021), S.C("sens", "Sens autorisé", "deux", {"deux": "Achats et ventes", "achat": "Achats seulement",
                                                                                          "vente": "Ventes seulement"}),
    S.N("capital", "Capital fictif (€)", 10000, 100, 10000000, 100), S.N("risque", "Risque par pari (%)", .75, .05, 3, .05),
    S.N("frais", "Frais (1 = normaux, 2 = doublés)", 1, 0, 5, .5),
]


class Invalide(ValueError):
    """Réglage refusé : le message est montré tel quel à l'utilisateur."""


# --- réglages -------------------------------------------------------------------------------------------
def _fr(v) -> str:
    return f"{v:g}".replace(".", ",")


def _valeurs(reglages: list[dict], x, ou: str) -> dict:
    x, sortie = x if isinstance(x, dict) else {}, {}
    for r in reglages:
        v = x.get(r["cle"], r["defaut"])
        if r["genre"] == "nombre":
            if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
                raise Invalide(f"{ou}, « {r['nom']} » : il faut un nombre.")
            if not r["min"] <= v <= r["max"]:
                raise Invalide(f"{ou}, « {r['nom']} » : entre {_fr(r['min'])} et {_fr(r['max'])}.")
            entier = float(r["pas"]).is_integer() and float(r["defaut"]).is_integer() and float(r["min"]).is_integer()
            v = int(round(v)) if entier else round(float(v), 4)
        elif r["genre"] == "choix":
            if v not in r["options"]:
                raise Invalide(f"{ou}, « {r['nom']} » : choix inconnu.")
        else:
            if not isinstance(v, list) or not v or any(isinstance(k, bool) or not isinstance(k, int) or not 0 <= k <= 6 for k in v):
                raise Invalide(f"{ou}, « {r['nom']} » : choisis au moins un jour.")
            v = sorted(set(v))
        sortie[r["cle"]] = v
    return sortie


def valider(x) -> dict:
    """Réglages complets et sûrs, ou Invalide avec une explication simple."""
    if not isinstance(x, dict):
        raise Invalide("Réglages illisibles.")
    if x.get("marche") not in CODES_LABO:
        raise Invalide("Marché inconnu.")
    e = x.get("entree") if isinstance(x.get("entree"), dict) else {}
    if e.get("type") not in S.ENTREES:
        raise Invalide("Stratégie inconnue.")
    d = S.ENTREES[e["type"]]
    if x.get("ut") not in UTS:
        raise Invalide("Unité de temps inconnue.")
    if x["ut"] not in d["uts"]:
        raise Invalide(f"« {d['nom']} » demande une unité de temps d'une heure ou moins.")
    f = x.get("filtres") if isinstance(x.get("filtres"), dict) else {}
    if any(k not in S.FILTRES for k in f):
        raise Invalide("Filtre inconnu.")
    c = {"marche": x["marche"], "ut": x["ut"], **_valeurs(GENERAL, x, "Général"),
         "entree": {"type": e["type"], "p": _valeurs(d["reglages"], e.get("p"), d["nom"])},
         "filtres": {k: _valeurs(S.FILTRES[k]["reglages"], f[k], S.FILTRES[k]["nom"]) for k in sorted(f)},
         "sortie": _valeurs(SORTIE, x.get("sortie"), "Sortie")}
    p = c["entree"]["p"]
    if {"rapide", "lente"} <= set(p) and p["rapide"] >= p["lente"]:
        raise Invalide("La moyenne rapide doit être plus courte que la lente.")
    for k, v in c["filtres"].items():
        if "mini" in v and v["mini"] >= v["maxi"]:
            raise Invalide(f"{S.FILTRES[k]['nom']} : le minimum doit être plus petit que le maximum.")
    if c["filtres"].get("heures", {}).get("de", 0) == c["filtres"].get("heures", {}).get("a", 1):
        raise Invalide("Heures autorisées : les deux heures sont identiques.")
    if c["marche"] == "NASDAQ":
        c["debut"] = max(c["debut"], 2019)
    elif MARCHES[c["marche"]].famille == "crypto":
        c["debut"] = max(c["debut"], 2017)
    return c


def empreinte(c: dict) -> str:
    """Deux essais identiques, à la taille des paris près, portent la même empreinte."""
    return hashlib.sha256(json.dumps({k: v for k, v in c.items() if k not in ("capital", "risque")}, sort_keys=True).encode()).hexdigest()[:16]


# --- exécution -------------------------------------------------------------------------------------------
class Marchand:
    """Bougies sur lesquelles on exécute, avec les frais de config.py.

    Vers 17 h à New York (23 h à Paris), les banques changent de journée : l'écart entre achat et vente s'élargit
    beaucoup, et les historiques y montrent de faux mouvements. Entrer ou sortir à ce moment coûte cinq fois l'écart normal."""

    def __init__(self, s: H.Serie, frais: float = 1.0, nuit_chere: bool = True):
        self.s, m = s, s.m
        self.ts, self.o, self.h, self.l, self.c, self.pas = s.ts, s.o, s.h, s.l, s.c, s.pas
        self.demi = s.o * m.frais_pct * frais if m.frais_pct else np.full(len(s), m.spread / 2 * frais)
        self.gliss = 0.0 if m.frais_pct else m.spread / 2 * frais
        ny = s.locale("new_york")
        self.creuse = (ny % 86400 >= 60900) & (ny % 86400 < 65100) & (m.famille != "crypto") & nuit_chere      # 16 h 55 à 18 h 05
        self.demi_ordre = np.where(self.creuse, 5 * self.demi, self.demi)
        libre = np.r_[np.where(self.creuse, len(s), np.arange(len(s))), len(s)]
        self.apres_creuse = np.minimum.accumulate(libre[::-1])[::-1]               # première bougie hors heure creuse
        self.nuit_debut, self.nuit_fin = (ny - 17 * 3600) // 86400, (ny + s.pas - 17 * 3600) // 86400
        self.soir = np.maximum.accumulate((ny - 60300) // 86400) if len(s) else ny      # change à 16 h 45
        self.nuit = {1: m.nuit_achat * frais / 365, -1: m.nuit_vente * frais / 365}


def simuler(X: Marchand, i0, s, dist, objectif=2.0, suiveur=None, equilibre=0.0, k=None):
    """Chaque pari est suivi séparément. i0 : bougie d'entrée. s : sens. dist : distance du stop. k : bougie où l'on sort
    à l'ouverture quoi qu'il arrive. Rend position de sortie (len(X.ts) si pas fini), en pleine bougie ou non,
    prix, motif (1 stop, 2 objectif, 3 sortie forcée), résultat net en R et frais en R."""
    n, N = len(i0), len(X.ts)
    i0, s, dist = np.asarray(i0, "int64"), np.asarray(s, "int64"), np.asarray(dist, float)
    k = np.full(n, N, "int64") if k is None else np.minimum(np.asarray(k, "int64"), N)
    e = s * X.o[i0] + X.demi_ordre[i0] + X.gliss               # tout est ramené à un achat : on multiplie les prix par le sens
    sl0, tp = e - dist, e + objectif * dist if objectif else np.full(n, np.inf)
    sortie, plein, prix, motif = np.full(n, N, "int64"), np.zeros(n, bool), np.full(n, np.nan), np.zeros(n, int)
    sommet, pos, reste, large = np.full(n, -np.inf), i0.copy(), np.arange(n), 64
    bouge = suiveur is not None or equilibre > 0
    while len(reste):
        garde = []
        for a in [reste[q:q + max(1, 1_500_000 // large)] for q in range(0, len(reste), max(1, 1_500_000 // large))]:
            j = pos[a][:, None] + np.arange(large)
            ok = j < k[a][:, None]
            jj, q = np.minimum(j, N - 1), s[a][:, None]
            D = X.demi[jj]
            ouv = q * X.o[jj] - D
            pire = np.where(q > 0, X.l[jj], -X.h[jj]) - D
            mieux = np.where(q > 0, X.h[jj], -X.l[jj]) - D
            sl = np.broadcast_to(sl0[a][:, None], ouv.shape)
            if bouge:                                     # le stop ne bouge qu'avec les bougies d'avant
                cumul = np.maximum.accumulate(np.where(ok, mieux, -np.inf), axis=1)
                vu = np.maximum(np.c_[np.full(len(a), -np.inf), cumul[:, :-1]], sommet[a][:, None])
                sommet[a] = np.maximum(sommet[a], cumul[:, -1])
                if suiveur is not None:
                    sl = np.maximum(sl, vu - np.asarray(suiveur, float)[a][:, None])
                if equilibre:
                    sl = np.where(vu >= (e + equilibre * dist)[a][:, None], np.maximum(sl, e[a][:, None]), sl)
            saut = (ouv <= sl) & (j > i0[a][:, None])
            stop = pire <= sl
            touche = (saut | stop | (mieux >= tp[a][:, None])) & ok
            fini, w, r = touche.any(1), touche.argmax(1), np.arange(len(a))
            f, w_, r_ = a[fini], w[fini], r[fini]
            au_saut, au_stop = saut[r_, w_], stop[r_, w_]
            sortie[f], plein[f] = j[r_, w_], ~au_saut
            prix[f] = np.where(au_saut, ouv[r_, w_] - X.gliss, np.where(au_stop, sl[r_, w_] - X.gliss, tp[f]))
            motif[f] = np.where(au_saut | au_stop, 1, 2)
            b = a[~fini]
            au_bout = pos[b] + large >= k[b]
            g = b[au_bout & (k[b] < N)]
            sortie[g], motif[g] = k[g], 3
            prix[g] = s[g] * X.o[k[g]] - X.demi_ordre[k[g]] - X.gliss
            suite = b[~au_bout]
            pos[suite] += large
            garde.append(suite)
        reste, large = np.concatenate(garde) if garde else reste[:0], min(large * 4, 4096)
    x = np.minimum(sortie, N - 1)
    nuits = np.maximum(0, np.where(plein, X.nuit_fin[x], X.nuit_debut[x]) - X.nuit_debut[i0])
    nuit_r = np.where(s > 0, X.nuit[1], X.nuit[-1]) * nuits * (s * e) / dist
    frais = (X.demi_ordre[i0] + X.gliss + np.where(motif == 3, X.demi_ordre[x], X.demi[x]) + np.where(motif == 2, 0.0, X.gliss)) / dist + nuit_r
    return sortie, plein, s * prix, motif, (prix - e) / dist - nuit_r, frais


class Dossier:
    """Un marché coupé à une date, avec ses bougies de 5 minutes et ses unités de temps. Gardé en mémoire."""

    def __init__(self, s: H.Serie):
        self.s = s
        self._marchands: dict = {}

    def vue(self, ut: str) -> "Vue":
        return Vue(self, ut)

    def marchand(self, pas: int, frais: float) -> Marchand:
        if (pas, frais) not in self._marchands:
            s = self.s
            if pas != s.pas:
                u = s.unites(pas)
                s = H.Serie(s.code, u.ts, u.o, u.h, u.l, u.c, pas)
            if len(self._marchands) > 4:
                self._marchands.clear()
            self._marchands[(pas, frais)] = Marchand(s, frais)
        return self._marchands[(pas, frais)]


class Vue:
    """Ce que voit une stratégie : le marché, dans une unité de temps."""

    def __init__(self, d: Dossier, ut: str):
        self.d, self.s, self.u = d, d.s, d.s.unites(UTS[ut])

    def prix_a(self, t):
        """Dernier prix connu à cet instant (clôture de la dernière bougie terminée)."""
        i = np.searchsorted(self.s.ts, np.asarray(t) - self.s.pas, "right") - 1
        return np.where(i >= 0, self.s.c[np.maximum(i, 0)], np.nan)

    def atr_a(self, t):
        return H.au_moment(self.u.fin, S.atr(self.u), np.asarray(t))


def candidats(d: Dossier, c: dict, debut: int, fin: int | None) -> dict:
    """Toutes les entrées demandées par la stratégie entre deux dates, avant la règle « un pari à la fois »."""
    V, e = d.vue(c["ut"]), S.ENTREES[c["entree"]["type"]]
    u = V.u
    precis = e["cle"] in ("seance", "heure", "annonce")
    X = d.marchand(H.PAS if UTS[c["ut"]] <= 3600 or precis else 3600, c["frais"])
    t, s = e["f"](V, u, c["entree"]["p"])
    t, s = np.asarray(t, "int64"), np.asarray(s, "int64")
    o = np.argsort(t, kind="stable")
    t, s = t[o], s[o]
    ok = np.isin(s, (1, -1)) & (t >= debut) & (t < (fin or 1 << 60))
    if c["sens"] != "deux":
        ok &= s == (1 if c["sens"] == "achat" else -1)
    t, s = t[ok], s[ok]
    for k, p in c["filtres"].items():
        if len(t):
            ok = np.asarray(S.FILTRES[k]["f"](V, u, t, s, p), bool)
            t, s = t[ok], s[ok]
    i = np.searchsorted(X.ts, t)
    if not precis:                                         # pas d'ordre pendant l'heure creuse : on attend qu'elle passe
        i = X.apres_creuse[np.minimum(i, len(X.ts))]
    ok = i < len(X.ts)
    t, s, i = t[ok], s[ok], i[ok]
    ok = X.ts[i] - t <= (1800 if precis else 5 * 86400)      # marché fermé : on attend l'ouverture, sauf pour une heure précise
    t, s, i = t[ok], s[ok], i[ok]
    if len(i):                                             # deux ordres pour la même bougie : le premier compte
        ok = np.r_[True, i[1:] != i[:-1]]
        t, s, i = t[ok], s[ok], i[ok]
    dist, duree, ok = distances(V, X, c, t, s, i)
    return {"V": V, "X": X, "t": t[ok], "s": s[ok], "i": i[ok], "dist": dist[ok], "duree": duree[ok]}


def distances(V: Vue, X: Marchand, c: dict, t, s, i):
    """Distance du stop, et bougie où la durée maximum est atteinte."""
    u, q = V.u, c["sortie"]
    j = np.searchsorted(u.fin, t, "right") - 1
    ok = j >= PREPARATION
    jj = np.maximum(j, 0)
    if not len(u) or not len(t):
        return np.zeros(len(t)), np.zeros(len(t), "int64"), np.zeros(len(t), bool)
    a = S.atr(u)[jj]
    if q["stop_type"] == "atr":
        dist = q["stop"] * a
    elif q["stop_type"] == "pct":
        dist = q["stop"] / 100 * X.o[i]
    else:
        bas, haut = u.garder(("creux", q["creux"]), lambda: (S.plus_bas(u.l, q["creux"]), S.plus_haut(u.h, q["creux"])))
        dist = np.where(s > 0, X.o[i] - bas[jj], haut[jj] - X.o[i]) + .1 * a
        dist = np.clip(dist, .5 * a, 10 * a)
    k = jj + int(q["duree"])
    fin = np.where(k < len(u), u.fin[np.minimum(k, len(u) - 1)], 1 << 60)
    return dist, np.searchsorted(X.ts, fin), ok & np.isfinite(dist) & (dist > 0)


def denouer(x: dict, c: dict, i=None, s=None, dist=None, duree=None):
    """Simule chaque candidat (ou des entrées données), avec toutes les règles de sortie."""
    X, q, V = x["X"], c["sortie"], x["V"]
    i, s, dist, duree = (x[k] if v is None else v for k, v in (("i", i), ("s", s), ("dist", dist), ("duree", duree)))
    k, pourquoi = np.maximum(duree, i + 1), np.full(len(i), 3)
    if q["inverse"] == "oui":
        for sens in (1, -1):
            contre = x["i"][x["s"] == -sens]
            m = s == sens
            p = np.searchsorted(contre, i[m], "right")
            v = np.where(p < len(contre), contre[np.minimum(p, max(len(contre) - 1, 0))], len(X.ts)) if len(contre) else np.full(m.sum(), len(X.ts))
            pourquoi[m] = np.where(v < k[m], 4, pourquoi[m])
            k[m] = np.minimum(k[m], v)
    if q["soir"] == "oui":
        v = np.searchsorted(X.soir, X.soir[i], "right")
        pourquoi, k = np.where(v < k, 5, pourquoi), np.minimum(k, v)
    suiveur = q["suiveur"] * V.atr_a(X.ts[i]) if q["suiveur"] else None
    sortie, plein, prix, motif, r, frais = simuler(X, i, s, dist, q["objectif"], suiveur, q["equilibre"], np.maximum(k, i + 1))
    return {"i": i, "s": s, "dist": dist, "sortie": sortie, "plein": plein, "prix": prix, "motif": np.where(motif == 3, pourquoi, motif),
            "r": r, "frais": frais}


def un_a_la_fois(y: dict, N: int) -> np.ndarray:
    """Un seul pari ouvert à la fois. Les paris pas finis à la fin de la période ne comptent pas."""
    i, libre, choix, p = y["i"], (y["sortie"] + y["plein"]).tolist(), [], 0
    while p < len(i):
        if y["sortie"][p] >= N:
            break
        choix.append(p)
        p = max(p + 1, int(np.searchsorted(i, libre[p])))
    return np.array(choix, int)


# --- mesure -------------------------------------------------------------------------------------------------
_dossiers: dict[tuple[str, bool], tuple[H.Serie, Dossier]] = {}


def dossier(code: str, base=None, coffre: bool = False) -> Dossier:
    s = H.charger(code, base)
    garde = _dossiers.get((code, coffre))
    if garde and garde[0] is s:
        return garde[1]
    for k in [k for k in _dossiers if k[0] not in H._series]:
        _dossiers.pop(k, None)
    d = Dossier(s if coffre else s.jusqua(COFFRE))
    _dossiers[(code, coffre)] = (s, d)
    return d


def periode(c: dict, coffre: bool) -> tuple[int, int | None]:
    return (COFFRE, None) if coffre else (int(np.datetime64(f"{c['debut']}-01-01", "s").astype("int64")), COFFRE)


def paris(d: Dossier, c: dict, coffre: bool = False) -> tuple[dict, dict]:
    x = candidats(d, c, *periode(c, coffre))
    y = denouer(x, c)
    g = un_a_la_fois(y, len(x["X"].ts))
    return x, {k: v[g] for k, v in y.items()}


def resumer(X: Marchand, y: dict) -> dict:
    """L'essentiel, pour les balayages : nombre de paris, gain moyen en R, solidité."""
    jours = (X.ts[y["i"]] // 86400).tolist()
    st = statistiques(y["r"].tolist(), jours)
    return {"n": st["n"], "moyenne": st["moyenne"], "t": st["t"], "erreur": st["erreur"], "total": float(y["r"].sum()),
            "gagnants": float((y["r"] > 0).mean()) if st["n"] else 0.0, "frais": float(y["frais"].mean()) if st["n"] else 0.0}


def seuil_chance(essais: int) -> float:
    """Solidité (t) que le MEILLEUR de N essais sans valeur n'atteint qu'une fois sur vingt."""
    return LOI.inv_cdf(1 - .05 / max(1, essais))


def compte(X: Marchand, y: dict, c: dict, debut: int) -> dict:
    """Évolution du capital : chaque pari risque un pourcentage fixe, sans dépasser le levier permis."""
    prix, r = X.o[y["i"]], y["r"]
    part = np.minimum(c["risque"] / 100, X.s.m.levier_max * y["dist"] / prix)
    v = c["capital"] * np.cumprod(np.maximum(1 + part * r, 0))
    fin = X.ts[np.minimum(y["sortie"], len(X.ts) - 1)]
    tout = np.r_[c["capital"], v]
    creux = 1 - tout / np.maximum.accumulate(tout)
    ans = max((int(X.ts[-1]) - max(debut, int(X.ts[0]))) / 86400 / 365.25, .01)
    final = float(tout[-1])
    return {"courbe": [[int(a), round(float(b), 2)] for a, b in zip(fin, v)], "euros": np.diff(tout), "final": final, "ans": ans,
            "rendement": (final / c["capital"] - 1) * 100,
            "par_an": ((final / c["capital"]) ** (1 / ans) - 1) * 100 if final > 0 else -100.0,
            "creux": float(creux.max()) * 100, "bride": float((part < c["risque"] / 100 * .999).mean()) if len(r) else 0.0}


def alleger(points: list, n: int = 500) -> list:
    if len(points) <= n:
        return points
    g = np.unique(np.linspace(0, len(points) - 1, n).astype(int))
    return [points[k] for k in g]


def tranches(y: dict, cles: np.ndarray, euros: np.ndarray) -> list[dict]:
    return [{"cle": int(k), "n": int(m.sum()), "moyenne": float(y["r"][m].mean()), "total": float(y["r"][m].sum()),
             "euros": float(euros[m].sum())} for k in np.unique(cles) for m in [cles == k]]


def hasard(x: dict, y: dict, c: dict, debut: int, fin: int | None, tirages: int = 5000) -> dict:
    """Mêmes sorties, même proportion d'achats et de ventes, mais moment d'entrée tiré au sort. Dit si le CHOIX DU
    MOMENT apporte quelque chose, une fois retirés les frais et la pente du marché."""
    X, V, n = x["X"], x["V"], len(y["r"])
    a, z = np.searchsorted(X.ts, [debut, fin or int(X.ts[-1]) + 1])
    if n < 5 or z - a < 1000:
        return {"moyenne": 0.0, "p": 1.0}
    g = np.random.default_rng(7)
    i = np.sort(g.integers(a, z - 1, tirages))
    s = g.choice(y["s"], tirages)
    dist, duree, ok = distances(V, X, c, X.ts[i], s, i)
    w = denouer(x, c, i[ok], s[ok], dist[ok], duree[ok])
    r = w["r"][w["sortie"] < len(X.ts)]
    if len(r) < 100:
        return {"moyenne": 0.0, "p": 1.0}
    z = (float(y["r"].mean()) - float(r.mean())) / math.hypot(float(r.std()) / math.sqrt(n), float(r.std()) / math.sqrt(len(r)))
    return {"moyenne": float(r.mean()), "p": 1 - LOI.cdf(z)}


def voisins(d: Dossier, c: dict) -> list[dict]:
    """Même stratégie, un réglage à la fois un peu plus petit ou plus grand. Une vraie idée ne s'effondre pas."""
    lot = []
    for ou, reglages in (("entree", S.ENTREES[c["entree"]["type"]]["reglages"]), ("sortie", SORTIE)):
        actuel = c["entree"]["p"] if ou == "entree" else c["sortie"]
        for r in reglages:
            if r["genre"] != "nombre" or not actuel[r["cle"]] or r["cle"] in ("tirage", "creux") or (ou == "sortie" and r["cle"] == "duree"):
                continue
            for f in (.8, 1.25):
                v = actuel[r["cle"]] * f
                v = min(r["max"], max(r["min"], v))
                v = (math.floor(v) if f < 1 else math.ceil(v)) if isinstance(actuel[r["cle"]], int) else round(v, 3)
                if v == actuel[r["cle"]]:
                    continue
                e = json.loads(json.dumps(c))
                (e["entree"]["p"] if ou == "entree" else e["sortie"])[r["cle"]] = v
                try:
                    x, y = paris(d, valider(e))
                except Invalide:
                    continue
                if len(y["r"]) >= 10:
                    lot.append({"nom": r["nom"], "valeur": v, "actuel": actuel[r["cle"]], "n": len(y["r"]), "moyenne": float(y["r"].mean())})
    return lot


def tester(c: dict, base=None, coffre: bool = False, essais: int = 1) -> dict:
    """Le test complet d'une stratégie. coffre=True : examen sur les années gardées de côté."""
    d = dossier(c["marche"], base, coffre)
    debut, fin = periode(c, coffre)
    x, y = paris(d, c, coffre)
    X, n = x["X"], len(y["r"])
    res = {"config": c, "coffre": coffre, "debut": max(debut, int(d.s.ts[0])), "fin": min(fin or 1 << 60, int(d.s.ts[-1])), **resumer(X, y),
           "signaux": len(x["i"]), "essais": essais, "seuil": seuil_chance(essais)}
    a = int(np.searchsorted(d.s.ts, debut))
    jour = d.s.unites(86400)
    m = jour.fin > debut
    res["garder"] = {"rendement": float((d.s.c[-1] / d.s.o[a] - 1) * 100),
                     "courbe": alleger([[int(t), round(float(v / d.s.o[a] * c["capital"]), 2)] for t, v in zip(jour.fin[m], jour.c[m])], 400)}
    if not n:
        return {**res, "controles": [], "verdict": "vide"}
    k = compte(X, y, c, debut)
    euros = k.pop("euros")
    entree = X.ts[y["i"]]
    paris_ = H.heures_locales(entree, "Europe/Paris")
    fin_ts = X.ts[np.minimum(y["sortie"], len(X.ts) - 1)] + np.where(y["plein"], X.pas, 0)
    annees = entree.astype("datetime64[s]").astype("datetime64[Y]").astype(int) + 1970
    r, gains, pertes = y["r"], y["r"][y["r"] > 0].sum(), -y["r"][y["r"] < 0].sum()
    pire = en_cours = 0
    for v in r:
        en_cours = en_cours + 1 if v <= 0 else 0
        pire = max(pire, en_cours)
    k["courbe"] = alleger([[res["debut"], c["capital"]], *k["courbe"]])
    res |= k | {
        "facteur": float(gains / pertes) if pertes > 0 else None, "brut": float((r + y["frais"]).mean()),
        "euros_jour": (k["final"] - c["capital"]) / (k["ans"] * 365.25), "duree_h": float(np.median(fin_ts - entree) / 3600), "serie_pertes": pire,
        "par_annee": tranches(y, annees, euros), "par_heure": tranches(y, paris_ % 86400 // 3600, euros),
        "par_jour": tranches(y, (paris_ // 86400 + 3) % 7, euros), "par_sens": tranches(y, y["s"], euros),
        "motifs": {MOTIFS[q]: int((y["motif"] == q).sum()) for q in range(1, 6) if (y["motif"] == q).any()},
        "repartition": np.histogram(np.clip(r, -3, 5), bins=np.arange(-3, 5.25, .5))[0].tolist(),
        "hasard": hasard(x, y, c, debut, fin),
        "paris": [{"ts": int(entree[q]), "fin": int(fin_ts[q]), "sens": int(y["s"][q]), "entree": float(y["s"][q] * (y["s"][q] * X.o[y["i"][q]] + X.demi_ordre[y["i"][q]] + X.gliss)),
                   "dist": float(y["dist"][q]), "sortie": float(y["prix"][q]), "r": float(r[q]), "euros": float(euros[q]),
                   "motif": MOTIFS[y["motif"][q]]} for q in range(max(0, n - 200), n)][::-1],
    }
    if c["frais"] > 0:
        _, w = paris(d, {**c, "frais": c["frais"] * 2}, coffre)
        res["double_frais"] = float(w["r"].mean()) if len(w["r"]) else 0.0
    else:
        res["double_frais"] = None
    res["voisins"] = [] if coffre else voisins(d, c)
    res["controles"] = controles(res)
    ratés = [q for q in res["controles"] if not q["ok"]]
    res["verdict"] = ("reussi" if not ratés else "rate") if coffre else \
        "candidate" if not ratés else "fragile" if res["moyenne"] > 0 and len(ratés) <= 3 else "rejetee"
    return res


def controles(r: dict) -> list[dict]:
    """Les questions qu'un professionnel poserait avant d'y croire."""
    f = lambda v, d=3: f"{v:+.{d}f}".replace(".", ",").replace("-", "−")  # noqa: E731
    g = lambda v, d=1: f"{v:.{d}f}".replace(".", ",").replace("-", "−")  # noqa: E731
    annees = [a for a in r["par_annee"] if a["n"] >= 3]
    bonnes = sum(a["total"] > 0 for a in annees)
    lot = [("Elle gagne après les frais", r["moyenne"] > 0, f"{f(r['moyenne'])} R par pari en moyenne, dont {g(r['frais'], 3)} R de frais déjà retirés")]
    if r["coffre"]:
        lot += [("Le gain de l'examen est net, pas juste au-dessus de zéro", r["t"] >= 1.65, f"solidité t = {g(r['t'], 2)}, il faut 1,65"),
                ("Assez de paris pendant l'examen", r["n"] >= 30, f"{r['n']} paris, il en faut 30"),
                ("Elle fait mieux que des entrées tirées au sort", r["hasard"]["p"] < .05, f"au hasard : {f(r['hasard']['moyenne'])} R par pari")]
    else:
        v = r["voisins"]
        lot += [("Assez de paris pour juger", r["n"] >= 100, f"{r['n']} paris, il en faut 100"),
                (f"Trop solide pour être un coup de chance après {r['essais']} essai{'s' if r['essais'] > 1 else ''}", r["t"] >= r["seuil"],
                 f"solidité t = {g(r['t'], 2)}, il faut {g(r['seuil'], 2)}. Plus tu essaies, plus la barre monte"),
                ("Elle fait mieux que des entrées tirées au sort", r["hasard"]["p"] < .05, f"au hasard, avec les mêmes sorties : {f(r['hasard']['moyenne'])} R par pari"),
                ("Elle gagne la plupart des années", bool(annees) and bonnes >= .6 * len(annees), f"{bonnes} année{'s' if bonnes > 1 else ''} gagnante{'s' if bonnes > 1 else ''} sur {len(annees)}"),
                ("Elle résiste si on change un peu les réglages", bool(v) and sum(q["moyenne"] > 0 for q in v) >= .75 * len(v),
                 f"{sum(q['moyenne'] > 0 for q in v)} variantes voisines gagnantes sur {len(v)}")]
    if r["double_frais"] is not None:
        lot.append(("Elle survit à des frais doublés", r["double_frais"] > 0, f"{f(r['double_frais'])} R par pari"))
    return [{"nom": a, "ok": bool(b), "detail": d} for a, b, d in lot]
