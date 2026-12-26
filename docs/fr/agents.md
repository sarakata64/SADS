# Agents, skills et prompts

*Version anglaise : [Agents, skills and prompts](../agents.md).*

SADS ne confie pas un projet entier à une seule IA. Il donne chaque tâche à un **agent** : un modèle qui travaille sous un **rôle**. Le rôle décide de ce que l'agent peut faire et de ce qu'on lui dit. Cette page présente :

- les rôles fournis avec SADS ;
- les skills qu'on peut leur attacher ;
- exactement ce qu'un agent reçoit comme prompt ;
- comment personnaliser chacun de ces éléments.

| | Où | Partagé par |
|---|---|---|
| Rôles | `agents/<rôle>.md` dans la copie de SADS | Tous les projets |
| Skills | `skills/<skill>/SKILL.md` dans la copie de SADS | Tous les rôles qui les citent |
| Réglages par projet | `.sads/project.yaml` dans le dépôt du projet (`instructions`, `write_scopes`, `gates`) | Ce projet seulement |
| Modèles | `<SADS_HOME>/config/providers.yaml` ([Configurer les fournisseurs](fournisseurs.md)) | Cette machine |

**Quand les changements s'appliquent.**

- **Les rôles et les skills** sont chargés une fois par processus. Après les avoir modifiés, redémarrez `sads run`, ainsi que `sads serve` et tout `plan-auto` en cours. Avec le script d'installation (installation éditable), il n'y a rien à réinstaller.
- **Les réglages du projet** sont lus dans la base pour chaque tâche. Après avoir modifié `.sads/project.yaml`, rechargez le projet avec **Recharger** sur la page Projets ou `POST /api/v1/projects/<nom>/reload` (sans redémarrer). Le rechargement réindexe aussi les connaissances du projet.

## Les 22 rôles

| Rôle | Outils | Écrit où | Skills | Produit |
|---|---|---|---|---|
| `project-manager` | read | — | project-analysis | Des plans (exige `structured_output`) |
| `software-architect` | read, write | `docs/**`, `adr/**`, `**/*.md` | project-analysis, public-api, post-quantum-crypto | Analyse |
| `backend-engineer` | read, write, shell | partout | testing, debugging, fastapi-backend, media-provenance, post-quantum-crypto, saas-security, public-api, billing-subscriptions, gdpr-privacy | Code |
| `frontend-engineer` | read, write, shell | partout | testing, debugging, static-website, nextjs-typescript, seo | Code |
| `mobile-engineer` | read, write, shell | partout | testing, debugging, flutter-mobile, post-quantum-crypto | Code |
| `database-engineer` | read, write, shell | partout | testing, fastapi-backend, gdpr-privacy | Code |
| `ai-engineer` | read, write, shell | partout | testing, media-forensics | Code |
| `cryptography-engineer` | read, write, shell | partout | testing, post-quantum-crypto, media-provenance, security-review | Code |
| `systems-engineer` | read, write, shell | partout | debugging, performance-analysis | Code |
| `network-engineer` | read, write, shell | partout | debugging, security-review, post-quantum-crypto | Code |
| `devops-engineer` | read, write, shell | fichiers de CI, Dockerfiles, `docker/**`, `scripts/**`, `infra/**`, `infrastructure/**`, `deploy/**`, Markdown | release-management, docker-deploy, post-quantum-crypto | Code |
| `qa-engineer` | read, write, shell | fichiers de test seulement | testing | Code |
| `release-manager` | read, write, shell | changelog, fichiers de version, `pyproject.toml`, `package.json`, Markdown | release-management | Code |
| `documentation-agent` | read, write | `docs/**`, `**/*.md`, `README*`, `CHANGELOG*` | aeo, geo | Analyse |
| `seo-specialist` | read, write, shell | sources des pages publiques (`**/app/**/*.tsx`, `**/pages/**`, `*.html`), `public/**`, `content/**`, traductions, Markdown, `robots.txt`, `llms.txt`, sitemaps | seo, aeo, geo | Code |
| `code-reviewer` | read, shell | — | code-audit | Des revues (exige `structured_output` ; indépendant) |
| `security-auditor` | read, shell | — | security-review, code-audit, media-provenance, post-quantum-crypto, saas-security | Analyse |
| `compliance-reviewer` | read, shell | — | code-audit, gdpr-privacy | Analyse |
| `performance-engineer` | read, shell | — | performance-analysis | Analyse |
| `reliability-engineer` | read, shell | — | debugging, docker-deploy | Analyse |
| `research-agent` | read, web | — | — | Analyse (le seul rôle avec accès au web) |
| `master-orchestrator` | read | — | — | Jamais assigné : l'orchestrateur de SADS tient ce rôle lui-même |

Cela fait **21 rôles qui peuvent recevoir des tâches**. Le planificateur choisit parmi eux pour chaque tâche d'une mission : une mission n'utilise que les rôles dont son plan a besoin.

**La colonne « Produit » compte :**

- Une tâche de **code** doit modifier le dépôt. Elle passe ensuite par les gates, la revue et l'intégration.
- Une tâche d'**analyse** produit un rapport (son résumé). Elle saute les gates et la revue, et son résumé est transmis aux tâches qui en dépendent.

## Anatomie d'un rôle

`agents/frontend-engineer.md` :

```markdown
---
name: frontend-engineer
title: Frontend Engineer
description: 'Implements user interfaces: components, state, accessibility and tests.'
tools:
- read
- write
- shell
write_scope:
- '**'
skills:
- testing
- debugging
- static-website
- nextjs-typescript
---

# Frontend Engineer

Follow the project's component and styling conventions. ...

## Rules that always apply
- Work only inside the task workspace. ...
```

| Champ | Défaut | Rôle |
|---|---|---|
| `name` | obligatoire | Identifiant utilisé dans les plans (`role: frontend-engineer`) ; minuscules, chiffres, `-` |
| `title`, `description` | obligatoires | Montrés au planificateur, qui choisit les rôles d'après leur description |
| `tools` | `[read]` | Catégories d'outils : `read`, `write`, `shell`, `web`. Tout le reste est refusé par la politique |
| `write_scope` | `[]` | Motifs (globs) où le rôle peut écrire. Un projet peut les remplacer par rôle (`write_scopes` dans `project.yaml`) |
| `skills` | `[]` | Skills dont le texte est ajouté au prompt |
| `required_capabilities` | `[]` | Capacités de modèle dont le rôle a besoin, en plus de celles qu'impliquent ses outils : `write` implique `edit_files`, `shell` implique `run_shell`, `web` implique `web_access` |
| `web` | `false` | Accès au web (seulement `research-agent`) |
| `independent` | `false` | Ne doit pas tourner sur le modèle qui a écrit le travail (relecteur) |
| `produces` | `code` | `code` ou `analysis` (voir plus haut) |
| `dispatchable` | `true` | `false` : ne reçoit jamais de tâche |

**Le prompt.** Le corps Markdown sous l'en-tête est le prompt système du rôle. Les rôles fournis sont écrits en anglais ; les agents écrivent dans la langue que demandent les instructions du projet, comme le montre l'exemple plus bas. Chaque rôle fourni se termine par la même section **« Rules that always apply »** :

- ne travailler que dans l'espace de la tâche ;
- ne jamais lire ni afficher de secret ;
- ne jamais pousser, étiqueter, publier ni déployer ;
- garder des changements ciblés ;
- terminer par un résumé.

Ces règles guident le modèle, mais ce ne sont pas elles qui vous protègent. Le moteur de politique de SADS impose les outils, les périmètres d'écriture et les commandes interdites quoi que fasse le modèle ([Sécurité](securite.md)).

**Ajouter un rôle.**

1. Créez `agents/<nom>.md` avec l'en-tête ci-dessus.
2. Gardez la section « Rules that always apply ».
3. Redémarrez `sads run`.

Le planificateur voit le nouveau rôle dans son catalogue à la planification suivante.

## Les skills

Un skill est une procédure courte et réutilisable (« comment tester », « comment relire la sécurité ») partagée par plusieurs rôles. C'est un fichier `skills/<nom>/SKILL.md` :

```markdown
---
name: static-website
description: How to build a fast, accessible static website without a framework.
---

# static-website

- Plain HTML5, CSS and, only where it adds something, small vanilla JavaScript. ...
- Run the project's site check gate before finishing and report its output.
```

| Skill | Ce qu'il enseigne | Utilisé par |
|---|---|---|
| `testing` | Trouver la commande de test du projet, un comportement par test, le test d'abord quand on corrige un bug, ne jamais affaiblir un test, donner la commande exacte | La plupart des rôles de code |
| `debugging` | Reproduire, une hypothèse à la fois, corriger la cause, garder un test de non-régression | backend-engineer, frontend-engineer, mobile-engineer, network-engineer, reliability-engineer, systems-engineer |
| `code-audit` | Liste de contrôle de revue : justesse, sécurité, maintenabilité | code-reviewer, compliance-reviewer, security-auditor |
| `security-review` | Liste de contrôle de sécurité inspirée de l'OWASP | cryptography-engineer, network-engineer, security-auditor |
| `performance-analysis` | Mesurer, localiser, puis optimiser | performance-engineer, systems-engineer |
| `project-analysis` | Comprendre vite un dépôt inconnu | project-manager, software-architect |
| `release-management` | Préparer une version sans risque | devops-engineer, release-manager |
| `static-website` | Site statique accessible, sans framework ni CDN (seulement pour un projet sans framework) | frontend-engineer |
| `nextjs-typescript` | Next.js en TypeScript strict avec Tailwind : composants serveur d'abord, aucun secret dans `NEXT_PUBLIC_`, vérification des types, lint, tests et build | frontend-engineer |
| `flutter-mobile` | Flutter pour Android et iOS : stockage sécurisé, permissions déclarées, configuration par `--dart-define`, `flutter analyze` et `flutter test` | mobile-engineer |
| `fastapi-backend` | FastAPI, Pydantic, SQLAlchemy 2.0, migrations Alembic réversibles, PostgreSQL comme source de vérité, Redis avec durée de vie, tests sur une base jetable | backend-engineer, database-engineer |
| `media-provenance` | SHA-256, signatures hybrides Ed25519 + ML-DSA, RFC 3161 et C2PA avec des bibliothèques reconnues uniquement : original conservé à l'octet près, données signées canoniques, clés hors du dépôt, tests qui altèrent le fichier | backend-engineer, cryptography-engineer, security-auditor |
| `docker-deploy` | Dockerfiles, Compose, Nginx, GitHub Actions, stockage compatible S3 (R2), OpenTelemetry, Prometheus et Grafana ; ne déploie jamais | devops-engineer, reliability-engineer |
| `post-quantum-crypto` | Privilégier les standards post-quantiques du NIST (ML-KEM, ML-DSA, SLH-DSA) en hybride avec un algorithme classique, agilité cryptographique, limites dites honnêtement là où un standard reste classique | backend-engineer, cryptography-engineer, devops-engineer, mobile-engineer, network-engineer, security-auditor, software-architect |
| `seo` | SEO technique : métadonnées, canonical et `hreflang`, contenu rendu côté serveur, `robots.txt` et sitemap, `noindex` sur les pages privées, JSON-LD conforme à la page, aucune affirmation inventée | frontend-engineer, seo-specialist |
| `aeo` | Answer Engine Optimization : une vraie question par titre, la réponse directe d'abord, étapes et tableaux, données FAQ ou HowTo seulement si elles sont visibles | documentation-agent, seo-specialist |
| `geo` | Generative Engine Optimization : une entité claire, des passages autonomes, des faits précis et sourcés, l'accès des robots d'IA laissé à la décision du projet, rien de caché destiné aux IA | documentation-agent, seo-specialist |
| `saas-security` | Passkeys, MFA, Argon2id, sessions, refus par défaut, isolation des organisations, limites de débit, protection contre le rejeu, clés d'API hachées, journal d'audit | backend-engineer, security-auditor |
| `gdpr-privacy` | Minimisation, localisation masquée par défaut, consentement enregistré, export et suppression, tâches de rétention, analyse d'impact ; n'affirme jamais la conformité | backend-engineer, compliance-reviewer, database-engineer |
| `public-api` | Contrat OpenAPI, versions `/v1`, scopes et quotas, `Idempotency-Key`, problem details, téléversements reprenables, webhooks signés | backend-engineer, software-architect |
| `billing-subscriptions` | Offres et prix stockés comme des données, prestataire de paiement en mode test uniquement, webhooks signés, quotas atomiques, factures immuables | backend-engineer |
| `media-forensics` | Détecteurs interchangeables, chaque analyse enregistrée, mesurée sur des données séparées, probabilités par détecteur, jamais « authentique parce que rien n'a été trouvé » | ai-engineer |

Chaque rôle reçoit ses skills sur tous les projets. C'est pourquoi chaque skill technologique commence par la condition dans laquelle il s'applique (« Applies when the project's package.json depends on `next` ») : sur un projet sans cette technologie, l'agent l'ignore.

**Ajouter un skill.**

1. Créez `skills/<nom>/SKILL.md`.
2. Ajoutez `- <nom>` à la liste `skills:` des rôles qui doivent l'utiliser.
3. Redémarrez `sads run`.

Un nom de skill sans `SKILL.md` correspondant est ignoré à la construction du prompt. La suite de tests vérifie que chaque rôle fourni ne cite que des skills existants.

**Skill ou instructions du projet ?**

- Un **skill** est un savoir-faire valable pour tout projet : comment construire un site statique.
- Les **instructions du projet** sont des faits propres à un projet : « le site est celui d'un studio photo à Lyon, en français ».
- La **base de connaissances** garde ce qui a été appris sur un projet : les leçons retenues après un échec, et les fichiers `.sads/knowledge/*.md` ([Guide d'utilisation](guide-utilisateur.md)).

## Ce que reçoit un agent

Chaque session d'agent reçoit deux textes. SADS les construit lui-même ; le modèle ne voit rien d'autre de SADS.

### Le prompt système (`build_system_prompt`)

Dans cet ordre :

1. Le corps Markdown du rôle, « Rules that always apply » comprises.
2. `## Skill: <nom>`, puis le texte du skill, pour chaque skill du rôle.
3. `## Project instructions (<projet>)`, tiré de `instructions:` dans `.sads/project.yaml`.
4. `## Your write scope` : le périmètre effectif, c'est-à-dire les `write_scopes` du projet pour ce rôle s'ils existent, sinon le `write_scope` du rôle. Seulement pour les rôles qui écrivent.
5. `## Quality gates SADS will run after you finish` : le nom et la commande de chaque gate.

### Le prompt de la tâche (`build_task_prompt`)

Dans cet ordre :

1. `# Task: <titre>`, puis la spécification de la tâche, écrite par le planificateur (ou par vous, dans un plan écrit à la main).
2. `## Acceptance criteria` : les critères de la tâche.
3. `## Previous attempt failed` : seulement lors d'une nouvelle tentative. On y trouve les preuves de l'échec (sortie des gates, remarques de la revue, sortie du périmètre), suivies de « Fix the cause before anything else. »
4. `## Merge conflicts to resolve first` : seulement quand l'intégration a trouvé des conflits.
5. `## Output of prerequisite task: <titre>` : le résumé de chaque tâche dont celle-ci dépend.
6. `## Relevant knowledge` : jusqu'à trois entrées des connaissances de ce projet et des connaissances partagées, jamais celles d'un autre projet.

Deux rôles reçoivent un prompt de tâche différent :

- **Le planificateur** reçoit l'objectif de la mission, les gates du projet, le catalogue des rôles assignables avec leur description, et le schéma JSON que son plan doit suivre.
- **Le relecteur** reçoit la tâche, la plage de commits à relire (`git diff base..head`), les résultats des gates sur ce commit exact, et le format JSON de son verdict.

### Un exemple réel

Voici ce que reçoit la première tâche du tutoriel du site vitrine : une tâche `frontend-engineer` sur le projet `mon-site`. Les textes sont abrégés.

```text
=== SYSTEM PROMPT ===
# Frontend Engineer
Follow the project's component and styling conventions. Keep components accessible ...

## Rules that always apply
- Work only inside the task workspace. ...

## Skill: testing
...
## Skill: debugging
...
## Skill: static-website
Applies only when the project is a plain static website with no framework ...
- Plain HTML5, CSS and, only where it adds something, small vanilla JavaScript. ...
## Skill: nextjs-typescript
Applies when the project's package.json depends on `next`. Otherwise ignore this skill.
...

## Project instructions (mon-site)
Site vitrine en français pour « Atelier Lumière », un studio de photographie à Lyon.
...
Toute page doit passer : python tools/check_site.py site

## Your write scope
You may only modify paths matching: site/**

## Quality gates SADS will run after you finish
- site-check: `python tools/check_site.py site`

=== TASK PROMPT ===
# Task: Feuille de style partagée, menu responsive, pied de page et page d'accueil

Dans site/, créer site/css/style.css (variables CSS, typographie, mise en page, ...

## Acceptance criteria
- site/css/style.css existe et est référencé par index.html via un chemin relatif
- Le menu se replie/adapte sous ~700px (media query) et reste utilisable au clavier
...
```

Lire ce prompt avant d'approuver le plan est utile. Dans ce tutoriel, il a révélé une contradiction :

- la tâche devait faire des liens vers des pages qui n'existaient pas encore ;
- la gate du projet refuse les liens cassés.

Une ligne ajoutée aux instructions du projet l'a réglée avant de dépenser quoi que ce soit (« créez une page minimale provisoire pour toute page vers laquelle vous faites un lien et qui n'existe pas encore »).

### Voir les prompts d'une exécution

La conversation de chaque exécution est gardée dans `<SADS_HOME>/transcripts/<exécution>.jsonl`. Vous pouvez la lire sur la page de l'exécution dans le tableau de bord, ou par `GET /api/v1/runs/<id>/transcript`. Pour calculer les prompts d'une tâche sans la lancer :

```python
# uv run python, depuis la copie de SADS
from sads.core.settings import Settings
from sads.db.session import create_db_engine, create_session_factory
from sads.db.models import Task, Project
from sads.agents.roles import get_role
from sads.projects.registry import project_config
from sads.orchestrator.dispatch import build_system_prompt, build_task_prompt
from sads.knowledge.store import knowledge_for_prompt

engine = create_db_engine(Settings().effective_database_url)
with create_session_factory(engine)() as db:
    task = db.get_one(Task, "<id de la tâche>")
    project = db.get_one(Project, task.project_id)
    print(build_system_prompt(get_role(task.role), project_config(project)))
    print(build_task_prompt(task, [], None, knowledge_for_prompt(db, task)))
```

Le vrai prompt d'une exécution contient aussi les résultats des tâches préalables et l'échec précédent, qui n'existent qu'une fois la tâche réellement lancée.

## Personnaliser, en pratique

| Objectif | Où |
|---|---|
| Dire quelque chose à tous les agents d'un projet (langue, public, conventions) | `instructions:` dans `.sads/project.yaml` |
| Restreindre où un rôle peut écrire dans un projet | `write_scopes:` dans `.sads/project.yaml` |
| Changer ce qui décide qu'un travail est acceptable | `gates:` dans `.sads/project.yaml` |
| Apprendre une technique à un rôle, pour tous les projets | Un skill, cité dans `skills:` du rôle |
| Changer le comportement ou les outils d'un rôle partout | Son fichier dans `agents/` |
| Choisir quel modèle joue quel rôle | `routing.role_overrides` dans `providers.yaml` ([Configurer les fournisseurs](fournisseurs.md)) |
| Choisir les rôles qu'utilise une mission | Lisez le plan proposé avant de l'approuver. Pour un autre plan, annulez la mission (`sads mission cancel <id>`), créez-en une nouvelle et joignez votre propre plan avant toute planification automatique : `sads mission plan <id> plan.yaml` |

Modifier `agents/` et `skills/` change votre copie de SADS. Gardez ces modifications dans une branche ou un fork, pour que le `git pull` de mise à jour de SADS n'entre pas en conflit avec elles.
