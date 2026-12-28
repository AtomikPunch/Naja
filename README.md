# L'Essaim

Vingt-huit agents Claude lisent 32 marchés toute la journée, en débattent et prennent des paris **en argent fictif**. Le projet cherche à savoir, preuves à l'appui, s'ils font mieux que le hasard.

> Aucun code de ce dépôt ne sait passer un ordre réel. Ceci n'est pas un conseil en investissement.

## Ce qu'il y a dedans

- **Les agents** : neuf lectrices, sept spécialistes qui s'écrivent et débattent, trois stratèges de styles opposés, une avocate du diable et trois juges. Une greffière garde la mémoire d'un conseil à l'autre. Des garde-fous écrits en code ont le dernier mot.
- **Les progrès** : une coach corrige les défauts de méthode mesurés par le code et teste ses autres idées en duel contre la consigne actuelle.
- **La mesure** : chaque pari est comparé au même pari tiré à pile ou face. La règle du jugement a été écrite avant le premier pari, dans [PROTOCOLE_SAISON2.md](PROTOCOLE_SAISON2.md).
- **Le tableau de bord** : prix, paris, agents en direct et performance.
- **Le serveur MCP** : pour questionner l'Essaim depuis Claude Code, en lecture seule.
- **Le laboratoire** : pour tester des stratégies sur les prix passés.
- **Le jeu** : pour comprendre le système en s'amusant.

Marchés suivis : 9 paires de monnaies, métaux, pétrole et gaz, 6 indices, l'obligation américaine, 6 géants de la tech et 4 cryptos.

## Installer et lancer

Il faut :

- Windows (seul système essayé) ;
- Python 3.12 ou plus récent ;
- [Claude Code](https://claude.com/claude-code) installé et connecté à un abonnement. Aucune clé API n'est utilisée.

Dans le dossier du projet :

```
python lancer.py
```

Ou double-clic sur `lancer.bat`. Le premier lancement installe les bibliothèques et passe les tests, puis le tableau de bord s'ouvre sur http://127.0.0.1:8777.

Les agents consomment beaucoup du quota de l'abonnement Claude, partagé avec tes autres sessions. Pour en utiliser moins :

```
python lancer.py --mode normal
```

Les autres commandes sont dans [GUIDE.md](GUIDE.md), les réglages dans `config.toml`.

## Les données ne sont pas dans le dépôt

Le dossier `donnees/` (paris, résultats, prix passés) reste sur le PC. Une copie neuve du projet démarre donc avec un compte vide.

Le laboratoire a besoin des prix passés, plusieurs centaines de Mo à télécharger après le premier lancement :

```
.venv/Scripts/python recherche/telecharger_histdata.py EURUSD GBPUSD USDJPY XAUUSD XAGUSD NSXUSD BTCUSDT ETHUSDT
.venv/Scripts/python -m essaim.historique
```

Les annonces économiques passées se préparent à part : voir `recherche/preparer_annonces.py`.

## Organisation

| Élément | Contenu |
|---|---|
| `essaim/` | le programme et ses pages web |
| `recherche/` | scripts de téléchargement et d'étude |
| `tests/` | tests automatiques, sans internet ni Claude |
| `config.toml` | réglages |
| `GUIDE.md` | mode d'emploi complet |
| `PROTOCOLE_SAISON2.md` | règle de mesure, à ne pas changer en cours de route (`PROTOCOLE.md` : saison 1, terminée) |

Lancer les tests :

```
.venv/Scripts/python -m pytest -q tests
```
