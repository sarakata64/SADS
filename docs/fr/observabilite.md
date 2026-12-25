# Graphiques, Prometheus, Alertmanager et Grafana

*Version anglaise : [Charts, Prometheus, Alertmanager and Grafana](../observability.md).*

SADS donne ses chiffres de deux façons :

- **La page Graphiques du tableau de bord**, sans rien installer : l'activité sur la période de votre choix, à la manière de Grafana.
- **Un point d'accès Prometheus**, pour Prometheus et Grafana : un long historique, vos propres tableaux de bord, des alertes qui arrivent dans le chat de votre équipe, et SADS à côté de vos autres services.

Les deux lisent les mêmes faits enregistrés (exécutions, résultats des gates, tâches, événements). Aucun des deux ne stocke quoi que ce soit en double dans SADS.

## 1. La page Graphiques

Ouvrez **Graphiques** dans le menu du tableau de bord.

| Quoi | Comment |
|---|---|
| Période | **1 h**, **6 h**, **24 h**, **7 jours**, **30 jours**, ou des dates exactes dans **Du** / **au** |
| Zoomer | Glissez sur n'importe quel graphique. **Retour** revient à la période précédente ; un double-clic ou **Dézoomer** la double |
| Valeurs à un instant | Survolez un graphique : tous les panneaux montrent le même instant (réticule partagé), celui sous la souris liste les valeurs |
| Une seule série | Cliquez sur sa légende ; recliquez pour tout revoir. La légende donne aussi le total (ou la moyenne, ou le maximum) sur la période |
| Les chiffres | **Tableau** sur un panneau montre les mêmes valeurs sous forme de tableau |
| Regroupement | **Regrouper par** résultat, rôle, fournisseur, modèle ou projet (exécutions et coût) |
| Un seul projet | **Projet** |
| Actualisation | Toutes les 10, 30 ou 60 s. Une période prédéfinie avance avec l'horloge ; une période zoomée reste fixe |
| Partager une vue | L'adresse garde la période, le regroupement, le projet et l'actualisation (`#/charts?range=7d&group=role`). **Copier le lien** la met dans le presse-papiers : la personne qui l'ouvre, avec le jeton, voit la même vue |

Panneaux :

- exécutions lancées ;
- agents au travail : le plus grand nombre d'exécutions en cours au même instant dans chaque intervalle ;
- durée des exécutions : moyenne et 95e centile des exécutions terminées ;
- coût ;
- jetons ;
- résultats des gates ;
- tâches terminées : finies, en échec, ou en attente d'une personne.

Les totaux de la période sont affichés au-dessus.

Chaque point couvre un intervalle : 1 minute pour une heure, 15 minutes pour une journée, 3 heures pour une semaine, 12 heures pour un mois. Un graphique montre au plus 8 séries ; les plus petites sont additionnées dans « autre ». Les mêmes données viennent de `GET /api/v1/metrics/series` ([API](api.md)).

## 2. Prometheus et Grafana

### Ce que SADS expose

`GET /api/v1/metrics/prometheus` renvoie le format texte de Prometheus. Comme toutes les routes, elle exige le jeton de l'API. Prometheus le lit dans un fichier (`authorization: credentials_file`) : le jeton n'est jamais écrit dans un fichier de configuration.

| Métrique | Type | Étiquettes | Sens |
|---|---|---|---|
| `sads_runs_total` | compteur | project, role, provider, model, outcome | Exécutions d'agents lancées |
| `sads_runs_active` | jauge | project, role, provider | Exécutions en cours |
| `sads_run_duration_seconds` | résumé (`_sum`, `_count`) | project, role, provider, model | Durée des exécutions terminées |
| `sads_tokens_total` | compteur | project, role, provider, model, direction | Jetons en entrée et en sortie |
| `sads_cost_usd_total` | compteur | project, role, provider, model | Coût estimé |
| `sads_gate_results_total` | compteur | project, gate, status | Résultats des gates |
| `sads_gate_duration_seconds` | résumé | project, gate, status | Temps passé dans les gates |
| `sads_tasks` | jauge | project, state | Tâches actuelles, dans chaque état (0 compris) |
| `sads_missions` | jauge | project, status | Missions actuelles |
| `sads_approvals_pending` | jauge | | Approbations qui attendent une personne |
| `sads_scheduler_up`, `sads_scheduler_processes` | jauge | | Un planificateur est vivant ; combien |
| `sads_scheduler_paused`, `sads_scheduler_concurrency` | jauge | | Mis en pause par une personne ; tâches permises en même temps |
| `sads_provider_enabled`, `sads_provider_paused` | jauge | provider (et reason) | Activé ; en pause (crédit, limite d'usage…) |
| `sads_provider_daily_budget_usd`, `sads_provider_spent_today_usd` | jauge | provider | Budget et dépense du jour (UTC) |
| `sads_events_total` | compteur | topic | Missions créées, terminées, livrées ; approbations ; pauses ; budgets atteints ; échecs de webhooks |
| `sads_webhook_failing` | jauge | webhook | Le dernier envoi a échoué |
| `sads_webhook_waiting` | jauge | webhook | Notifications qui attendent un nouvel envoi |
| `sads_info` | jauge | version | Toujours 1 |

Les étiquettes ne contiennent que des noms : projet, rôle, fournisseur, modèle, gate, état. Jamais d'objectif, de titre, de chemin, de texte d'erreur ni de secret.

### Démarrer Prometheus, Alertmanager et Grafana (Docker)

`docker/observability/` contient une installation prête :

- Prometheus lit SADS toutes les 30 s et garde 90 jours d'historique.
- Grafana a déjà la source de données Prometheus et le tableau de bord **SADS**.
- Les règles d'alerte sont dans `alerts.yml` ; l'Alertmanager transmet les alertes déclenchées à SADS (`alertmanager.yml`).

Les trois ne sont publiés que sur 127.0.0.1 (ports 9090, 9093 et 3000).

Sous Windows, avec SADS démarré par `sads up` :

```powershell
$env:SADS_TOKEN_FILE = "$env:LOCALAPPDATA\SADS\config\api_token"
docker compose -f docker/observability/compose.yaml up -d
```

Ouvrez <http://127.0.0.1:3000> : le tableau de bord SADS est la page d'accueil. Prometheus est sur <http://127.0.0.1:9090>.

| Situation | Ce qu'il faut changer |
|---|---|
| SADS sur un autre port que 8765 | Copiez `prometheus.yml` en `docker/observability/prometheus.local.yml` et `alertmanager.yml` en `alertmanager.local.yml`, changez le port dans les deux, puis définissez `$env:SADS_PROMETHEUS_CONFIG = "prometheus.local.yml"` et `$env:SADS_ALERTMANAGER_CONFIG = "alertmanager.local.yml"` |
| Vos propres règles d'alerte | Copiez `alerts.yml` en `alerts.local.yml`, modifiez-le, puis définissez `$env:SADS_ALERT_RULES = "alerts.local.yml"` |
| `SADS_API_TOKEN` défini à la place du fichier du jeton | Écrivez le jeton dans un fichier que vous seul pouvez lire, et faites pointer `SADS_TOKEN_FILE` dessus |
| SADS dans Docker (`docker/compose.yaml`) | Il publie lui aussi 127.0.0.1:8765, donc la même installation fonctionne. Écrivez le jeton dans un fichier, hors du dépôt : `docker compose -f docker/compose.yaml exec api sads token show | Out-File -Encoding ascii -NoNewline $HOME\sads_token` (PowerShell ; `> ~/sads_token` dans un shell POSIX), puis faites pointer `SADS_TOKEN_FILE` sur ce fichier |
| Linux | Sous Linux, Docker ne peut pas joindre le 127.0.0.1 de l'hôte par `host.docker.internal`. Lancez les services Prometheus et Alertmanager avec `network_mode: host` et l'adresse `127.0.0.1:8765` dans les deux fichiers (Prometheus joint alors l'Alertmanager sur `127.0.0.1:9093`), ou installez-les en paquets avec les mêmes fichiers |

Arrêt : `docker compose -f docker/observability/compose.yaml down`. Ajoutez `-v` pour effacer aussi l'historique.

**Accès à Grafana.** Toute personne qui peut ouvrir 127.0.0.1:3000 sur cette machine voit les tableaux de bord, en lecture seule. Pour modifier, connectez-vous en `admin` (mot de passe `admin`, que Grafana demande de changer à la première connexion).

### Sans Docker

Installez Prometheus et Grafana, puis :

- utilisez `docker/observability/prometheus.yml` avec la cible `127.0.0.1:8765`, un `credentials_file` qui pointe sur votre fichier de jeton et l'Alertmanager sur `127.0.0.1:9093` ;
- utilisez `docker/observability/alertmanager.yml` avec l'adresse `http://127.0.0.1:8765/api/v1/alerts/prometheus` et le même fichier de jeton ;
- dans Grafana, ajoutez une source de données Prometheus avec l'UID `sads-prometheus` ;
- importez `docker/observability/grafana/dashboards/sads.json` (**Dashboards → New → Import**).

### Le tableau de bord Grafana

| Ligne | Panneaux |
|---|---|
| Now | Planificateur en marche ou arrêté, planification active ou en pause, agents au travail, tâches en attente, en attente d'une personne, dépense du jour |
| Activity | Exécutions lancées par heure selon le résultat, agents au travail par rôle, tâches par état, durée moyenne des exécutions par rôle |
| Quality | Taux de réussite des gates, résultats des gates par heure et par gate |
| Cost and providers | Coût par heure et par fournisseur, jetons par heure, budget journalier consommé, fournisseur en pause |

Les filtres **Project** et **Provider** en haut s'appliquent à tous les panneaux. Le tableau de bord est fourni par le fichier et est en lecture seule dans Grafana. Pour le changer, enregistrez-en une copie, ou modifiez `sads.json`.

### Alertes

`alerts.yml` définit six règles. Prometheus les montre sur <http://127.0.0.1:9090/alerts>, et l'Alertmanager sur <http://127.0.0.1:9093>.

| Alerte | Se déclenche quand |
|---|---|
| `SadsUnreachable` | Prometheus ne peut pas lire SADS pendant 2 minutes (API arrêtée, mauvais port, mauvais jeton) |
| `SadsSchedulerDown` | Des tâches sont prêtes, mais aucun planificateur n'a tourné depuis 5 minutes |
| `SadsProviderPaused` | Un fournisseur est en pause depuis 15 minutes |
| `SadsBudgetReached` | Le budget journalier d'un fournisseur est atteint |
| `SadsTasksNeedAPerson` | Des tâches ou des approbations attendent une personne depuis 30 minutes |
| `SadsWebhookFailing` | Un webhook échoue depuis 10 minutes |

### Les alertes vers votre équipe

L'Alertmanager envoie chaque alerte à `POST /api/v1/alerts/prometheus` sur SADS, avec le jeton de l'API lu dans le même fichier. SADS l'enregistre comme un événement `monitoring.alert` (nom, état, gravité, résumé et fournisseur seulement), et ses webhooks la transmettent :

```text
Prometheus  →  Alertmanager  →  SADS (/api/v1/alerts/prometheus)  →  Slack, Teams, Discord ou JSON
```

- Un webhook reçoit les alertes quand ses événements comprennent le groupe `problems` (par défaut), ou les types `alert.firing` et `alert.resolved`. Configurez d'abord les webhooks : [Configuration, section 10](configuration.md#10-notifications-déquipe--notificationsyaml).
- Le message dit « Alerte : SadsProviderPaused » avec le résumé de la règle, puis « Résolue : … » quand elle se termine. Il pointe vers la page Graphiques.
- Les alertes déclenchées ensemble sont envoyées en un seul groupe après 30 s ; une alerte qui dure est répétée toutes les 4 heures (`alertmanager.yml`).
- C'est le planificateur qui envoie les messages, comme pour toutes les notifications : sans planificateur, ils attendent. `SadsUnreachable` ne peut pas joindre SADS, par définition : la page de l'Alertmanager la montre.
- Pour envoyer les alertes vers un endroit que SADS ne connaît pas, ajoutez un « receiver » à `alertmanager.yml` ([configuration de l'Alertmanager](https://prometheus.io/docs/alerting/latest/configuration/)).

Sans Prometheus, les webhooks de SADS préviennent déjà votre équipe quand un fournisseur est en pause, qu'un budget est atteint ou qu'une tâche échoue ([Configuration, section 10](configuration.md#10-notifications-déquipe--notificationsyaml)).

### Vérifier l'installation automatiquement

`uv run pytest -m packaging tests/packaging/test_observability.py` démarre les trois services dans Docker à côté d'un SADS temporaire, avec leurs propres ports et leur propre nom de projet. Il vérifie que Prometheus lit SADS avec le jeton, que les règles se chargent, qu'une alerte atteint un webhook en passant par l'Alertmanager et SADS, et que Grafana sert le tableau de bord avec une source de données qui fonctionne. Il supprime ensuite ses conteneurs et ses volumes.
