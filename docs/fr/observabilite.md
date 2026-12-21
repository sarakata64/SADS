# Graphiques, Prometheus et Grafana

SADS donne ses chiffres de deux façons :

- **La page Graphiques du tableau de bord**, sans rien installer : l'activité sur la période de votre choix, à la manière de Grafana.
- **Un point d'accès Prometheus**, pour Prometheus et Grafana : un long historique, vos propres tableaux de bord, des alertes, et SADS à côté de vos autres services.

Les deux lisent les mêmes faits enregistrés (exécutions, résultats des gates, tâches, événements). Aucun des deux ne stocke quoi que ce soit en double dans SADS. La liste complète des métriques est dans la [version anglaise](../observability.md).

## 1. La page Graphiques

Ouvrez **Graphiques** dans le menu du tableau de bord.

| Quoi | Comment |
|---|---|
| Période | **1 h**, **6 h**, **24 h**, **7 jours**, **30 jours**, ou des dates exactes dans **Du** / **au** |
| Zoomer | Glissez sur n'importe quel graphique. **Retour** revient à la période précédente ; un double-clic ou **Dézoomer** la double |
| Valeurs à un instant | Survolez un graphique : tous les panneaux montrent le même instant, celui sous la souris liste les valeurs |
| Une seule série | Cliquez sur sa légende ; recliquez pour tout revoir. La légende donne aussi le total (ou la moyenne, ou le maximum) sur la période |
| Les chiffres | **Tableau** sur un panneau montre les mêmes valeurs sous forme de tableau |
| Regroupement | **Regrouper par** résultat, rôle, fournisseur, modèle ou projet (exécutions et coût) |
| Un seul projet | **Projet** |
| Actualisation | Toutes les 10, 30 ou 60 s. Une période prédéfinie avance avec l'horloge ; une période zoomée reste fixe |

Panneaux :

- exécutions lancées ;
- agents au travail : le plus grand nombre d'exécutions en cours au même instant dans chaque intervalle ;
- durée des exécutions : moyenne et 95e centile des exécutions terminées ;
- coût ;
- jetons ;
- résultats des gates ;
- tâches terminées : finies, en échec, ou en attente d'une personne.

Les totaux de la période sont affichés au-dessus.

Chaque point couvre un intervalle : 1 minute pour une heure, 15 minutes pour une journée, 3 heures pour une semaine, 12 heures pour un mois.

## 2. Prometheus et Grafana

`GET /api/v1/metrics/prometheus` renvoie le format texte de Prometheus. Comme toutes les routes, elle exige le jeton de l'API. Prometheus le lit dans un fichier (`authorization: credentials_file`) : le jeton n'est jamais écrit dans une configuration.

Les étiquettes ne contiennent que des noms : projet, rôle, fournisseur, modèle, gate, état. Jamais d'objectif, de titre, de chemin, de texte d'erreur ni de secret.

### Démarrer Prometheus et Grafana (Docker)

Sous Windows, avec SADS démarré par `sads up` :

```powershell
$env:SADS_TOKEN_FILE = "$env:LOCALAPPDATA\SADS\config\api_token"
docker compose -f docker/observability/compose.yaml up -d
```

Ouvrez <http://127.0.0.1:3000> : le tableau de bord SADS est la page d'accueil. Prometheus est sur <http://127.0.0.1:9090>.

- Prometheus lit SADS toutes les 30 s et garde 90 jours d'historique.
- Grafana a déjà la source de données et le tableau de bord **SADS**, avec des filtres **Project** et **Provider**.
- Les deux ne sont publiés que sur 127.0.0.1.

Tout le monde peut consulter Grafana depuis cette machine, en lecture seule. Pour modifier, connectez-vous en `admin` (mot de passe `admin`, que Grafana demande de changer à la première connexion).

Arrêt : `docker compose -f docker/observability/compose.yaml down` (ajoutez `-v` pour effacer l'historique).

Autres cas :

- SADS sur un autre port ;
- SADS lui-même dans Docker ;
- Linux ;
- installation sans Docker.

Ces cas sont décrits dans la [version anglaise](../observability.md#start-prometheus-and-grafana-docker).

### Alertes

`docker/observability/alerts.yml` définit six règles, visibles sur <http://127.0.0.1:9090/alerts> :

| Alerte | Se déclenche quand |
|---|---|
| `SadsUnreachable` | SADS est injoignable |
| `SadsSchedulerDown` | Des tâches sont prêtes, mais aucun planificateur ne tourne |
| `SadsProviderPaused` | Un fournisseur est en pause depuis 15 minutes |
| `SadsBudgetReached` | Le budget journalier est atteint |
| `SadsTasksNeedAPerson` | Des tâches ou des approbations attendent une personne depuis 30 minutes |
| `SadsWebhookFailing` | Un webhook échoue |

Pour recevoir les alertes ailleurs, branchez un Alertmanager ou les alertes de Grafana. Pour simplement prévenir l'équipe dans son chat, les webhooks de SADS suffisent ([guide d'utilisation](guide-utilisateur.md)).
