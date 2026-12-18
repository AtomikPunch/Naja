"""L'arène : suit les trades, fabrique le singe, mesure qui a vraiment du talent.

Le singe : pour chaque trade de l'Essaim, on simule aussi le pari INVERSE (même instant, même stop, même
objectif). Un singe qui tire à pile ou face gagne en moyenne la moyenne des deux. C'est donc le singe
« moyen », sans la part de chance d'un tirage particulier. Battre ce singe, c'est savoir choisir un sens.
"""
from __future__ import annotations

import math

import numpy as np

from . import prix
from .base import Base
from .config import MARCHES, Reglages
from .courtier import Plan, Suivi, inverse, simuler
from .temps import debut_jour, debut_semaine, en_date, maintenant

# Protocole écrit avant le premier trade (voir PROTOCOLE.md). Ne pas assouplir après coup.
POINTS_DE_CONTROLE = (100, 200, 400)
T_EXIGE = 2.5
JOURS_EXIGES = 90
HORIZON_AVIS = 86400


def statistiques(x: list[float], groupes: list | None = None) -> dict:
    """Moyenne, erreur et t. Avec `groupes`, les valeurs d'un même groupe ne comptent pas comme des preuves
    séparées : trois paris pris le même jour gagnent ou perdent souvent ensemble."""
    n = len(x)
    if groupes is not None and n:
        moy, sommes = float(np.mean(x)), {}
        for v, g in zip(x, groupes):
            sommes[g] = sommes.get(g, 0.0) + v - moy
        k = len(sommes)
        err = math.sqrt(sum(s * s for s in sommes.values()) * k / (k - 1)) / n if k > 1 else 0.0
        return {"n": n, "moyenne": moy, "t": moy / err if err > 1e-12 else 0.0, "erreur": err}
    if n == 0:
        return {"n": 0, "moyenne": 0.0, "t": 0.0, "erreur": 0.0}
    moy = float(np.mean(x))
    if n < 2:
        return {"n": n, "moyenne": moy, "t": 0.0, "erreur": 0.0}
    err = float(np.std(x, ddof=1) / math.sqrt(n))
    return {"n": n, "moyenne": moy, "t": moy / err if err > 1e-12 else 0.0, "erreur": err}


class Arene:
    def __init__(self, base: Base, reglages: Reglages):
        self.base, self.reglages = base, reglages
        self._clos: dict[tuple[int, bool], tuple[Suivi, str]] = {}     # trades finis ou annulés, dans les deux sens
        self._avis: dict[int, tuple[dict, str, int]] = {}
        self._corrections = len(base.corrections)

    def _rafraichir(self) -> None:
        """Une bougie en retard a comblé un trou, ou un contrat a changé : les résultats gardés sont refaits."""
        nouvelles = self.base.corrections[self._corrections:]
        self._corrections += len(nouvelles)
        for marche, ts in nouvelles:
            for cle, (s, m) in list(self._clos.items()):
                if m == marche and s.sortie_ts >= ts:
                    self._clos.pop(cle, None)
            for cle, (_, m, emis) in list(self._avis.items()):
                if m == marche and emis + 5 * 86400 >= ts:
                    self._avis.pop(cle, None)

    # --- suivi d'un trade ----------------------------------------------------------------------
    def suivi(self, t: dict, instant: int, contraire: bool = False) -> Suivi:
        """État du trade tel qu'on pouvait le connaître à `instant`."""
        self._rafraichir()
        cle = (t["id"], contraire)
        fini = self._clos.get(cle)
        if fini and fini[0].sortie_ts <= instant:
            return fini[0]
        plan = Plan(MARCHES[t["marche"]], t["sens"], t["dist_sl"], t["objectif_r"], t["ts"], t["expire"], t["ferme_ts"])
        # inutile de lire au-delà de la première bougie après l'échéance : elle ferme le trade quoi qu'il arrive
        derniere = self.base.un("SELECT MIN(ts) AS t FROM bougies WHERE marche=? AND ts>=?", t["marche"], t["expire"])["t"]
        jusqua = instant - prix.PAS + 1 if derniere is None else min(instant - prix.PAS, derniere) + 1
        b = prix.bougies(self.base, t["marche"], t["ts"], jusqua, repere=t["ts"])
        deux = {False: simuler(plan, b, instant), True: simuler(inverse(plan), b, instant)}
        for sens, s in deux.items():
            if s.statut in ("clos", "annule"):
                self._clos[(t["id"], sens)] = (s, t["marche"])
        return deux[contraire]

    def trades(self, genre: str = "reel", instant: int | None = None) -> list[dict]:
        instant = instant or maintenant()
        lot = []
        for t in self.base.lire("SELECT * FROM trades WHERE genre=? AND ts<=? ORDER BY id", genre, instant):
            s = self.suivi(t, instant)
            lot.append({**t, "statut": s.statut, "motif": s.motif, "entree": s.entree, "entree_ts": s.entree_ts,
                        "sl": s.sl, "tp": s.tp, "sortie": s.sortie, "sortie_ts": s.sortie_ts, "r": s.r,
                        "frais_r": s.frais_r, "dernier": s.dernier, "eur": s.r * t["risque_eur"]})
        return lot

    def ouverts(self, instant: int | None = None) -> list[dict]:
        lot = [t for t in self.trades("reel", instant) if t["statut"] in ("ouvert", "attente")]
        for t in lot:
            p = prix.dernier_prix(self.base, t["marche"])
            t["prix"] = t["entree"] or (p[0] if p else t["dist_sl"])
        return lot

    # --- comptes ---------------------------------------------------------------------------------
    def valeur(self, instant: int) -> float:
        return self.reglages.capital_labo + sum(t["eur"] for t in self.trades("reel", instant))

    def compte(self, instant: int | None = None) -> dict:
        instant = instant or maintenant()
        v = self.valeur(instant)
        jour, semaine = self.valeur(debut_jour(instant)), self.valeur(debut_semaine(instant))
        reprise = self.base.meta("reprise") or {"jour": "", "valeur": self.reglages.capital_labo}
        sommet = max([reprise["valeur"], v] + [x["valeur"] for x in self.base.lire(
            "SELECT valeur FROM courbe WHERE compte='essaim' AND jour>?", reprise["jour"])])
        n = self.base.un("SELECT COUNT(*) AS n FROM trades WHERE genre='reel' AND ts>=? AND ts<=?",
                         debut_jour(instant), instant)["n"]
        perte = lambda ref: max(0.0, (ref - v) / ref)  # noqa: E731
        return {"valeur": v, "perte_jour": perte(jour), "perte_semaine": perte(semaine),
                "perte_totale": perte(sommet), "gain_jour": v - jour, "trades_jour": n}

    def arret(self, instant: int | None = None, compte: dict | None = None) -> str | None:
        """Limites de perte. Une fois franchie, une limite reste fermée jusqu'au lendemain, jusqu'au lundi, ou
        jusqu'à ta décision (perte totale) : si un pari ouvert remonte, on ne recommence pas pour autant."""
        instant = instant or maintenant()
        c, r = compte or self.compte(instant), self.reglages.risque
        arrets = self.base.meta("arrets") or {}
        periodes = {"total": 0, "semaine": debut_semaine(instant), "jour": debut_jour(instant)}
        nouveaux = {k: p for k, p in periodes.items() if c[f"perte_{'totale' if k == 'total' else k}"] >=
                    r[f"perte_{'totale' if k == 'total' else k}_max"] and arrets.get(k) != p}
        if nouveaux:
            arrets |= nouveaux
            self.base.fixer_meta("arrets", arrets)
            self.base.noter(f"Limite de perte franchie ({', '.join(nouveaux)}) : plus de nouveau pari", "attention")
        textes = {"total": "le labo a perdu trop : arrêt total, il faut une décision humaine",
                  "semaine": "perte maximale de la semaine atteinte", "jour": "perte maximale du jour atteinte"}
        return next((textes[k] for k, p in periodes.items() if arrets.get(k) == p), None)

    def reprendre(self) -> None:
        """Décision humaine après un arrêt total : la limite de 20 % repart de la valeur actuelle."""
        instant = maintenant()
        self.base.fixer_meta("reprise", {"jour": str(en_date(instant).date()), "valeur": self.valeur(instant)})
        self.base.fixer_meta("arrets", {})
        self.base.noter("Reprise du labo décidée à la main")

    def valeur_singe(self, instant: int) -> float:
        total = self.reglages.capital_labo
        for t in self.base.lire("SELECT * FROM trades WHERE genre='reel' AND ts<=?", instant):
            total += t["risque_eur"] * (self.suivi(t, instant).r + self.suivi(t, instant, True).r) / 2
        return total

    # --- mesures ---------------------------------------------------------------------------------
    def paires(self, genre: str = "reel", instant: int | None = None) -> list[dict]:
        """Trades terminés dans les deux sens : le résultat et son écart avec le singe moyen."""
        instant = instant or maintenant()
        lot = []
        for t in self.trades(genre, instant):
            contraire = self.suivi(t, instant, True)
            if t["statut"] == "clos" and contraire.statut == "clos":
                lot.append({**t, "ecart": (t["r"] - contraire.r) / 2})
        return lot

    def verdict(self, instant: int | None = None) -> dict:
        instant = instant or maintenant()
        p = self.paires("reel", instant)
        gain, talent = self.juger(p)
        depart = self.base.meta("depart", instant)
        jours = (instant - depart) / 86400
        n, faits = len(p), self._controles(p, instant)
        palier = next((k for k in POINTS_DE_CONTROLE if k not in faits), POINTS_DE_CONTROLE[-1])
        controle = faits[max(faits)] if faits else None
        reussi = bool(controle and controle["t_gain"] >= T_EXIGE and controle["t_talent"] >= T_EXIGE and jours >= JOURS_EXIGES)
        gagnants = [x for x in p if x["r"] > 0]
        return {"n": n, "gain": gain, "talent": talent, "jours": jours, "prochain_palier": palier,
                "controle": controle, "reussi": reussi, "t_exige": T_EXIGE, "jours_exiges": JOURS_EXIGES,
                "taux_gagnants": len(gagnants) / n if n else 0.0,
                "frais_r": float(np.mean([x["frais_r"] for x in p])) if n else 0.0,
                "proba_annoncee": float(np.mean([x["proba"] for x in p])) if n else 0.0,
                "objectifs_atteints": 100 * sum(x["motif"] == "objectif" for x in p) / n if n else 0.0}

    @staticmethod
    def juger(p: list[dict]) -> tuple[dict, dict]:
        jours = [str(en_date(x["ts"]).date()) for x in p]
        return statistiques([x["r"] for x in p], jours), statistiques([x["ecart"] for x in p], jours)

    def _controles(self, p: list[dict], instant: int) -> dict[int, dict]:
        """Points de contrôle. Chacun porte sur les k premiers trades DÉCIDÉS, attend qu'ils soient tous terminés
        (et leurs jumeaux aussi), puis se calcule une seule fois et ne change plus jamais."""
        faits = {int(k): v for k, v in (self.base.meta("controles") or {}).items()}
        restants = [k for k in POINTS_DE_CONTROLE if k not in faits and len(p) >= k]
        if restants:
            finis = {x["id"]: x for x in p}
            decides = [t["id"] for t in self.trades("reel", instant) if t["statut"] != "annule"]
            for k in restants:
                if all(i in finis for i in decides[:k]):
                    g, s = self.juger([finis[i] for i in decides[:k]])
                    faits[k] = {"palier": k, "t_gain": g["t"], "t_talent": s["t"], "gain": g["moyenne"],
                                "talent": s["moyenne"], "ts": instant}
                    self.base.fixer_meta("controles", faits)
        return faits

    def refus_juges(self, instant: int | None = None) -> list[dict]:
        """Trades refusés puis terminés : un seul par marché, par sens et par jour. Une même idée refusée à chaque
        conseil de la journée n'est pas une nouvelle preuve."""
        vus, lot = set(), []
        for t in self.paires("fantome", instant):
            cle = (t["marche"], t["sens"], en_date(t["ts"]).date(), (t["refus"] or "").split(" ")[0])
            if cle not in vus:
                vus.add(cle)
                lot.append(t)
        return lot

    def filtres(self, instant: int | None = None) -> dict:
        """Les trades refusés auraient-ils perdu ? Un bon filtre refuse des trades perdants."""
        f = self.refus_juges(instant)
        return {k: statistiques([x["r"] for x in f if (x["refus"] or "").startswith(k)]) for k in ("avocat", "risque")}

    # --- fiabilité des lecteurs --------------------------------------------------------------------
    def avis_juges(self, agent: str, instant: int | None = None) -> list[dict]:
        """Un avis par marché et par jour (le premier), jugé 24 h plus tard en ATR journaliers. Si le marché est
        fermé à ce moment-là (week-end), le juge est le premier prix à la réouverture."""
        instant = instant or maintenant()
        self._rafraichir()
        lot, vus = [], set()
        for a in self.base.lire("SELECT * FROM avis WHERE agent=? AND ts<=? ORDER BY ts, id", agent,
                                instant - HORIZON_AVIS - 1800):
            cle = (a["marche"], en_date(a["ts"]).date())
            if cle in vus:
                continue
            vus.add(cle)
            if a["id"] not in self._avis:
                mouvement = self._mouvement(a, instant)
                if mouvement is None:
                    continue
                self._avis[a["id"]] = ({"mouvement": mouvement, "points": a["score"] / 100 * mouvement}, a["marche"], a["ts"])
            lot.append({**a, **self._avis[a["id"]][0], "jour": str(cle[1])})
        return lot

    def _mouvement(self, a: dict, instant: int) -> float | None:
        """Mouvement du marché dans les 24 h après l'avis, en ATR. None tant qu'on ne peut pas juger."""
        premiere = "SELECT MIN(ts) AS t FROM bougies WHERE marche=? AND ts>=? AND ts<=?"
        debut = self.base.un(premiere, a["marche"], a["ts"], a["ts"] + 5400)["t"]
        but = a["ts"] + HORIZON_AVIS
        fin = self.base.un(premiere, a["marche"], but, min(instant - prix.PAS, but + 4 * 86400))["t"]
        if debut is None or fin is None:
            return None
        b = prix.bougies(self.base, a["marche"], debut, fin + 1, repere=a["ts"])
        return float((b["o"].iloc[-1] - b["o"].iloc[0]) / a["atr"])

    def fiabilite(self, agent: str, version: int | None = None, instant: int | None = None) -> dict:
        lot = [a for a in self.avis_juges(agent, instant) if version is None or a["version"] == version]
        nets = [a for a in lot if abs(a["score"]) >= 20 and a["mouvement"] != 0]
        justes = sum(a["score"] * a["mouvement"] > 0 for a in nets)
        par_jour: dict[str, list[float]] = {}
        for a in lot:                          # les marchés bougent ensemble : on compte en jours
            par_jour.setdefault(a["jour"], []).append(a["points"])
        return {"avis": len(lot), "nets": len(nets), "justes": justes / len(nets) if nets else 0.0,
                "jours": statistiques([float(np.mean(v)) for v in par_jour.values()])}

    def fiabilite_texte(self, agent: str) -> str:
        f = self.fiabilite(agent)
        if f["nets"] < 10:
            return f"pas encore mesurée ({f['nets']} avis nets jugés)"
        fin = "" if f["nets"] >= 60 else ", échantillon encore petit"
        return f"{f['justes'] * 100:.0f} % de bons sens sur {f['nets']} avis nets{fin} (50 % = pile ou face)"
