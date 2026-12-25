# Installer SADS

*Version anglaise : [Installing SADS](../installation.md).*

SADS fonctionne sous Windows 11 et Linux, soit depuis une copie des sources installée par un script, soit dans Docker. Dans les deux cas, les données sont rangées dans `SADS_HOME`, hors de l'arborescence des sources.

## Prérequis

| Outil | Version | Sert à |
|---|---|---|
| Git | 2.40+ | Projets, worktrees, branches d'intégration |
| [uv](https://docs.astral.sh/uv/getting-started/installation/) | récente | Installer Python 3.12 et les dépendances de SADS |
| Node.js | 22+ | Construire le tableau de bord (facultatif : la CLI et l'API fonctionnent sans) |
| Au moins un fournisseur de LLM | | Voir [Fournisseurs](#3-déclarer-vos-fournisseurs) |
| Docker | facultatif | Lancer les gates dans des conteneurs, ou SADS lui-même dans un conteneur |

Les scripts d'installation vérifient ces prérequis. Ils ne les installent jamais à votre place.

## Option A : le script d'installation

```powershell
# Windows (PowerShell)
git clone https://github.com/sarakata64/SADS.git
cd SADS
powershell -ExecutionPolicy Bypass -File scripts\install.ps1
```

```sh
# Linux
git clone https://github.com/sarakata64/SADS.git
cd SADS
sh scripts/install.sh
```

Le script fait quatre choses (cinq avec `-Service` / `--service`) :

1. Il vérifie la présence de Git et de uv, et de Node 22+ pour construire le tableau de bord.
2. Il installe la commande `sads` comme outil uv, en mode éditable : la copie que vous avez clonée *est* l'installation. Python 3.12 est fourni par uv.
3. Il construit le tableau de bord dans `dashboard/dist`. `-NoDashboard` / `--no-dashboard` saute cette étape ; sans Node, elle est sautée d'office, avec un message.
4. Il lance `sads init` (base de données, jeton de l'API, connaissances partagées) puis `sads health`.
5. Avec `-Service` (Windows) ou `--service` (Linux), il lance `sads service install`, pour que SADS démarre à chaque ouverture de session.

**Mettre à jour.** Récupérez la nouvelle version (`git pull`), puis relancez le script. Il met à jour sur place et garde vos données et votre jeton.

Si le script signale que le dossier des outils uv n'est pas dans votre `PATH`, lancez `uv tool update-shell` puis ouvrez un nouveau terminal.

### Où vont les données

`SADS_HOME` vaut par défaut `%LOCALAPPDATA%\SADS` sous Windows et `~/.local/share/sads` sous Linux. Définissez la variable d'environnement `SADS_HOME` pour choisir un autre emplacement.

| Chemin | Contenu |
|---|---|
| `sads.db` | Projets, missions, tâches, exécutions, résultats des gates, approbations, chaîne d'audit, connaissances |
| `config/providers.yaml` | Vos fournisseurs de LLM (des références aux clés, jamais les clés) |
| `config/api_token` | Le jeton d'accès à l'API (fichier lisible par vous seul) |
| `logs/` | Journaux de l'application et des gates |
| `runs/` | Fichiers d'audit de la politique et du hook, par exécution |
| `transcripts/` | Conversations des agents |
| `worktrees/` | Un worktree Git par tâche active (temporaire) |
| `backups/` | Emplacement par défaut de `sads backup create` |

## Option B : Docker

L'image contient l'API, le tableau de bord et le planificateur. Elle tourne avec un utilisateur sans privilèges (uid 10001) et garde toutes ses données dans le volume `/data`.

```sh
docker compose -f docker/compose.yaml up -d --build
docker compose -f docker/compose.yaml exec api sads token show
```

Le tableau de bord est alors sur <http://127.0.0.1:8765>. Le fichier compose ne publie le port que sur `127.0.0.1`.

- **Dépôts.** Ils doivent être montés dans le conteneur. Le fichier compose monte `./repos` (à côté de `compose.yaml`) sur `/repos`. Enregistrez un dépôt avec `docker compose -f docker/compose.yaml exec api sads project add /repos/<nom>`. Un dépôt dont les fichiers appartiennent à un autre utilisateur (toujours le cas pour un montage depuis Windows) demande aussi `git config --global --add safe.directory /repos/<nom>` dans le conteneur.
- **Fournisseurs.** Dans l'image, les agents joignent les modèles en HTTP (`openai_compat`, `anthropic`, `gemini`). La CLI Claude Code et les autres CLI d'agents ne sont pas installées dans l'image : pour elles, utilisez l'installation par script.
- **Clés d'API.** Passez-les en variables d'environnement des services `scheduler` et `api`, et référencez-les en `env://VARIABLE` dans `providers.yaml`. N'écrivez jamais une clé dans le fichier compose.

Pour construire l'image seule : `docker build -f docker/Dockerfile -t sads .` (depuis la racine du dépôt).

## Après l'installation

### 1. Vérifier l'installation

```sh
sads health      # SADS_HOME, base de données joignable, schéma à jour
```

### 2. Démarrer les services

```sh
sads up          # API + tableau de bord sur http://127.0.0.1:8765, et le planificateur
```

`sads up` démarre ce qui ne tourne pas encore, attend l'API, puis ouvre le tableau de bord **déjà connecté**, grâce à un lien à usage unique valable 60 secondes. Ctrl+C arrête ce qu'il a démarré. Ses options : `--no-browser`, `--port`, `--max-concurrency`, `--no-scheduler`, `--log-file`.

Les deux processus peuvent aussi tourner séparément, par exemple dans deux terminaux : `sads serve` (API et tableau de bord) et `sads run` (planificateur : agents, gates, revue, intégration). Connectez-vous ensuite au tableau de bord avec `sads open`, ou en collant le jeton donné par `sads token show`.

Pour démarrer SADS automatiquement à l'ouverture de session, lancez `sads service install`, ou passez `-Service` / `--service` au script d'installation (voir [Exploitation](exploitation.md#processus)).

### 3. Déclarer vos fournisseurs

SADS fonctionne avec n'importe quel LLM. Au choix :

- lancez `sads provider init-claude` si la CLI Claude Code est installée et connectée ;
- ajoutez un fournisseur depuis la page **Fournisseurs** du tableau de bord (**Ajouter un fournisseur**) ;
- ou copiez `configs/providers.example.yaml` vers `<SADS_HOME>/config/providers.yaml` et gardez les fournisseurs que vous utilisez : API compatibles OpenAI (OpenAI, Ollama, vLLM, LM Studio, OpenRouter, Mistral…), API Anthropic, Gemini, ou une autre CLI d'agent.

Les clés d'API sont des références :

- `env://OPENAI_API_KEY` lit une variable d'environnement ;
- `secret://openai` lit le trousseau du système (`sads secret set openai`).

Une clé saisie dans le tableau de bord va directement dans le trousseau.

Chaque champ, et la façon dont SADS choisit un modèle, est expliqué dans [Configurer les fournisseurs](fournisseurs.md). Vérifiez ensuite chaque modèle :

```sh
sads provider test <id-du-fournisseur> --model <modèle>
```

### 4. Enregistrer un projet

```sh
sads project scan C:\chemin\vers\depot     # lecture seule : détecte les technologies et propose des gates
sads project add C:\chemin\vers\depot --accept-proposal
```

Relisez le `.sads/project.yaml` proposé, surtout les gates : ce sont les commandes qui décident si un travail est accepté. Vous pouvez aussi écrire ce fichier vous-même et le commiter dans le dépôt. Le [guide d'utilisation](guide-utilisateur.md) explique les missions.

## Désinstaller

```sh
uv tool uninstall sads
```

Supprimez ensuite `SADS_HOME` si vous n'avez plus besoin des données ; faites d'abord une sauvegarde (`sads backup create`). SADS ne modifie jamais vos dépôts en dehors des branches qu'il crée (`sads/...`) et des livraisons que vous approuvez.
