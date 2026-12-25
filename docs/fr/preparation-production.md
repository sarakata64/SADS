# Évaluation de la préparation à la production : SADS 0.1.0

*Version anglaise : [Production-readiness assessment](../readiness.md).*

Date : 2026-12-20

Ce document dit ce que l'on peut confier à SADS aujourd'hui, sur quelles preuves, et ce qui manque. « Vérifié » signifie qu'un test du dépôt l'exerce ; les rapports de phase contiennent les sorties réelles.

## Verdict

**Prêt pour :**
- un développeur seul ;
- SADS sur sa propre machine (Windows 11 ou Linux) ou dans son image Docker ;
- ses propres dépôts ;
- le suivi des missions depuis le tableau de bord et l'approbation des livraisons.

Les missions vont jusqu'au bout :
- avec un modèle scripté, par toutes les interfaces et à travers un arrêt brutal ;
- avec la vraie CLI Claude Code.

**Pas prêt pour :**
- plusieurs utilisateurs sur une même installation ;
- une exposition sur un réseau sans proxy inverse ;
- un fonctionnement entièrement sans surveillance sur du code ou des modèles auxquels vous ne faites pas confiance, sauf si les gates et SADS lui-même tournent dans des conteneurs.

## Par domaine

| Domaine | État | Preuves | Manques |
|---|---|---|---|
| Moteur de tâches (machine à états, graphe de dépendances, baux, priorités, parallélisme) | Vérifié | Tests exhaustifs des transitions ; détection des cycles ; tests du planificateur (phases 2 et 3) | — |
| Reprise après plantage | Vérifié | Arrêt brutal d'un vrai processus planificateur en pleine tâche. Le suivant reprend la tâche et l'agent reprend sa conversation (phase 9 de bout en bout ; phases 3 et 5) | — |
| Isolation par worktree et tâches parallèles | Vérifié | Agents en parallèle sur de vrais dépôts, résolution de conflits, nouvelles tentatives sur les verrous Windows (phase 5) ; chevauchement mesuré de bout en bout (phase 9) | — |
| Gates de qualité | Vérifié | Gates sur l'hôte et dans Docker ; une gate sautée n'est jamais comptée comme réussie ; journaux hachés. Les fichiers produits par les gates ne peuvent pas fuir dans la revue ni dans les commits (correctif de la phase 9) | Les gates Docker sont sans réseau par défaut depuis la 0.1.0 : un projet dont les gates Docker téléchargent des dépendances doit indiquer `network: true` |
| Revue indépendante | Vérifié | Un modèle différent est préféré et contrôlé ; une revue qui modifie des fichiers est écartée ; les remarques bloquantes font échouer la tentative (phase 6 ; en réel en phase 9) | La qualité de la revue dépend du modèle |
| Livraison et approbations | Vérifié | La livraison exige des gates réussies sur le commit d'intégration exact et une approbation humaine qui le nomme ; elle est refusée si quoi que ce soit a bougé (phases 6 et 9) | SADS ne pousse jamais ; le push reste manuel |
| Application de la politique | Vérifié | Tests par outil ; le vrai hook sous un double et sous le vrai Claude Code (en réel) ; l'exécuteur `sads_agent` | Un filtre, pas un bac à sable : voir [Sécurité](securite.md) |
| Secrets | Vérifié | Configuration par références uniquement, trousseau du système, masquage dans les journaux des gates, scanner intégré dans les gates | Le jeton de l'API est un fichier, pas une entrée du trousseau (voulu, pour l'usage sans interface) |
| Audit | Vérifié | Chaîne de hachage avec détection des falsifications (phase 6) ; intacte après une restauration et après des sauvegardes simultanées (phase 10) | — |
| Fournisseurs | Vérifié en partie | Tests de contrat des adaptateurs compatibles OpenAI, Anthropic et Gemini, et des CLI. En réel : Claude Code (phases 4 et 9). La boucle d'agent intégrée fonctionne en vrai HTTP contre un serveur compatible OpenAI scripté (phase 9) | Seul Claude Code a été vérifié en réel sur cette machine. Lancez `sads provider test` pour chaque autre fournisseur. Les « thought signatures » de Gemini dans les échanges à plusieurs tours avec outils ne sont pas gérées |
| Connaissances | Vérifié | FTS5 limité par portée, avec des tests de fuite entre projets (recherche, API, prompts, tentatives d'injection) (phase 8) | Recherche par mots-clés seulement, sans embeddings |
| Surveillance | Vérifié | Métriques, signaux de vie, services dans `/health` (phase 8). Page Graphiques, point d'accès Prometheus, tableau de bord Grafana et règles d'alerte (phase 14). Les alertes atteignent les webhooks par l'Alertmanager ; un test démarre et contrôle toute la pile Docker (phase 15) | La pile d'observabilité n'a été testée que sous Windows avec Docker Desktop |
| Tableau de bord | Vérifié | 29 scénarios Playwright sur la vraie API (phases 7 à 15) | Testé sur Chromium seulement |
| API | Vérifié | Jeton sur chaque point d'accès, authentification WebSocket dans le flux, CSP stricte ; document OpenAPI contrôlé par rapport au code (phase 10) | HTTP simple ; pas de limitation du débit ; un seul jeton, tous les droits |
| Installation | Vérifié | `install.ps1` sur une copie propre de l'arborescence, avec des outils uv et un `SADS_HOME` isolés, deux fois (la mise à jour sur place garde le jeton). `install.sh` dans un conteneur `python:3.12-slim` neuf. Refus quand uv manque (phase 10) | macOS non testé. Les scripts n'installent jamais les prérequis |
| Image Docker | Vérifié | Construite depuis l'arborescence ; tourne sans root ; init, serve, tableau de bord, enregistrement d'un projet, création d'une mission, healthcheck et sauvegarde dans le conteneur (phase 10) | Ni Claude Code ni autre CLI d'agent dans l'image. Les dépôts montés depuis Windows demandent `safe.directory` |
| Sauvegarde et restauration | Vérifié | Aller-retour vers un autre dossier avec réécriture des chemins ; instantanés cohérents pendant des écritures. Refus : falsification, zip-slip, schéma plus récent, planificateur en marche, base ouverte, données existantes sans `--force` (phase 10) | Seulement la base SQLite intégrée. Les secrets du trousseau ne sont pas sauvegardés |
| Licence | MIT | `LICENSE`, déclarée dans `pyproject.toml` | — |
| Documentation | Faite | Installation, guide d'utilisation, API, sécurité, exploitation, architecture, rapports de phase ; référence en anglais et en français | — |

## Résultats mesurés

| Vérification | Résultat |
|---|---|
| Suite de tests par défaut | Voir le [rapport de la phase 10](../phase-reports/phase-10.md) : tests unitaires, d'intégration et de bout en bout, avec une couverture des lignes de `sads` au-dessus de 90 % |
| Mission de bout en bout (modèle scripté, vrais processus, arrêt brutal et reprise) | Environ 70 s, réussie |
| Mission réelle (Claude Code : haiku code et planifie, sonnet relit) | Réussie ; 0,04 $ pour la planification, deux tâches et deux revues |
| Contrôles statiques | `ruff` et `mypy --strict` propres |

## Risques connus et parades conseillées

1. **Le code écrit par les agents s'exécute sur l'hôte** quand les gates ou les commandes autorisées lancent des tests.
   - Parade : des gates Docker, ou SADS dans son conteneur, pour le travail non fiable.
2. **Le comportement des fournisseurs change** (options des CLI, changements d'API, qualité des modèles).
   - Parade : `sads provider test` après chaque mise à jour, et les tests réels (`uv run pytest -m live`).
3. **SQLite sous un fort parallélisme.**
   - Le parallélisme par défaut est de 2, et les baux plus `BEGIN IMMEDIATE` gardent les écritures cohérentes.
   - Beaucoup de planificateurs ou un parallélisme élevé augmentent la contention. Une base de données serveur n'est pas encore prise en charge.
4. **Modèle de sécurité à un seul utilisateur.**
   - Quiconque a le jeton, ou le compte du système, a le contrôle complet.
   - Gardez l'API sur l'adresse locale, protégez le compte, et changez le jeton s'il a pu fuir.
5. **Coûts.**
   - Chaque fournisseur a un budget journalier (`daily_budget_usd`), et le routeur n'utilise plus un fournisseur qui l'a atteint.
   - Fixez les budgets avant de lancer de longues missions.

## Avant de vous en servir pour du vrai travail

- [ ] Lancez `sads provider test` pour chaque fournisseur déclaré.
- [ ] Relisez les gates de chaque projet : ce sont le contrat d'acceptation.
- [ ] Indiquez `classification`, et `allowed_providers` là où il le faut.
- [ ] Utilisez des gates Docker pour les projets aux dépendances ou aux sorties de modèle non fiables.
- [ ] Planifiez `sads backup create` et copiez les sauvegardes hors de la machine.
- [ ] Lancez `sads audit verify` régulièrement.
