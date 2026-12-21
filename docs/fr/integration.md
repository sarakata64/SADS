# Intégrer SADS à vos projets et à vos outils

SADS travaille sur des dépôts Git que vous avez déjà, avec les commandes qu'ils utilisent déjà. Cette page explique comment faire entrer un projet existant, lancer les mêmes contrôles que SADS dans votre CI, et piloter SADS depuis des scripts.

## 1. Faire entrer un dépôt existant

```powershell
sads project scan C:\work\mon-app        # lecture seule : propose .sads/project.yaml
sads project add C:\work\mon-app --accept-proposal --write-config
```

`scan` reconnaît les projets Python, Node, CMake, .NET, Gradle et Android, Maven, Rust et Go. Il propose des gates à partir des commandes qu'ils déclarent déjà (`pytest`, `npm test`, `ctest`, `dotnet test`…). Relisez la proposition avant de l'accepter. `--write-config` l'écrit dans le dépôt, où vous la commitez comme n'importe quel fichier. La [référence de configuration](../configuration.md#what-a-gate-can-be) explique ce qu'une gate peut être.

## 2. Lancer vous-même les contrôles de SADS

Avant de confier un projet aux agents, vérifiez que ses gates passent :

```powershell
cd C:\work\mon-app
sads project check
```

La commande lance le détecteur de secrets intégré sur les changements commités, puis chaque gate obligatoire de `.sads/project.yaml`, dans l'ordre où elles sont déclarées, exactement comme SADS le fait pour une tâche. Code de sortie : 0 si tout passe, 1 si une gate échoue (la fin de son journal s'affiche), 2 si la configuration est incorrecte. `--gate NOM` ne lance que certaines gates. Aucune base SADS n'est nécessaire : la commande marche aussi sur une machine où SADS est seulement installé.

## 3. Le même contrat en CI

Lancez `sads project check` dans votre pipeline : les changements faits par des personnes respectent alors le même contrat que ceux des agents.

GitHub Actions, dans `.github/workflows/sads-check.yml` :

```yaml
name: SADS gates
on: [push, pull_request]
jobs:
  check:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
        with:
          fetch-depth: 0          # le détecteur de secrets compare avec le début de la branche
      - uses: astral-sh/setup-uv@v5
      - run: uv tool install git+https://github.com/sarakata64/SADS.git
      # Installez ici ce dont vos gates ont besoin (compilateur, Node...).
      - run: sads project check .
```

GitLab CI, dans `.gitlab-ci.yml` :

```yaml
sads-check:
  image: python:3.12
  variables:
    GIT_DEPTH: "0"
  script:
    - pip install uv
    - uv tool install git+https://github.com/sarakata64/SADS.git
    - export PATH="$HOME/.local/bin:$PATH"
    - sads project check .
```

Les gates qui utilisent des secrets les lisent dans des variables d'environnement (`env` dans la gate). Fournissez-les par les réglages de secrets de votre CI, jamais dans le YAML.

## 4. Piloter SADS depuis des scripts

Tout ce que fait le tableau de bord passe par l'API HTTP locale, décrite dans [API](../api.md) et dans `docs/api/openapi.json`. Chaque appel prend le jeton affiché par `sads token show` :

```powershell
$token = sads token show
$h = @{ Authorization = "Bearer $token" }
$m = Invoke-RestMethod -Method Post -Headers $h -ContentType "application/json" `
  -Uri http://127.0.0.1:8765/api/v1/projects/mon-app/missions `
  -Body (@{ goal = "Ajouter l'export CSV à la page des rapports" } | ConvertTo-Json)
Invoke-RestMethod -Method Post -Headers $h -Uri "http://127.0.0.1:8765/api/v1/missions/$($m.id)/plan-auto"
```

L'API n'écoute que sur 127.0.0.1. Le jeton donne le contrôle complet de SADS : gardez-le hors des scripts que vous partagez et hors des journaux.

Le WebSocket `/api/v1/ws` diffuse chaque événement au moment où il se produit (changements d'état des tâches, exécutions, approbations, pauses de fournisseur), pour un script qui doit y réagir.

## 5. Où se trouve quoi

| Quoi | Où |
|---|---|
| Le contrat d'un projet (gates, zones d'écriture, consignes) | `.sads/project.yaml` dans le projet, versionné avec lui |
| Ce que les agents ont appris sur un projet | `.sads/knowledge/*.md` dans le projet |
| Fournisseurs, clés, budgets | `SADS_HOME/config/providers.yaml`, clés sous forme de références `secret://` ou `env://` |
| Exécutions, journaux, base de données | `SADS_HOME`, jamais dans vos dépôts |

SADS ne pousse jamais rien et ne fusionne jamais dans votre branche principale de lui-même : la livraison attend toujours votre approbation.
