"""Fabrique essaim/web/jeu.html à partir de jeu_modele.html et des VRAIES données du système.

Usage : python recherche/fabriquer_jeu.py [numéro du conseil à raconter]
- 24 extraits de prix tirés au hasard (graine fixe, aucun tri) et jugés par le même courtier que l'Essaim ;
- un vrai conseil d'agents, mot pour mot ;
- les résultats du socle (recherche/resultats.json).
"""
import json
import sys
from pathlib import Path

import numpy as np

ICI = Path(__file__).resolve().parent
sys.path.insert(0, str(ICI.parent))
from essaim import indicateurs, prix  # noqa: E402
from essaim.base import Base  # noqa: E402
from essaim.config import CODES_LABO, DONNEES, MARCHES, charger  # noqa: E402
from essaim.courtier import Plan, simuler  # noqa: E402
from essaim.temps import est_ouvert, texte  # noqa: E402

VUES, CACHEES, NOMBRE = 48, 24, 24
LECTRICES = {"sentiment": "Sonde des réseaux", "news": "Lectrice de news", "annonces": "Veilleuse d'annonces",
             "technicien": "Technicienne"}         # le jeu raconte un conseil de la saison 1, à sept agents


def extraits(base: Base) -> list[dict]:
    g, lot = np.random.default_rng(20261215), []
    codes = CODES_LABO
    while len(lot) < NOMBRE:
        m = MARCHES[codes[len(lot) % len(codes)]]
        b = prix.bougies(base, m.code)
        t = int(g.integers(b.index[0] + 8 * 86400, b.index[-1] - 3 * 86400)) // 3600 * 3600
        if not est_ouvert(m.code, t) or not est_ouvert(m.code, t + 3600):
            continue
        h = prix.regrouper(b, 3600)
        avant, apres = h[h.index < t].iloc[-VUES:], h[h.index >= t].iloc[:CACHEES]
        if len(avant) < VUES or len(apres) < CACHEES or apres.index[0] - avant.index[-1] > 7200:
            continue
        atr = indicateurs.atr(avant)
        fin = int(apres.index[-1]) + 3600
        suite = b[(b.index >= t) & (b.index < fin)]
        r = {}
        for nom, s in (("achat", 1), ("vente", -1)):
            x = simuler(Plan(m, s, 1.5 * atr, 1.5, t, int(suite.index[-1])), suite, fin)
            r[nom] = {"r": round(x.r, 3), "frais": round(x.frais_r, 3), "motif": x.motif,
                      "sl": round(x.sl, m.decimales), "tp": round(x.tp, m.decimales)}
        lot.append({"marche": m.nom, "quand": texte(t, fmt="%d/%m à %H h"), "d": m.decimales,
                    "avant": np.round(avant.to_numpy(), m.decimales).tolist(),
                    "apres": np.round(apres.to_numpy(), m.decimales).tolist(), **r})
    return lot


def conseil(base: Base, numero: int | None) -> dict:
    c = base.un("SELECT * FROM conseils WHERE id=?", numero) if numero else base.un(
        "SELECT c.* FROM conseils c JOIN trades t ON t.conseil=c.id WHERE c.etat='terminé' ORDER BY c.id DESC LIMIT 1") \
        or base.un("SELECT * FROM conseils WHERE etat='terminé' ORDER BY id DESC LIMIT 1")
    r = {x["agent"]: json.loads(x["contenu"]) for x in base.lire("SELECT * FROM rapports WHERE conseil=?", c["id"])}
    t = base.lire("SELECT marche, sens, horizon, objectif_r, genre, refus, risque_eur, conviction, proba, raison, objection "
                  "FROM trades WHERE conseil=? ORDER BY id", c["id"])
    return {"quand": texte(c["ts"], fmt="%d/%m/%Y à %H h %M"), "numero": c["id"],
            "lecteurs": [{"code": a, "nom": LECTRICES[a], "synthese": r[a]["synthese"],
                          "avis": {x["marche"]: {"score": x["score"], "confiance": x["confiance"], "pourquoi": x["pourquoi"]}
                                   for x in r[a]["avis"]}} for a in LECTRICES if a in r],
            "stratege": {k: r["stratege"][k] for k in ("lecture_du_marche", "pourquoi_pas_plus")}, "trades": t,
            "noms": {k: MARCHES[k].nom for k in CODES_LABO}}


if __name__ == "__main__":
    base, reg = Base(DONNEES / "essaim.db"), charger()
    etude = json.loads((ICI / "resultats.json").read_text(encoding="utf-8"))
    d = {"extraits": extraits(base), "conseil": conseil(base, int(sys.argv[1]) if len(sys.argv) > 1 else None),
         "mois": etude["mois"], "periodes": etude["periodes"], "mois_positifs": etude["mois_positifs"],
         "risque": reg.risque["risque_par_trade"], "labo": reg.capital_labo, "socle": reg.capital_socle}
    # dans une balise <script>, seul « < » est dangereux : les textes des agents viennent en partie d'internet
    bloc = json.dumps(d, ensure_ascii=False, separators=(",", ":")).replace("<", "\\u003c").replace("\u2028", " ").replace("\u2029", " ")
    web = ICI.parent / "essaim" / "web"
    page = (web / "jeu_modele.html").read_text(encoding="utf-8")
    assert page.count("/*DONNEES*/null") == 1
    (web / "jeu.html").write_text(page.replace("/*DONNEES*/null", bloc), encoding="utf-8")
    r = [x[s]["r"] for x in d["extraits"] for s in ("achat", "vente")]
    print(f"jeu.html écrit, conseil {d['conseil']['numero']}, {len(d['extraits'])} extraits, "
          f"singe moyen {np.mean(r):+.3f} R par pari, {len(bloc) // 1024} Ko de données")
