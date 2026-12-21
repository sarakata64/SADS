# Worked example: a C++ desktop application, step by step

This page builds a second project with SADS: a **stock-management desktop application for Windows**, written in C++. It assumes SADS is already installed, a provider is declared and tested, and you know the basics from the [website example](configuration-example.md). Here, only what differs for a compiled desktop program is explained.

The application is for a small shop. It manages items (reference, name, category, quantity, alert threshold, unit price), stock entries and exits with their history, low-stock alerts, the total stock value and an inventory export.

Commands are for **Windows PowerShell**. The example uses `C:\work\gestion-stock-cpp`; use any folder you like. Version française : [Tutoriel : une application desktop en C++](fr/tutoriel-app-stock-cpp.md).

| Step | What you configure | File or command |
|---|---|---|
| [1](#1-choose-the-technology) | The technology | — |
| [2](#2-check-the-c-tools) | The compiler and build tools | `cmake`, Visual Studio |
| [3](#3-create-the-project-from-the-cpp-cmake-template) | The project and its gates | `sads project init --template cpp-cmake` |
| [4](#4-describe-the-architecture-to-the-agents) | The architecture the agents follow | `.sads/project.yaml` → `instructions` |
| [5](#5-create-the-mission-and-review-the-plan) | The work to do | Mission, plan |
| [6](#6-follow-the-work-and-the-budget) | — | Dashboard |
| [7](#7-try-the-application-before-delivering-it) | — | `git worktree`, the executable |
| [8](#8-deliver) | — | Approval, delivery |

---

## 1. Choose the technology

A desktop program needs a user-interface toolkit, and the gates need a compiler. This example uses only what a Windows PC with Visual Studio already has:

| Part | Choice | Why |
|---|---|---|
| Language | C++17 | Supported by every current compiler |
| Interface | The native Windows API (Win32: windows, list views, dialog boxes) | Nothing to download or install. Qt or wxWidgets would be more comfortable, but they are large installs |
| Data | One CSV file in `%APPDATA%\GestionStock\` | Readable in a spreadsheet, nothing to install, easy to test |
| Build | CMake, with the Visual Studio compiler (MSVC) | CMake finds Visual Studio by itself |
| Tests | A small test runner included in the project, run by `ctest` | No test framework to download |

The important design rule: **the logic and the interface are separate.**
- The logic (items, movements, alerts, CSV) is standard C++, never includes `windows.h`, and is fully tested.
- The interface only calls the logic. It cannot be tested automatically, so it stays thin. Its only automatic check is that it compiles without a warning.

## 2. Check the C++ tools

The gates run on your machine, so the tools must be there before the agents start:

```powershell
cmake --version                       # 3.20 or newer (ctest --test-dir needs it)
& "${env:ProgramFiles(x86)}\Microsoft Visual Studio\Installer\vswhere.exe" -property displayName
```

The second command must list a Visual Studio (Community is enough) with the **Desktop development with C++** workload. Without it, CMake finds no compiler and the `configure` gate fails. You do not need a "Developer PowerShell": the Visual Studio generator of CMake locates the compiler itself.

## 3. Create the project from the `cpp-cmake` template

```powershell
sads project templates
sads project init C:\work\gestion-stock-cpp --template cpp-cmake --name gestion-stock-cpp --description "Application desktop Windows de gestion de stock pour une petite boutique : articles, quantités, entrées et sorties, alertes de stock bas. Interface en français, simple et claire."
```

The description is in French because the agents also read it: it sets the language of the application. The command creates the folder and a Git repository, writes the files below, commits them and registers the project:

| File | Role |
|---|---|
| `CMakeLists.txt` | C++17; **compiler warnings are errors** (`/W4 /WX` with MSVC, `-Wall -Wextra -Wpedantic -Werror` elsewhere); a core library, the program, the test program |
| `include/gestion_stock_cpp/core.hpp`, `src/core.cpp` | The core library, where the logic goes |
| `src/main.cpp` | A starting console program; the interface task replaces it |
| `tests/test_main.cpp` | The test runner: `TEST(name) { CHECK(expression); }`. It prints one line per test and exits with 1 when a check fails |
| `.sads/project.yaml` | The project's SADS configuration, with its three gates |
| `.gitignore`, `README.md` | The build folder stays out of Git; how to build |

The gates in `.sads/project.yaml`:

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

| Gate | It checks | Note |
|---|---|---|
| `configure` | CMake can read the project and finds a compiler | |
| `build` | Everything compiles **without a single warning** | Warnings as errors make this gate the project's linter too |
| `test` | Every test passes | `-C Debug` is required: the Visual Studio generator builds several configurations, and `ctest` refuses to run without being told which one |

SADS runs the gates in the order they are declared, so keep `configure` first, then `build`, then `test`: each one uses the previous one's `build` folder.

Run the gates yourself once, before any agent does:

```powershell
cd C:\work\gestion-stock-cpp
cmake -S . -B build
cmake --build build --config Debug
ctest --test-dir build -C Debug --output-on-failure    # expected: 100% tests passed
```

The first configuration takes a little while (CMake inspects the compiler). Then break a test on purpose, for example change `CHECK(... == 0)` into `CHECK(... == 1)` in `tests/test_main.cpp`, and check that `ctest` fails. Undo it with `git checkout -- tests`.

> **An existing C++ project.** `sads project scan <path>` detects `CMakeLists.txt` and proposes the same kind of gates, in a `build-sads` folder: configure, build with `--config Debug`, and `ctest -C Debug`. Review the proposal, then register it with `sads project add <path> --accept-proposal`, or with `--config file.yaml` after editing it.

## 4. Describe the architecture to the agents

The template's `instructions` say how to build and test. For this application, add the architecture rules at the end of the `instructions` block of `.sads/project.yaml`. Every agent of the project receives them in its prompt:

```yaml
instructions: |
  ...                                 # the template's lines stay as they are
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

Each rule prevents a known problem:

| Rule | Without it |
|---|---|
| No `windows.h` in the logic | The rules end up in window code, where no test reaches them |
| Rules listed explicitly (never negative, unique references) | The agent decides them alone, and the tests check whatever it decided |
| Interface only under `if(WIN32)` | The core no longer builds on Linux |
| Unicode with UTF-8 at the boundaries | Accented French text is garbled in the window or in the file |
| Atomic write | A crash while saving leaves a half-written, unreadable file |

Commit the change, then reload the project so that SADS applies it:

```powershell
git add .sads/project.yaml
git commit -m "Consignes d'architecture pour les agents"
```

Then click **Reload** on the project's line on the **Projects** page. The **Configuration** button shows the configuration as SADS applies it.

> **Write scopes.** The template sets none: here every task may write anywhere in the repository. To keep the interface agent away from the logic, you could add `write_scopes: {frontend-engineer: ["src/ui/**", "CMakeLists.txt"]}`. This example does not, because the interface task must also add its files to `CMakeLists.txt` and may need small changes elsewhere.

## 5. Create the mission and review the plan

On the **Start** page, choose `gestion-stock-cpp` and describe the result. From the terminal, the same thing:

```powershell
sads mission create gestion-stock-cpp "Créer l'application desktop de gestion de stock. Fonctions : liste des articles (référence, nom, catégorie, quantité, seuil d'alerte, prix unitaire) avec recherche ; ajouter, modifier et supprimer un article ; enregistrer une entrée ou une sortie de stock avec date et motif, et consulter l'historique des mouvements d'un article ; mettre en évidence les articles sous leur seuil d'alerte ; valeur totale du stock ; export CSV de l'inventaire. Les données sont conservées entre deux lancements."
sads mission plan-auto <mission-id>
```

The goal lists the features and the fields, not the steps. The Project Manager proposed this plan:

| # | Task | Role | Depends on |
|---|---|---|---|
| 1 | Business logic: items, movements, alerts, stock value | `backend-engineer` | — |
| 2 | Atomic UTF-8 CSV reading and writing, inventory export | `backend-engineer` | 1 |
| 3 | Native Win32 interface in French (`src/ui/`) | `frontend-engineer` | 2 |
| 4 | Independent review of the whole | `code-reviewer` (analysis) | 3 |

Unlike the website, the tasks run **one after the other**. Every task changes `CMakeLists.txt` to add its source files. Run in parallel, they would conflict on that file, as the pages of the website did on the shared style sheet.

Review the plan on the mission page. **Edit** lets you change it before approving. For example, give the interface to `systems-engineer` instead of `frontend-engineer`, whose skills are oriented towards the web. Then click **Approve plan**, or:

```powershell
sads mission approve <mission-id> --reason "Plan relu"
```

## 6. Follow the work and the budget

Follow the work as for the website: the mission page shows the progress bar, the dependency graph and the agents' activity on a timeline. The Overview shows the agents at work live.

For each task, SADS commits the agent's work, then runs the three gates on that commit in the task's own worktree. A compiler warning or a failing test sends the task back to the agent, with the compiler or test output in its next prompt.

A compiled application with an interface is more work than a few web pages: expect several dollars. When a provider reaches its `daily_budget_usd`, the router stops giving it tasks until midnight UTC. The tasks wait; nothing is lost. To raise the limit, edit `providers.yaml` and restart SADS (Ctrl+C, then `sads up`).

## 7. Try the application before delivering it

For a website, **Preview the result** shows the pages. For a program, you build it and launch it yourself. Do it from the integration branch, in a separate folder, so that your checkout of `main` stays clean (delivery is refused when it has uncommitted changes):

```powershell
cd C:\work\gestion-stock-cpp
git branch --list "sads/integration/*"          # the mission's integration branch
git worktree add ..\stock-essai <integration-branch>
cd ..\stock-essai
cmake -S . -B build
cmake --build build --config Debug
Get-ChildItem build\Debug\*.exe                  # the program and the test program
```

Launch the program (not the `_tests` one), then try every feature:
- add an item;
- record an entry, then an exit larger than the stock: it must be refused;
- check the alert and the total value;
- export the inventory;
- close the program and open it again: the data must still be there.

When you are done, remove the trial folder:

```powershell
cd C:\work\gestion-stock-cpp
git worktree remove ..\stock-essai
```

If something is wrong, do not deliver. Create a new mission for the project that describes the problem, for example « La sortie de stock accepte une quantité supérieure au stock ».

## 8. Deliver

The same as for the website, from the mission page (**Verify integration**, **Request delivery**, then the **Approvals** page) or the terminal:

```powershell
sads mission verify <mission-id>
sads mission deliver <mission-id>
sads approval approve <approval-id> --reason "Application essayée"
sads mission deliver <mission-id>
```

`main` then moves to the approved commit. SADS never pushes: push it yourself if the repository has a remote.

---

## Retiring a project

A project that is no longer needed can be archived: `POST /api/v1/projects/<name>/archive` with your token. The scheduler no longer runs its tasks, and creating a mission for it is refused. **Its name stays taken**: a new project needs another name. SADS never deletes the project's folder; delete it yourself if you want to.

## Troubleshooting

| Symptom | Cause and fix |
|---|---|
| `configure` fails: "No CMAKE_CXX_COMPILER could be found" | The Visual Studio C++ workload is missing. Install **Desktop development with C++** with the Visual Studio Installer |
| `test` fails: "Test not available without configuration" | `ctest` without `-C Debug` on a Visual Studio build. Keep the template's gate as it is |
| `build` fails on a warning, such as `C4244` (conversion, possible loss of data) | This is intended: warnings are errors. The agent receives the compiler output and must fix the code; do not remove `/WX` |
| The first gate run hits its timeout | The first configuration and build are slow. Raise `timeout_s` of the gate in `project.yaml`, commit, reload |
| Accented letters are garbled in the window or in the CSV file | The interface must use wide strings and convert to UTF-8 when reading and writing. Remind the agent with a new mission that quotes the rule of step 4 |
| Tasks wait and nothing starts | `sads doctor`: often the daily budget is reached |

## Command summary

```powershell
cmake --version
sads project init <path> --template cpp-cmake --name <name> --description "..."
cmake -S . -B build; cmake --build build --config Debug; ctest --test-dir build -C Debug
sads mission create <project> "<goal>"
sads mission plan-auto <mission-id>
sads mission approve <mission-id>
git worktree add ..\stock-essai <integration-branch>    # build and try the program there
sads mission verify <mission-id>
sads mission deliver <mission-id>
sads approval approve <approval-id>
sads mission deliver <mission-id>
```
