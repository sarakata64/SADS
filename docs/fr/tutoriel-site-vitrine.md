# Tutoriel : configurer SADS et créer un site vitrine, pas à pas

Ce tutoriel va d'une installation neuve jusqu'à un site livré. Chaque étape donne la commande à taper et explique ce qu'elle configure. Le projet d'exemple est le site vitrine d'**Atelier Lumière**, un studio photo fictif. Il est en HTML et CSS simples, sans framework.

Les commandes sont pour **Windows PowerShell**. Sous Linux, les commandes `sads` sont les mêmes ; seuls les chemins et la syntaxe du shell changent. L'exemple utilise le dossier `C:\work\mon-site` : prenez celui que vous voulez.

La liste complète des réglages est dans la [référence de configuration](../configuration.md) (en anglais). Cette page les montre en situation. Version anglaise de ce tutoriel : [Worked example](../configuration-example.md).

| Étape | Ce que vous configurez | Fichier ou commande |
|---|---|---|
| [1](#1-installer-et-vérifier) | L'installation | `install.ps1`, `sads doctor` |
| [2](#2-déclarer-le-fournisseur-de-modèles) | Les modèles | `providers.yaml` |
| [3](#3-créer-le-projet) | Le projet et son contrat | `sads project init` |
| [4](#4-comprendre-et-ajuster-sadsprojectyaml) | Les règles du projet | `.sads/project.yaml` |
| [5](#5-démarrer-sads-et-ouvrir-le-tableau-de-bord) | — | `sads up` |
| [6](#6-créer-une-mission-et-obtenir-un-plan) | Le travail à faire | Page **Démarrer** |
| [7](#7-relire-modifier-et-approuver-le-plan) | — | Éditeur de plan, approbation |
| [8](#8-suivre-le-travail) | — | Tableau de bord |
| [9](#9-changer-un-réglage-en-cours-de-route) | Les changements | Recharger ou redémarrer |
| [10](#10-vérifier-prévisualiser-et-livrer) | — | Aperçu, `verify`, `deliver` |
| [11](#11-aller-plus-loin--skills-et-connaissances) | Le savoir-faire des agents | Skills, `.sads/knowledge/` |

---

## 1. Installer et vérifier

```powershell
git clone https://github.com/sarakata64/SADS.git
cd SADS
powershell -ExecutionPolicy Bypass -File scripts\install.ps1
```

Le script installe la commande `sads`, construit le tableau de bord et lance `sads init`. Cette commande crée `SADS_HOME` (par défaut `%LOCALAPPDATA%\SADS`) : la base de données, le jeton d'API et le dossier de configuration. Ajoutez `-Service` pour que SADS démarre tout seul à chaque ouverture de session.

Vérifiez :

```powershell
sads version
sads doctor
```

`sads doctor` contrôle l'installation, les fournisseurs, les budgets, les services et le travail en attente. Pour chaque problème trouvé, il affiche la commande qui le corrige. Il ne modifie rien. À ce stade, il signale qu'aucun fournisseur n'est configuré : c'est l'étape suivante. Si `sads` est introuvable, lancez `uv tool update-shell` et ouvrez un nouveau terminal.

## 2. Déclarer le fournisseur de modèles

SADS ne contient aucun modèle. Vous déclarez les vôtres dans `<SADS_HOME>\config\providers.yaml`. Cet exemple utilise la CLI Claude Code, déjà installée et connectée sur la machine. Tout autre fournisseur se déclare de la même façon (voir [Providers](../providers.md)).

```powershell
claude --version                 # la CLI doit d'abord fonctionner seule
sads provider init-claude        # ajoute un fournisseur d'identifiant "claude"
notepad "$env:LOCALAPPDATA\SADS\config\providers.yaml"
```

Modifiez le fichier pour choisir les modèles et un budget quotidien :

```yaml
providers:
  claude:
    type: claude_code
    description: Claude Code CLI installed on this machine
    command: claude
    daily_budget_usd: 3.0          # au-delà de 3 $ par jour, le routeur n'utilise plus ce fournisseur
    models:
      sonnet:                      # écrit le code (meilleur rang)
        capabilities: [long_context]
        rank: 10
      haiku:                       # relit le code : un autre modèle donne une revue indépendante
        rank: 20
```

- **`rank`** : plus il est bas, plus le modèle est préféré. Pour chaque tâche, le routeur prend le modèle le mieux classé qui a toutes les capacités demandées par le rôle.
- **Deux modèles** : le relecteur préfère un modèle différent de celui de l'auteur. Avec un seul modèle, la revue a quand même lieu, sur le même modèle.
- **Aucune clé dans ce fichier.** Claude Code utilise sa propre connexion. Un fournisseur HTTP prend `api_key: env://VARIABLE` ou `secret://nom` (enregistré avec `sads secret set nom`), jamais la clé elle-même.

Vérifiez le fournisseur :

```powershell
sads provider list               # fournisseurs, modèles, dernière vérification
sads provider test claude        # un vrai appel : quelques jetons, quelques centimes au plus
```

> Le planificateur lit `providers.yaml` **une seule fois, à son démarrage**. Après une modification, redémarrez-le.

## 3. Créer le projet

Un projet est un dépôt Git. SADS n'accepte une tâche que si les **gates** du projet passent sur son commit : la gate est le contrat que les agents doivent respecter.

> **Ce script appartient à cet exemple, pas à SADS.** SADS n'impose ni Python ni HTML. Une gate est n'importe quelle commande qui réussit quand le travail est acceptable : `pytest`, `npm test`, `ctest`, `dotnet test`, `cargo test`… Un site en HTML pur n'a pas d'outil de test, alors cet exemple fournit un petit vérificateur ; un projet dans un autre langage utilise ses commandes habituelles de compilation et de test. Voir l'[exemple C++](tutoriel-app-stock-cpp.md), qui n'a aucun script, et la section « What a gate can be » de la [référence de configuration](../configuration.md#what-a-gate-can-be).

Le modèle `static-web` crée tout en une commande : le dossier, le dépôt Git, une page provisoire, la gate de qualité et la configuration SADS. Puis il commite ces fichiers et enregistre le projet :

```powershell
sads project templates
sads project init C:\work\mon-site --template static-web --description "Site vitrine d'Atelier Lumière, un studio photo à Lyon. Ton chaleureux et professionnel."
```

La même chose se fait depuis le tableau de bord : page **Projets**, section **Nouveau projet à partir d'un modèle**. Aucun fichier existant n'est jamais écrasé.

Le projet contient alors :

| Fichier | Rôle |
|---|---|
| `site/index.html` | Une page d'attente valide |
| `tools/check_site.py` | La gate (bibliothèque standard Python uniquement). Pour chaque page, elle vérifie : le doctype, `lang`, un `<title>` unique, les balises meta viewport et description, exactement un `<h1>`, le texte alternatif des images, l'absence de CDN, et les liens internes cassés. Code de sortie 0 si tout passe, 1 sinon |
| `.sads/project.yaml` | La configuration du projet (étape 4) |
| `README.md` | Une présentation courte |

Essayez la gate vous-même avant de la confier aux agents :

```powershell
cd C:\work\mon-site
python tools\check_site.py site      # attendu : "1 pages checked, 0 problems", code de sortie 0
```

Cassez aussi une page exprès (supprimez le `<h1>`, ajoutez un lien vers une page absente) et vérifiez que la gate échoue avec le code 1. Annulez ensuite la modification avec `git checkout -- site`. Une gate qui n'échoue jamais ne protège rien.

> **Projet existant.** Pour un dépôt qui existe déjà, `sads project scan <chemin>` propose une configuration sans rien modifier, et `sads project add <chemin>` enregistre le projet. Si le dépôt contient déjà `.sads/project.yaml`, c'est ce fichier qui est utilisé.

## 4. Comprendre et ajuster `.sads/project.yaml`

Ce fichier est commité avec le code : toute personne qui clone le projet a le même contrat. Voici celui de l'exemple, une fois complété avec des consignes propres au studio :

```yaml
version: 1
name: mon-site
description: "Site vitrine d'Atelier Lumière, un studio photo à Lyon. Ton chaleureux et professionnel."
classification: internal        # public | internal | confidential | local-only
default_branch: main
protected_branches: [main]      # la livraison sur main demande votre approbation
stacks: [static-web]

# Le contrat d'acceptation : une tâche n'est finie que si ces gates passent sur son commit.
gates:
  site-check:
    command: [python, tools/check_site.py, site]
    timeout_s: 120

# Où chaque rôle peut écrire dans ce projet.
write_scopes:
  frontend-engineer: ["site/**"]
  documentation-agent: ["README.md", "docs/**"]

allowed_providers: [claude]     # seuls ces fournisseurs peuvent travailler sur ce projet
max_parallel_tasks: 2           # au plus 2 tâches de ce projet en même temps

# Ajouté au prompt de chaque agent de ce projet. Toutes les langues conviennent.
instructions: |
  Site vitrine en français pour « Atelier Lumière », un studio de photographie à Lyon.
  Ton chaleureux et professionnel. Pages statiques dans site/, une feuille de style
  partagée site/css/style.css, pas de framework ni de CDN.
  Pas de photos réelles disponibles : utilise des dégradés CSS ou des SVG simples
  écrits à la main, avec un texte alternatif.
  Toute page doit passer : python tools/check_site.py site
  Si tu ajoutes un lien vers une page du site qui n'existe pas encore, crée-la
  aussitôt comme page provisoire minimale mais valide (gabarit commun, un h1,
  title et meta description propres) : la tâche de cette page la remplacera.
```

Ce que contrôle chaque partie :

| Clé | Effet dans cet exemple |
|---|---|
| `classification` | `internal` autorise tous les types de fournisseurs. `confidential` n'autoriserait que les modèles auto-hébergés ou locaux, `local-only` seulement les locaux |
| `protected_branches` | SADS n'écrit jamais seul sur `main`. La livraison demande votre approbation |
| `gates` | Chaque commit de tâche doit passer `site-check`. Une tâche qui casse le site est relancée, avec la sortie de la gate dans son prompt |
| `write_scopes` | L'agent frontend ne peut écrire que sous `site/`. Toute modification ailleurs fait échouer la tentative |
| `allowed_providers` | Limite le projet au fournisseur `claude` |
| `instructions` | Le contexte du projet, ajouté au prompt de chaque agent |

Le dernier paragraphe des `instructions` a une raison d'être : la gate refuse les liens cassés. Sans lui, la tâche qui construit le menu ferait des liens vers des pages que les autres tâches n'ont pas encore créées, et elle échouerait. Les consignes et les gates ne doivent jamais se contredire. Le modèle `static-web` contient déjà ce paragraphe.

Après une modification : commitez, puis rechargez le projet (étape 9).

```powershell
git add .sads/project.yaml
git commit -m "Consignes du studio pour les agents"
```

## 5. Démarrer SADS et ouvrir le tableau de bord

```powershell
sads up --max-concurrency 2
```

`sads up` démarre l'API avec le tableau de bord et le planificateur (agents, gates, revue, intégration). Il ouvre ensuite <http://127.0.0.1:8765> dans votre navigateur, **déjà connecté**. Gardez ce terminal ouvert : Ctrl+C arrête tout ce qu'il a démarré.

`--max-concurrency` est le nombre de tâches exécutées en même temps, tous projets confondus. Sa valeur par défaut vient de `SADS_MAX_CONCURRENCY` (2).

Pour rouvrir le tableau de bord plus tard dans un nouvel onglet, lancez `sads open`. Son lien de connexion ne sert qu'une fois, pendant 60 secondes, et il ne contient jamais le jeton lui-même. Vous pouvez aussi vous connecter à la main :

```powershell
sads token show | Set-Clipboard  # copie le jeton ; collez-le dans le champ de connexion
```

Choisissez **Français** en bas à gauche. Sur la page **Vue d'ensemble**, toutes les lignes de la carte **État** doivent être `ok`.

> **Deux terminaux à la place.** `sads up` lance les deux mêmes processus que vous pouvez démarrer vous-même : `sads serve` (API et tableau de bord) et `sads run --max-concurrency 2` (planificateur).
>
> **Démarrage à l'ouverture de session.** `sads service install` lance `sads up` en arrière-plan à chaque ouverture de session, sans droits administrateur. `sads down` l'arrête, et `sads service uninstall` retire le démarrage automatique.

## 6. Créer une mission et obtenir un plan

Une mission est un objectif pour un projet, décrit en langage courant. Sur le tableau de bord, la page **Démarrer** vous guide :

1. elle vérifie qu'un fournisseur est configuré, que le planificateur tourne et qu'un projet existe ;
2. vous choisissez le projet ;
3. vous décrivez ce que vous voulez, puis cliquez sur **Créer la mission et proposer un plan**.

Exemple d'objectif :

> Créer le site vitrine : pages accueil, services (portraits, mariages, entreprises, tarifs indicatifs), portfolio, à propos et contact, responsive, avec une feuille de style commune.

Décrivez le résultat, pas les étapes : pages, public, contraintes. Plus l'objectif est précis, meilleur est le plan.

Le rôle « chef de projet » (Project Manager) lit le dépôt **en lecture seule** et propose des tâches, en général en 1 à 3 minutes. La mission passe alors à `awaiting_plan_approval`, et **rien ne s'exécute** avant votre approbation. Le coût de cette planification apparaît sur la page **Coûts**.

Depuis le terminal, c'est équivalent :

```powershell
sads mission create mon-site "Créer le site vitrine : pages accueil, services, portfolio, à propos et contact, responsive, avec une feuille de style commune"
sads mission plan-auto <id-mission>
sads mission show <id-mission>
```

Pour cet objectif, un plan typique compte six tâches :

| Tâche | Rôle | Dépend de |
|---|---|---|
| Feuille de style commune, menu responsive, pied de page et page d'accueil | `frontend-engineer` | — |
| Page Services | `frontend-engineer` | la base |
| Page Portfolio | `frontend-engineer` | la base |
| Page À propos | `frontend-engineer` | la base |
| Page Contact | `frontend-engineer` | la base |
| Revue finale (cohérence, accessibilité, gate) | `code-reviewer`, `kind: analysis` | les quatre pages |

> **Écrire le plan soi-même.** Tant que la mission est un brouillon, vous pouvez joindre votre propre plan au lieu de `plan-auto` : `sads mission plan <id-mission> plan.yaml`. Le format est décrit dans le [tutoriel anglais](../configuration-example.md#7-create-a-mission-and-get-a-plan) et dans la [référence](../configuration.md#4-mission-plan).

## 7. Relire, modifier et approuver le plan

Ouvrez la mission (page **Missions et tâches**). Le plan s'affiche de trois façons : un **graphe des dépendances** (une colonne par niveau, une flèche part de chaque prérequis), le tableau des tâches, et la liste des dépendances.

Si le plan ne vous convient pas, cliquez sur **Modifier** dans **Modifier le plan avant de l'approuver**. Pour chaque tâche, vous pouvez changer :
- le titre et les **consignes pour l'agent** ;
- le rôle et le type (`code` ou `analysis`) ;
- les prérequis (cases **Nécessite d'abord**).

Vous pouvez aussi supprimer une tâche, ou en ajouter une avec une nouvelle clé. **Enregistrer le plan** le remplace, après les mêmes vérifications que tout plan : rôles connus, gates déclarées, pas de cycle de dépendances. La modification est inscrite dans le journal d'audit. Une fois qu'une tâche a commencé, le plan ne peut plus être modifié : il faut annuler la mission et en créer une autre.

Puis approuvez avec **Approuver le plan**, ou depuis le terminal :

```powershell
sads mission approve <id-mission> --reason "Plan relu"
```

L'approbation du plan se fait sur la mission elle-même. Elle n'apparaît jamais sur la page **Approbations**.

## 8. Suivre le travail

Pour chaque tâche dont les prérequis sont terminés, le planificateur suit ces étapes :
1. Il prépare un worktree et une branche séparés.
2. L'agent travaille sous la politique de SADS : il ne peut ni écrire hors de son périmètre, ni pousser, ni lire de secrets.
3. SADS commite son travail, puis lance la gate `site-check` sur ce commit.
4. Un agent `code-reviewer` relit le diff (ici sur `haiku`).
5. SADS fusionne la tâche dans la branche d'intégration de la mission.

Dans le tableau de bord :

| Page | Ce qu'elle montre |
|---|---|
| Vue d'ensemble | Chiffres clés, **activité des agents en direct** sur une frise chronologique, tâches par état, événements récents écrits en phrases |
| Missions et tâches | Barre d'avancement, graphe des dépendances coloré par état, frise des sessions d'agents de la mission, tableau des tâches. Sur la page d'une tâche, l'agent au travail **en direct** (actualisé toutes les 2 secondes) |
| Exécutions | Chaque session d'agent : modèle, durée, jetons, transcription |
| Qualité | Résultats des gates et leurs journaux (les preuves de chaque tentative) |
| Coûts | Dépense du jour face à chaque budget quotidien, dépense par jour, détail par modèle |

Activez les **notifications** dans **Paramètres**. Quand l'onglet est en arrière-plan, le navigateur vous prévient si un plan est à relire, si une approbation vous attend, si une tâche est bloquée ou si une mission est terminée. Le titre de l'onglet compte aussi les événements non vus.

Depuis le terminal :

```powershell
sads mission show <id-mission>
sads task list --mission <id-mission>
sads task show <id-tâche>            # état, tentatives, branche, dernière erreur
sads doctor                          # ce qui bloque, et quoi faire
```

**Quand une tâche échoue**, elle est relancée automatiquement, avec la sortie de la gate ou les remarques de la revue dans le prompt suivant. Le délai double à chaque tentative (30 s au départ). Après la dernière tentative (3 par défaut), la tâche passe à `needs_human`. Lisez la dernière erreur, corrigez la cause (souvent les consignes ou la gate), puis cliquez sur **Remettre en file** sur la page de la tâche, ou :

```powershell
sads task requeue <id-tâche> --reason "Consignes précisées"
```

## 9. Changer un réglage en cours de route

Les réglages ne sont pas tous relus au même moment :

| Vous avez modifié | Faites ceci |
|---|---|
| `.sads/project.yaml` (gates, périmètres, consignes) | Commitez, puis **Recharger** sur la ligne du projet (page **Projets**). Pas de redémarrage |
| `.sads/knowledge/*.md` | Commitez, puis `sads knowledge reindex --project mon-site` (ou **Recharger**) |
| `providers.yaml` | Redémarrez le planificateur : Ctrl+C dans le terminal de `sads up` (ou `sads down`), puis `sads up`. Les tâches interrompues sont reprises |
| Un rôle (`agents/*.md`) ou un skill (`skills/*/SKILL.md`) | Redémarrez : Ctrl+C, puis `sads up` |
| Une variable d'environnement `SADS_*` | Redémarrez le processus concerné |

Le bouton **Configuration** de la page **Projets** affiche la configuration telle que SADS l'applique. Les tâches déjà en cours gardent la configuration de leur démarrage. Les suivantes prennent la nouvelle.

## 10. Vérifier, prévisualiser et livrer

Quand toutes les tâches sont terminées, la mission passe à `completed`. Votre branche `main` n'a **pas encore** changé : le travail est sur la branche d'intégration.

**Regardez le site d'abord.** Sur la page de la mission, **Aperçu du résultat** donne un lien valable 15 minutes. Il ouvre `site/index.html` du commit d'intégration dans un nouvel onglet, avec la feuille de style et les images. Pour votre sécurité, les scripts des pages ne s'exécutent pas dans l'aperçu.

Puis vérifiez et livrez, depuis la mission (boutons **Vérifier** et **Demander la livraison**) ou le terminal :

```powershell
sads mission verify <id-mission>     # relance toutes les gates sur le commit d'intégration
sads mission deliver <id-mission>    # crée une demande d'approbation pour ce commit précis
```

Approuvez la livraison sur la page **Approbations**, qui montre le diff, ou :

```powershell
sads approval list --pending
sads approval approve <id-approbation> --reason "Site relu"
sads mission deliver <id-mission>    # avance main jusqu'au commit approuvé
```

Publiez ensuite vous-même : SADS ne pousse jamais.

```powershell
cd C:\work\mon-site
git log --oneline -5
python tools\check_site.py site
start site\index.html                # ouvre le site dans le navigateur
git push                             # seulement si vous avez un dépôt distant et que tout vous convient
```

La livraison est refusée dans quatre cas :
- les gates n'ont pas passé sur le commit d'intégration ;
- l'approbation porte sur un autre commit ;
- `main` a bougé depuis le début de la mission ;
- votre copie de travail contient des modifications non commitées.

## 11. Aller plus loin : skills et connaissances

Les **skills** sont des savoir-faire partagés par tous les projets. Chacun est un fichier `skills/<nom>/SKILL.md` du dépôt SADS, donné aux rôles qui le citent. SADS fournit un skill `static-website`, déjà utilisé par le rôle `frontend-engineer`. Pour ajouter le vôtre :

```powershell
mkdir skills\ton-de-marque
notepad skills\ton-de-marque\SKILL.md
```

```markdown
---
name: ton-de-marque
description: Rédiger les textes web d'une petite entreprise.
---
# Ton de marque

- Phrases courtes, voix active, pas de jargon.
- Un seul appel à l'action par page, à la fin du contenu principal.
```

Ajoutez ensuite `ton-de-marque` à la liste `skills:` en tête de `agents\frontend-engineer.md`, et redémarrez SADS (Ctrl+C, puis `sads up`). Un skill cité mais absent est ignoré sans message : vérifiez l'orthographe.

Les **connaissances du projet** restent dans un seul projet. Ajoutez des fichiers Markdown sous `.sads\knowledge\` dans le dépôt du projet :

```powershell
cd C:\work\mon-site
mkdir .sads\knowledge
notepad .sads\knowledge\studio.md      # adresse, horaires, prestations, tarifs...
git add .sads\knowledge
git commit -m "Informations du studio pour les agents"
sads knowledge reindex --project mon-site
sads knowledge search "horaires" --project mon-site   # ce qu'un agent recevra
```

Les agents reçoivent les passages pertinents dans leur prompt. Réservez les connaissances du projet aux faits sur ce projet, et les skills au savoir-faire valable pour beaucoup de projets. Le fonctionnement des rôles, des skills et des prompts est détaillé dans [Agents, skills and prompts](../agents.md) (en anglais).

---

## Dépannage

Commencez toujours par `sads doctor`.

| Symptôme | Cause et solution |
|---|---|
| Le tableau de bord redemande le jeton | Lancez `sads open`, ou collez la sortie de `sads token show` sans espace ni retour à la ligne |
| « Ce lien de connexion est invalide, expiré ou déjà utilisé » | Un lien de `sads up` / `sads open` ne sert qu'une fois, pendant 60 s. Relancez `sads open` |
| Toutes les tâches échouent sur la gate avec un lien cassé | Le menu pointe vers des pages pas encore créées. Ajoutez la consigne des pages provisoires (étape 4), commitez, rechargez |
| Une tâche est `needs_human` | La page de la tâche (ou `sads task show <id>`) montre la dernière erreur. Corrigez la cause, puis **Remettre en file** |
| Aucune tâche ne démarre après l'approbation | `sads doctor` dit pourquoi : planificateur arrêté, budget du jour atteint, commande du fournisseur introuvable… Vérifiez aussi `allowed_providers` |
| Une modification de `providers.yaml` est sans effet | Redémarrez le planificateur (Ctrl+C, puis `sads up`) |
| Un nouveau skill n'apparaît pas dans le prompt | Redémarrez SADS, et vérifiez son nom dans la liste `skills:` du rôle |
| `sads mission deliver` est refusé | Lancez d'abord `sads mission verify`. Commitez ou mettez de côté les modifications locales du projet. Puis relivrez |

## Résumé des commandes

```powershell
# Installation et diagnostic
sads doctor
sads provider init-claude ; sads provider list ; sads provider test claude

# Projet
sads project templates
sads project init <chemin> --template static-web --description "..."
sads project scan <chemin> ; sads project add <chemin> ; sads project show <nom>

# Services
sads up --max-concurrency 2      # API + tableau de bord + planificateur, ouvre le tableau de bord connecté
sads open                        # un nouvel onglet connecté
sads service install             # démarrage à l'ouverture de session ; sads down pour arrêter

# Mission
sads mission create <projet> "<objectif>"
sads mission plan-auto <id-mission>
sads mission show <id-mission>
sads mission approve <id-mission>
sads task list --mission <id-mission> ; sads task show <id-tâche>
sads task requeue <id-tâche> --reason "..."

# Livraison
sads mission verify <id-mission>
sads mission deliver <id-mission>
sads approval list --pending ; sads approval approve <id-approbation>
sads mission deliver <id-mission>
```
