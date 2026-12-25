# Configurer les fournisseurs (`providers.yaml`)

*Version anglaise : [Configuring providers](../providers.md).*

`providers.yaml` dit à SADS quels modèles d'IA il peut utiliser, et dans quel ordre de préférence. Les agents ne choisissent jamais un modèle eux-mêmes : c'est le routeur de SADS qui le fait, uniquement parmi ce que ce fichier déclare.

| | |
|---|---|
| Emplacement | `<SADS_HOME>/config/providers.yaml`, soit `%LOCALAPPDATA%\SADS\config\providers.yaml` sous Windows et `~/.local/share/sads/config/providers.yaml` sous Linux |
| Portée | Cette machine seulement. Ne le commitez jamais dans un dépôt |
| Point de départ | `sads provider init-claude` écrit une entrée Claude Code ; la page **Fournisseurs** du tableau de bord en ajoute d'autres ; `configs/providers.example.yaml` montre tous les types de fournisseurs |
| Vérification | `sads provider list`, puis `sads provider test <fournisseur> --model <modèle>` |

**Quand les changements s'appliquent.** Dès la tâche suivante, sans rien redémarrer : l'API et les commandes ponctuelles lisent le fichier à chaque usage, et le planificateur (`sads run`) le relit quand il change. Si le nouveau fichier n'est pas valide, le planificateur garde le dernier valide et `sads provider list` dit ce qui ne va pas.

**Depuis le tableau de bord.** La page **Fournisseurs** modifie ce fichier pour vous : l'activation, le budget, l'adresse, la commande, le délai, la localisation des données et la clé d'un fournisseur ; ses modèles (capacités, rang, limites, prix) ; les nouveaux fournisseurs ; et la section `routing`. Une clé saisie là va dans le trousseau du système sous `secret://provider-<id>`, jamais dans le fichier. L'ancien fichier est gardé en `providers.yaml.bak` ; les commentaires ne sont pas conservés. `headers`, `command_template`, `extra_args`, `inherit_env`, `max_tokens_param`, `max_retries` et `role_overrides` se modifient dans le fichier.

## Un exemple commenté

Cette configuration fait écrire le code par Claude Code avec `sonnet` et le fait relire par `haiku`, avec un plafond de 3 $ par jour :

```yaml
providers:
  claude:                          # identifiant du fournisseur, utilisé dans project.yaml (allowed_providers)
    type: claude_code              # comment SADS parle au modèle
    description: CLI Claude Code installée sur cette machine
    command: claude                # programme à lancer (dans le PATH, ou un chemin complet)
    daily_budget_usd: 3.0          # ce fournisseur n'est plus choisi une fois 3 $ dépensés aujourd'hui
    models:
      sonnet:                      # transmis tel quel à `claude --model`
        capabilities: [long_context]
        rank: 10                   # plus bas = préféré : sonnet écrit le code
      haiku:
        rank: 20                   # second choix : relit le travail de sonnet
      # opus:                      # en commentaire = jamais utilisé
      #   capabilities: [long_context]
      #   rank: 5
```

Avec ce fichier, une mission sur un projet qui autorise `claude` est répartie ainsi :

| Qui | Modèle | Pourquoi |
|---|---|---|
| Planification (`project-manager`) | sonnet | Meilleur rang ; il a `structured_output`, qu'exige le rôle |
| Code (`frontend-engineer`, `backend-engineer`, …) | sonnet | Meilleur rang |
| Revue (`code-reviewer`) | haiku | Le relecteur prend le premier modèle admissible qui n'a pas écrit le code |

Si vous inversez les rangs, haiku écrit (moins cher, moins fort) et sonnet relit. Un modèle absent de `models` n'est jamais utilisé.

## Champs d'un fournisseur

| Champ | Défaut | Rôle |
|---|---|---|
| `type` | obligatoire | `claude_code`, `openai_compat`, `anthropic`, `gemini` ou `external_cli` (voir plus bas) |
| `enabled` | `true` | `false` garde l'entrée mais ne l'utilise jamais |
| `description` | `""` | Texte libre affiché sur la page Fournisseurs du tableau de bord |
| `data_location` | `cloud` | Où va votre code : `cloud` (un tiers), `self_hosted` (une infrastructure que vous contrôlez), `local` (cette machine). Voir la [classification des données](#localisation-des-données-et-classification-des-projets) |
| `command` | — | Programme pour `claude_code` |
| `command_template` | — | argv pour `external_cli` ; doit contenir `{prompt}` ou `{prompt_file}` |
| `extra_args` | `[]` | Arguments ajoutés à la ligne de commande de la CLI |
| `base_url` | — | Adresse de l'API ; obligatoire pour `openai_compat` (par exemple `http://127.0.0.1:11434/v1` pour Ollama) |
| `api_key` | aucune | Une **référence**, jamais la clé : `env://VARIABLE` (variable d'environnement) ou `secret://nom` (trousseau du système, enregistré avec `sads secret set nom`). Une clé écrite en clair est refusée au chargement du fichier |
| `headers` | `{}` | En-têtes HTTP supplémentaires (sans secret) |
| `inherit_env` | `[]` | Variables d'environnement transmises au processus de l'agent (pour les CLI qui ont besoin de leur propre clé) |
| `max_tokens_param` | `max_tokens` | Mettez `max_completion_tokens` pour les API qui l'exigent (modèles OpenAI récents) |
| `timeout_s` | `600` | Limite d'une requête au modèle (5 à 86400 s) |
| `max_retries` | `2` | Nouvelles tentatives d'une requête après une erreur passagère |
| `daily_budget_usd` | aucun | Plafond de dépense journalier de ce fournisseur (voir [Budgets](#budgets)) |
| `models` | obligatoire | Au moins un modèle (voir plus bas) |

L'identifiant du fournisseur (`claude` ci-dessus) s'écrit en minuscules, chiffres, `-` ou `_`.

### Types de fournisseurs

| Type | Ce que c'est | Qui exécute les actions de l'agent |
|---|---|---|
| `claude_code` | La CLI `claude` installée sur la machine | Claude Code, avec le hook PreToolUse de SADS qui vérifie chaque action. Jamais lancée avec `bypassPermissions` |
| `openai_compat` | N'importe quelle API compatible OpenAI : OpenAI, passerelles Azure, Ollama, LM Studio, vLLM, serveur llama.cpp, OpenRouter, Mistral, Groq… | SADS lui-même (boucle `sads_agent`) : le modèle propose, SADS vérifie et exécute |
| `anthropic` | L'API Messages d'Anthropic | SADS lui-même |
| `gemini` | L'API Google Gemini | SADS lui-même |
| `external_cli` | Une autre CLI d'agent de code (par exemple aider) | La CLI. Le contrôle est réduit : SADS ne peut vérifier les chemins modifiés qu'après l'exécution |

Pour les trois types d'API, un modèle ne peut agir comme agent que s'il déclare `tool_use`. Sans cela, il ne sert qu'aux rôles qui se contentent de répondre, jamais aux rôles qui écrivent.

## Champs d'un modèle

| Champ | Défaut | Rôle |
|---|---|---|
| `rank` | `100` | Préférence : **plus bas = préféré**. Seul l'ordre compte (10 avant 20) |
| `capabilities` | `[]` | Ce que le modèle sait faire (liste ci-dessous). Le routeur écarte un modèle à qui il manque une capacité exigée par le rôle |
| `context_window` | aucune | Taille du contexte en jetons (informatif) |
| `max_output_tokens` | `8192` | Limite de sortie par requête (types d'API) |
| `pricing` | aucun | `{input_per_mtok, output_per_mtok}` en dollars par million de jetons : sert à estimer les coûts et à la stratégie `cost` |

### Capacités

`edit_files`, `run_shell`, `tool_use`, `web_access`, `long_context`, `vision`, `structured_output`, `resumable_session`, `subagents`.

Vous déclarez ce que le modèle sait faire ; le runtime ajoute ce qu'il fournit :

- **`claude_code`** ajoute `edit_files`, `run_shell`, `tool_use`, `structured_output`, `resumable_session`, `subagents` et `web_access`. C'est pourquoi `sads provider list` montre plus de capacités que le fichier n'en déclare.
- **`external_cli`** ajoute `edit_files` et `run_shell`.
- **Un modèle d'un type d'API qui déclare `tool_use`** reçoit `edit_files`, `run_shell` et `resumable_session` de la boucle d'agent de SADS.

Les rôles indiquent ce dont ils ont besoin dans leur définition (`agents/<rôle>.md`, `required_capabilities`). Par exemple :

- `project-manager` et `code-reviewer` exigent `structured_output`, car ils doivent répondre en JSON ;
- un rôle qui écrit exige un runtime d'agent.

## Comment SADS choisit un modèle

Pour chaque session d'agent, le routeur suit ces étapes :

1. **Il liste tous les modèles de tous les fournisseurs, puis écarte ceux qui :**
   - appartiennent à un fournisseur désactivé ;
   - appartiennent à un fournisseur absent des `allowed_providers` du projet ;
   - appartiennent à un fournisseur que la classification du projet n'autorise pas ;
   - appartiennent à un fournisseur qui a atteint son budget du jour ;
   - appartiennent à un fournisseur en pause (crédit épuisé, limite d'usage, erreurs de débit répétées) ;
   - n'ont pas une capacité exigée par le rôle ;
   - ne peuvent pas agir comme agent alors que le rôle le doit ;
   - n'ont pas réussi `sads provider test`, quand `require_verified` est activé.
2. **Il ordonne les autres :**
   - d'abord selon vos `routing.preferences` ;
   - puis selon la stratégie (par défaut `quality` : le `rank`, puis local avant auto-hébergé avant cloud).
3. **Il applique `routing.role_overrides`**, qui attache un rôle à un fournisseur ou un modèle quand celui-ci est admissible.
4. **Il lance le premier candidat.**
   - Un **relecteur** prend le premier candidat qui n'a pas écrit le code, et ne se rabat sur le même modèle que si rien d'autre n'est admissible ; la revue est alors marquée non indépendante.
   - Une **tâche interrompue** reprend sur le modèle qu'elle utilisait, s'il est toujours admissible.

`sads task show <id>` et le tableau de bord indiquent quel fournisseur et quel modèle chaque exécution a utilisés. Quand aucun modèle n'est admissible, l'erreur de la tâche liste chaque modèle et la raison de son rejet.

### La section `routing` (facultative)

Elle se règle aussi sur la page Fournisseurs (**Comment SADS choisit un modèle**), sauf `role_overrides`.

```yaml
routing:
  strategy: quality          # quality | cost | local-first
  preferences: []            # ex. [claude/sonnet, ollama] : ceux-ci passent d'abord, dans cet ordre
  role_overrides: {}         # ex. {code-reviewer: claude/haiku, documentation-agent: ollama}
  require_verified: false    # true : seulement les modèles qui ont réussi 'sads provider test'
```

| Stratégie | Ordre |
|---|---|
| `quality` | `rank`, puis local → auto-hébergé → cloud |
| `cost` | Le moins cher selon `pricing` (les modèles sans prix passent en dernier), puis `rank` |
| `local-first` | local → auto-hébergé → cloud, puis `rank` |

## Budgets

`daily_budget_usd` plafonne ce qu'un fournisseur peut dépenser par jour (UTC). Avant chaque session d'agent, SADS additionne les coûts estimés des exécutions du jour de ce fournisseur. Une fois le plafond atteint, le fournisseur n'est plus choisi.

- La vérification a lieu **avant** le début d'une session : une session déjà en cours peut dépasser légèrement le plafond.
- Si aucun autre fournisseur n'est admissible, les tâches suivantes attendent le lendemain (UTC) sans consommer de tentative, et un événement `budget.reached` est enregistré une fois par fournisseur et par jour. Pour reprendre plus tôt, augmentez le plafond sur la page Fournisseurs ou avec `sads provider set <id> --budget N` : les tâches en attente le voient à leur prochain essai. Une tâche déjà en `needs_human` repart avec `sads task requeue <id>`.
- **D'où viennent les coûts.** Avec `claude_code`, ce sont les estimations de la CLI elle-même ; avec un abonnement Claude, ce n'est pas une facture. Avec les types d'API, les coûts viennent de `pricing` ; sans `pricing`, ils comptent pour zéro et le plafond ne se déclenche jamais.

La page Coûts montre la dépense par fournisseur, modèle, projet et mission.

## Localisation des données et classification des projets

Chaque projet a une `classification` dans son `.sads/project.yaml`. Elle limite les `data_location` qui peuvent recevoir son code :

| Classification du projet | Fournisseurs autorisés |
|---|---|
| `public`, `internal` | tous |
| `confidential` | `self_hosted` ou `local` |
| `local-only` | `local` seulement |

`allowed_providers: [claude]` dans un projet le restreint davantage, aux identifiants de fournisseurs listés.

## Exemples

**Un modèle local avec Ollama** (gratuit, hors ligne). Téléchargez d'abord le modèle (`ollama pull qwen2.5-coder:7b`). Depuis le tableau de bord : **Ajouter un fournisseur**, type « API compatible OpenAI », adresse `http://127.0.0.1:11434/v1`, localisation `local`, pas de clé.

```yaml
  ollama:
    type: openai_compat
    base_url: http://127.0.0.1:11434/v1
    data_location: local
    timeout_s: 1800              # les modèles locaux sont lents
    models:
      qwen2.5-coder:7b:
        capabilities: [tool_use]
        rank: 30
```

Les petits modèles locaux réussissent les tâches moins sûrement que les grands modèles hébergés. Les gates et la revue décident toujours de ce qui est accepté, et elles s'appliquent à tous les modèles.

**OpenAI**, avec la clé dans une variable d'environnement :

```yaml
  openai:
    type: openai_compat
    base_url: https://api.openai.com/v1
    api_key: env://OPENAI_API_KEY
    max_tokens_param: max_completion_tokens
    daily_budget_usd: 10
    models:
      gpt-4.1:
        capabilities: [tool_use, structured_output, long_context]
        pricing: {input_per_mtok: 2.0, output_per_mtok: 8.0}
        rank: 30
```

**L'API Anthropic**, avec la clé dans le trousseau du système (`sads secret set anthropic`) :

```yaml
  anthropic-api:
    type: anthropic
    api_key: secret://anthropic
    models:
      claude-sonnet-5-5:
        capabilities: [tool_use, structured_output, long_context]
        pricing: {input_per_mtok: 3.0, output_per_mtok: 15.0}
        rank: 20
```

Les identifiants de modèles et les prix de ces exemples sont des illustrations : utilisez ceux que publie votre fournisseur.

**Mélanger les fournisseurs.** Claude écrit le code, le modèle local écrit la documentation :

```yaml
routing:
  role_overrides:
    documentation-agent: ollama
```

## Dépannage

| Symptôme | À vérifier |
|---|---|
| `sads provider list` échoue | La syntaxe YAML, un champ inconnu (les champs sont stricts), une `api_key` en clair, un `base_url` manquant pour `openai_compat` |
| Une tâche échoue avec « no provider satisfies this task » | L'erreur liste chaque modèle et la raison de son rejet : capacité manquante, `allowed_providers`, classification, budget, fournisseur désactivé |
| Un changement du fichier n'a pas d'effet sur les tâches | `sads provider list` : si le nouveau fichier n'est pas valide, le planificateur continue avec le dernier valide |
| La revue est marquée « non indépendante » | Un seul modèle admissible : déclarez un second modèle ou fournisseur |
| `sads provider test` échoue | Pour `claude_code` : `claude` est-il dans le PATH et connecté ? Pour les API : l'adresse, la référence de la clé (`echo $env:VARIABLE`, `sads secret set`) et l'identifiant du modèle |
