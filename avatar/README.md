# Avatar — rejeu d'une session, vue « user » et vue « dev »

Premier « corps » du simulateur ([ADR 0004](../docs/adr/0004-avatar-contrat-de-prestation.md)). Le moteur
décide de tout. L'avatar se contente de **jouer** le contrat de prestation (`performance.json`) : mots,
chronologie de la parole, voix et signes du corps. Il ne contient aucune logique métier.

## Lancer

```bash
# 1. Exporter un journal de session (sessions/*.json) ; --voice rend l'audio, --debug-map la carte de la vue dev
uv run nichd-sim export-avatar sessions/session_XXXX.json -o avatar_sessions/demo --voice --debug-map
# 2. Servir l'avatar et la session (127.0.0.1, passe par le tunnel SSH comme l'UI)
uv run nichd-sim avatar avatar_sessions/demo --port 8600
# 3. Ouvrir http://127.0.0.1:8600/ puis « Lancer le rejeu »
```

Options d'URL :
- `?mode=user` (défaut) ou `?mode=dev` : la vue, aussi réglable avec le bouton **Dev / User** ;
- `?map=1` : vue dev avec la carte, `?map=0` : vue dev sans la carte ;
- `?turn=N` : tour de départ ;
- `?autoplay=0` : pas d'enchaînement automatique ;
- `?at=MS` : figer la réponse à cet instant (captures) ;
- `?start=1` : démarrer sans cliquer (l'audio peut alors être bloqué par le navigateur) ;
- `?debrief=1` : ouvrir le bilan (captures) ;
- `?clock=manual` : horloge virtuelle pour l'enregistrement image par image (`window.__avatar.advance(ms)`, sans son).

Sans `--voice`, la chronologie est estimée (environ 65 ms par caractère, silences exacts) et l'avatar reste
muet.

## En direct : parler à l'enfant

```bash
# clavier seulement (LLM pour classer et faire parler l'enfant, sans voix)
uv run nichd-sim live scenarios/s08_violences_maison_secret.yaml
# avec la voix de l'enfant et le micro (Whisper) ; préchauffage d'environ 30 s au lancement
uv run nichd-sim live scenarios/s08_violences_maison_secret.yaml --voice
# puis ouvrir http://127.0.0.1:8600/?live=1 (par le tunnel SSH)
```

![Entretien en direct, vue user](../docs/presentation/img/avatar-direct-user.png)

- **Parler à l'enfant.** On tape sa question (Entrée), ou on **maintient** le bouton 🎤 pour parler. Le
  navigateur accepte le micro parce que la page est servie sur `localhost`. Pendant que l'enfant « réfléchit »,
  la question reste affichée.
- **Laisser un silence.** « Attendre » laisse l'enfant poursuivre. Le silence le fait aussi tout seul, une fois
  par question, si on ne tape rien pendant le temps d'attente du moteur (`wait_turn_ms`).
- **Terminer.** « Terminer » ouvre le bilan.
- **Suivi du protocole.** Il se met à jour à chaque tour, sans rien dévoiler. Seule l'entrée du tour courant est
  envoyée, et sur un scénario à faits cachés le compteur reste à `? / N` jusqu'au bilan.
- **Vue dev.** On y suit les étapes du moteur pendant le calcul, et la carte du système de chaque tour.
- **Temps de calcul.** Il se loge dans le silence que le moteur prévoit avant la réponse de l'enfant, au lieu de
  s'y ajouter. L'audio est raccourci d'autant, sans jamais couper la parole (`RenderedSpeech.started_late`).
- **Le serveur.** Un seul port pour la page et le WebSocket `/live`. Il écoute sur 127.0.0.1 et mène un
  entretien à la fois. Le protocole est décrit en tête de `src/nichd_sim/live.py`.
- **Ce qui reste après.** Chaque entretien laisse un export ordinaire dans `avatar_sessions/live-<session>/` :
  journal, `performance.json`, `coaching.json`, audio et cartes. Il se rejoue (`nichd-sim avatar
  avatar_sessions/live-<session>`) et s'enregistre en vidéo comme les autres. Le journal se rejoue à l'identique
  (`nichd-sim replay`).

## Vue user : l'entretien

L'enfant est assis dans une salle d'audition adaptée aux mineurs (« salle Mélanie »), construite en three.js sans
fichier externe. Le décor reste sobre pour ne pas distraire. Le corps ne s'exprime que par ses mouvements, ses larmes
et la didascalie : aucune couleur de débogage.

Le panneau de droite vient de `coaching.json`, écrit par `export-avatar` quand le scénario est trouvé :
- **Faits** : faits recueillis sur faits à recueillir. Le compteur monte à la fin de la réponse ;
- **Phase du protocole** : phase en cours, phases passées, phases sautées (hachurées) ;
- **Journal** : chaque phrase de l'interviewer, taguée `conforme`, `à surveiller` ou `écart`, avec ses alertes.

Le tag et l'alerte du tour s'affichent aussi avec la question. Le **bilan** apparaît à la fin du rejeu.

Le suivi ne doit pas servir de détecteur de vérité (voir l'ADR 0004) :
- un fait obtenu par une suggestion tombée juste n'est compté qu'au bilan ;
- dans un scénario avec dissimulation, le compteur affiche `? / N` jusqu'au bilan.

Le barème des niveaux est une proposition, à valider par un formateur NICHD.

## Vue dev : ce que fait le corps

Chaque élément a sa zone, sans superposition : la question en haut, la carte à gauche, l'avatar puis ses détails à
droite, le texte de l'enfant et les contrôles en bas.

- **Axe du regard** : la flèche rose suit l'orientation réelle de la tête et des yeux. Les pointillés montrent la
  direction de l'interviewer. La légende donne les angles.
- **Surbrillance** : les parties du corps mises en jeu par les signes s'éclairent, à la couleur de la famille.
  La légende indique les parties de chaque signe.
- **Halo au sol** : l'activation, du bleu au rouge.
- **Carte du système** : avec `--debug-map`, la carte (celle de la vue « Graphe du système » de l'UI) suit le tour :
  classification pendant la question, décision au début de la réponse, fin quand la réponse est finie.

La carte est un **canal de débogage, hors contrat** : elle montre les rouages du moteur (règle, mensonge, filtre),
que `performance.json` ne contient jamais. Sans `--debug-map`, le bouton **Carte** est désactivé.

| Famille | Couleur | Mouvement (dans les deux vues) |
|---|---|---|
| Regard (`gaze`) | rose | tête et yeux tournés (fuyant), baissés, ou regard fixe sans mouvement des yeux |
| Agitation (`fidget`) | jaune | jambes, mains, ou une main qui frotte la manche |
| Crispation (`tension`) | rouge | épaules relevées, poings serrés, bouche serrée |
| Respiration (`breathing`) | orange | tronc qui pulse vite, ou immobile |
| Tremblement (`tremor`) | violet | mains ou menton qui vibrent |
| Repli (`withdrawal`) | gris foncé | bras serrés, genoux remontés, buste penché |
| Figement (`freeze`) | gris | plus aucun mouvement, tête qui s'affaisse si l'enfant est absent |
| Pleurs (`tears`) | bleu | larme au coin de l'œil, larmes qui coulent |
| Détente (`ease`) | vert | léger recul, sourire |

Voix :
- la bouche s'ouvre sur les segments parlés du plan d'élocution, y compris les « euh » et les faux départs ;
- elle s'ouvre moins quand l'enfant parle à voix basse ou chuchote ;
- elle vibre quand la voix tremble.

## Fichiers

| Fichier | Rôle |
|---|---|
| `index.html` | page, panneaux des deux vues, three.js épinglé (`0.170.0`, jsDelivr) |
| `figure.js` | scène, caméras des vues, enfant stylisé (squelette et un matériau par partie du corps) |
| `body.js` | surfaces continues (buste, manches, jambes, cou) skinnées sur le squelette : elles se plient aux articulations |
| `room.js` | salle d'audition (vue user) |
| `cues.js` | signe → mouvement et parties du corps (cibles lissées, animation) |
| `debug.js` | axe du regard, surbrillance, halo (vue dev) |
| `coaching.js` | suivi du protocole et bilan (vue user) |
| `main.js` | chargement des données, vues, horloge (audio ou interne), enchaînement des tours |
| `live.js` | mode en direct : WebSocket, bouton micro (`MediaRecorder`) ; serveur : `src/nichd_sim/live.py` |
| `record_demo.py` | enregistre une vidéo du rejeu avec la voix (`--mode user` ou `dev`, Playwright + ffmpeg) |

## Enregistrer une vidéo

```bash
uv run nichd-sim avatar avatar_sessions/demo --port 8602 &
uv run --no-project --with playwright==1.55.0 python avatar/record_demo.py avatar_sessions/demo demo.mp4 --mode user
```

L'enregistrement se fait **image par image** : la page tourne sur une horloge virtuelle et chaque image est capturée puis
envoyée à ffmpeg. La vidéo a donc toutes ses images (30 par seconde, `--fps`), même si le rendu est lent, et chaque réponse
est calée sur son audio à l'image près. Chrome utilise le GPU s'il le voit (ANGLE/Vulkan), sinon le rendu logiciel, plus
lent, pour la même vidéo. Compter environ 3 fois la durée du rejeu sur le GPU. `--limit S` s'arrête après S secondes
(aperçu). `--realtime` garde l'ancien enregistrement en temps réel, qui perd des images quand le rendu est lent.

## Suite (ADR 0004)

1. ~~Direct par WebSocket~~ : fait, `nichd-sim live` (ci-dessus). Pas encore d'interruption de l'enfant en
   pleine phrase (barge-in) en direct.
2. WebXR.
3. Vrai modèle 3D à la place de l'enfant stylisé, avec le même contrat.
