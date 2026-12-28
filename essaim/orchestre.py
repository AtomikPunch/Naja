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

from . import agents, analyses, apprentissage, coach, indicateurs, prix, robots, risque, socle, sources
from .arene import Arene
from .base import Base
from .claude import Claude, ClaudeIndisponible
from .config import ACTIONS, CODES, MARCHES, Reglages
from .temps import a_l_heure, en_date, est_ouvert, lire_heure, maintenant, texte

AGE_PRIX_MAX = 2700          # au-delà de 45 min sans prix, un marché est considéré comme figé (férié, panne)
ABANDON = 1800               # une collecte bloquée depuis 30 min est oubliée, on en relance une autre
ECART_CONSEILS = 600         # jamais deux conseils à moins de 10 minutes
CADENCES = {"prix": 300, "news": 600, "social": 1200, "calendrier": 3600, "barometres": 1800, "paris_publics": 3600,
            "positions": 3600, "resultats": 43200, "archive": 3600, "comptes": 300}
INDISPENSABLES = {"prix", "news", "social", "calendrier", "barometres"}      # attendues avant le premier conseil
LECTRICES_MIN = 5                # en dessous, trop d'yeux manquent : pas de décision
PARIS_PAR_CONSEIL = 5            # examinés par l'avocate et les juges
SECOUSSE = 3.0                   # mouvement en 15 minutes, en ATR horaires, qui réunit un conseil sans attendre
URGENCES_MAX = 8                 # conseils hors rendez-vous par jour : avec 32 marchés, il y en a toujours un qui bouge


class Orchestre:
    def __init__(self, base: Base, reglages: Reglages, avec_claude: bool = True, demarrer: bool = True,
                 archive: Base | None = None):
        self.base, self.reglages, self.avec_claude, self.archive = base, reglages, avec_claude, archive
        self.claude, self.arene = Claude(base, reglages), Arene(base, reglages)
        self.mesure = apprentissage.Mesure(base)
        self.arret = threading.Event()
        self._fils: dict[str, tuple[threading.Thread, float]] = {}
        self._finies: set[str] = set()
        self._debut = time.monotonic()
        self._conseil: threading.Thread | None = None
        self._coach_apres = self._autopsie_apres = 0.0
        self._corr, self._voix = None, {}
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
        return INDISPENSABLES <= self._finies or time.monotonic() - self._debut > 300

    def collecter(self) -> None:
        b = self.base
        self.tache("prix", lambda: prix.mettre_a_jour(b))
        self.tache("calendrier", lambda: sources.collecter_calendrier(b))
        self.tache("news", lambda: sources.collecter_news(b))
        self.tache("social", lambda: sources.collecter_social(b))
        self.tache("barometres", lambda: sources.collecter_barometres(b))
        self.tache("paris_publics", lambda: sources.collecter_paris_publics(b))
        self.tache("positions", lambda: sources.collecter_positions_crypto(
            b, {c: m.binance for c, m in MARCHES.items() if m.binance}))
        self.tache("resultats", lambda: sources.collecter_resultats(b, ACTIONS))
        if self.archive:
            self.tache("archive", self.suivre_archive)
        if self.pret():
            self.tache("comptes", self.compter)

    def suivre_archive(self) -> None:
        """La saison précédente est finie, mais ses derniers paris vont jusqu'au bout : on continue de leur donner des prix."""
        vieux = Arene(self.archive, self.reglages)
        ouverts = vieux.ouverts()
        if ouverts:
            prix.mettre_a_jour(self.archive, sorted({t["marche"] for t in ouverts}))
        lot = vieux.trades("reel")
        finis = [t for t in lot if t["statut"] == "clos"]
        self.base.fixer_meta("archive", {
            "paris": len([t for t in lot if t["statut"] != "annule"]), "ouverts": len(vieux.ouverts()), "finis": len(finis),
            "resultat": round(sum(t["eur"] for t in lot), 2), "gagnants": sum(t["r"] > 0 for t in finis),
            "debut": self.archive.meta("depart"), "fin": max((t["ts"] for t in lot), default=None)})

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
        b.noter(f"Conseil {numero} ({declencheur}) : {len(fiches)} marchés ouverts")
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

    def _equipe(self, f, noms: list[str]) -> tuple[dict, list[str]]:
        """Fait travailler plusieurs agents en même temps. Rend (réponses par agent, pannes). Une panne n'arrête personne."""
        reponses, pannes = {}, []

        def un(nom):
            try:
                return nom, f(nom)
            except ClaudeIndisponible as e:
                return nom, str(e)
            except (KeyError, TypeError, ValueError) as e:             # réponse mal formée malgré le format imposé
                self.base.noter(f"Réponse illisible de {agents.NOMS.get(nom, nom)} : {type(e).__name__} {str(e)[:120]}", "attention")
                return nom, "réponse illisible"

        if noms:
            with ThreadPoolExecutor(len(noms)) as ex:
                for nom, r in ex.map(un, noms):
                    if isinstance(r, dict):
                        reponses[nom] = r
                    else:
                        pannes.append(r)
        return reponses, pannes

    def preparer_tour(self, numero: int, fiches: dict) -> agents.Tour:
        """Tout ce que le code sait calculer avant que les agents ne commencent."""
        b, instant, codes = self.base, maintenant(), list(fiches)
        self._corr = analyses.correlations(b, list(CODES), instant)
        heures = {}
        for c in codes:
            h = prix.regrouper(prix.bougies(b, c, instant - 4 * 86400, instant), 3600)["c"].iloc[-30:]
            heures[c] = [round(float(x), MARCHES[c].decimales) for x in h]
        fiab = {a: self.arene.fiabilite(a + agents.APRES_DEBAT if a in agents.SPECIALISTES else a) for a in agents.AVISEURS}
        self._voix = {a: apprentissage.poids(f) for a, f in fiab.items()}
        bulletins = {a: self.arene.fiabilite_texte(a + agents.APRES_DEBAT if a in agents.SPECIALISTES else a) for a in agents.AVISEURS}
        # gardé pour le tableau de bord : ces calculs relisent tous les avis, inutile de les refaire à chaque affichage
        b.fixer_meta("notes_agents", {a: {"fiabilite": bulletins.get(a, ""), "voix": self._voix.get(a), "defauts": apprentissage.defauts(b, a, instant)}
                                      for a in (*agents.AVISEURS, *agents.STRATEGES, *agents.JUGES)})
        b.fixer_meta("notes_duels", {str(d["id"]): apprentissage.score_duel(self.mesure, d, instant) for d in apprentissage.duels(b)})
        return agents.Tour(numero, instant, fiches, analyses.liens(self._corr, fiches), analyses.passe(b, fiches, instant),
                           analyses.positions_fonds(codes), bulletins, heures, {}, {}, self.arene.ouverts())

    def _conseil_interne(self, numero: int, fiches: dict) -> dict:
        b, t = self.base, self.preparer_tour(numero, fiches)

        # 1. lecture, avec les duels : la version à l'essai lit la même chose au même moment, sans rien décider
        essais = {f"{d['agent']}~{d['id']}": d for d in apprentissage.duels(b)}
        def lecture(nom):
            return agents.lire(self.claude, nom.split("~")[0], t, essais.get(nom))
        lus, pannes = self._equipe(lecture, agents.LECTEURS + [e for e, d in essais.items() if d["agent"] in agents.LECTEURS])
        t.rapports |= {a: r for a, r in lus.items() if "~" not in a}
        if len(t.rapports) < LECTRICES_MIN:
            raise ClaudeIndisponible(f"{len(t.rapports)} lectrices sur {len(agents.LECTEURS)} ont répondu ({pannes[0] if pannes else '?'})")

        # 2. spécialistes, puis 3. débat : chacune lit les autres, répond et corrige
        presentes = [a for a in agents.SPECIALISTES if any(c in fiches for c in agents.AGENTS[a].marches)]
        def etude(nom):
            return agents.etudier(self.claude, nom.split("~")[0], t, essais.get(nom))
        vus, _ = self._equipe(etude, presentes + [e for e, d in essais.items() if d["agent"] in presentes])
        t.rapports |= {a: r for a, r in vus.items() if "~" not in a}
        parlent = [a for a in presentes if a in t.rapports]
        if len(parlent) > 1:
            debat, _ = self._equipe(lambda nom: agents.debattre(self.claude, nom, t), parlent)
            t.rapports |= {a + agents.APRES_DEBAT: r for a, r in debat.items()}
        t.consensus = apprentissage.consensus(t.rapports, self._voix, fiches)
        b.ecrire_lot("INSERT OR REPLACE INTO consensus VALUES (?,?,?,?,?)",
                     [(numero, c, x["valeur"], x["accord"], x["voix"]) for c, x in t.consensus.items()])

        # 4. stratégie
        instant = maintenant()
        compte, evs = self._compte(instant), self._evenements(instant)
        r, n = self.reglages.risque, len(t.ouverts)
        t.places = (f"{max(0, int(r['positions_max']) - n)} position(s), {max(0, int(r['trades_max_jour']) - compte['trades_jour'])} "
                    f"pari(s) encore possibles aujourd'hui, {compte['trades_jour']} déjà pris")
        interdits = self._interdits(fiches, compte, t.ouverts, instant, evs)
        t.impossibles = "\n".join(f"- {'achat' if sens > 0 else 'vente'} {c} : {m}" for (c, sens), m in interdits.items())
        complet = all((c, sens) in interdits for c in fiches for sens in (1, -1))        # rien n'est permis : inutile de demander
        cahier, lecons = coach.cahier(b), apprentissage.lecons(b)
        paires = apprentissage.par_stratege(b, self.arene.trades("reel"))

        def strategie(nom):
            if nom == "gestion":
                return agents.surveiller(self.claude, t)
            derniers = "\n".join(f"- {'achat' if x['sens'] > 0 else 'vente'} {x['marche']} : {x['r']:+.2f} R, {x['motif'] or 'en cours'}"
                                 for x in paires[nom][-8:])
            return agents.decider(self.claude, nom, t, lecons, cahier, derniers)
        idees, pannes = self._equipe(strategie, ([] if complet else agents.STRATEGES) + (["gestion"] if t.ouverts else []))
        if not complet and not any(x in idees for x in agents.STRATEGES):
            raise ClaudeIndisponible(f"aucune stratège n'a répondu ({pannes[0] if pannes else '?'})")
        fermes = self._fermer(idees.pop("gestion", {"fermetures": []})["fermetures"], t.ouverts)

        # 5. contrôle et 6. mémoire
        props, ecartes = fusionner(idees, fiches, interdits)
        lignes = self._trader(t, props, cahier, evs) if props else []
        pris = sum(x["refus"] is None for x in lignes)
        bilan = f"paris proposés : {len(props)}, pris : {pris}, fermés : {len(fermes)}"
        decisions = "\n".join([
            *(f"- {x['sens']} {x['marche']} ({apprentissage.nom_auteurs(x['auteurs'])}) : " + (f"refusé, {x['refus']}" if x["refus"] else "PRIS")
              + f". Raison : {x['raison']}" for x in lignes),
            *(f"- fermé : pari {f['numero']}, {f['raison']}" for f in fermes), *(f"- écarté : {x}" for x in ecartes),
            *(f"- {agents.NOMS[a]} : {x['lecture_du_marche']} {x['pourquoi_pas_plus']}" for a, x in idees.items())])
        try:
            t.ouverts = self.arene.ouverts()
            agents.retenir(self.claude, t, decisions)
        except ClaudeIndisponible as e:              # les décisions sont prises : un oubli ne doit pas les effacer
            b.noter(f"Greffière absente, pas de note pour le prochain conseil : {e}", "attention")
        return {"etat": "terminé", "resume": bilan}

    def _evenements(self, instant: int) -> list[dict]:
        return sources.evenements(self.base, instant - 3600, instant + 21 * 86400, ("High",))

    def _compte(self, instant: int) -> dict:
        c = self.arene.compte(instant)
        return c | {"arret": self.arene.arret(instant, c), "calendrier_ok": sources.calendrier_a_jour(self.base, instant)}

    def _interdits(self, fiches: dict, compte: dict, ouverts: list[dict], instant: int, evs: list[dict]) -> dict:
        lot = {}
        for c in fiches:
            for sens in (1, -1):
                m = risque.interdit(MARCHES[c], sens, compte, ouverts, instant, evs, self.reglages, self._corr)
                if m:
                    lot[(c, sens)] = m
        return lot

    def _fermer(self, demandes: list[dict], ouverts: list[dict]) -> list[dict]:
        numeros, faits = {t["id"] for t in ouverts if t["ferme_ts"] is None}, []
        for f in demandes:
            if f["numero"] in numeros:
                numeros.discard(f["numero"])
                faits.append(f)
                self.base.ecrire("UPDATE trades SET ferme_ts=?, ferme_raison=? WHERE id=? AND ferme_ts IS NULL", maintenant(),
                                 f["raison"][:400], f["numero"])
        return faits

    def _trader(self, t: agents.Tour, props: list[dict], cahier: str, evs: list[dict]) -> list[dict]:
        """L'avocate attaque, les trois juges votent, puis le code a le dernier mot."""
        b = self.base
        for p in props:             # la chance de ce pari s'il était pris au hasard : le point de départ des juges
            plan = risque.preparer(p, t.fiches[p["marche"]], maintenant(), evs, self.reglages)
            p["au_hasard"] = analyses.au_hasard(b, p["marche"], plan["dist_sl"] / plan["prix"], plan["objectif_r"], plan["expire"] - maintenant(),
                                                maintenant()) or {"gagnant_pct": round(100 / (1 + plan["objectif_r"]), 1),
                                                                  "gain_moyen_r": plan["objectif_r"], "perte_moyenne_r": 1.0}
        try:
            objections = agents.contester(self.claude, t, props)
        except ClaudeIndisponible as e:
            b.noter(f"Avocate du diable absente, aucun pari pris : {e}", "attention")
            objections = None
        verdicts = {} if objections is None else self._equipe(
            lambda j: agents.juger(self.claude, j, t, props, objections, cahier), agents.JUGES)[0]
        lignes = []
        for i, p in enumerate(props, 1):
            instant = maintenant()
            plan = risque.preparer(p, t.fiches[p["marche"]], instant, evs, self.reglages)
            compte, ouverts = self._compte(instant), self.arene.ouverts(instant)
            plan["risque_eur"] = math.floor(self.reglages.risque["risque_par_trade"] * compte["valeur"] * 100) / 100
            votes = [{"juge": j, **{k: v[i][k] for k in ("garder", "proba_succes", "motif")}} for j, v in verdicts.items() if i in v]
            objection = (objections or {}).get(i, {}).get("objection", "")
            cout = risque.cout_complet_r(MARCHES[plan["marche"]], plan, instant)
            if objections is None:
                refus, chance, gain = "absent : pas d'objection de l'avocate", 0, 0.0
            else:
                refus, chance, gain = risque.jury(votes, p["au_hasard"], cout)
            if refus is None:
                motif = risque.examiner(plan, compte, ouverts, instant, evs, self.reglages, self._corr)
                refus = f"risque : {motif}" if motif else None
            numero = b.ecrire(
                "INSERT INTO trades (conseil, ts, marche, sens, horizon, dist_sl, objectif_r, expire, genre, refus,"
                " risque_eur, conviction, proba, raison, objection, version) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                t.numero, instant, plan["marche"], plan["sens"], plan["horizon"], plan["dist_sl"], plan["objectif_r"],
                plan["expire"], "fantome" if refus else "reel", refus, plan["risque_eur"], plan["conviction"],
                chance or plan["proba"], plan["raison"][:800], objection[:800], agents.consigne(b, p["auteurs"][0])[0])
            b.ecrire("INSERT INTO details VALUES (?,?,?,?,?,?)", numero, json_texte(p["auteurs"]), json_texte(votes),
                     t.consensus.get(plan["marche"], {}).get("valeur"), gain, p["au_hasard"]["gagnant_pct"])
            sens = "achat" if plan["sens"] > 0 else "vente"
            b.noter(f"{sens} {plan['marche']} {plan['horizon']} ({apprentissage.nom_auteurs(p['auteurs'])}) : " + (
                f"refusé ({refus})" if refus else f"PRIS, {plan['risque_eur']:.2f} € fictifs risqués"))
            lignes.append({"marche": plan["marche"], "sens": sens, "refus": refus, "auteurs": p["auteurs"], "raison": p["raison"]})
        return lignes

    # --- entre deux conseils --------------------------------------------------------------------------
    def autopsier(self) -> int:
        """La légiste examine les paris terminés, un par un. Trois au plus par passage."""
        b, faits = self.base, 0
        for t in apprentissage.a_autopsier(b, self.arene)[:3]:
            m = MARCHES[t["marche"]]
            a = agents.AGENTS[next(s for s in agents.SPECIALISTES if t["marche"] in agents.AGENTS[s].marches)]
            heures = max(1, min(72, (t["sortie_ts"] - t["entree_ts"]) // 3600 + 1))
            message = "\n\n".join([
                agents.entete(maintenant()),
                agents._donnees("pari terminé", json_texte({k: t[k] for k in (
                    "marche", "horizon", "objectif_r", "conviction", "proba", "raison", "objection", "motif", "ferme_raison", "frais_r")}
                    | {"sens": "achat" if t["sens"] > 0 else "vente", "resultat_r": round(t["r"], 2), "entree": texte(t["entree_ts"]),
                       "sortie": texte(t["sortie_ts"]), "nom": m.nom})),
                agents._donnees("votes des juges", json_texte(apprentissage.votes(b).get(t["id"], []))),
                agents._donnees("chemin du prix, en R (0 = entrée, -1 = stop)", json_texte(apprentissage.parcours(b, t))),
                agents._donnees("presse pendant le pari", agents.depeches(b, t["sortie_ts"], a.themes, heures, 40, a.mots, 8)),
                "Fais l'autopsie. « recit » : trois phrases simples."])
            _, r = agents.appeler(self.claude, "legiste", message, resume=lambda r: f"{m.nom}, {agents.CAUSES[r['cause']]} : {r['lecon']}")
            b.ecrire("INSERT OR REPLACE INTO autopsies VALUES (?,?,?,?,?)", t["id"], maintenant(), r["cause"], r["lecon"][:400], r["recit"][:900])
            faits += 1
        return faits

    def ronde(self, instant: int) -> str | None:
        """La sentinelle lit les nouveaux titres. Rend la raison de réunir un conseil, ou None."""
        b, depuis = self.base, self.base.meta("ronde", instant - 1800)
        b.fixer_meta("ronde", instant)
        bougent = []
        for c in self.marches_vivants(instant):
            x = prix.bougies(b, c, instant - 2 * 86400, instant)
            a = indicateurs.atr(prix.regrouper(x, 3600))
            if len(x) > 8 and a > 0:
                bougent.append((abs(x["c"].iloc[-1] - x["c"].iloc[-7]) / a, f"- {c} : {(x['c'].iloc[-1] / x['c'].iloc[-7] - 1) * 100:+.2f} %"))
        lignes = "\n".join(x for _, x in sorted(bougent, reverse=True)[:12])
        _, r = agents.appeler(self.claude, "sentinelle", agents.message_sentinelle(b, instant, depuis, lignes), delai=120,
                              resume=lambda r: ("Urgence : " if r["urgence"] else "Rien d'urgent. ") + r["raison"])
        return f"sentinelle : {r['raison'][:160]}" if r["urgence"] else None

    def alerte_franchie(self, instant: int) -> str | None:
        """Les niveaux posés par la greffière. Surveillés par le code, sans appel à Claude."""
        for a in self.base.lire("SELECT * FROM alertes WHERE etat='active' ORDER BY id"):
            if a["expire"] <= instant:
                self.base.ecrire("UPDATE alertes SET etat='expirée', fin=? WHERE id=?", instant, a["id"])
                continue
            b = prix.bougies(self.base, a["marche"], a["ts"], instant)
            if len(b) and est_ouvert(a["marche"], instant) and (b["h"].max() >= a["niveau"] if a["sens"] > 0 else b["l"].min() <= a["niveau"]):
                self.base.ecrire("UPDATE alertes SET etat='franchie', fin=? WHERE id=?", instant, a["id"])
                return f"alerte : {MARCHES[a['marche']].nom} franchit {a['niveau']:g}"
        return None

    # --- quand réunir le conseil ? --------------------------------------------------------------
    def _cadence(self) -> int:
        """Minutes entre deux conseils. Le rythme s'adapte seul à ton abonnement : chaque quota atteint dans les trois derniers
        jours l'allonge d'autant (x2, x3, x4 au plus). Sans nouvelle panne, il revient à la normale."""
        return self.reglages.minutes_conseil * ralenti(self.base)

    def aux_heures(self, instant: int) -> bool:
        h = self.reglages.horaires
        return a_l_heure(instant, lire_heure(h["debut"])) <= instant < a_l_heure(instant, lire_heure(h["fin"]))

    def raison_de_reunir(self, instant: int) -> str | None:
        dernier = self.base.un("SELECT MAX(ts) AS t FROM conseils")["t"] or 0
        age = instant - dernier
        if age < ECART_CONSEILS or not self.aux_heures(instant):
            return None
        ouverts = self.marches_vivants(instant)
        if not ouverts:
            return None
        cryptos = all(MARCHES[c].famille == "crypto" for c in ouverts)
        attente = int(self.reglages.horaires["minutes_conseil_weekend"]) if cryptos else self._cadence()
        if age >= attente * 60:
            return "cryptos seules" if cryptos else "rendez-vous régulier"
        hors = "SELECT COUNT(*) AS n FROM conseils WHERE ts>=? AND declencheur NOT IN ('rendez-vous régulier','cryptos seules')"
        if self.base.un(hors, instant - 86400)["n"] >= URGENCES_MAX:
            return None
        alerte = self.alerte_franchie(instant)
        if alerte:
            return alerte
        devises = {x for c in ouverts for x in MARCHES[c].devises}
        for e in sources.evenements(self.base, instant - 1500, instant - 420, ("High",)):
            if e["devise"] in devises and e["ts"] + 420 > dernier:
                return f"annonce : {e['devise']} {e['titre']}"
        for c in ouverts:
            b = prix.bougies(self.base, c, instant - 2 * 86400)
            if len(b) > 100 and instant - b.index[-1] < 1500 and b.index[-1] > dernier:
                atr = indicateurs.atr(prix.regrouper(b, 3600))
                if atr > 0 and abs(b["c"].iloc[-1] - b["c"].iloc[-4]) > SECOUSSE * atr and b.index[-1] - b.index[-4] == 3 * prix.PAS:
                    return f"mouvement brusque sur {MARCHES[c].nom}"
        return None

    def creneau_coach(self, instant: int) -> str | None:
        """La revue à faire maintenant (« 2026-12-18 22:15 »), ou None si la dernière due est faite."""
        dus = [h for h in self.reglages.horaires["heures_coach"] if instant >= a_l_heure(instant, lire_heure(h))]
        cle = f"{en_date(instant).date()} {dus[-1]}" if dus else None
        return cle if cle != self.base.meta("coach_creneau") else None

    def faire_la_revue(self, instant: int) -> bool:
        cle = self.creneau_coach(instant)
        if cle is None or self.claude.empechement() or time.monotonic() < self._coach_apres:
            return False
        avant = self.base.meta("coach_creneau")
        self.base.fixer_meta("coach_creneau", cle)
        try:
            r = coach.revue(self.claude, self.arene, self.mesure)
            self.base.noter(f"Revue du coach faite, {sum(c['applique'] for c in r['changements'])} changement(s) appliqué(s)")
            for x in r["retours"]:
                self.base.noter(x)
        except ClaudeIndisponible as e:
            self.base.fixer_meta("coach_creneau", avant)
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

    def _tour_de_garde(self, instant: int) -> None:
        """Un seul travail à la fois, par ordre d'importance : conseil, revue, autopsies, ronde."""
        raison = self.raison_de_reunir(instant)
        if raison:
            self.conseil(raison)
            return
        if self.creneau_coach(instant) and self.faire_la_revue(instant):
            return
        if time.monotonic() >= self._autopsie_apres:
            try:
                if self.autopsier():
                    return
            except ClaudeIndisponible:
                pass
            self._autopsie_apres = time.monotonic() + 300
        minutes = int(self.reglages.horaires["minutes_ronde"])
        dernier = self.base.un("SELECT MAX(ts) AS t FROM conseils")["t"] or 0
        if minutes and self.aux_heures(instant) and instant - max(dernier, self.base.meta("ronde", 0)) >= minutes * 60 and \
                self.marches_vivants(instant):
            try:
                raison = self.ronde(instant)
            except ClaudeIndisponible:
                return
            if raison and instant - dernier >= ECART_CONSEILS:
                self.conseil(raison)

    def _travail_claude(self, instant: int) -> None:
        if not self.pret() or self._conseil and self._conseil.is_alive() or self.claude.empechement():
            return
        self._conseil = threading.Thread(target=self._proteger, args=(self._tour_de_garde, instant), daemon=True)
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


def fusionner(idees: dict[str, dict], fiches: dict, interdits: dict) -> tuple[list[dict], list[str]]:
    """Réunit les propositions des stratèges. Même pari chez deux stratèges : un seul, signé des deux. Paris opposés sur
    un marché : aucun, un désaccord n'est pas une preuve. Paris impossibles : écartés avant de déranger le jury."""
    par_marche: dict[str, dict[str, dict]] = {}
    ecartes = []
    for auteur, r in idees.items():
        for p in r["propositions"]:
            c, sens = p["marche"], 1 if p["sens"] == "achat" else -1
            if c not in fiches:
                continue
            if (c, sens) in interdits:
                ecartes.append(f"{p['sens']} {c}, impossible : {interdits[(c, sens)]}")
                continue
            deja = par_marche.setdefault(c, {}).get(p["sens"])
            if deja and auteur in deja["auteurs"]:
                continue
            auteurs = (deja["auteurs"] if deja else []) + [auteur]
            meilleur = p if deja is None or p["conviction"] > deja["conviction"] else deja
            par_marche[c][p["sens"]] = {**meilleur, "auteurs": auteurs}
    props = []
    for c, d in par_marche.items():
        if len(d) == 2:
            ecartes.append(f"{c} : les stratèges se contredisent")
        else:
            props += d.values()
    props.sort(key=lambda p: (-len(p["auteurs"]), -p["conviction"]))
    ecartes += [f"{p['sens']} {p['marche']} : plus de place dans ce conseil" for p in props[PARIS_PAR_CONSEIL:]]
    return props[:PARIS_PAR_CONSEIL], ecartes


def ralenti(base: Base) -> int:
    return min(4, 1 + sum(maintenant() - t < 3 * 86400 for t in base.meta("quotas") or []))


def json_texte(x) -> str:
    return json.dumps(x, ensure_ascii=False)


def veille(empecher: bool) -> None:
    """Empêche (ou réautorise) la mise en veille de Windows tant que l'Essaim tourne."""
    if sys.platform == "win32":
        ctypes.windll.kernel32.SetThreadExecutionState(0x80000001 if empecher else 0x80000000)
