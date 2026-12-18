"""Le chef d'orchestre : fait tourner tout l'Essaim, jour et nuit, sans jamais s'arrêter sur une panne."""
from __future__ import annotations

import ctypes
import json
import math
import sys
import threading
import time
import traceback
from concurrent.futures import ThreadPoolExecutor

from . import agents, coach, indicateurs, prix, robots, risque, socle, sources
from .arene import Arene
from .base import Base
from .claude import Claude, ClaudeIndisponible
from .config import CODES, MARCHES, Reglages
from .temps import a_l_heure, en_date, est_ouvert, lire_heure, maintenant, texte

AGE_PRIX_MAX = 2700          # au-delà de 45 min sans prix, un marché est considéré comme figé (férié, panne)
ABANDON = 1800               # une collecte bloquée depuis 30 min est oubliée, on en relance une autre
ECART_CONSEILS = 600         # jamais deux conseils à moins de 10 minutes
CADENCES = {"prix": 300, "news": 600, "social": 1200, "calendrier": 3600, "barometres": 1800, "comptes": 300}


class Orchestre:
    def __init__(self, base: Base, reglages: Reglages, avec_claude: bool = True, demarrer: bool = True):
        self.base, self.reglages, self.avec_claude = base, reglages, avec_claude
        self.claude, self.arene = Claude(base, reglages), Arene(base, reglages)
        self.arret = threading.Event()
        self._fils: dict[str, tuple[threading.Thread, float]] = {}
        self._finies: set[str] = set()
        self._debut = time.monotonic()
        self._conseil: threading.Thread | None = None
        self._coach_apres = 0.0
        if not demarrer:             # simple consultation : ne rien modifier
            return
        if base.meta("depart") is None:
            base.fixer_meta("depart", maintenant())
        base.ecrire("UPDATE conseils SET etat='interrompu', fin=? WHERE etat='en cours'", maintenant())

    # --- tâches de fond ------------------------------------------------------------------------
    def tache(self, nom: str, f) -> None:
        """Lance f dans son propre fil si sa cadence est échue. Une panne ou un site qui ne répond plus n'arrête
        jamais le reste."""
        if nom not in self._fils:      # après une relance : inutile de redemander ce qui vient d'être lu
            vu = maintenant() - (self.base.meta(f"sources_{nom}") or {}).get("ts", 0)
            if 0 <= vu < CADENCES[nom]:
                self._fils[nom] = (None, time.monotonic() - vu)
                self._finies.add(nom)
        fil, lance = self._fils.get(nom, (None, -1e12))
        age = time.monotonic() - lance
        if age < CADENCES[nom] or (fil and fil.is_alive() and age < ABANDON):
            return

        def travail():
            try:
                f()
            except Exception as e:  # noqa: BLE001
                self.base.noter(f"Collecte « {nom} » en échec : {type(e).__name__} {str(e)[:160]}", "attention")
                self._fils[nom] = (None, time.monotonic() - max(0, CADENCES[nom] - 600))     # nouvel essai dans 10 min au plus
            self._finies.add(nom)

        fil = threading.Thread(target=travail, name=nom, daemon=True)
        self._fils[nom] = (fil, time.monotonic())
        fil.start()

    def attendre_collecte(self, secondes: float = 300) -> None:
        fin = time.monotonic() + secondes
        for fil, _ in list(self._fils.values()):
            if fil:
                fil.join(max(0.0, fin - time.monotonic()))

    def pret(self) -> bool:
        """Premier conseil : seulement quand chaque collecte a été faite une fois (ou après cinq minutes)."""
        return set(CADENCES) - {"comptes"} <= self._finies or time.monotonic() - self._debut > 300

    def collecter(self) -> None:
        b = self.base
        self.tache("prix", lambda: prix.mettre_a_jour(b))
        self.tache("calendrier", lambda: sources.collecter_calendrier(b))
        self.tache("news", lambda: sources.collecter_news(b))
        self.tache("social", lambda: sources.collecter_social(b))
        self.tache("barometres", lambda: sources.collecter_barometres(b))
        if self.pret():
            self.tache("comptes", self.compter)

    def compter(self) -> None:
        """Photographie des comptes pour les courbes."""
        instant, depart = maintenant(), self.base.meta("depart")
        jour = str(en_date(instant).date())
        s = socle.bilan(self.base, depart, self.reglages.capital_socle)
        r = robots.bilan(self.base, depart, self.reglages.capital_labo)
        self.base.fixer_meta("socle", s)
        self.base.fixer_meta("robots", r)
        valeurs = {"essaim": self.arene.valeur(instant), "singe": self.arene.valeur_singe(instant),
                   "socle": s["valeur"], "paresseux": s["paresseux"]} | {x["code"]: x["valeur"] for x in r}
        self.arene.arret(instant)            # une limite franchie entre deux conseils compte aussi
        self.base.ecrire_lot("INSERT INTO courbe VALUES (?,?,?) ON CONFLICT(jour, compte) DO UPDATE SET "
                             "valeur=excluded.valeur", [(jour, k, round(v, 2)) for k, v in valeurs.items()])
        self.base.ecrire_lot("INSERT OR REPLACE INTO valeurs VALUES (?,?,?)",
                             [(instant, k, round(v, 3)) for k, v in valeurs.items()])

    # --- conseil ---------------------------------------------------------------------------------
    def fiches(self) -> dict[str, dict]:
        instant, lot = maintenant(), {}
        for c in self.marches_vivants(instant):
            try:
                f = indicateurs.fiche(self.base, c, instant)
            except Exception as e:  # noqa: BLE001  (un marché en panne n'empêche pas les autres)
                b = f"{type(e).__name__} {str(e)[:120]}"
                self.base.noter(f"Fiche de {MARCHES[c].nom} impossible : {b}", "attention")
                continue
            if f:
                lot[c] = indicateurs.arrondir(f, MARCHES[c].decimales)
        return lot

    def marches_vivants(self, instant: int) -> list[str]:
        """Marchés ouverts dont les prix arrivent. Un jour férié, les prix figés écartent le marché."""
        return [c for c in CODES if est_ouvert(c, instant)
                and prix.age_dernier_prix(self.base, c, instant) <= AGE_PRIX_MAX]

    def conseil(self, declencheur: str) -> dict:
        """Un tour complet : lire, décider, contester, contrôler, trader."""
        b = self.base
        fiches = self.fiches()
        if not fiches:
            return {"etat": "aucun marché ouvert"}
        numero = b.ecrire("INSERT INTO conseils (ts, declencheur) VALUES (?,?)", maintenant(), declencheur)
        b.noter(f"Conseil {numero} ({declencheur}) : {', '.join(fiches)}")
        try:
            bilan = self._conseil_interne(numero, fiches)
        except ClaudeIndisponible as e:
            bilan = {"etat": "interrompu", "resume": f"Claude indisponible : {e}"}
        except Exception as e:  # noqa: BLE001
            traceback.print_exc()
            bilan = {"etat": "erreur", "resume": f"{type(e).__name__} {str(e)[:200]}"}
        b.ecrire("UPDATE conseils SET etat=?, resume=?, fin=? WHERE id=?", bilan["etat"], bilan["resume"], maintenant(),
                 numero)
        b.noter(f"Conseil {numero} {bilan['etat']} : {bilan['resume']}")
        return bilan | {"numero": numero}

    def _conseil_interne(self, numero: int, fiches: dict) -> dict:
        b, rapports, pannes = self.base, {}, []

        def travail(agent):
            try:
                return agent, agents.lire(self.claude, agent, numero, fiches)
            except ClaudeIndisponible as e:
                return agent, str(e)

        with ThreadPoolExecutor(len(agents.LECTEURS)) as ex:
            for agent, r in ex.map(travail, agents.LECTEURS):
                if isinstance(r, dict):
                    rapports[agent] = r
                else:
                    pannes.append(r)
        if len(rapports) < 3:
            raise ClaudeIndisponible(f"{len(rapports)} lecteurs sur 4 ont répondu ({pannes[0] if pannes else '?'})")

        fiabilite = {a: self.arene.fiabilite_texte(a) for a in agents.LECTEURS}
        ouverts, compte = self.arene.ouverts(), self.arene.compte()
        places = (f"{max(0, int(self.reglages.risque['positions_max']) - len(ouverts))} position(s), "
                  f"{max(0, int(self.reglages.risque['trades_max_jour']) - compte['trades_jour'])} trade(s) encore "
                  f"possibles aujourd'hui, {compte['trades_jour']} déjà pris")
        d = agents.decider(self.claude, rapports, fiches, ouverts, fiabilite, places)
        instant = maintenant()
        b.ecrire("INSERT INTO rapports (conseil, agent, ts, version, contenu) VALUES (?,?,?,?,?)", numero, "stratege",
                 instant, agents.consigne(b, "stratege")[0], json_texte(d))

        numeros, fermes = {t["id"] for t in ouverts if t["ferme_ts"] is None}, 0
        for f in d["fermetures"]:
            if f["numero"] in numeros:
                numeros.discard(f["numero"])
                fermes += 1
                b.ecrire("UPDATE trades SET ferme_ts=?, ferme_raison=? WHERE id=? AND ferme_ts IS NULL", instant,
                         f["raison"][:400], f["numero"])
        props, vus = [], set()
        for p in d["propositions"]:
            if p["marche"] in fiches and p["marche"] not in vus:
                vus.add(p["marche"])
                props.append(p)
        pris = self._trader(numero, props, rapports, fiches, fiabilite) if props else 0
        return {"etat": "terminé", "resume": f"paris proposés : {len(props)}, pris : {pris}, fermés : {fermes}"}

    def _trader(self, numero: int, props: list[dict], rapports: dict, fiches: dict, fiabilite: dict) -> int:
        b = self.base
        try:
            verdicts = agents.contester(self.claude, props, rapports, fiches, fiabilite)
            b.ecrire("INSERT INTO rapports (conseil, agent, ts, version, contenu) VALUES (?,?,?,?,?)", numero, "avocat",
                     maintenant(), agents.consigne(b, "avocat")[0], json_texte(verdicts))
        except ClaudeIndisponible as e:
            b.noter(f"Avocat du diable absent, aucun trade pris : {e}", "attention")
            verdicts = {}
        pris = 0
        for i, p in enumerate(props, 1):
            instant = maintenant()
            evs = sources.evenements(b, instant - 3600, instant + 21 * 86400, ("High",))
            plan = risque.preparer(p, fiches[p["marche"]], instant, evs, self.reglages)
            compte, ouverts = self.arene.compte(instant), self.arene.ouverts(instant)
            compte |= {"arret": self.arene.arret(instant, compte), "calendrier_ok": sources.calendrier_a_jour(b, instant)}
            plan["risque_eur"] = math.floor(self.reglages.risque["risque_par_trade"] * compte["valeur"] * 100) / 100
            v = verdicts.get(i)
            if v is None:
                refus = "absent : pas de verdict de l'avocat"
            elif not v["garder"]:
                refus = f"avocat : {v['objection'][:400]}"
            else:
                motif = risque.examiner(plan, compte, ouverts, instant, evs, self.reglages)
                refus = f"risque : {motif}" if motif else None
            b.ecrire("INSERT INTO trades (conseil, ts, marche, sens, horizon, dist_sl, objectif_r, expire, genre, refus,"
                     " risque_eur, conviction, proba, raison, objection, version) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                     numero, instant, plan["marche"], plan["sens"], plan["horizon"], plan["dist_sl"], plan["objectif_r"],
                     plan["expire"], "fantome" if refus else "reel", refus, plan["risque_eur"], plan["conviction"],
                     plan["proba"], plan["raison"][:800], (v or {}).get("objection", "")[:800],
                     agents.consigne(b, "stratege")[0])
            sens = "achat" if plan["sens"] > 0 else "vente"
            b.noter(f"{sens} {plan['marche']} {plan['horizon']} : " + (f"refusé ({refus})" if refus else
                    f"PRIS, {plan['risque_eur']:.2f} € fictifs risqués"))
            pris += refus is None
        return pris

    # --- quand réunir le conseil ? --------------------------------------------------------------
    def raison_de_reunir(self, instant: int) -> str | None:
        d, h = en_date(instant), self.reglages.horaires
        dernier = self.base.un("SELECT MAX(ts) AS t FROM conseils")["t"] or 0
        age = instant - dernier
        if age < ECART_CONSEILS or not a_l_heure(instant, lire_heure(h["debut"])) <= instant < a_l_heure(
                instant, lire_heure(h["fin"])):
            return None
        ouverts = self.marches_vivants(instant)
        if not ouverts:
            return None
        if all(MARCHES[c].famille == "crypto" for c in ouverts):
            return "cryptos seules" if age >= int(h["minutes_conseil_weekend"]) * 60 else None
        if age >= self.reglages.minutes_conseil * 60:
            return "rendez-vous régulier"
        devises = {x for c in ouverts for x in MARCHES[c].devises}
        for e in sources.evenements(self.base, instant - 1500, instant - 420, ("High",)):
            if e["devise"] in devises and e["ts"] + 420 > dernier:
                return f"annonce : {e['devise']} {e['titre']}"
        for c in ouverts:
            b = prix.bougies(self.base, c, instant - 2 * 86400)
            if len(b) > 200 and instant - b.index[-1] < 1500 and b.index[-1] > dernier:
                atr = indicateurs.atr(prix.regrouper(b, 3600))
                if atr > 0 and abs(b["c"].iloc[-1] - b["c"].iloc[-4]) > 1.8 * atr:
                    return f"mouvement brusque sur {MARCHES[c].nom}"
        return None

    def coach_du_soir(self, instant: int) -> bool:
        jour = str(en_date(instant).date())
        if instant < a_l_heure(instant, lire_heure(self.reglages.horaires["heure_coach"])) or \
                self.base.meta("coach_jour") == jour or self.claude.empechement() or time.monotonic() < self._coach_apres:
            return False
        self.base.fixer_meta("coach_jour", jour)
        try:
            r = coach.revue(self.claude, self.arene)
            self.base.noter(f"Revue du coach faite, {sum(c['applique'] for c in r['changements'])} changement(s) appliqué(s)")
        except ClaudeIndisponible as e:
            self.base.fixer_meta("coach_jour", None)
            self._coach_apres = time.monotonic() + 900        # nouvel essai dans un quart d'heure
            self.base.noter(f"Revue du coach reportée : {e}", "attention")
        except Exception as e:  # noqa: BLE001
            self.base.noter(f"Revue du coach en erreur : {type(e).__name__} {str(e)[:200]}", "attention")
        return True

    def _proteger(self, f, *args) -> None:
        try:
            f(*args)
        except Exception as e:  # noqa: BLE001
            traceback.print_exc()
            self.base.noter(f"Conseil ou revue en erreur : {type(e).__name__} {str(e)[:200]}", "attention")

    def _travail_claude(self, instant: int) -> None:
        if not self.pret() or self._conseil and self._conseil.is_alive():
            return
        raison = None if self.claude.empechement() else self.raison_de_reunir(instant)
        if raison:
            self._conseil = threading.Thread(target=self._proteger, args=(self.conseil, raison), daemon=True)
            self._conseil.start()
        elif instant >= a_l_heure(instant, lire_heure(self.reglages.horaires["heure_coach"])):
            self._conseil = threading.Thread(target=self._proteger, args=(self.coach_du_soir, instant), daemon=True)
            self._conseil.start()

    def tourner(self) -> None:
        veille(self.reglages.empecher_veille)
        self.base.noter(f"Essaim démarré, mode {self.reglages.mode}, argent fictif, "
                        f"{texte(maintenant())} heure de Paris")
        try:
            while not self.arret.is_set():
                try:
                    self.collecter()
                    self.base.fixer_meta("battement", maintenant())
                    if self.avec_claude:
                        self._travail_claude(maintenant())
                except Exception as e:  # noqa: BLE001
                    traceback.print_exc()
                    self.base.noter(f"Erreur de boucle : {type(e).__name__} {str(e)[:200]}", "attention")
                for _ in range(20):           # par petits pas : sous Windows, Ctrl+C attend la fin de chaque pause
                    if self.arret.wait(1):
                        break
        finally:
            veille(False)


def json_texte(x) -> str:
    return json.dumps(x, ensure_ascii=False)


def veille(empecher: bool) -> None:
    """Empêche (ou réautorise) la mise en veille de Windows tant que l'Essaim tourne."""
    if sys.platform == "win32":
        ctypes.windll.kernel32.SetThreadExecutionState(0x80000001 if empecher else 0x80000000)
