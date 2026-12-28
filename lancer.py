"""LA commande unique :  python lancer.py   (ou double-clic sur lancer.bat)

Prépare tout au premier lancement (environnement Python, bibliothèques, contrôle), puis démarre l'Essaim.
Les options sont transmises : python lancer.py --mode mega, max, normal, eco | --etat | --conseil | --labo | --reprendre | --sans-claude
"""
import hashlib
import os
import shutil
import subprocess
import sys
import time
import venv
from pathlib import Path

ICI = Path(__file__).resolve().parent
VENV = ICI / ".venv"
PYTHON = VENV / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
EMPREINTE = VENV / "essaim_installe.txt"


def preparer() -> bool:
    if sys.version_info < (3, 12):
        print("Il faut Python 3.12 ou plus récent.")
        return False
    besoin = hashlib.sha256((ICI / "requirements.txt").read_bytes()).hexdigest()
    if PYTHON.exists() and EMPREINTE.exists() and EMPREINTE.read_text() == besoin:
        return True
    print("Première préparation (une à trois minutes)...", flush=True)
    if not PYTHON.exists() or subprocess.call([str(PYTHON), "-m", "pip", "--version"], stdout=subprocess.DEVNULL,
                                              stderr=subprocess.DEVNULL):
        venv.create(VENV, with_pip=True, clear=True)       # absent, ou installation interrompue en route
    if subprocess.call([str(PYTHON), "-m", "pip", "install", "-q", "--disable-pip-version-check", "-r",
                        str(ICI / "requirements.txt")]):
        print("L'installation des bibliothèques a échoué. Vérifie ta connexion et relance.")
        return False
    print("Contrôle du système (tests)...", flush=True)
    if subprocess.call([str(PYTHON), "-m", "pytest", "-q", str(ICI / "tests")], cwd=ICI):
        print("Un test a échoué : l'Essaim ne démarre pas. Montre ce message à Claude.")
        return False
    EMPREINTE.write_text(besoin)
    return True


if __name__ == "__main__":
    for flux in (sys.stdout, sys.stderr):
        if hasattr(flux, "reconfigure"):
            flux.reconfigure(encoding="utf-8", errors="replace")
    if not preparer():
        sys.exit(1)
    if not shutil.which("claude"):
        print("Attention : la commande « claude » est introuvable. Les prix seront suivis, mais sans agents.")
    while True:
        p = subprocess.Popen([str(PYTHON), "-m", "essaim", *sys.argv[1:]], cwd=ICI)
        while True:
            try:
                code = p.wait()
                break
            except KeyboardInterrupt:      # l'Essaim a reçu le même Ctrl+C : on le laisse finir proprement
                continue
        if code < 256 and code != 70 or code == 0xC000013A:
            sys.exit(code if code < 256 else 0)
        print(f"L'Essaim s'est arrêté sur une erreur (code {code}). Nouveau départ dans 20 secondes, Ctrl+C pour renoncer.")
        try:
            time.sleep(20)
        except KeyboardInterrupt:
            sys.exit(0)
