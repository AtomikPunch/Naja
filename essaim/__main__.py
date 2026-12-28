"""python -m essaim : lance tout. Options : --mode, --conseil, --labo, --sans-claude, --sans-navigateur, --etat."""
from __future__ import annotations

import argparse
import os
import sys
import threading
import time
import traceback
import webbrowser

from .base import Base
from .config import CODES_LABO, DONNEES, charger
from .orchestre import Orchestre
from .serveur import fabriquer
from .temps import maintenant, texte

PANNE = 70          # code de sortie : lancer.py relance l'Essaim


def montrer_etat(base: Base, o: Orchestre) -> None:
    instant = maintenant()
    c, v = o.arene.compte(instant), o.arene.verdict(instant)
    print(f"Labo : {c['valeur']:.2f} € fictifs (départ {o.reglages.capital_labo:.0f} €), aujourd'hui {c['gain_jour']:+.2f} €")
    print(f"Trades terminés : {v['n']} sur {v['prochain_palier']} avant le prochain point de contrôle, "
          f"résultat moyen {v['gain']['moyenne']:+.2f} R, talent {v['talent']['moyenne']:+.2f} R")
    for t in o.arene.ouverts(instant):
        print(f"  ouvert : {'achat' if t['sens'] > 0 else 'vente'} {t['marche']} depuis {texte(t['ts'])}, {t['r']:+.2f} R")
    bat = base.meta("battement", 0)
    print("L'Essaim tourne." if instant - bat < 180 else f"L'Essaim ne tourne pas (dernier signe de vie : {texte(bat) if bat else 'jamais'}).")


def console_sans_gel() -> None:
    """Windows : un clic dans la fenêtre passe en mode sélection et gèlerait tout l'Essaim. On retire ce mode."""
    if sys.platform != "win32":
        return
    import ctypes
    k, mode = ctypes.windll.kernel32, ctypes.c_uint32()
    k.CreateFileW.restype = ctypes.c_void_p
    entree = ctypes.c_void_p(k.CreateFileW("CONIN$", 0xC0000000, 3, None, 3, 0, None))
    if k.GetConsoleMode(entree, ctypes.byref(mode)):
        k.SetConsoleMode(entree, (mode.value & ~0x40) | 0x80)


def labo_seul(base: Base, serveur, adresse: str, navigateur: bool) -> int:
    """Le laboratoire sans les agents. Claude n'est appelé que si tu cliques sur un bouton qui le demande."""
    from . import prix

    def rafraichir():
        while True:
            try:
                prix.mettre_a_jour(base, CODES_LABO)
            except Exception as e:  # noqa: BLE001
                print(f"Prix récents indisponibles ({type(e).__name__}), l'historique suffit.", flush=True)
            time.sleep(900)
    console_sans_gel()
    threading.Thread(target=rafraichir, daemon=True).start()
    threading.Thread(target=serveur.serve_forever, daemon=True).start()
    print(f"\nLaboratoire seul, sans agents : {adresse}\nPour arrêter : Ctrl+C\n", flush=True)
    if navigateur:
        webbrowser.open(adresse)
    try:
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        print("\nLaboratoire fermé. Tes essais sont gardés.")
    finally:
        if serveur.labo:
            serveur.labo.claude.tout_arreter()
    return 0


def main() -> int:
    for flux in (sys.stdout, sys.stderr):
        if hasattr(flux, "reconfigure"):
            flux.reconfigure(encoding="utf-8", errors="replace")
    p = argparse.ArgumentParser(prog="essaim", description="Essaim d'agents Claude, trading en argent fictif")
    p.add_argument("--mode", choices=["mega", "max", "normal", "eco"], help="consommation de Claude")
    p.add_argument("--conseil", action="store_true", help="réunit un seul conseil puis s'arrête")
    p.add_argument("--etat", action="store_true", help="affiche l'état et s'arrête")
    p.add_argument("--reprendre", action="store_true", help="relance le labo après un arrêt pour perte totale")
    p.add_argument("--sans-claude", action="store_true", help="suit prix et positions sans appeler Claude")
    p.add_argument("--labo", action="store_true", help="ouvre seulement le laboratoire de backtest : aucun agent, aucun quota consommé")
    p.add_argument("--sans-navigateur", action="store_true")
    a = p.parse_args()

    reglages = charger(mode=a.mode)
    base = Base(reglages.chemin_base)
    if a.etat:
        montrer_etat(base, Orchestre(base, reglages, demarrer=False))
        return 0
    if a.reprendre:
        Orchestre(base, reglages, demarrer=False).arene.reprendre()
        print("Le labo est de nouveau autorisé à parier. La limite de 20 % repart de sa valeur actuelle.")
        return 0
    try:
        serveur = fabriquer(base, reglages)
    except OSError:
        print(f"Le port {reglages.port} est déjà pris : l'Essaim tourne sans doute déjà. "
              f"Ouvre http://127.0.0.1:{reglages.port}")
        return 1
    if a.labo:
        return labo_seul(base, serveur, f"http://127.0.0.1:{reglages.port}/labo", not a.sans_navigateur)
    ancienne = DONNEES / "essaim.db"           # la saison 1 : ses derniers paris sont suivis jusqu'au bout
    archive = Base(ancienne) if reglages.saison > 1 and ancienne.exists() else None
    o = Orchestre(base, reglages, avec_claude=not a.sans_claude, archive=archive)
    if a.conseil:
        o.collecter()
        o.attendre_collecte()
        o.conseil("demandé à la main")
        o.compter()
        serveur.server_close()
        return 0

    console_sans_gel()
    threading.Thread(target=serveur.serve_forever, daemon=True).start()
    adresse = f"http://127.0.0.1:{reglages.port}"
    print(f"\nTableau de bord : {adresse}\nLe laboratoire  : {adresse}/labo\nLe jeu          : {adresse}/jeu\nPour arrêter    : Ctrl+C\n", flush=True)
    if not a.sans_navigateur:
        webbrowser.open(adresse)
    try:
        o.tourner()
    except KeyboardInterrupt:
        print("\nArrêt demandé. Les positions fictives restent en mémoire et seront recalculées au prochain lancement.")
    finally:
        o.arret.set()
        o.claude.tout_arreter()
        if serveur.labo:
            serveur.labo.claude.tout_arreter()
    return 0


if __name__ == "__main__":
    try:
        code = main()
    except SystemExit:
        raise
    except KeyboardInterrupt:
        code = 0
    except BaseException:  # noqa: BLE001
        traceback.print_exc()
        code = PANNE
    sys.stdout.flush()
    os._exit(code)         # sans attendre les fils encore occupés (collecte ou réponse de Claude)
