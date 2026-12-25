# Guide d'utilisation de SADS

SADS transforme un objectif (« ajouter l'export CSV à la page des rapports ») en un plan de tâches. Des agents d'IA réalisent ces tâches, chacune dans son propre worktree Git. Chaque résultat est vérifié par vos gates de qualité et par une revue indépendante. Votre branche principale ne change qu'après votre approbation.

Ce guide suppose que SADS est installé ([Installation](../installation.md), en anglais), que SADS tourne (`sads up`) et qu'au moins un fournisseur est déclaré et testé. Pour un premier projet complet, suivez le [tutoriel du site vitrine](tutoriel-site-vitrine.md). Version anglaise de ce guide : [User guide](../user-guide.md).

Tout ce qui suit se fait depuis le tableau de bord (<http://127.0.0.1:8765>), la CLI ou l'[API HTTP](../api.md). Les trois agissent sur les mêmes données. Sur le tableau de bord, la page **Démarrer** guide une première mission : elle vérifie qu'un fournisseur et le planificateur sont prêts, vous fait choisir un projet et transforme votre objectif en plan proposé.

## Notions

| Terme | Sens |
|---|---|
| **Projet** | Un dépôt Git enregistré dans SADS. Sa configuration est dans `.sads/project.yaml` |
| **Mission** | Un objectif pour un projet. Elle est planifiée en tâches, exécutée, vérifiée, puis livrée |
| **Tâche** | Une unité de travail pour un rôle, par exemple « Ajouter la route d'export » pour `backend-engineer`. Elle peut dépendre d'autres tâches |
| **Rôle** | L'une des 20 définitions d'agent de `agents/` : ce que fait l'agent, les outils qu'il peut utiliser, où il peut écrire |
| **Exécution** (run) | Une session d'agent sur une tâche (ou une session de planification ou de revue). Une tâche peut demander plusieurs exécutions |
| **Gate** | Une commande de `project.yaml` (tests, linter, vérificateur de types, build) qui doit passer sur le commit de l'agent |
| **Approbation** | Une décision que seul un humain peut prendre : plan, livraison, commande destructive, partage d'une leçon |

## 1. Configurer un projet

Pour un nouveau projet, partez d'un modèle : `sads project init <chemin> --template static-web` (`sads project templates` liste les modèles), ou la page **Projets** du tableau de bord.

Pour un dépôt existant, `sads project scan <chemin>` l'examine sans le modifier : il détecte les technologies et propose une configuration. `sads project add <chemin>` enregistre le dépôt :
- avec `--accept-proposal`, SADS utilise la configuration proposée telle quelle ;
- avec `--config fichier.yaml`, il utilise la configuration que vous avez relue ;
- sans option, il utilise le `.sads/project.yaml` déjà commité dans le dépôt.

```yaml
version: 1
name: shop
description: Online shop backend
classification: internal        # public | internal | confidential | local-only
default_branch: main
protected_branches: [main]
gates:
  unit:
    command: [uv, run, pytest, -q]
    timeout_s: 900
  lint:
    command: [uv, run, ruff, check, .]
  types:
    command: [uv, run, mypy]
    mandatory: true             # par défaut : chaque tâche doit la passer
  e2e:
    command: [npm, run, test:e2e]
    docker_image: node:22       # exécutée dans un conteneur
    network: false              # conteneur sans réseau (par défaut)
write_scopes:                   # facultatif : limite où un rôle peut écrire
  frontend-engineer: ["web/**"]
allowed_providers: [claude, local-llama]   # facultatif
max_parallel_tasks: 2
instructions: |
  Use the repository's existing patterns. Money is in integer cents.
```

- **Les gates s'exécutent dans l'ordre de `project.yaml`**, pour les tâches comme pour la vérification de la mission : une gate peut donc utiliser le résultat de la précédente (`configure`, puis `build`, puis `test`).
- **Les gates sont le contrat.** Une tâche n'est finie que si toutes les gates obligatoires passent sur son commit exact. Une gate dont l'outil est absent est `skipped` : elle ne compte jamais comme réussie. SADS passe aussi chaque modification à son détecteur de secrets intégré.
- **La classification limite les fournisseurs.** Un projet `confidential` n'utilise que des fournisseurs `self_hosted` ou `local`, un projet `local-only` seulement des `local`.
- **Les modifications prennent effet au rechargement.** Après avoir modifié `project.yaml`, commitez-le puis cliquez sur **Recharger** sur la ligne du projet (page **Projets**), ou relancez `sads project add`.

Toutes les clés sont décrites dans la [référence de configuration](../configuration.md) (en anglais).

## 2. Créer et planifier une mission

```powershell
sads mission create shop "Ajouter l'export CSV au rapport mensuel des ventes, avec des tests"
sads mission plan-auto <id-mission>
```

`plan-auto` lance le rôle Project Manager en lecture seule. Il propose les tâches, leurs rôles, leurs critères d'acceptation et leurs dépendances. Vous pouvez aussi écrire le plan vous-même (`sads mission plan <id> plan.yaml`), dans le format affiché par `sads mission show <id>`.

Relisez le plan. Sur le tableau de bord, vous pouvez le modifier avant de l'approuver : titre, consignes, rôle, type ou prérequis d'une tâche, suppression ou ajout d'une tâche. Le plan modifié est vérifié comme tout plan. Puis approuvez-le :

```powershell
sads mission approve <id-mission>
```

Rien ne s'exécute avant cette approbation.

### Plusieurs missions à la suite : la file

Un gros projet, c'est plusieurs missions, l'une après l'autre : chacune part du résultat de la précédente, une fois celle-ci livrée. Au lieu de les créer une par une, mettez-les dans la **file de missions** du projet (page **Démarrer**, onglet **Plusieurs missions à la suite**, ou la ligne de commande) :

```powershell
sads queue add shop "Rédiger les documents de conception" "Construire l'API du catalogue"
sads queue list shop
```

Tant que le planificateur tourne (`sads up`), SADS démarre le premier objectif dès que le projet n'a plus de mission ouverte, et le chef de projet le planifie. Vous approuvez le plan, les agents travaillent, vous vérifiez et livrez ; puis la suivante démarre toute seule. Une mission en échec, ou que vous ne livrez pas, retient la file jusqu'à ce que vous la livriez ou l'annuliez. Mettre le planificateur en pause met aussi la file en pause.

**À partir d'un cahier des charges.** Si le dépôt contient un cahier des charges (un brief, un backlog, `docs/SPEC.md`), laissez le chef de projet proposer les missions qu'il demande :

```powershell
sads roadmap propose shop docs/SPEC.md --instructions "la phase 1 seulement"
```

Il lit le document en lecture seule et propose une liste ordonnée : pour chaque mission, un titre et un objectif qui se suffit à lui-même, en suivant les phases demandées par le document. Relisez-la dans le même onglet (modifiez titres et objectifs, changez l'ordre, retirez des missions) ou avec `sads roadmap export` / `edit`, puis approuvez-la : les missions rejoignent la fin de la file. Approuver une feuille de route ne lance aucun travail d'agent à lui seul ; le plan et la livraison de chaque mission demandent toujours votre approbation.

## 3. Pendant l'exécution

Pour chaque tâche dont les prérequis sont terminés, le planificateur suit ces étapes :

1. **Attribution.** Le routeur choisit un fournisseur et un modèle qui respectent les besoins du rôle, la classification du projet et les budgets. SADS prépare le worktree et la branche de la tâche (`sads/<tâche>-<slug>`), puis lance l'agent. Chaque appel d'outil passe par la politique de SADS : l'agent ne peut ni écrire hors de son périmètre, ni pousser, ni modifier la configuration Git, ni lire de secrets, ni sortir de son worktree.
2. **Commit.** SADS commite ce que l'agent a modifié et compare chaque chemin modifié au périmètre d'écriture du rôle.
3. **Gates.** SADS lance les gates du projet sur ce commit et garde leurs journaux comme preuves.
4. **Revue.** Un agent `code-reviewer` relit le diff en lecture seule, sur un autre modèle quand il en existe un. Une remarque bloquante fait échouer la tentative.
5. **Intégration.** La branche de la tâche est fusionnée dans la branche d'intégration de la mission (`sads/integration/...`). Les conflits sont confiés à un agent, puis le résultat repasse les gates.

**Quand une tentative échoue** (gate, remarque bloquante, écriture hors périmètre), la tâche est relancée, avec les preuves de l'échec dans le prompt suivant. Après sa dernière tentative, elle passe à `needs_human` : lisez sa dernière erreur, puis relancez-la (**Remettre en file**, ou `sads task requeue <id>`) ou annulez-la.

**Si le planificateur s'arrête ou plante,** `sads up` le relance de lui-même ; sinon, utilisez **Démarrer le planificateur** sur la Vue d'ensemble, ou `sads up`. Les tâches interrompues sont reprises, et les agents reprennent leur session quand c'est possible.

**Pilotez-le depuis le tableau de bord.** La carte Planificateur (Vue d'ensemble et Paramètres) montre s'il tourne et combien d'emplacements de tâche sont occupés. Elle permet de le mettre en pause (le travail en cours se termine, rien de nouveau ne démarre), de le reprendre, et de changer le nombre de tâches en parallèle. Sur la page Fournisseurs, vous activez ou désactivez un fournisseur, réglez son budget du jour, changez son adresse, son délai et sa clé, ajoutez ou modifiez ses modèles, ajoutez un nouveau fournisseur (une API compatible OpenAI comme OpenRouter ou Ollama, Anthropic, Gemini, Claude Code) et choisissez comment SADS choisit un modèle. Tout s'applique dès la prochaine tâche, sans redémarrer ; une clé saisie là va dans le trousseau de l'ordinateur. En ligne de commande : `sads scheduler pause`, `resume`, `concurrency N`, et `sads provider set <id> --budget N`, `--base-url`, `--key`.

Suivez l'avancement sur les pages Missions, Tâche et Exécutions du tableau de bord, actualisées en direct :
- la page d'une mission montre une barre d'avancement et le plan sous forme de graphe des dépendances (un nœud par tâche, avec son état) ;
- la page d'une tâche montre l'agent au travail en direct ;
- la Vue d'ensemble montre les chiffres clés, l'activité des agents en direct sur une frise chronologique (survolez une barre pour voir le modèle, la durée, le résultat et le coût), les tâches par état et les derniers événements écrits en phrases.

Activez les notifications dans **Paramètres** pour être prévenu des plans à relire, des approbations et des tâches bloquées quand l'onglet est en arrière-plan. Depuis la CLI : `sads mission show <id>`, `sads task list --mission <id>` et `sads task show <id>`.

## 4. Vérifier et livrer

Quand toutes les tâches sont terminées, la mission passe à `completed`. Votre branche principale n'a pas encore changé. Sur la page de la mission, **Aperçu du résultat** ouvre les fichiers du commit d'intégration dans un nouvel onglet. Le lien est signé et valable 15 minutes, et les pages s'affichent sans exécuter leurs scripts. Vous pouvez ainsi regarder un site avant de le livrer.

```powershell
sads mission verify <id-mission>     # relance toutes les gates sur le commit d'intégration
sads mission deliver <id-mission>    # crée une demande d'approbation pour ce commit précis
sads approval list
sads approval approve <id-approbation>   # ou la page Approbations, qui montre le diff
sads mission deliver <id-mission>    # avance main jusqu'au commit approuvé
```

La livraison est refusée dans quatre cas :
- les gates n'ont pas passé sur le commit d'intégration ;
- l'approbation porte sur un autre commit, parce que la branche d'intégration a bougé depuis ;
- `main` a bougé depuis le début de la mission ;
- votre copie de travail de `main` contient des modifications non commitées.

SADS ne pousse jamais. Poussez `main` vous-même quand le résultat vous convient.

## 5. Approbations

| Type | Créée quand |
|---|---|
| `merge_protected` | Une mission est livrée sur une branche protégée |
| `destructive_command` | Un agent a besoin d'une commande que la politique n'autorise qu'avec approbation (reset dur, checkout d'une branche protégée). L'approbation vaut pour cette commande exacte, pour cette tâche |
| `secret_access` | Une commande d'un agent cite un fichier de secrets |
| `knowledge_promote` | Quelqu'un demande à partager une leçon d'un projet avec tous les projets |

Les approbations sont listées sur le tableau de bord et par `sads approval list`. Chaque décision est inscrite dans la chaîne d'audit, avec son auteur et sa raison (`--reason`). Les agents ne peuvent jamais rien approuver.

## 6. Connaissances

SADS donne aux agents les connaissances utiles, tirées de trois sources :

- **Connaissances du projet.** Des fichiers Markdown commités sous `.sads/knowledge/` sur la branche par défaut. Modifiez-les dans le dépôt, puis lancez `sads knowledge reindex --project <nom>`.
- **Leçons.** Quand une tâche réussit après un échec, SADS note ce qui n'allait pas et ce qui l'a corrigé, pour ce projet seulement. Vous pouvez modifier les leçons sur la page Connaissances.
- **Connaissances partagées.** Les fiches de `knowledge/global/`, plus les leçons partagées après approbation (`sads knowledge promote <id>`).

Un projet ne voit jamais les connaissances d'un autre projet. `sads knowledge search "<mots>" --project <nom>` montre ce qu'un agent de ce projet recevrait.

## 7. Surveillance et coûts

| Où | Ce qu'on y voit |
|---|---|
| `sads metrics` ou la page Supervision | Taux de réussite et durées par rôle et par modèle, taux de réussite des gates, file d'attente, état du planificateur |
| La page Graphiques | Exécutions, agents au travail, durées, coût, jetons, gates et tâches sur la période de votre choix ; glissez pour zoomer. **Copier le lien** partage la même vue. Prometheus, Grafana et les alertes vers votre équipe : [Graphiques, Prometheus et Grafana](observabilite.md) |
| La page Coûts | Dépense du jour face à chaque budget quotidien (`daily_budget_usd`), dépense par jour, jetons et coûts estimés par fournisseur, modèle, projet et mission. Quand le budget d'un fournisseur est atteint, les tâches qui en ont besoin attendent le lendemain (UTC) sans perdre de tentative |
| `sads doctor` | Ce qui bloque, et la commande qui le corrige |
| `sads health`, ou `/api/v1/health` avec votre jeton | L'état de l'installation |
| `sads audit verify` | Vérifie toute la chaîne d'audit ; code de sortie 2 si un enregistrement a été modifié |

### Quand un fournisseur n'a plus de crédit, ou que la machine s'arrête

Certains échecs ne sont pas la faute de la tâche. SADS attend alors, au lieu de consommer ses tentatives (3 par défaut) :

| Ce qui arrive | Ce que fait SADS | Ce que vous faites |
|---|---|---|
| Plus de crédit ni de quota sur le compte du fournisseur | Met le fournisseur en pause et revérifie toutes les 15 minutes. Une bannière l'indique sur la Vue d'ensemble et la page Fournisseurs, ainsi qu'une notification si vous les avez activées | Rechargez le compte, puis **Reprendre maintenant** (ou `sads provider resume <id>`) |
| Limite d'utilisation d'un abonnement atteinte | Attend l'heure de remise à zéro quand le fournisseur la donne, sinon 15 minutes | Rien, ou **Reprendre maintenant** |
| Débit limité, panne, réseau coupé | Courte pause (2 à 5 minutes), puis nouvel essai | Rien |
| Budget du jour atteint (`daily_budget_usd`) | Les tâches attendent le lendemain (UTC) | Augmentez le budget sur la page Fournisseurs (ou `sads provider set <id> --budget N`) : c'est pris en compte tout de suite. Ou attendez |
| SADS arrêté, PC redémarré ou mis en veille | La tâche interrompue repart et reprend la session de l'agent quand c'est possible. Jusqu'à 3 interruptions par tâche ne comptent pas comme des tentatives | Rien. Avec `sads up`, un planificateur qui s'arrête est relancé |

Si un autre fournisseur de `providers.yaml` sait faire le travail, SADS l'utilise pendant la pause. `sads doctor` liste chaque pause avec ce qu'il faut faire.

### Prévenir l'équipe dans son chat

Dans **Paramètres → Notifications d'équipe**, ajoutez un webhook : un nom, le service (Slack, Microsoft Teams, Discord, ou un autre programme en JSON), l'adresse du webhook donnée par le service, et ce qu'il doit recevoir : **Vous attend** (un plan ou une approbation attend, une tâche demande de l'aide), **Terminé** (une mission terminée, en échec, livrée ou annulée), **Problèmes** (une tâche en échec, un fournisseur en pause, un budget atteint, une alerte Prometheus). **Envoyer un test** le vérifie tout de suite. L'adresse est gardée dans le trousseau de l'ordinateur et n'est plus jamais affichée ; **Changer l'adresse** la remplace. Un message qui ne peut pas être remis est réessayé pendant une journée au plus. Le planificateur envoie les messages en une dizaine de secondes ; chacun dit ce qui s'est passé et renvoie vers la bonne page du tableau de bord. Choisissez **Français** comme langue des messages sur la même carte. Détails : [Configuration, section 10](../configuration.md#10-team-notifications-notificationsyaml) (en anglais).

## 8. Commandes de tous les jours

| Pour | Commande |
|---|---|
| Tout démarrer et ouvrir le tableau de bord | `sads up` (Ctrl+C arrête tout), ou `sads service install` pour démarrer à chaque ouverture de session |
| Ouvrir le tableau de bord déjà connecté | `sads open` |
| Trouver ce qui bloque | `sads doctor` |
| Lancer vous-même les gates d'un projet, ou en CI | `sads project check <chemin>` |
| Réutiliser un fournisseur après l'avoir rechargé | `sads provider resume <id>` |
| Prévenir l'équipe dans son chat | `sads notify add equipe --kind slack`, puis `sads notify test equipe` |
| Créer un nouveau projet | `sads project init <chemin> --template static-web` |
| Mettre des missions en file, l'une après l'autre | `sads queue add <projet> "<objectif>" ...`, `sads queue list <projet>` |
| Proposer les missions d'un cahier des charges | `sads roadmap propose <projet> docs/SPEC.md`, puis `sads roadmap approve <id>` |
| Lister projets, missions, tâches | `sads project list`, `sads mission list`, `sads task list` |
| Annuler | `sads mission cancel <id>`, `sads task cancel <id>` |
| Relancer une tâche bloquée | `sads task requeue <id> --reason "..."` |
| Afficher le jeton d'API | `sads token show` |
| Enregistrer la clé d'un fournisseur | Page Fournisseurs : **Modifier**, puis **saisir une clé**. Ou `sads provider set <id> --key`, ou `sads secret set <nom>` et `secret://<nom>` dans `providers.yaml` |
| Sauvegarder | `sads backup create` (voir [Operations](../operations.md)) |

Chaque commande a une option `--help`.
