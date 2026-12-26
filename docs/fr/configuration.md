# Référence de configuration

*Version anglaise : [Configuration reference](../configuration.md).*

Cette page rassemble **tous les réglages de SADS** : ce que chacun fait, sa valeur par défaut, et quand un changement prend effet. Deux guides expliquent le raisonnement plus en détail : [Configurer les fournisseurs](fournisseurs.md) et [Agents, skills et prompts](agents.md). Pour voir ces réglages utilisés du début à la fin, suivez le [tutoriel du site vitrine](tutoriel-site-vitrine.md).

## Où se trouvent les réglages

| # | Quoi | Fichier ou source | Portée | Un changement prend effet |
|---|---|---|---|---|
| 1 | Installation | Variables d'environnement `SADS_*` (ou un fichier `.env`) | Un processus | Au prochain démarrage du processus |
| 2 | Modèles | `<SADS_HOME>/config/providers.yaml` | Cette machine | Dès la tâche suivante, sans redémarrer (le fichier est relu quand il change) |
| 3 | Projet | `.sads/project.yaml` dans le dépôt du projet | Un projet | Après un rechargement : **Recharger** sur la page Projets, ou `POST /api/v1/projects/<nom>/reload` (sans redémarrer) |
| 4 | Plan de mission | Proposé par `plan-auto`, ou votre propre YAML/JSON (`sads mission plan`) | Une mission | Figé une fois le plan approuvé |
| 5 | Rôles | `agents/<rôle>.md` dans la copie de SADS | Tous les projets | Au prochain démarrage de `sads run` et `sads serve` |
| 6 | Skills | `skills/<skill>/SKILL.md` dans la copie de SADS | Tous les rôles qui les citent | Au prochain démarrage de `sads run` et `sads serve` |
| 7 | Connaissances du projet | `.sads/knowledge/*.md` dans le dépôt du projet | Un projet | Après `sads knowledge reindex --project <nom>` ou un rechargement |
| 8 | Options des commandes | `sads serve`, `sads run`, … | Cette commande | Immédiatement |
| 9 | Tableau de bord | Le navigateur | Ce navigateur | Immédiatement |
| 10 | Notifications d'équipe | `<SADS_HOME>/config/notifications.yaml` | Cette machine | `sads run` : dans les 10 secondes (le fichier est relu à chaque tour) |

---

## 1. Installation : variables d'environnement

Chaque réglage ci-dessous se lit dans une variable d'environnement préfixée `SADS_`. Un fichier `.env` dans le dossier où la commande est lancée est lu aussi ; les variables d'environnement l'emportent sur lui.

| Variable | Défaut | Rôle |
|---|---|---|
| `SADS_HOME` | `%LOCALAPPDATA%\SADS` (Windows), `~/.local/share/sads` (Linux) | Où SADS garde toutes ses données (voir ci-dessous) |
| `SADS_DATABASE_URL` | `sqlite:///<SADS_HOME>/sads.db` | Base de données. Seule la base SQLite intégrée est prise en charge ; les sauvegardes en ont besoin |
| `SADS_API_HOST` | `127.0.0.1` | Adresse d'écoute de `sads serve`. Une adresse autre que la boucle locale exige aussi `--allow-remote` |
| `SADS_API_PORT` | `8765` | Port de `sads serve` |
| `SADS_API_TOKEN` | aucun | Remplace le fichier de jeton. Au moins 32 caractères. Ne le commitez jamais |
| `SADS_MAX_CONCURRENCY` | `2` | Tâches que `sads run` exécute en même temps (1–64), sauf si `--max-concurrency` est donné |
| `SADS_OWNER_NAME` | `owner` | Votre nom dans le journal d'audit : les décisions prises avec le jeton sont enregistrées comme `user:<nom>`. Lettres, chiffres, `.`, `_`, `-` |
| `SADS_MIN_FREE_DISK_BYTES` | `1000000000` (1 Go) | En dessous de cet espace libre, `/health` signale le disque comme non OK |
| `SADS_DASHBOARD_DIR` | `dashboard/dist` à côté des sources de SADS | D'où le tableau de bord construit est servi |

### Ce que contient `SADS_HOME`

| Chemin | Contenu |
|---|---|
| `sads.db` | Projets, missions, tâches, exécutions, résultats des gates, approbations, chaîne d'audit, connaissances |
| `config/providers.yaml` | Vos modèles (section 2) |
| `config/notifications.yaml` | Vos webhooks (section 10). Les adresses n'y sont que des références |
| `config/api_token` | Jeton de l'API, créé par `sads init` (fichier lisible par vous seul). Affichez-le avec `sads token show`. Supprimez-le pour en changer |
| `logs/<canal>/` | Journaux JSON-lines `application`, `agents`, `providers` et `security`. Chaque fichier tourne à 10 Mo et garde 5 anciens fichiers |
| `logs/gates/` | Journaux des gates : des preuves, jamais tournés |
| `runs/<exécution>/` | Audit de la politique et du hook, par exécution |
| `transcripts/` | Conversations des agents |
| `worktrees/` | Un worktree Git par tâche active |
| `backups/` | Emplacement par défaut de `sads backup create` |
| `login-codes/` | Empreintes des codes de connexion à usage unique de `sads up` et `sads open` (lisibles par vous seul, jamais sauvegardés). Les codes expirés sont purgés |
| `up.pid` | Les processus démarrés par `sads up`, pour que `sads down` arrête ceux-là et rien d'autre |
| `logs/up.log` | Sortie de `sads up` quand il tourne à l'ouverture de session (`sads service install`) |

---

## 2. Modèles : `providers.yaml`

Explications complètes et exemples : [Configurer les fournisseurs](fournisseurs.md). La plupart de ces réglages se modifient aussi depuis la page **Fournisseurs** du tableau de bord (section 9).

```yaml
providers:
  <id>:                       # minuscules, chiffres, - et _
    type: claude_code         # claude_code | openai_compat | anthropic | gemini | external_cli
    ...champs du fournisseur...
    models:
      <id du modèle>:
        ...champs du modèle...
routing:
  ...champs du routage...
```

### Champs d'un fournisseur

| Champ | Défaut | Rôle |
|---|---|---|
| `type` | obligatoire | Comment SADS parle au modèle (voir les [types de fournisseurs](fournisseurs.md#types-de-fournisseurs)) |
| `enabled` | `true` | `false` garde l'entrée mais ne l'utilise jamais |
| `description` | `""` | Affichée sur la page Fournisseurs |
| `data_location` | `cloud` | `cloud`, `self_hosted` ou `local` : limite les projets qui peuvent l'utiliser (section 3, `classification`) |
| `command` | — | Programme pour `claude_code` (par exemple `claude`) |
| `command_template` | — | argv pour `external_cli` ; doit contenir `{prompt}` ou `{prompt_file}` |
| `extra_args` | `[]` | Arguments supplémentaires pour la CLI |
| `base_url` | — | Adresse de l'API. Obligatoire pour `openai_compat` |
| `api_key` | aucune | `env://VARIABLE` ou `secret://nom` uniquement ; une clé écrite en clair est refusée |
| `headers` | `{}` | En-têtes HTTP supplémentaires |
| `inherit_env` | `[]` | Variables d'environnement transmises au processus de l'agent |
| `max_tokens_param` | `max_tokens` | Ou `max_completion_tokens`, pour les API qui l'exigent |
| `timeout_s` | `600` | Par requête au modèle, 5–86400 |
| `max_retries` | `2` | Nouvelles tentatives d'une requête après une erreur passagère, 0–10 |
| `daily_budget_usd` | aucun | Plafond journalier : le fournisseur n'est plus choisi une fois la dépense du jour atteinte |
| `models` | obligatoire | Au moins un |

### Champs d'un modèle

| Champ | Défaut | Rôle |
|---|---|---|
| `rank` | `100` | Plus bas = préféré |
| `capabilities` | `[]` | Parmi `edit_files`, `run_shell`, `tool_use`, `web_access`, `long_context`, `vision`, `structured_output`, `resumable_session`, `subagents`. Le runtime ajoute les siennes : Claude Code les fournit toutes sauf `long_context` et `vision`. Un modèle d'API avec `tool_use` gagne `edit_files`, `run_shell` et `resumable_session` |
| `context_window` | aucune | Informatif |
| `max_output_tokens` | `8192` | Limite de sortie par requête (types d'API) |
| `pricing` | aucun | `{input_per_mtok, output_per_mtok}` en $ : estimation des coûts et stratégie `cost` |

### Champs du routage

| Champ | Défaut | Rôle |
|---|---|---|
| `routing.strategy` | `quality` | `quality` (rang), `cost` (prix), `local-first` (local, puis auto-hébergé, puis cloud) |
| `routing.preferences` | `[]` | Fournisseurs ou `fournisseur/modèle` essayés en premier, dans cet ordre |
| `routing.role_overrides` | `{}` | Attache un rôle à un fournisseur ou un modèle, par exemple `{code-reviewer: claude/haiku}` |
| `routing.require_verified` | `false` | N'utiliser que les modèles qui ont réussi `sads provider test` |

### Commandes

| Commande | Usage |
|---|---|
| `sads provider init-claude [--force]` | Écrit une entrée Claude Code |
| `sads provider list` | Valide le fichier et montre les capacités effectives de chaque modèle |
| `sads provider set <id> [--enable/--disable] [--budget N] [--no-budget] [--base-url URL] [--command CMD] [--timeout S] [--key-ref env://VAR] [--key]` | Modifie un fournisseur sur place (`''` retire une valeur ; `--key` demande la clé et la garde dans le trousseau du système sous `secret://provider-<id>`) |
| `sads provider test <id> --model <modèle>` | Vérifie un modèle pour de vrai |
| `sads secret set <nom>` / `sads secret delete <nom>` | Enregistre ou retire une clé du trousseau du système, à utiliser comme `secret://<nom>` |

---

## 3. Projet : `.sads/project.yaml`

Ce fichier est commité dans le dépôt du projet. `sads project scan <chemin>` en propose un, et `sads project add <chemin>` enregistre le projet. Modifiez le fichier dans le dépôt, commitez, puis rechargez le projet.

```yaml
version: 1
name: mon-site
description: Site vitrine statique
classification: internal
default_branch: main
protected_branches: [main]
stacks: [static-web]
gates:
  site-check:
    command: [python, tools/check_site.py, site]
    timeout_s: 120
write_scopes:
  frontend-engineer: ["site/**"]
allowed_providers: [claude]
budget:
  per_task_usd: 1.0
max_parallel_tasks: 2
instructions: |
  Texte ajouté au prompt système de chaque agent pour ce projet.
```

| Champ | Défaut | Rôle |
|---|---|---|
| `version` | `1` | Version du format (seulement 1) |
| `name` | obligatoire | Nom du projet dans les commandes et l'API : lettres, chiffres, `.`, `_`, `-` (100 au plus) |
| `description` | `""` | Texte libre |
| `classification` | `internal` | Quels fournisseurs peuvent voir le code. `public` et `internal` : tous. `confidential` : `self_hosted` ou `local` seulement. `local-only` : `local` seulement |
| `default_branch` | `main` | Branche de départ des missions et de leur livraison. Toujours protégée |
| `protected_branches` | `[main, master]` | Branches que les agents ne peuvent jamais extraire ni modifier. Une livraison vers elles exige une approbation humaine |
| `stacks` | `[]` | Technologies détectées ou déclarées (informatif) |
| `gates` | `{}` | Les contrôles qu'une tâche doit réussir (ci-dessous) |
| `write_scopes` | `{}` | Par rôle, les motifs (globs) où il peut écrire dans ce projet. Remplace le `write_scope` du rôle |
| `allowed_providers` | aucun (tous) | Identifiants des fournisseurs que ce projet peut utiliser |
| `budget` | `{}` | Seul `per_task_usd` est utilisé : la limite de coût d'une session d'agent (tâche ou revue). Claude Code la reçoit en `--max-budget-usd` ; la boucle d'agent intégrée s'arrête quand elle est dépassée. La tentative échoue alors. Les autres clés sont ignorées. Le budget par tâche se choisit aussi depuis la page Projets ou avec `sads project budget` : ce choix est gardé par SADS et remplace cette valeur, sans modifier le fichier |
| `max_parallel_tasks` | `1` | Tâches de ce projet qui peuvent tourner en même temps (1–16), dans la limite du planificateur |
| `instructions` | `""` | Ajoutées au prompt système de chaque agent pour ce projet |

### Une gate

| Champ | Défaut | Rôle |
|---|---|---|
| `command` | obligatoire | Liste argv, ou une chaîne découpée comme le ferait un shell. Tourne dans le worktree de la tâche, sans shell |
| `timeout_s` | `900` | Limite, 1–86400 s |
| `mandatory` | `true` | Les gates obligatoires tournent pour chaque tâche de code dont le plan ne fixe pas `required_gates`, et toujours à la vérification de la mission avant livraison. Une gate non obligatoire ne tourne que pour les tâches qui la citent dans `required_gates` |
| `env` | `[]` | Variables données à la gate : `NOM` transmet la variable de la machine ; `NOM=env://X` ou `NOM=secret://n` résout une référence. Les valeurs sont masquées dans le journal |
| `docker_image` | aucune | Lance la gate dans cette image, avec le worktree monté sur `/work` |
| `network` | `false` | Pour les gates Docker : `false` lance le conteneur avec `--network none` |

Les gates tournent dans l'ordre où elles sont déclarées dans ce fichier, pour les tâches comme à la vérification de la mission : une gate peut donc s'appuyer sur le résultat d'une précédente (par exemple `configure`, puis `build`, puis `test`). Toutes les gates tournent, même après un échec, pour que le rapport soit complet. Les noms de gates utilisent des minuscules, des chiffres, `-` et `_`. L'analyseur de secrets intégré tourne toujours en plus de vos gates et ne peut pas être désactivé. Un projet sans aucune gate obligatoire ne peut pas recevoir de tâches de code : un tel plan est refusé.

#### Ce que peut être une gate

SADS n'impose aucun langage ni outil. Une gate est **n'importe quelle commande** qui se termine avec le code 0 quand le travail est acceptable, et avec un autre code sinon ; sa sortie est gardée comme preuve. Utilisez les commandes que votre projet lance déjà pour se construire et se tester :

| Projet | Gates habituelles |
|---|---|
| Python | `[uv, run, pytest, -q]`, `[uv, run, ruff, check, .]` |
| Node, React, Vue | `[npm, test]`, `[npm, run, lint]`, `[npm, run, build]` |
| C++ avec CMake | `[cmake, -S, ., -B, build]`, `[cmake, --build, build, --config, Debug]`, `[ctest, --test-dir, build, -C, Debug]` |
| .NET | `[dotnet, build]`, `[dotnet, test]` |
| Java, Kotlin, Android | `[./gradlew, test]`, `[mvn, -q, verify]` |
| Rust | `[cargo, build]`, `[cargo, test]` |
| Go | `[go, vet, ./...]`, `[go, test, ./...]` |
| HTML et CSS simples | Un script de contrôle à vous, comme celui du [tutoriel du site vitrine](tutoriel-site-vitrine.md), ou un outil comme `html-validate` |

`sads project scan <chemin>` propose des gates d'après les fichiers trouvés (`pyproject.toml`, `package.json`, `CMakeLists.txt`, `build.gradle`…), et les modèles de `sads project init` viennent avec les leurs. N'écrivez un script à vous que si aucun outil existant ne vérifie ce qui vous importe.

---

### Partir d'un modèle de projet

`sads project init <chemin> --template <nom>` crée le dossier, en fait un dépôt Git, écrit un premier jeu de fichiers dont `.sads/project.yaml` et ses gates, commite exactement ces fichiers avec votre identité Git, et enregistre le projet. Il n'écrase jamais un fichier. Modèles fournis :

| Modèle | Gates | Périmètres d'écriture |
|---|---|---|
| `static-web` | `site-check` : structure, bases de l'accessibilité, liens et aucun CDN (`tools/check_site.py`, bibliothèque standard de Python seulement) | `frontend-engineer` : `site/**` |
| `python-package` | `unit` (`uv run pytest -q`), `lint` (`uv run ruff check .`), `types` (`uv run mypy`) | aucun |
| `cpp-cmake` | `configure` (`cmake -S . -B build`), `build` (`cmake --build build --config Debug`, les avertissements du compilateur sont des erreurs), `test` (`ctest --test-dir build -C Debug` ; les tests utilisent un petit lanceur intégré, rien à télécharger) | aucun |

Les gates des trois modèles sont vérifiées par des tests de SADS sur un projet tout juste généré.

Un modèle est un dossier `templates/<nom>/` de la copie de SADS : un `template.yaml` avec une `description`, et une arborescence `files/`. Contenus et chemins peuvent utiliser `{{name}}`, `{{package}}` (le nom sous forme d'identifiant Python), `{{description}}` et `{{description_json}}` (entre guillemets, pour YAML et TOML). Le `.sads/project.yaml` produit est validé avant que quoi que ce soit soit écrit.

---

## 4. Plan de mission

`sads mission plan-auto <id>` propose un plan. Vous pouvez aussi joindre le vôtre tant que la mission est un brouillon : `sads mission plan <id> plan.yaml`.

```yaml
summary: Deux pages, puis une revue.
tasks:
  - key: home
    role: frontend-engineer
    title: Page d'accueil
    spec: Écrire site/index.html ...
    acceptance_criteria: ["un seul h1", "site-check réussit"]
  - key: review
    role: code-reviewer
    title: Revue finale
    kind: analysis
    depends_on: [home]
```

| Champ | Défaut | Rôle |
|---|---|---|
| `summary` | `""` | Résumé du plan |
| `tasks[].key` | obligatoire | Identifiant court, unique dans le plan : minuscules, chiffres, `-`, `_` |
| `role` | obligatoire | Un des rôles assignables (section 5) |
| `title` | obligatoire | 3 à 300 caractères |
| `spec` | `""` | Ce qu'il faut faire : le corps du prompt de la tâche |
| `acceptance_criteria` | `[]` | Listés dans le prompt de la tâche |
| `kind` | `code` | `code` : doit modifier le dépôt, puis passe par les gates, la revue et l'intégration. `analysis` : produit seulement un rapport |
| `priority` | `100` | 0–1000. Parmi les tâches prêtes, la priorité la plus haute passe d'abord |
| `depends_on` | `[]` | Clés des tâches à terminer avant. Les cycles sont refusés |
| `required_capabilities` | `[]` | Capacités de modèle supplémentaires pour cette tâche |
| `required_gates` | toutes les gates obligatoires | Remplace l'ensemble des gates lancées pour cette tâche (gates déclarées seulement). Les gates obligatoires tournent quand même à la vérification de la mission |
| `max_attempts` | `3` | 1–10. Après la dernière tentative ratée, la tâche passe en `needs_human` |
| `timeout_s` | `3600` | Limite d'une session d'agent pour cette tâche, 60–86400 s |

---

## 5. Rôles : `agents/<rôle>.md`

Il y a 22 rôles ; 21 peuvent recevoir des tâches. La liste complète et ce que chacun peut faire : [Agents, skills et prompts](agents.md#les-22-rôles).

| Champ d'en-tête | Défaut | Rôle |
|---|---|---|
| `name` | obligatoire | Identifiant du rôle |
| `title`, `description` | obligatoires | Montrés au planificateur, qui choisit les rôles d'après leur description |
| `tools` | `[read]` | `read`, `write`, `shell`, `web` |
| `write_scope` | `[]` | Motifs où le rôle peut écrire (les projets peuvent les remplacer avec `write_scopes`) |
| `skills` | `[]` | Skills ajoutés au prompt |
| `required_capabilities` | `[]` | Capacités de modèle supplémentaires. Les outils ajoutent les leurs : `write` exige `edit_files`, `shell` exige `run_shell`, `web` exige `web_access` |
| `web` | `false` | Accès au web |
| `independent` | `false` | Doit tourner sur un autre modèle que celui de l'auteur |
| `produces` | `code` | `code` ou `analysis` |
| `dispatchable` | `true` | `false` : ne reçoit jamais de tâche |

Le corps Markdown est le prompt système du rôle.

---

## 6. Skills : `skills/<nom>/SKILL.md`

| Champ d'en-tête | Rôle |
|---|---|
| `name` | Identifiant du skill, cité dans `skills:` des rôles |
| `description` | Une ligne |

Le corps Markdown est ajouté au prompt système de chaque rôle qui cite le skill, sous `## Skill: <nom>`.

---

## 7. Connaissances du projet : `.sads/knowledge/*.md`

- **Ce qui est indexé.** Les fichiers Markdown commités sur la **branche par défaut** du projet ; les brouillons et les autres branches ne le sont pas. Le titre est le premier titre `# `, sinon le nom du fichier.
- **Comment les agents s'en servent.** Les agents de ce projet reçoivent jusqu'à trois entrées pertinentes (6000 caractères au plus). Les agents des autres projets ne les voient jamais.
- **Connaissances partagées.** Elles se trouvent dans `knowledge/global/` de la copie de SADS. Une leçon de projet ne devient partagée qu'au travers d'un `sads knowledge promote <id>` approuvé.

| Commande | Usage |
|---|---|
| `sads knowledge reindex --project <nom>` | Relit les fichiers commités (sans `--project` : les connaissances partagées) |
| `sads knowledge search "<mots>" --project <nom>` | Ce qu'un agent de ce projet trouverait |
| `sads knowledge list --project <nom>` | Liste les entrées de connaissances du projet |

---

## 8. Options des commandes

| Commande | Options |
|---|---|
| `sads init` | aucune. Crée `SADS_HOME`, met à jour la base, crée le jeton, indexe les connaissances partagées. Peut être relancée sans risque |
| `sads up` | `--no-browser`, `--port`, `--max-concurrency N`, `--no-scheduler`, `--log-file fichier` (toute la sortie dans un fichier). Ne démarre que ce qui ne tourne pas encore, puis le maintient : un service qui s'arrête est relancé (abandon après 6 arrêts en 10 minutes) |
| `sads project check [chemin]` | `--gate NOM` (répétable ; défaut : toutes les gates obligatoires), `--base REF` (référence de comparaison de l'analyse des secrets ; défaut : là où la branche a quitté la branche par défaut). Lance l'analyse des secrets et les gates comme SADS le fait, dans l'ordre déclaré, sur la copie de travail. Code de sortie 0 quand tout réussit, 1 sinon, 2 pour une erreur de configuration. N'a pas besoin de la base de SADS : utilisable en CI |
| `sads provider resume <id>` | Termine tout de suite la pause d'un fournisseur (par exemple une fois son compte rechargé) et réveille les tâches qui l'attendaient |
| `sads provider set <id>` | `--enable/--disable`, `--budget USD`, `--no-budget`, `--base-url URL`, `--command CMD`, `--timeout S`, `--key-ref env://VAR` ou `--key` (demande la clé ; trousseau du système). `''` retire une valeur. Modifie `providers.yaml` sur place, garde l'ancien fichier en `providers.yaml.bak` ; pas besoin de redémarrer |
| `sads notify address <nom>` | `--url-ref env://VAR` (ou saisissez la nouvelle adresse à l'invite). Garde les événements et les projets du webhook |
| `sads queue add <projet> [objectif ...]` | `--file objectifs.txt` (un objectif par paragraphe). Aussi `sads queue list <projet>`, `sads queue move <id> <place>` (1 démarre en premier), `sads queue remove <id>` |
| `sads roadmap propose <projet> <document>` | `--instructions "..."` (ce dont tenir compte, par exemple « la phase 1 seulement »). Le document est un chemin à l'intérieur du dépôt. Ensuite `sads roadmap show <id>`, `export <id> fichier.json`, `edit <id> fichier.json`, `approve <id>`, `reject <id> --reason` |
| `sads scheduler status`, `pause`, `resume`, `concurrency [N]` | La pause n'arrête que le nouveau travail ; `concurrency` sans N revient à `SADS_MAX_CONCURRENCY`. Chaque planificateur obéit dès son prochain tour |
| `sads open` | `--print` (affiche le lien de connexion à usage unique au lieu de l'ouvrir) |
| `sads serve` | `--host`, `--port` (défauts : `SADS_API_HOST`, `SADS_API_PORT`), `--allow-remote` (obligatoire pour une adresse autre que la boucle locale) |
| `sads run` | `--max-concurrency N` (défaut `SADS_MAX_CONCURRENCY`), `--retry-base-seconds S` (défaut 30 : délai avant la première nouvelle tentative, doublé à chaque tentative, 30 minutes au plus) |
| `sads project add <chemin>` | `--config fichier.yaml` (utiliser cette configuration), `--write-config` (l'écrire dans le dépôt), `--accept-proposal` (utiliser la proposition de l'analyse) |
| `sads project init <chemin>` | `--template nom` (obligatoire ; `sads project templates` les liste), `--name`, `--description`, `--no-commit`, `--no-register` |
| `sads doctor`, `sads down`, `sads service install/uninstall/status` | aucune |
| `sads backup create` | `--output fichier.zip` |
| `sads backup restore <fichier>` | `--force` (met d'abord les données existantes de côté) |
| `sads metrics` | `--days N` (1–365, défaut 7) |
| Commandes de décision (`mission approve`, `approval approve/reject`, `task cancel/requeue`, `mission cancel`) | `--reason "..."`, enregistrée dans le journal d'audit |

Chaque commande a une option `--help`.

### Limites fixes (non réglables)

| Limite | Valeur |
|---|---|
| Session d'agent pour une tâche | `timeout_s` de la tâche (1 heure par défaut), 60 tours |
| Session de revue | 30 minutes au plus, 40 tours |
| Session de planification | 30 minutes, 40 tours ; une nouvelle tentative avec l'erreur en retour |
| Bail du planificateur | 60 s, renouvelé toutes les 20 s ; un planificateur est signalé arrêté après 60 s sans signe de vie |
| Pause d'un fournisseur limité en débit (coupe-circuit) | Automatique, puis le fournisseur est réessayé |
| Connaissances dans un prompt | 3 entrées, 6000 caractères |
| Lien de connexion (`sads up`, `sads open`) | Valable 60 s, utilisable une fois |
| Lien d'aperçu d'un résultat | Valable 15 minutes, pour un commit ; fichiers de 10 Mo au plus ; les scripts ne s'exécutent jamais |
| `sads up` | Attend jusqu'à 180 s que l'API réponde |
| `sads down`, Ctrl+C sur `sads up` | 30 s pour que le planificateur termine son étape en cours, puis les processus sont arrêtés |
| `sads doctor` | Avertit à 80 % d'un budget journalier, échoue à 100 % ; signale une tâche active inchangée depuis 2 heures |
| Démarrage à l'ouverture de session sous Windows | La commande de la tâche planifiée fait 261 caractères au plus : un chemin `SADS_HOME` très long est refusé |

---

## 9. Tableau de bord

| Réglage | Où |
|---|---|
| Jeton | Demandé à la connexion, sauf si vous ouvrez le tableau de bord avec `sads up` ou `sads open` (lien à usage unique). Gardé dans le stockage de session de l'onglet, et oublié quand l'onglet se ferme |
| Langue | Liste English/Français en bas du menu latéral. Elle est mémorisée dans le navigateur ; par défaut, elle suit la langue du navigateur |
| Adresse | Fixée par `sads serve` (section 1) |
| Notifications | Page Paramètres : notifications de bureau (plans à relire, approbations, tâches bloquées, missions terminées, fournisseur sans crédit, budget atteint) quand l'onglet est en arrière-plan. Mémorisées dans le navigateur ; le navigateur demande l'autorisation une fois |

Ce que vous pouvez changer depuis le tableau de bord pendant que SADS tourne, avec la commande correspondante :

| Changement | Tableau de bord | Commande | Enregistré dans |
|---|---|---|---|
| Mettre le planificateur en pause (rien de nouveau ne démarre ; le travail en cours finit son étape), le reprendre | Carte Planificateur de la Vue d'ensemble ou des Paramètres | `sads scheduler pause`, `sads scheduler resume` | Événements `scheduler.paused` / `scheduler.resumed` dans la base : chaque processus planificateur obéit à son prochain tour, et un redémarrage le conserve |
| Tâches en parallèle (1 à 16), ou retour à `SADS_MAX_CONCURRENCY` | Carte Planificateur : − et + | `sads scheduler concurrency [N]` | Événement `scheduler.concurrency` |
| Démarrer un planificateur quand aucun ne tourne (après `sads up --no-scheduler` ou `sads serve`) | Carte Planificateur : **Démarrer le planificateur** | `sads run` | Un processus enfant de l'API, sortie dans `SADS_HOME/logs/scheduler.log` |
| Budget par tâche d'un projet : un montant, aucune limite, ou la valeur de `.sads/project.yaml` | Page Projets : colonne **Budget par tâche** | `sads project budget <projet> --usd N`, `--unlimited`, `--from-file` | La base de SADS (pas le dépôt du projet), événement `project.budget_changed` et journal d'audit. Pris en compte dès la prochaine session d'agent |
| Activer ou désactiver un fournisseur, fixer ou retirer son budget du jour | Page Fournisseurs | `sads provider set <id> --enable/--disable`, `--budget N`, `--no-budget` | `providers.yaml`, réécrit sur place (les commentaires ne sont pas conservés ; l'ancien fichier est `providers.yaml.bak`). Un planificateur en marche le prend en compte à son prochain routage, sans redémarrer |
| L'adresse d'API, la commande, le délai, la localisation des données, la description et la clé d'un fournisseur | Page Fournisseurs : **Modifier** | `sads provider set <id> --base-url`, `--command`, `--timeout`, `--key-ref`, `--key` | `providers.yaml`. Une clé saisie dans la page ou à l'invite de `--key` va dans le trousseau du système sous `secret://provider-<id>`, jamais dans le fichier, et n'est plus jamais affichée. Déplacer la clé ailleurs, ou supprimer le fournisseur, efface celle que SADS gardait |
| Ajouter, modifier ou retirer un modèle (capacités, rang, prix, limites) | Page Fournisseurs : **Ajouter un modèle**, **Modifier**, **Supprimer** | Modifier le fichier | `providers.yaml`. Le dernier modèle d'un fournisseur ne peut pas être retiré : supprimez le fournisseur |
| Ajouter ou supprimer un fournisseur (API compatible OpenAI, Anthropic, Gemini, Claude Code) | Page Fournisseurs : **Ajouter un fournisseur**, **Supprimer** | Modifier le fichier, ou `sads provider init-claude` | `providers.yaml`. Supprimer un fournisseur le retire aussi de `routing.preferences` et `routing.role_overrides` ; ses exécutions et coûts passés restent |
| Routage : stratégie, fournisseurs ou modèles préférés, modèles vérifiés seulement | Page Fournisseurs : **Comment SADS choisit un modèle** | Modifier le fichier | `providers.yaml`, `routing` |
| Terminer la pause d'un fournisseur | Page Fournisseurs ou Vue d'ensemble : **Reprendre maintenant** | `sads provider resume <id>` | Événement `provider.resumed` |
| Ajouter, tester, désactiver ou supprimer un webhook ; la langue de ses messages | Paramètres : **Notifications d'équipe** | `sads notify add`, `test`, `enable`, `disable`, `remove` | `notifications.yaml` (ancien fichier : `notifications.yaml.bak`) ; adresses dans le trousseau du système |
| Changer l'adresse où poste un webhook, en gardant ses événements et ses projets | Paramètres : **Changer l'adresse** | `sads notify address <nom> [--url-ref env://VAR]` | La nouvelle adresse remplace l'ancienne dans le trousseau |

Ce qui reste uniquement dans les fichiers : les gates et instructions des projets (`.sads/project.yaml`, relus et versionnés avec le code), et les champs de fournisseur rarement modifiés (`headers`, `command_template`, `extra_args`, `inherit_env`, `max_tokens_param`, `max_retries`, `routing.role_overrides`). Un fournisseur `external_cli` se déclare dans le fichier, car il a besoin d'un `command_template`.

---

## 10. Notifications d'équipe : `notifications.yaml`

SADS peut envoyer un court message dans le chat d'une équipe (Slack, Microsoft Teams, Discord) ou à n'importe quel programme quand quelque chose attend une personne, qu'une mission se termine, ou que le travail s'arrête. C'est le planificateur (`sads run`) qui les envoie : quand aucun planificateur ne tourne, rien n'est envoyé. Ajoutez les webhooks depuis **Paramètres → Notifications d'équipe**, ou avec `sads notify add`.

```yaml
language: fr                          # en ou fr : la langue des messages
dashboard_url: https://sads.exemple   # début des liens des messages (défaut : http://<SADS_API_HOST>:<SADS_API_PORT>)
webhooks:
  - name: equipe                      # minuscules, chiffres, - et _
    kind: slack                       # slack, teams, discord ou json
    url: secret://webhook-equipe      # une référence, jamais l'adresse elle-même
    events: [needs_you, finished, problems]
    projects: []                      # noms ou identifiants de projets ; vide : tous les projets
    enabled: true
  - name: ci-bot
    kind: json
    url: env://SADS_CI_HOOK
    events: [mission.delivered, task.failed]
    signing_key: secret://ci-bot-key  # json seulement : signe chaque corps en HMAC-SHA256
```

**Pourquoi une référence.** Quiconque possède l'adresse d'un webhook peut poster dans le canal : l'adresse est donc un secret. `url` vaut `secret://nom` (trousseau du système) ou `env://VARIABLE`, comme pour les clés des fournisseurs. Une adresse saisie dans le tableau de bord, ou à l'invite de `sads notify add`, va dans le trousseau sous `webhook-<nom>`, et supprimer le webhook l'efface. L'adresse doit commencer par `https://` ; `http://` n'est accepté que vers cette machine (un relais local).

**Ce qui est envoyé.** Un titre, une phrase, le nom du projet et un lien vers le tableau de bord. Les objectifs de mission et les titres de tâche sont raccourcis à 200 caractères. Les transcriptions, diffs, sorties d'outils et textes d'erreur ne sont jamais envoyés.

| Groupe | Types de notification |
|---|---|
| `needs_you` | `mission.plan_ready` (un plan attend votre approbation), `approval.requested`, `task.needs_human`, `roadmap.proposed` (missions proposées à partir d'un cahier des charges) |
| `finished` | `mission.completed`, `mission.failed`, `mission.delivered`, `mission.cancelled`, `mission.planning_failed` |
| `problems` | `task.failed`, `provider.paused` (crédit épuisé, limite d'usage, panne…), `budget.reached`, `roadmap.failed`, `alert.firing` et `alert.resolved` (alertes Prometheus transmises par un Alertmanager : [Observabilité](observabilite.md#les-alertes-vers-votre-équipe)) |

`events` accepte des groupes, des types, ou les deux. Par défaut : les trois groupes.

**Formats.** `slack` : un Incoming Webhook. `teams` : un workflow Teams (« Publier dans un canal à la réception d'une requête webhook »), qui reçoit une Adaptive Card. `discord` : un webhook de canal ; les mentions sont désactivées. `json` : n'importe quel point d'accès HTTPS reçoit :

```json
{"kind": "mission.delivered", "seq": 812, "ts": "2026-12-21T09:30:00+00:00",
 "project_id": "…", "project": "mon-app", "title": "Mission livrée",
 "text": "Ajouter l'export CSV (sur main, commit 3f2a9c1e0b)",
 "link": "https://sads.exemple/#/missions/…", "mission_id": "…"}
```

avec les en-têtes `X-SADS-Event: <type>` et, quand `signing_key` est défini, `X-SADS-Signature: sha256=<hex>` : le HMAC-SHA256 du corps exact avec cette clé.

**Règles d'envoi.**

| Règle | Valeur |
|---|---|
| Fréquence à laquelle le planificateur cherche de nouveaux événements | Toutes les 10 secondes |
| Un nouveau webhook | Commence au dernier événement : il ne reçoit jamais l'historique |
| Nouvelles tentatives immédiates | 3 tentatives pour les erreurs réseau, HTTP 429 (en respectant `Retry-After` jusqu'à 30 s) et 5xx. Un 4xx n'est pas retenté tout de suite |
| Une notification qui échoue encore | Gardée et renvoyée après 1 min, 5 min, 15 min, 1 h, 3 h et 6 h ; abandonnée après le dernier essai ou au bout de 24 heures. Chaque échec apparaît sur la page Paramètres et dans `sads notify list` (avec le nombre de notifications en attente), et est enregistré comme un événement `notify.failed` sans l'adresse : son `retry_at` donne le prochain essai, `null` une fois que SADS abandonne. Un destinataire qui a répondu trop tard peut recevoir une notification deux fois |
| Un webhook désactivé | Ses notifications en attente sont gardées 24 heures, puis abandonnées ; le supprimer les efface |
| Adresse manquante (`env://` non définie, entrée du trousseau disparue) | Rien n'est envoyé et les événements attendent, jusqu'à 24 heures |
| Événements de plus de 24 heures | Ignorés (par exemple après une machine éteinte) |
| Plus de 20 notifications d'un coup pour un webhook | 19 sont envoyées, puis une seule « N notifications de plus » |

Commandes : `sads notify list`, `sads notify add <nom> --kind slack [--url-ref env://VAR] [--event needs_you ...] [--project mon-app]`, `sads notify test <nom>`, `sads notify address <nom> [--url-ref env://VAR]`, `sads notify enable|disable <nom>`, `sads notify remove <nom>`.

---

## 11. Docker

L'image fixe `SADS_HOME=/data` et `SADS_API_HOST=0.0.0.0` ; le port de l'API reste `SADS_API_PORT` (8765).

| Réglage | Où |
|---|---|
| Clés des fournisseurs | `environment:` des services `api` et `scheduler`, référencées en `env://VARIABLE` dans `providers.yaml`. Jamais dans le fichier compose lui-même |
| `providers.yaml` | `/data/config/providers.yaml` dans le volume |
| Dépôts | Montés sur `/repos` (`./repos` à côté de `compose.yaml`) |
| Port publié | `127.0.0.1:8765` par défaut dans `compose.yaml` |

Voir [Installation](installation.md#option-b--docker).
