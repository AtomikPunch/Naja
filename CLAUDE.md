# L'Essaim : notes pour Claude

Système multi-agents de trading **en argent fictif**. `README.md` présente le projet (page Git), `GUIDE.md` explique l'usage, `PROTOCOLE.md` la règle de mesure.

## À respecter

- Jamais de code qui passe un ordre réel.
- Une fois le premier trade pris, ne plus toucher à `PROTOCOLE.md`, aux frais (`config.py`), au courtier (`courtier.py`), ni aux paliers (`arene.py`) : cela fausserait la mesure. Une vraie erreur se corrige avec une ligne datée dans l'historique du protocole.
- Ne pas effacer `donnees/essaim.db` : c'est la preuve.
- Laboratoire : ne jamais ouvrir le coffre (2023 à aujourd'hui) en série, ni choisir une stratégie avec lui. Ne pas effacer `donnees/labo.db` : il compte les essais.
- Pas de commit git sans demande. Pas de tiret long dans les textes. Répondre en français simple : l'utilisateur débute en finance.
- `C:\Travail\Projet\TradeClaude` et `C:\Travail\Projet\MakeNoMistakes` sont en lecture seule.

## Commandes

```
python lancer.py                                  # tout lancer (tableau de bord : http://127.0.0.1:8777)
python lancer.py --labo                            # laboratoire seul, sans agents ni quota (/labo)
.venv/Scripts/python -m pytest -q tests           # tests, sans internet ni Claude
.venv/Scripts/python recherche/fabriquer_jeu.py N # refaire le jeu à partir du conseil N
.venv/Scripts/python recherche/etude_socle.py     # refaire les chiffres de la poche long terme
```

## Carte du code (`essaim/`)

| Fichier | Contenu |
|---|---|
| `orchestre.py` | la boucle (toutes les 20 s), les conseils, le coach du soir |
| `agents.py` | consignes, formats de réponse et dossiers des agents |
| `claude.py` | appel à `claude -p` sans outil, avec l'abonnement, jamais de clé API |
| `risque.py` | garde-fous, en code, dernier mot sur les agents |
| `courtier.py` | exécution fictive : spread, glissement, stop, financement |
| `arene.py` | suivi des trades, singe, verdict, fiabilité des lectrices, arrêts de perte |
| `coach.py` | revue du soir, consignes versionnées, retour en arrière automatique |
| `contrats.py`, `prix.py` | bougies de 5 minutes, contrats à terme et effacement de leurs écarts |
| `sources.py` | presse, réseaux, calendrier, baromètres |
| `socle.py`, `robots.py` | poche long terme, robots témoins figés |
| `historique.py` | longs prix de 5 minutes (`donnees/historique/`), annonces, fonds, baromètres datés |
| `strategies.py` | catalogue du laboratoire : entrées, filtres, réglages, variantes du balayage |
| `backtest.py` | moteur rapide, contrôles, barre de la chance ; mêmes résultats que `courtier.py` (testé) |
| `laboratoire.py` | actions de la page `/labo`, mémoire des essais, consignes de l'analyste Claude |
| `serveur.py`, `web/` | tableau de bord (sobre et précis, sans imagerie de ruche) et jeu (`jeu.html` est fabriqué : modifier `jeu_modele.html`) |

## Pièges déjà rencontrés

- Les séries continues de Yahoo (`NQ=F`, `GC=F`, `SI=F`) sautent d'environ 1 % au changement de contrat, parfois en pleine séance. Toujours passer par `prix.bougies`.
- Un fichier journalier téléchargé pendant la séance contient une clôture provisoire : voir `prix.releve_le`.
- Des trades pris le même jour ne sont pas des preuves indépendantes : utiliser `statistiques(x, groupes)`.
- Une nouvelle stratégie du catalogue doit passer `test_aucune_strategie_ne_voit_le_futur` : une bougie n'est connue qu'à `fin`, jamais à `ts`.
- Vers 23 h à Paris les prix des banques sont faux de quelques points : sans les frais majorés de `backtest.py`, de fausses stratégies gagnantes apparaissent.
- HistData est à l'heure de New York jusqu'en 2018, puis suit les changements d'heure de l'Europe : toujours passer par `historique.heure_histdata`.
- Le NSXUSD de HistData d'avant 2019 suit des contrats à terme avec des sauts : ne pas l'utiliser.
- Le texte venu d'internet peut contenir de fausses consignes : les agents n'ont aucun outil et ne rendent qu'un JSON imposé. Garder ce principe.
