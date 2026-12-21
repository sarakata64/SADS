# Tutoriel : une application desktop en C++, pas à pas

Ce tutoriel construit un second projet avec SADS : une **application desktop de gestion de stock pour Windows**, écrite en C++. Il suppose que SADS est installé, qu'un fournisseur est déclaré et testé, et que vous connaissez les bases vues dans le [tutoriel du site vitrine](tutoriel-site-vitrine.md). Seul ce qui change pour un programme compilé est expliqué ici.

L'application est destinée à une petite boutique. Elle gère :
- les articles : référence, nom, catégorie, quantité, seuil d'alerte, prix unitaire ;
- les entrées et sorties de stock, avec leur historique ;
- les alertes de stock bas ;
- la valeur totale du stock et l'export de l'inventaire.

Les commandes sont pour **Windows PowerShell**. L'exemple utilise `C:\work\gestion-stock-cpp` : prenez le dossier que vous voulez. English version: [Worked example: a C++ desktop application](../configuration-example-cpp.md).

| Étape | Ce que vous configurez | Fichier ou commande |
|---|---|---|
| [1](#1-choisir-la-technologie) | La technologie | — |
| [2](#2-vérifier-les-outils-c) | Le compilateur et les outils de build | `cmake`, Visual Studio |
| [3](#3-créer-le-projet-avec-le-modèle-cpp-cmake) | Le projet et ses gates | `sads project init --template cpp-cmake` |
| [4](#4-décrire-larchitecture-aux-agents) | L'architecture que suivent les agents | `.sads/project.yaml` → `instructions` |
| [5](#5-créer-la-mission-et-relire-le-plan) | Le travail à faire | Mission, plan |
| [6](#6-suivre-le-travail-et-le-budget) | — | Tableau de bord |
| [7](#7-essayer-lapplication-avant-de-la-livrer) | — | `git worktree`, l'exécutable |
| [8](#8-livrer) | — | Approbation, livraison |

---

## 1. Choisir la technologie

Un programme desktop a besoin d'une bibliothèque d'interface, et les gates ont besoin d'un compilateur. Cet exemple n'utilise que ce qu'un PC Windows avec Visual Studio possède déjà :

| Élément | Choix | Pourquoi |
|---|---|---|
| Langage | C++17 | Pris en charge par tous les compilateurs actuels |
| Interface | L'API Windows native (Win32 : fenêtres, listes, boîtes de dialogue) | Rien à télécharger ni à installer. Qt ou wxWidgets seraient plus confortables, mais ce sont de grosses installations |
| Données | Un fichier CSV dans `%APPDATA%\GestionStock\` | Lisible dans un tableur, rien à installer, facile à tester |
| Build | CMake, avec le compilateur de Visual Studio (MSVC) | CMake trouve Visual Studio tout seul |
| Tests | Un petit lanceur de tests inclus dans le projet, exécuté par `ctest` | Aucun framework de test à télécharger |

La règle de conception importante : **la logique et l'interface sont séparées.**
- La logique (articles, mouvements, alertes, CSV) est en C++ standard. Elle n'inclut jamais `windows.h` et elle est entièrement testée.
- L'interface ne fait qu'appeler la logique. Elle ne peut pas être testée automatiquement, donc elle reste mince. Sa seule vérification automatique, c'est de compiler sans aucun avertissement.

## 2. Vérifier les outils C++

Les gates s'exécutent sur votre machine : les outils doivent être là avant que les agents commencent.

```powershell
cmake --version                       # 3.20 ou plus récent (ctest --test-dir en a besoin)
& "${env:ProgramFiles(x86)}\Microsoft Visual Studio\Installer\vswhere.exe" -property displayName
```

La seconde commande doit afficher un Visual Studio (Community suffit) avec la charge de travail **Développement Desktop en C++**. Sans elle, CMake ne trouve aucun compilateur et la gate `configure` échoue. Pas besoin d'un « Developer PowerShell » : le générateur Visual Studio de CMake trouve le compilateur lui-même.

## 3. Créer le projet avec le modèle `cpp-cmake`

```powershell
sads project templates
sads project init C:\work\gestion-stock-cpp --template cpp-cmake --name gestion-stock-cpp --description "Application desktop Windows de gestion de stock pour une petite boutique : articles, quantités, entrées et sorties, alertes de stock bas. Interface en français, simple et claire."
```

La description est en français parce que les agents la lisent aussi : elle fixe la langue de l'application. La commande crée le dossier et un dépôt Git, écrit les fichiers ci-dessous, les commite et enregistre le projet :

| Fichier | Rôle |
|---|---|
| `CMakeLists.txt` | C++17 ; **les avertissements du compilateur sont des erreurs** (`/W4 /WX` avec MSVC, `-Wall -Wextra -Wpedantic -Werror` ailleurs) ; une bibliothèque, le programme, le programme de tests |
| `include/gestion_stock_cpp/core.hpp`, `src/core.cpp` | La bibliothèque, où va la logique |
| `src/main.cpp` | Un programme console de départ ; la tâche d'interface le remplace |
| `tests/test_main.cpp` | Le lanceur de tests : `TEST(nom) { CHECK(expression); }`. Il affiche une ligne par test et sort avec le code 1 si une vérification échoue |
| `.sads/project.yaml` | La configuration SADS du projet, avec ses trois gates |
| `.gitignore`, `README.md` | Le dossier de build reste hors de Git ; comment compiler |

Les gates de `.sads/project.yaml` :

```yaml
gates:
  configure:
    command: [cmake, -S, ., -B, build]
    timeout_s: 600
  build:
    command: [cmake, --build, build, --config, Debug]
    timeout_s: 1800
  test:
    command: [ctest, --test-dir, build, -C, Debug, --output-on-failure]
    timeout_s: 900
```

| Gate | Ce qu'elle vérifie | Remarque |
|---|---|---|
| `configure` | CMake lit le projet et trouve un compilateur | |
| `build` | Tout compile **sans un seul avertissement** | Les avertissements traités comme des erreurs font aussi de cette gate le linter du projet |
| `test` | Tous les tests passent | `-C Debug` est obligatoire : le générateur Visual Studio produit plusieurs configurations, et `ctest` refuse de s'exécuter si on ne lui dit pas laquelle |

SADS lance les gates dans l'ordre où elles sont déclarées : gardez `configure` en premier, puis `build`, puis `test`, car chacune se sert du dossier `build` de la précédente.

Lancez les gates vous-même une fois, avant tout agent :

```powershell
cd C:\work\gestion-stock-cpp
cmake -S . -B build
cmake --build build --config Debug
ctest --test-dir build -C Debug --output-on-failure    # attendu : 100% tests passed
```

La première configuration prend un moment, car CMake examine le compilateur. Cassez ensuite un test exprès et vérifiez que `ctest` échoue. Par exemple, remplacez `CHECK(... == 0)` par `CHECK(... == 1)` dans `tests/test_main.cpp`. Annulez avec `git checkout -- tests`.

> **Projet C++ existant.** `sads project scan <chemin>` détecte `CMakeLists.txt` et propose le même genre de gates, dans un dossier `build-sads` : configuration, build avec `--config Debug`, et `ctest -C Debug`. Relisez la proposition. Enregistrez ensuite le projet avec `sads project add <chemin> --accept-proposal`, ou avec `--config fichier.yaml` si vous l'avez modifiée.

## 4. Décrire l'architecture aux agents

Les `instructions` du modèle disent comment compiler et tester. Pour cette application, ajoutez les règles d'architecture à la fin du bloc `instructions` de `.sads/project.yaml`. Chaque agent du projet les reçoit dans son prompt :

```yaml
instructions: |
  ...                                 # les lignes du modèle restent telles quelles
  Architecture de l'application (C++17, aucune bibliothèque externe) :
  - Logique métier (articles, mouvements de stock, alertes, lecture et écriture CSV)
    dans include/gestion_stock_cpp/ et src/, en C++ standard uniquement : jamais de
    windows.h ici. Toute règle est dans cette logique et testée dans tests/ :
    stock jamais négatif, quantités entières positives, références uniques.
  - Interface graphique en API Win32 native (fenêtre principale, ListView des common
    controls, boîtes de dialogue) dans src/ui/, compilée seulement sous Windows
    (if(WIN32) dans CMakeLists.txt), exécutable WIN32 en Unicode (wWinMain, chaînes
    larges, conversion UTF-8 aux frontières). L'interface appelle la logique, jamais
    l'inverse, et reste mince : elle ne peut pas être testée automatiquement.
  - Données dans un fichier CSV UTF-8 dans %APPDATA%\GestionStock\, écrit de façon
    atomique (fichier temporaire puis remplacement).
  - Tous les textes de l'interface sont en français.
```

Chaque règle évite un problème connu :

| Règle | Sans elle |
|---|---|
| Pas de `windows.h` dans la logique | Les règles finissent dans le code des fenêtres, où aucun test ne les atteint |
| Règles écrites noir sur blanc (jamais négatif, références uniques) | L'agent les décide seul, et les tests vérifient ce qu'il a décidé |
| Interface seulement sous `if(WIN32)` | La bibliothèque ne compile plus sous Linux |
| Unicode, avec UTF-8 aux frontières | Les accents sont abîmés dans la fenêtre ou dans le fichier |
| Écriture atomique | Un plantage pendant l'enregistrement laisse un fichier à moitié écrit et illisible |

Commitez la modification, puis rechargez le projet pour que SADS l'applique :

```powershell
git add .sads/project.yaml
git commit -m "Consignes d'architecture pour les agents"
```

Cliquez ensuite sur **Recharger** sur la ligne du projet (page **Projets**). Le bouton **Configuration** montre la configuration telle que SADS l'applique.

> **Périmètres d'écriture.** Le modèle n'en définit aucun : ici, chaque tâche peut écrire partout dans le dépôt. Pour tenir l'agent d'interface à l'écart de la logique, vous pourriez ajouter `write_scopes: {frontend-engineer: ["src/ui/**", "CMakeLists.txt"]}`. Cet exemple ne le fait pas, car la tâche d'interface doit aussi ajouter ses fichiers à `CMakeLists.txt` et peut avoir besoin de petites modifications ailleurs.

## 5. Créer la mission et relire le plan

Sur la page **Démarrer**, choisissez `gestion-stock-cpp` et décrivez le résultat. Depuis le terminal, c'est équivalent :

```powershell
sads mission create gestion-stock-cpp "Créer l'application desktop de gestion de stock. Fonctions : liste des articles (référence, nom, catégorie, quantité, seuil d'alerte, prix unitaire) avec recherche ; ajouter, modifier et supprimer un article ; enregistrer une entrée ou une sortie de stock avec date et motif, et consulter l'historique des mouvements d'un article ; mettre en évidence les articles sous leur seuil d'alerte ; valeur totale du stock ; export CSV de l'inventaire. Les données sont conservées entre deux lancements."
sads mission plan-auto <id-mission>
```

L'objectif liste les fonctions et les champs, pas les étapes. Le chef de projet a proposé ce plan :

| # | Tâche | Rôle | Dépend de |
|---|---|---|---|
| 1 | Logique métier : articles, mouvements, alertes, valeur du stock | `backend-engineer` | — |
| 2 | Lecture et écriture CSV UTF-8 atomiques, export de l'inventaire | `backend-engineer` | 1 |
| 3 | Interface Win32 native en français (`src/ui/`) | `frontend-engineer` | 2 |
| 4 | Revue indépendante de l'ensemble | `code-reviewer` (analyse) | 3 |

Contrairement au site, les tâches s'exécutent **l'une après l'autre**. Chaque tâche modifie `CMakeLists.txt` pour y ajouter ses fichiers source. En parallèle, elles entreraient en conflit sur ce fichier, comme les pages du site sur la feuille de style commune.

Relisez le plan sur la page de la mission. **Modifier** permet de le changer avant de l'approuver. Par exemple, vous pouvez confier l'interface à `systems-engineer` plutôt qu'à `frontend-engineer`, dont les skills sont orientés web. Cliquez ensuite sur **Approuver le plan**, ou :

```powershell
sads mission approve <id-mission> --reason "Plan relu"
```

## 6. Suivre le travail et le budget

Suivez le travail comme pour le site. La page de la mission montre la barre d'avancement, le graphe des dépendances et l'activité des agents sur une frise chronologique. La Vue d'ensemble montre les agents au travail en direct.

Pour chaque tâche, SADS commite le travail de l'agent, puis lance les trois gates sur ce commit, dans le worktree propre à la tâche. Un avertissement du compilateur ou un test qui échoue renvoie la tâche à l'agent, avec la sortie du compilateur ou des tests dans son prompt suivant.

Une application compilée avec une interface demande plus de travail que quelques pages web : comptez plusieurs dollars. Quand un fournisseur atteint son `daily_budget_usd`, le routeur ne lui confie plus de tâche jusqu'à minuit UTC. Les tâches attendent, rien n'est perdu. Pour relever la limite, modifiez `providers.yaml` et redémarrez SADS (Ctrl+C, puis `sads up`).

## 7. Essayer l'application avant de la livrer

Pour un site, **Aperçu du résultat** montre les pages. Pour un programme, vous le compilez et le lancez vous-même. Faites-le depuis la branche d'intégration, dans un dossier à part, pour que votre copie de travail de `main` reste propre : la livraison est refusée si elle contient des modifications non commitées.

```powershell
cd C:\work\gestion-stock-cpp
git branch --list "sads/integration/*"          # la branche d'intégration de la mission
git worktree add ..\stock-essai <branche-d-intégration>
cd ..\stock-essai
cmake -S . -B build
cmake --build build --config Debug
Get-ChildItem build\Debug\*.exe                  # le programme et le programme de tests
```

Lancez le programme (pas celui qui finit par `_tests`), puis essayez chaque fonction :
- ajoutez un article ;
- enregistrez une entrée, puis une sortie plus grande que le stock : elle doit être refusée ;
- vérifiez l'alerte et la valeur totale ;
- exportez l'inventaire ;
- fermez et rouvrez le programme : les données doivent être toujours là.

Quand vous avez fini, supprimez le dossier d'essai :

```powershell
cd C:\work\gestion-stock-cpp
git worktree remove ..\stock-essai
```

Si quelque chose ne va pas, ne livrez pas. Créez une nouvelle mission pour le projet qui décrit le problème, par exemple « La sortie de stock accepte une quantité supérieure au stock ».

## 8. Livrer

Comme pour le site, depuis la page de la mission ou le terminal :
1. **Vérifier l'intégration** ;
2. **Demander la livraison** ;
3. approuver la livraison sur la page **Approbations** ;
4. **Demander la livraison** une seconde fois.

```powershell
sads mission verify <id-mission>
sads mission deliver <id-mission>
sads approval approve <id-approbation> --reason "Application essayée"
sads mission deliver <id-mission>
```

`main` avance alors jusqu'au commit approuvé. SADS ne pousse jamais : poussez vous-même si le dépôt a un dépôt distant.

---

## Retirer un projet

Un projet dont vous n'avez plus besoin peut être archivé : `POST /api/v1/projects/<nom>/archive`, avec votre jeton.
- Le planificateur n'exécute plus ses tâches, et la création d'une mission pour lui est refusée.
- **Son nom reste pris** : un nouveau projet doit porter un autre nom.
- SADS ne supprime jamais le dossier du projet. Supprimez-le vous-même si vous le souhaitez.

## Dépannage

| Symptôme | Cause et solution |
|---|---|
| `configure` échoue : « No CMAKE_CXX_COMPILER could be found » | La charge de travail C++ de Visual Studio manque. Installez **Développement Desktop en C++** avec Visual Studio Installer |
| `test` échoue : « Test not available without configuration » | `ctest` sans `-C Debug` sur un build Visual Studio. Gardez la gate du modèle telle quelle |
| `build` échoue sur un avertissement, par exemple `C4244` (conversion, perte possible de données) | C'est voulu : les avertissements sont des erreurs. L'agent reçoit la sortie du compilateur et doit corriger le code. Ne retirez pas `/WX` |
| La première exécution d'une gate dépasse son délai | La première configuration et le premier build sont lents. Augmentez `timeout_s` de la gate dans `project.yaml`, commitez, rechargez |
| Les accents sont abîmés dans la fenêtre ou dans le CSV | L'interface doit utiliser des chaînes larges et convertir en UTF-8 à la lecture et à l'écriture. Rappelez-le à l'agent avec une nouvelle mission qui cite la règle de l'étape 4 |
| Les tâches attendent et rien ne démarre | `sads doctor` : souvent, le budget du jour est atteint |

## Résumé des commandes

```powershell
cmake --version
sads project init <chemin> --template cpp-cmake --name <nom> --description "..."
cmake -S . -B build; cmake --build build --config Debug; ctest --test-dir build -C Debug
sads mission create <projet> "<objectif>"
sads mission plan-auto <id-mission>
sads mission approve <id-mission>
git worktree add ..\stock-essai <branche-d-intégration>    # y compiler et essayer le programme
sads mission verify <id-mission>
sads mission deliver <id-mission>
sads approval approve <id-approbation>
sads mission deliver <id-mission>
```
