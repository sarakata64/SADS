# L'API HTTP de SADS

*Version anglaise : [SADS HTTP API](../api.md).*

Le tableau de bord utilise cette API, et elle permet d'automatiser SADS. Sa description complète, lisible par une machine, est [`docs/api/openapi.json`](../api/openapi.json) (OpenAPI 3.1). Un serveur en marche la sert aussi sur `/openapi.json`, avec une documentation interactive sur `/docs`.

Le fichier `openapi.json` commité est généré depuis le code (`uv run python -m sads.api.export docs/api/openapi.json`). Un test échoue quand il n'est plus à jour.

## Les bases

| | |
|---|---|
| Adresse de base | `http://127.0.0.1:8765/api/v1` (`SADS_API_HOST`, `SADS_API_PORT`, ou `sads serve --host/--port`) |
| Authentification | `Authorization: Bearer <jeton>` sur chaque point d'accès `/api/v1`, `/health` compris. Le jeton vient de `sads token show` (ou de `SADS_API_TOKEN`). Jeton absent ou faux : `401`. Ouverts sans jeton : `GET /livez` (le processus tourne, sans données), `POST /api/v1/auth/exchange` (un code de connexion à usage unique sert de preuve) et `GET /preview/...` (un lien signé et limité dans le temps sert de preuve) |
| Format | JSON en entrée et en sortie. Les heures sont en UTC, au format ISO 8601. Les identifiants sont des chaînes hexadécimales de 32 caractères |
| Erreurs | `{"detail": "...", "error": "<type>"}` avec `400` (requête invalide ou opération refusée), `404` (identifiant inconnu), `409` (une garde ou une transition d'état a refusé l'opération), `422` (validation, avec le détail des champs) |
| Auteur | Les décisions prises par l'API (approbation d'un plan, approbations) sont enregistrées au nom de l'humain `user:<SADS_OWNER_NAME>`, par défaut `user:owner` |

Écouter sur autre chose qu'une adresse de boucle locale exige `sads serve --allow-remote`. Dans ce cas, placez un proxy inverse TLS devant : l'API elle-même parle en HTTP simple.

## Points d'accès

**Système**

| Méthode | Chemin | Rôle |
|---|---|---|
| GET | `/health` | Base de données, schéma, disque ; `services` donne l'état du planificateur et des fournisseurs |
| GET | `/events?after=<seq>` | Journal des événements par numéro de séquence. `latest=true` renvoie plutôt les `limit` derniers événements (toujours du plus ancien au plus récent) |
| GET | `/metrics?days=7` | Statistiques des exécutions et des gates, file d'attente, tâches par état |
| GET | `/metrics/series?from=&to=&step=&group=&project=` | Séries temporelles de la page Graphiques : exécutions (regroupées par `outcome`, `role`, `provider`, `model` ou `project`), agents au travail, durée (moyenne, 95e centile), coût, jetons, gates, tâches terminées, et totaux. Par défaut : les dernières 24 heures, une centaine d'intervalles ; 500 au plus |
| GET | `/metrics/prometheus` | Le format texte de Prometheus ([Graphiques, Prometheus et Grafana](observabilite.md)) |
| GET | `/costs?days=30` | Jetons utilisés et coûts estimés |

**Connexion**

| Méthode | Chemin | Rôle |
|---|---|---|
| POST | `/auth/exchange` | `{"code"}` : un code à usage unique de `sads open` / `sads up` donne `{"token"}`, une seule fois, dans les 60 s. Sinon `401` |

**Projets**

| Méthode | Chemin | Rôle |
|---|---|---|
| POST | `/projects/scan` | `{"path"}` : analyse en lecture seule et configuration proposée |
| POST | `/projects` | `{"path", "config"?, "write_config"?}` : enregistrer |
| GET | `/projects`, `/projects/{nom-ou-id}` | Lister, afficher |
| POST | `/projects/{ref}/reload` | Relire `.sads/project.yaml` et réindexer les connaissances |
| PUT | `/projects/{ref}/budget` | Budget par tâche gardé par SADS à la place de celui du fichier : `{"per_task_usd": 5}`, `{"per_task_usd": null}` (aucune limite) ou `{"follow_file": true}` |
| POST | `/projects/{ref}/archive` | Archiver |
| GET | `/templates` | Modèles de projet : nom, description, fichiers |
| POST | `/projects/init` | `{"path", "template", "name"?, "description"?}` : créer le dossier et le dépôt depuis un modèle, commiter, enregistrer (`201`). N'écrase jamais un fichier |

**Missions**

| Méthode | Chemin | Rôle |
|---|---|---|
| POST | `/projects/{ref}/missions` | `{"goal"}` : créer (état `draft`) |
| GET | `/missions`, `/missions/{id}` | Lister ; afficher avec les tâches |
| POST | `/missions/{id}/plan-auto` | Lancer la planification par le rôle Project Manager (`202` ; le résultat arrive sous forme de tâches et d'événements) |
| POST | `/missions/{id}/plan` | `{"plan": {...}}` : joindre votre propre plan |
| PUT | `/missions/{id}/plan` | `{"plan": {...}}` : remplacer un plan proposé tant qu'il attend l'approbation et qu'aucune tâche n'a démarré. Enregistré dans le journal d'audit |
| POST | `/missions/{id}/preview` | Un lien signé vers les fichiers du commit d'intégration (ou livré), valable 15 minutes : `{"url", "commit", "entry", "expires_at"}`. Un `GET` sur l'URL ne demande pas de jeton ; les pages sont servies dans un bac à sable CSP, sans scripts |
| POST | `/missions/{id}/approve` | `{"reason"?}` : approuver le plan ; les tâches démarrent |
| POST | `/missions/{id}/cancel` | Annuler |
| POST | `/missions/{id}/verify` | Relancer toutes les gates sur le commit d'intégration |
| POST | `/missions/{id}/deliver` | Demander l'approbation de livraison, ou livrer une fois approuvé |

**File de missions et feuilles de route**

| Méthode | Chemin | Rôle |
|---|---|---|
| GET | `/projects/{ref}/queue` | Les objectifs en attente dans l'ordre, ceux déjà démarrés (avec l'état de leur mission), `blocked_by` (la mission ouverte que la suivante attend) et `paused` |
| POST | `/projects/{ref}/queue` | `{"goals": [{"goal", "title"?}]}` : ajouter à la fin, dans l'ordre (201). Le premier démarre quand le projet n'a plus de mission ouverte et que le planificateur tourne |
| PATCH | `/queue/{id}` | `{"goal", "title", "index"}` (n'importe lesquels) : modifier un objectif en attente ou sa place (`index` 0 démarre en premier) |
| DELETE | `/queue/{id}` | Retirer un objectif en attente |
| POST | `/projects/{ref}/roadmaps` | `{"spec": "docs/SPEC.md", "instructions"?}` : le chef de projet lit le document (un chemin dans le dépôt, en lecture seule) et propose des missions (202 ; `roadmap.proposed` ou `roadmap.failed` suit) |
| GET | `/projects/{ref}/roadmaps`, `/roadmaps/{id}` | Les feuilles de route, de la plus récente à la plus ancienne ; une feuille de route avec sa proposition |
| PUT | `/roadmaps/{id}` | `{"proposal": {"summary", "missions": [{"title", "goal", "phase"}]}}` : remplacer les missions proposées avant de les approuver |
| POST | `/roadmaps/{id}/approve`, `/roadmaps/{id}/reject` | Approuver : les missions rejoignent la fin de la file (inscrit au journal d'audit). Rejeter : `{"reason"?}` |

**Tâches et exécutions**

| Méthode | Chemin | Rôle |
|---|---|---|
| GET | `/tasks?project_id=&mission_id=&state=`, `/tasks/{id}` | Lister ; afficher avec les dépendances |
| POST | `/tasks/{id}/cancel`, `/tasks/{id}/requeue` | `{"reason"?}` |
| GET | `/runs?task_id=&mission_id=&project_id=`, `/runs/{id}` | Exécutions d'agents |
| GET | `/runs/{id}/transcript` | La conversation de l'exécution (la fin) |
| GET | `/gates?task_id=&mission_id=`, `/gates/{id}/log` | Résultats des gates ; journal |

**Approbations et audit**

| Méthode | Chemin | Rôle |
|---|---|---|
| GET | `/approvals?status=pending` | Demandes d'approbation |
| GET | `/approvals/{id}/preview` | Ce que l'approbation permettrait (diff, commande) |
| POST | `/approvals/{id}/approve`, `/approvals/{id}/reject` | `{"reason"?}` |
| GET | `/audit`, `/audit/verify` | Événements d'audit ; vérification de la chaîne |

**Fournisseurs, planificateur, notifications et connaissances**

| Méthode | Chemin | Rôle |
|---|---|---|
| GET | `/providers` | Fournisseurs déclarés : type, adresse, commande, délai, référence de la clé (`api_key_ref`, jamais la clé), budget ; modèles avec capacités, rang, limites, prix et état de vérification ; et `paused` (raison, jusqu'à quand, détail) quand SADS n'utilise pas un fournisseur en ce moment |
| GET | `/providers/settings` | Le routage (`strategy`, `preferences`, `role_overrides`, `require_verified`) et les valeurs que proposent les formulaires : types de fournisseurs, capacités, localisations des données, réglages modifiables |
| PATCH | `/providers/{id}` | N'importe lesquels de `enabled`, `daily_budget_usd`, `description`, `base_url`, `command`, `timeout_s`, `data_location` ; `null` revient à la valeur par défaut. La clé : `api_key` (la clé elle-même, gardée dans le trousseau du système sous `secret://provider-<id>`) ou `api_key_ref` (`env://` ou `secret://` ; `null` la retire). Modifie `providers.yaml` sur place (ancien fichier : `providers.yaml.bak`) ; renvoie le fournisseur |
| POST | `/providers` | Ajouter un fournisseur : `{"id", "type", "base_url", "command", "data_location", "description", "api_key" ou "api_key_ref", "daily_budget_usd", "model": {...}}` (201). Tout est vérifié avant qu'une clé atteigne le trousseau |
| DELETE | `/providers/{id}` | Supprimer un fournisseur, ses préférences de routage et la clé que SADS gardait pour lui ; ses exécutions passées restent |
| POST | `/providers/{id}/models` | Ajouter ou remplacer un modèle : `{"name", "capabilities", "rank", "max_output_tokens", "context_window", "input_per_mtok", "output_per_mtok"}` (les deux prix ou aucun) |
| DELETE | `/providers/{id}/models/{modèle}` | Retirer un modèle (un nom avec `/` fonctionne). Le dernier modèle ne peut pas être retiré |
| PUT | `/providers/routing` | `{"strategy", "preferences", "require_verified"}` (n'importe lesquels) |
| POST | `/providers/{id}/resume` | Terminer tout de suite la pause d'un fournisseur ; renvoie `{"woken": n}`, les tâches qui l'attendaient |
| POST | `/providers/{id}/models/{modèle}/test` | Vérification réelle d'un modèle |
| GET | `/scheduler` | En marche ou non, en pause ou non (par qui, depuis quand), tâches en parallèle, processus planificateurs vus dans les dernières 24 heures |
| POST | `/scheduler/pause`, `/scheduler/resume` | Ne plus démarrer de tâche / les redémarrer ; le travail en cours n'est jamais arrêté |
| PUT | `/scheduler/concurrency` | `{"value": 1..16}` ou `{"value": null}` pour la valeur par défaut |
| POST | `/scheduler/start` | Démarrer un planificateur à côté de l'API quand aucun ne tourne (409 sinon) |
| GET | `/roles` | Rôles qu'un plan peut utiliser (nom, titre, description, lecture seule) |
| GET | `/notifications` | Webhooks (nom, type, référence, événements, projets, actif ou non, dernier envoi ou dernière erreur, `waiting` : notifications en attente d'un nouvel envoi), groupes et types, langue des messages, cible des liens. Jamais une adresse |
| POST | `/notifications/webhooks` | `{"name", "kind", "url" ou "url_ref", "events", "projects", "signing_key"}`. Une `url` est vérifiée (`https://`) et gardée dans le trousseau du système |
| PATCH | `/notifications/webhooks/{nom}` | `{"enabled", "events", "projects"}` (n'importe lesquels), et une nouvelle adresse : `url` (gardée dans le trousseau) ou `url_ref`, pas les deux |
| DELETE | `/notifications/webhooks/{nom}` | Le supprimer, avec l'adresse que SADS gardait pour lui |
| POST | `/notifications/webhooks/{nom}/test` | Envoyer une notification de test tout de suite : `{"ok": true}` ou `{"ok": false, "error": "..."}` |
| PUT | `/notifications/settings` | `{"language": "en" ou "fr", "dashboard_url": "..." ou null}` |
| POST | `/alerts/prometheus` | Pour un Alertmanager (`webhook_configs`, format version 4) : chaque alerte, 50 au plus par appel, devient un événement `monitoring.alert` que les webhooks transmettent ([Observabilité](observabilite.md#les-alertes-vers-votre-équipe)). Renvoie `{"received": n}` |
| GET | `/knowledge?project=`, `/knowledge/search?q=&project=`, `/knowledge/{id}` | Lecture, limitée aux connaissances partagées et à ce projet |
| PUT | `/knowledge/{id}` | Modifier une leçon |
| POST | `/knowledge/{id}/promote` | Demander à la rendre partagée (crée une approbation) |
| POST | `/knowledge/reindex?project=` | Réindexer |

## Mises à jour en direct

`WS /api/v1/ws` diffuse les événements.

1. Envoyez `{"token": "<jeton>", "after": <dernier seq vu>}` comme premier message, dans les quelques secondes. Le jeton n'est jamais mis dans l'URL. Un jeton faux ou absent ferme la connexion avec le code `4401`. Sans `after`, le flux commence au dernier événement.
2. Le serveur répond `{"type": "ready", "after": <seq>}`, puis envoie chaque événement sous la forme `{"type": "event", "seq", "ts", "topic", "project_id", "payload"}`. Les événements enregistrés par d'autres processus (le planificateur) sont inclus. Pour reprendre après une déconnexion, reconnectez-vous avec le dernier `seq` vu.

## Exemple : une mission depuis un script

```sh
TOKEN=$(sads token show)
API=http://127.0.0.1:8765/api/v1
H="Authorization: Bearer $TOKEN"

MID=$(curl -s -H "$H" -H 'content-type: application/json' \
  -d '{"goal":"Ajouter un point d accès /healthz avec un test"}' \
  $API/projects/shop/missions | jq -r .id)
curl -s -X POST -H "$H" $API/missions/$MID/plan-auto
# ...relisez les tâches de GET $API/missions/$MID, puis :
curl -s -H "$H" -H 'content-type: application/json' -d '{"reason":"ça me va"}' \
  $API/missions/$MID/approve
```

Sous PowerShell, le [guide d'intégration](integration.md) donne les mêmes appels avec `Invoke-RestMethod`.

Le test de bout en bout `tests/e2e/test_mission_e2e.py` mène une mission complète par cette API et la CLI : planification, approbation, vérification, approbation de livraison et livraison.
