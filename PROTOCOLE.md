# Protocole de mesure

Écrit le 15/12/2026, avant le premier trade. Il fixe à l'avance ce qui compte comme une preuve. Le changer après avoir vu les résultats lui enlèverait toute valeur.

## La question

Des agents Claude qui lisent les news, les réseaux sociaux, les annonces et les prix savent-ils choisir un sens mieux que le hasard, et gagner de l'argent après les frais ?

Un backtest ne peut pas répondre : Claude connaît déjà une partie du passé. Seul le direct compte.

## Les concurrents

| Concurrent | Rôle |
|---|---|
| L'Essaim | les agents Claude, 0,75 % du labo risqué par trade |
| Le Singe | les mêmes trades, au même moment, avec un sens tiré à pile ou face (moyenne exacte des deux sens) |
| Trois robots | des règles de day trading sans Claude, figées, issues de l'étude v4 de MakeNoMistakes |
| Le Socle | le portefeuille long terme |
| Le Paresseux | acheter le S&P 500 le premier jour et dormir |

## Feu vert pour reparler d'argent réel

Les trois conditions ensemble, jugées **seulement** à 100, 200 et 400 trades terminés, jamais entre deux :

1. le résultat moyen par trade, frais compris, est positif avec t ≥ 2,5 ;
2. l'écart moyen avec le Singe est positif avec t ≥ 2,5 ;
3. au moins 90 jours se sont écoulés depuis le départ.

(t mesure à quel point un résultat dépasse ce que la chance seule produirait. À 2,5, la chance seule y arrive environ une fois sur cent par test, vérifié par simulation.)

Deux précisions qui évitent de se mentir :

- les trades pris le même jour gagnent ou perdent souvent ensemble. Ils comptent donc comme un seul paquet de preuves, pas comme trois preuves ;
- un point de contrôle porte sur les 100 (200, 400) premiers trades **décidés**. On attend qu'ils soient tous terminés, on calcule une seule fois, et le résultat ne bouge plus.

Sans ces trois conditions, la réponse est non.

## Règles du jeu

- Un ordre est exécuté à l'ouverture de la première bougie qui commence **après** la décision.
- Frais, glissement et financement de nuit sont comptés, plutôt trop que pas assez.
- Stop et objectif touchés dans la même bougie : c'est le stop qui compte.
- Or, argent et Nasdaq : on suit de vrais contrats à terme. Quand on passe d'un contrat au suivant, l'écart de prix entre les deux est effacé, sinon il créerait de faux gains.
- Une limite de perte franchie reste fermée (jour, semaine, ou jusqu'à une décision humaine pour les 20 %), même si un trade ouvert remonte ensuite.
- Tous les trades restent dans la base, y compris les refusés, suivis en fantômes.
- Le coach peut changer les consignes des agents, jamais les garde-fous, les frais, ni ce protocole.
- Si le coach change une consigne, les trades suivants comptent dans le même total : on juge le système entier.

## Historique

- 15/12/2026, première version.
- 15/12/2026, le même jour, avant le premier trade : ajout du calcul par paquets de jours, du gel des points de contrôle et de l'effacement des écarts de contrat, après une relecture indépendante du code.
- 15/12/2026, le même jour : deux trades pris pendant la mise au point (vente du Nasdaq à 19 h 07, achat du bitcoin à 19 h 27) ont été effacés avant le départ officiel. Décidé sans regarder leur résultat. À partir du départ officiel, plus rien ne s'efface.
