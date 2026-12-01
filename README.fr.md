# bazarr-ai-transcriber

[English](README.md) | [繁體中文](README.zh-Hant.md) | [简体中文](README.zh-Hans.md) | [Deutsch](README.de.md) | **Français** | [Español](README.es.md) | [Português (Brasil)](README.pt-BR.md)

> La version anglaise [README.md](README.md) fait foi ; cette traduction peut avoir du retard.

Des sous-titres pour les vidéos que personne n'a sous-titrées.

Certaines séries et certains films n'ont jamais de sous-titres : vieilles émissions de télé, petites
sorties, tout ce qui est dans une langue que les sites de sous-titres ne couvrent pas. Bazarr ne
trouve rien et l'élément reste « manquant » pour toujours. Ce service écoute l'audio sur votre
propre GPU (Whisper, environ 17× le temps réel sur un Mac M4), écrit les sous-titres dans la langue
parlée, puis peut les traduire dans la langue dans laquelle vous regardez vraiment.

- **Aucun sous-titre nulle part ?** Il transcrit l'audio en local ; l'audio ne quitte jamais votre machine.
- **Vous le voulez dans votre langue ?** Il traduit avec un compte LLM que vous avez déjà
  (les outils en ligne de commande de Gemini, Claude ou ChatGPT, ou n'importe quelle API compatible
  OpenAI), en gardant les noms cohérents sur toute une série.
- **Sans intervention.** Une tâche nocturne complète ce qui manque encore après quelques jours :
  les sous-titres faits par des humains ont toujours la priorité et remplacent ceux de l'IA dès
  qu'ils apparaissent.

Il se branche sur [Bazarr](https://www.bazarr.media/) comme fournisseur Whisper et comme traducteur ;
Bazarr reste votre gestionnaire de sous-titres. *Non officiel, sans lien avec le projet Bazarr.*

## Fonctionnement

Il ne gère **pas** les sous-titres lui-même. Bazarr reste le seul gestionnaire de sous-titres (quand
chercher, noms de fichiers, historique, mises à niveau) ; ce service répond à deux API que Bazarr
parle déjà, plus une tâche nocturne facultative qui appuie sur les boutons de Bazarr à votre place :

| Réglage Bazarr | API servie ici | Rôle |
|---|---|---|
| Providers → **Whisper** | whisper-asr-webservice : `POST /asr`, `POST /detect-language` | Parole → SRT dans la langue d'origine (Whisper large-v3-turbo), redécoupé en sous-titres lisibles, hallucinations supprimées |
| Subtitles → Translating → **Lingarr** | Lingarr : `POST /api/translate/content` | Traduit un sous-titre avec un LLM, par lots avec un glossaire, noms mémorisés par série et vérification que chaque ligne reste bien alignée |
| — | rattrapage nocturne | Pour les éléments auxquels il manque encore votre langue après N jours : demande à Bazarr de traduire un sous-titre existant, ou d'abord de récupérer une transcription Whisper |

Bazarr « télécharge » le sous-titre Whisper comme n'importe quel résultat de fournisseur, avec un
score bas fixe : les sous-titres faits par des humains l'emportent donc toujours et le remplacent
dès qu'ils apparaissent. Ce score bas explique aussi pourquoi Bazarr ne le choisit jamais de
lui-même ; c'est le rattrapage nocturne qui fait passer un élément de « manquant » à « sous-titré ».

## Plateformes

La transcription utilise [whisper.cpp](https://github.com/ggml-org/whisper.cpp) par défaut : un seul
moteur pour tous les GPU, via le backend avec lequel votre `whisper-cli` a été compilé. Sur un Mac M4
(Metal), un épisode de 46 minutes prend environ 2,5 minutes (17× le temps réel). Le modèle
(`large-v3-turbo`, 1,6 Go) est téléchargé à la première utilisation.

| | Whisper | Comment l'obtenir |
|---|---|---|
| macOS (Apple Silicon) | whisper.cpp, Metal | `brew install whisper-cpp` |
| Linux, GPU NVIDIA / AMD / Intel | whisper.cpp compilé avec CUDA / ROCm ou Vulkan / Vulkan | le paquet de votre distribution, ou le compiler (installateur *en cours*) |
| Linux, NVIDIA sans compilation | faster-whisper | extra `pip` `[cuda]` (apporte les bibliothèques CUDA ; seul le pilote est nécessaire) |
| CPU uniquement | l'un ou l'autre | plus lent |
| Docker (Linux) | faster-whisper (CPU / NVIDIA) ou whisper.cpp (CPU / Vulkan) | exemple de la communauté dans [`examples/docker`](examples/docker) |

Les chemins NVIDIA/AMD/Intel sont écrits d'après la documentation mais pas encore testés sur du vrai
matériel : vos retours sont les bienvenus.

## Installation

```sh
git clone https://github.com/wnameless/bazarr-ai-transcriber.git
cd bazarr-ai-transcriber
./install.sh          # asks for the port, autostart and the Whisper engine
./install.sh --yes    # same, with the defaults / the previous answers
./uninstall.sh        # remove the service; asks whether to keep your settings (--keep / --purge to skip the question)
```

`install.sh` fonctionne sur macOS et Linux, installe [uv](https://docs.astral.sh/uv/) si besoin et
lance le service en arrière-plan : un agent launchd sur macOS (démarre à l'ouverture de session), un
service utilisateur systemd sur Linux (avec linger, pour qu'il démarre au boot sans que personne ne
se connecte). On le relance pour mettre à jour ou changer ses réponses ; le fichier de configuration
n'est jamais écrasé.

Choix du moteur Whisper (l'installateur détecte le GPU et en propose un) :

| `--whisper` | pour | remarques |
|---|---|---|
| `whisper.cpp` | macOS (Metal), ou toute machine qui a déjà `whisper-cli` | macOS : propose `brew install whisper-cpp` |
| `faster-whisper-cuda` | Linux + NVIDIA | pip uniquement, seul le pilote NVIDIA est nécessaire |
| `build-cuda` / `build-vulkan` / `build-hip` | Linux + NVIDIA / AMD ou Intel / AMD ROCm | compile whisper.cpp dans `~/.local/bin` ([`scripts/build-whisper-cpp.sh`](scripts/build-whisper-cpp.sh)) |
| `faster-whisper` | CPU uniquement | environ 3× le temps réel sur 9 cœurs CPU ; whisper.cpp sur le CPU faisait environ 1,4× |
| `skip` | traduction uniquement | |

Ouvrez ensuite <http://127.0.0.1:6769/> : sur une nouvelle installation, l'assistant **Configuration**
s'ouvre tout seul.

1. **Bazarr** : URL + clé API, testées sur-le-champ (la clé est enregistrée dans un fichier en chmod 600,
   pas dans la configuration).
2. **Whisper** : vérifie `whisper-cli`, télécharge le modèle avec une barre de progression, fait un essai
   et affiche le backend réellement utilisé (par ex. « Apple GPU (Metal) », « NVIDIA GPU (CUDA) », ou un
   avertissement CPU).
3. **Moteur de traduction** : choisissez agy / claude / codex / une API compatible OpenAI et traduisez
   deux lignes de test, ce qui valide d'un coup la connexion, le nom du modèle et le quota.
4. **Faire pointer Bazarr ici** : détermine l'URL que Bazarr doit utiliser (`host.docker.internal`
   depuis un conteneur Docker Desktop / OrbStack, le pont Docker sur Linux, l'adresse LAN/VPN quand
   Bazarr est sur une autre machine ; jamais une adresse publique), active le fournisseur Whisper de
   Bazarr et son traducteur Lingarr avec cette URL, et règle la langue cible et l'horaire du rattrapage
   nocturne. Si ce service doit écouter au-delà de localhost, il peut basculer, créer un jeton et
   redémarrer de lui-même.

Le service écoute sur le port 6769 (à côté du 6767 de Bazarr). Le fournisseur Whisper de Bazarr propose `http://127.0.0.1:9000`, le port de l'ancien whisper-asr-webservice ; la dernière étape de l'assistant remplit la bonne adresse pour vous.

## Mises à jour

Le service consulte les **GitHub Releases** de ce dépôt toutes les 12 heures (`update.check` ;
uniquement les versions étiquetées, jamais le dernier commit de la branche) et affiche les nouvelles
versions dans l'interface web avec leurs notes. Pour une copie installée avec `install.sh` dont le
checkout git n'a pas de modifications locales, le bandeau propose un bouton **Mettre à jour** : il
fait un checkout du tag de la version, relance `./install.sh --yes` (mêmes réponses qu'avant) et
attend que le service revienne sur la nouvelle version, puis **revient** au checkout précédent si
ce n'est pas le cas. La progression et le journal se trouvent dans le dossier de données
(`update.json`, `update.json.log`).

À la main : `git fetch --tags && git checkout <tag> && ./install.sh --yes`.
Les installations Docker ou autres reçoivent seulement l'avis ; mettez-les à jour de la même façon
que vous les avez installées.

## Interface web et configuration

<http://127.0.0.1:6769/> : tâches en cours avec leur progression, état du moteur et des solutions de
repli, file du rattrapage nocturne (Lancer maintenant / Mettre en pause / Traiter maintenant /
Ignorer), historique et un onglet **Paramètres**.

Le fichier de configuration (`~/.config/bazarr-ai-transcriber/config.yaml`, voir
[`config.example.yaml`](config.example.yaml)) fait référence. L'onglet Paramètres modifie ce même
fichier sur place, en conservant ses commentaires, donc l'édition à la main continue de fonctionner ;
un enregistrement basé sur une copie périmée du fichier est refusé au lieu de l'écraser. Les
modifications enregistrées s'appliquent sans redémarrage (sauf `server.*`).

Chaque réglage peut aussi être défini par variable d'environnement : `BAT_HOST`, `BAT_PORT`,
`BAT_TOKEN`, `BAT_DATA_DIR`, `BAT_CONFIG`, ou `BAT__<section>__<key>=<yaml>` pour tout le reste
(`BAT__translate__engine=openai`). Elles l'emportent sur le fichier et apparaissent verrouillées
dans l'interface.

L'interface est disponible en English, 繁體中文, 简体中文, Deutsch, Français, Español et Português
(Brasil) ; elle suit la langue du navigateur et peut être changée depuis l'en-tête. Les textes se
trouvent dans [`bazarr_ai_transcriber/i18n/`](bazarr_ai_transcriber/i18n), un fichier JSON par
langue, `en.json` servant de source. Pour ajouter une langue, copiez `en.json` vers `<code>.json`
(une étiquette BCP 47), traduisez les valeurs et renseignez `_meta.name` / `_meta.locale` ; les clés
omises retombent sur l'anglais. Les noms de langues viennent du navigateur (`Intl.DisplayNames`).

## Sécurité

- Écoute sur `127.0.0.1` par défaut. Le service exécute des outils d'IA sous votre compte : ne
  l'exposez pas sur Internet.
- Si vous le liez à une adresse LAN ou du pont Docker, définissez `server.token` : l'interface web le
  demande une fois, et Bazarr l'envoie depuis le champ « API key » de Lingarr.
- Le fournisseur Whisper de Bazarr ne peut pas envoyer de jeton, donc `/asr` n'est protégé que par
  `server.allow` (plages d'adresses privées par défaut).

## Moteurs de traduction

| moteur | authentification | réglage du modèle | remarques |
|---|---|---|---|
| `agy` | connexion Antigravity CLI | motif glob sur `agy models`, par ex. `gemini-[0-9]*-hydrogen` + `effort: medium` | supprime les conversations qu'il crée |
| `claude` | connexion Claude Code | `sonnet` / `opus` / `haiku` | `--no-session-persistence`, aucun outil |
| `codex` | connexion Codex CLI | motif glob sur `codex debug models` | `--ephemeral`, bac à sable en lecture seule |
| `openai` | clé API (fichier ou variable d'environnement) | n'importe quel id de `/v1/models` | OpenAI, DeepSeek, Gemini API, OpenRouter, Ollama, LiteLLM |

- Les motifs glob désignent la version correspondante la plus récente. Fixez un chiffre
  (`gemini-[0-9]*-neon`, pas `gemini-*-neon`) pour qu'ils ne puissent pas correspondre à des modèles
  sans rapport.
- `quota_fallback` bascule vers des moteurs moins chers quand l'un d'eux n'a plus de quota, avec un
  délai de refroidissement.
- Les CLI sur abonnement ne sont pilotées que via leurs modes non interactifs officiels. Savoir si un
  usage scripté est couvert par votre offre se règle entre vous et le fournisseur : consultez leurs
  conditions.

Les sous-titres sont envoyés par lots numérotés (80 sous-titres par défaut) avec un glossaire des noms
établi une fois par fichier. Les noms choisis pour un épisode sont mémorisés pour la série
(`series-glossary.json` dans le dossier de données, modifiable) et réutilisés dans les suivants.
Chaque ligne traduite reprend aussi les premiers mots de sa ligne source, si bien qu'un lot où le
modèle a redistribué les phrases d'un sous-titre à l'autre (chaque sous-titre décalé d'une ligne, ce
qu'une vérification des id ne peut pas détecter) est refait. Des lots plus gros vont plus vite mais
rendent ce décalage plus probable.

- `codex` utilise par défaut le niveau `luna`, qui fonctionne avec un compte ChatGPT gratuit.
- La vérification des lignes n'est activée par défaut que pour le moteur `openai` (`check_alignment: auto`) : ce sont les modèles locaux et petits qui décalent les lignes, et elle ajoute environ 30 % au temps de traduction. `on` ou `off` la forcent.
- Serveurs locaux compatibles OpenAI : si un petit modèle recopie la source ou complète sa réponse
  avec des espaces, définissez `json_mode: object` ; pour les modèles à raisonnement, définissez aussi
  `effort: none`.

## Licence

MIT
