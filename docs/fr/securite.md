# Sécurité de SADS

*Version anglaise : [SADS security](../security.md).*

SADS laisse des agents d'IA modifier du code sur votre machine. Ce document décrit :

- ce qui vous protège ;
- ce contre quoi SADS ne protège pas ;
- comment le faire tourner en sécurité.

La conception est décrite dans [ARCHITECTURE.md §11](../architecture/ARCHITECTURE.md#11-security) (en anglais). Ce document en donne la vue de l'utilisateur.

## Modèle de menace

| Menace | Exemple |
|---|---|
| Un modèle qui se comporte mal | Il suit une injection de prompt cachée dans le dépôt, le texte d'un ticket ou une page web, ou il fait simplement une erreur destructrice |
| Un fournisseur compromis ou négligent | Il voit les prompts et le code que vous lui envoyez |
| Un autre utilisateur de la machine, ou une page web dans votre navigateur | Il essaie de joindre l'API de SADS |
| La falsification de l'historique | Quelqu'un modifie la base pour cacher ce qu'un agent ou un humain a fait |

SADS suppose que la personne qui l'installe contrôle la machine et le compte de SADS. C'est un outil mono-utilisateur.

## Ce qui vous protège

### Les agents n'agissent qu'à travers une politique que SADS fait respecter

- **La politique s'applique en dehors du modèle.**
  - Claude Code tourne avec un hook PreToolUse (`python -m sads.security.hook`) qui vérifie chaque appel d'outil. Il n'est jamais lancé avec `bypassPermissions`.
  - Avec le runtime intégré `sads_agent`, le modèle ne touche jamais la machine : SADS exécute lui-même chaque appel d'outil, après la même vérification.
- **Les outils inconnus sont refusés.** Chaque rôle a une liste d'outils (read, write, shell, web) et un périmètre d'écriture (globs).
- **Les chemins sont confinés.** Les écritures hors du worktree de la tâche ou hors du périmètre du rôle sont refusées. Tout accès à `.git/`, `.sads/`, `.claude/` ou à des fichiers secrets (`.env`, clés, magasins de clés, fichiers d'identifiants) l'est aussi.
- **Les commandes shell sont filtrées.** Sont refusés :
  - les push et les publications ;
  - les modifications de la configuration Git et l'administration des références ou des branches ;
  - les réinitialisations dures (hard reset) ;
  - l'élévation de privilèges et l'envoi vers un shell par tube ;
  - les outils réseau (sauf si le rôle a accès au web) ;
  - les arguments qui pointent hors du worktree.
- **Certaines commandes destructrices peuvent être approuvées.** Un hard reset ou l'extraction d'une branche protégée devient une demande d'approbation pour cette commande exacte ; rien d'autre n'est levé. Pousser, publier et administrer les références ne peuvent jamais être approuvés pour un agent.
- **Les changements sont vérifiés après chaque exécution.** SADS vérifie chaque chemin modifié par rapport au périmètre du rôle. Une exécution sortie de son périmètre est mise en quarantaine sous `refs/sads/rejected/<exécution>`, et son travail n'est pas utilisé.
- **Les CLI d'agents externes ont un contrôle réduit.** On ne peut pas les surveiller outil par outil : elles sont marquées `reduced_control`, et la vérification du périmètre après exécution est leur principale protection.

### Rien n'atteint vos branches sans preuves et sans un humain

- **Chaque tâche travaille dans son propre worktree et sa propre branche.** Les tâches n'écrivent jamais dans votre copie de travail.
- **Une tâche n'est terminée qu'avec des preuves :**
  - les gates du projet réussissent sur son commit exact (les journaux sont gardés avec leur SHA-256) ;
  - l'analyseur de secrets intégré ne trouve rien ;
  - un relecteur indépendant, sur un autre modèle quand c'est possible, approuve.
- **La livraison est gardée.**
  - Les gates sont relancées sur le commit d'intégration de la mission.
  - Un humain doit approuver ce commit exact.
  - SADS refuse de livrer si la branche ou `main` ont bougé.
- **SADS ne pousse jamais.**

### Les secrets

- **Aucun secret n'est stocké dans la configuration.** `providers.yaml` contient des références : `env://VARIABLE` lit une variable d'environnement ; `secret://nom` lit le trousseau du système (`sads secret set nom`). Une clé écrite en clair est refusée au chargement du fichier.
- **Les clés et les adresses de webhook saisies dans le tableau de bord vont directement dans le trousseau du système** (`secret://provider-<id>`, `secret://webhook-<nom>`), après vérification du reste du changement. L'API ne les renvoie jamais, les pages les effacent une fois enregistrées, et SADS supprime les entrées qu'il a créées quand elles ne servent plus.
- **Les messages des webhooks ne contiennent ni secret ni code** : un titre, une phrase, un nom de projet et un lien. Les échecs d'envoi sont enregistrés sans l'adresse.
- **Les outils de surveillance lisent le jeton dans un fichier.** Prometheus et l'Alertmanager de `docker/observability` utilisent `credentials_file` : le jeton n'est jamais écrit dans leur configuration, et leurs ports ne sont publiés que sur 127.0.0.1.
- **Les gates ne reçoivent un secret que sur demande.** Une gate n'obtient un secret que si elle le déclare dans `env`, et sa valeur est masquée dans le journal de la gate.
- **Les secrets ne sont jamais mis dans les prompts des agents.** L'analyseur de secrets bloque un changement qui en contient un.
- **Le jeton de l'API est une valeur aléatoire de 256 bits.**
  - Il est gardé dans `SADS_HOME/config/api_token` : mode 0600 sous POSIX ; sous Windows, protégé par les ACL de votre profil dans `%LOCALAPPDATA%`.
  - Il n'est jamais inclus dans les sauvegardes.

### L'API

- **Boucle locale par défaut.** Elle écoute sur `127.0.0.1` ; écouter ailleurs exige `--allow-remote`.
- **Chaque point d'accès `/api/v1` exige le jeton,** comparé en temps constant. Le WebSocket le reçoit dans son premier message, jamais dans l'URL.
- **Les liens de connexion portent un code à usage unique, pas le jeton.** `sads up` et `sads open` créent un code aléatoire de 256 bits, valable 60 secondes et utilisable une fois, et ouvrent `/#/login/<code>`. Le code est dans le fragment de l'URL, que les navigateurs n'envoient jamais au serveur : il n'apparaît dans aucun journal d'accès. Le tableau de bord l'échange une fois (`POST /api/v1/auth/exchange`) contre le jeton, puis l'efface de la barre d'adresse et de l'historique. Seul le SHA-256 du code est écrit sur le disque (`SADS_HOME/login-codes`, jamais sauvegardé). Quiconque peut lancer `sads open` en votre nom peut déjà lire le fichier du jeton.
- **Protections du navigateur.** Pas de CORS : le tableau de bord est servi depuis l'origine de l'API, sous une Content-Security-Policy stricte (`default-src 'self'`, pas de script en ligne, `frame-ancestors 'none'`), avec `nosniff` et `no-referrer`. Une page web dans votre navigateur ne peut ni lire l'API ni intégrer le tableau de bord dans un cadre.
- **L'accès aux fichiers est confiné.** L'API ne sert les transcriptions et les journaux des gates que depuis `SADS_HOME`.

### La traçabilité

- **Chaque décision de sécurité est enregistrée.** Les refus de la politique, les approbations et leurs auteurs, les livraisons et les décisions du hook sont écrits dans un journal d'audit en ajout seul, chaîné par empreintes.
- **La falsification est détectée.** `sads audit verify` (ou la page Sécurité) détecte tout enregistrement modifié, supprimé ou réordonné, et nomme le premier qui est rompu.

### Les données et les fournisseurs

- **La classification restreint les fournisseurs.**
  - Les projets `confidential` ne sont envoyés qu'à des fournisseurs `self_hosted` ou `local`.
  - Les projets `local-only` ne sont envoyés qu'à des fournisseurs `local`.
  - `allowed_providers` restreint encore un projet.
- **Les projets restent séparés.** Les connaissances et les prompts ne les mélangent jamais : les agents d'un projet ne voient que les connaissances de ce projet et les entrées partagées.

## Ce contre quoi SADS ne protège pas

- **Les gates exécutent du code écrit par les agents.** Les tests et les builds exécutent le code que l'agent a écrit. Une gate sur la machine le lance avec les privilèges de votre utilisateur. Lancez les gates dans Docker (`docker_image` dans `project.yaml`), sans réseau (le défaut pour les gates Docker), quand le code ou le modèle n'est pas de confiance.
- **Les commandes autorisées exécutent aussi du code écrit par les agents.** Un rôle avec accès au shell lance des commandes dans son worktree, avec vos privilèges (`python -m pytest`, `npm test`). La politique bloque les motifs dangereux connus, mais c'est un filtre, pas un bac à sable. Pour un travail non fiable, faites tourner SADS tout entier dans son image Docker, ou dans une machine virtuelle.
- **La protection avec Claude Code dépend de Claude Code.** Elle repose sur le fait que Claude Code respecte son hook PreToolUse ; SADS le teste pour de vrai (`tests/live`). La vérification du périmètre après exécution et les gates restent en seconde ligne.
- **Votre fournisseur voit ce que vous lui envoyez.** Choisissez les fournisseurs selon la classification de chaque projet.
- **SADS ne protège pas la machine elle-même.** Quiconque a accès à votre compte utilisateur peut lire `SADS_HOME`, y compris le jeton de l'API et les transcriptions.
- **Il n'y a pas de contrôle d'accès multi-utilisateur.** Un jeton donne le contrôle complet.

## Faire tourner SADS en sécurité

1. Gardez l'API sur la boucle locale. S'il vous faut un accès à distance, passez par un tunnel SSH ou un proxy inverse TLS avec sa propre authentification. N'exposez jamais le port directement.
2. Donnez à chaque projet une `classification` et, pour du code sensible, des `allowed_providers`.
3. Lancez les gates dans Docker pour tout projet dont vous ne faites pas entièrement confiance au code ou aux résultats du modèle.
4. Gardez des périmètres d'écriture étroits pour les rôles qui ne doivent pas tout toucher (`write_scopes` dans `project.yaml`).
5. Enregistrez les clés des fournisseurs avec `sads secret set`, dans le tableau de bord, ou dans des variables d'environnement, jamais dans des fichiers d'un dépôt.
6. Lisez les demandes d'approbation avant de décider : la page Approbations montre la commande ou le diff exact.
7. Lancez `sads audit verify` régulièrement, et faites des sauvegardes (`sads backup create`). Elles contiennent des transcriptions et des extraits de code : rangez-les comme du code source.
8. Changez le jeton de l'API s'il a pu fuiter : arrêtez `sads serve`, supprimez `SADS_HOME/config/api_token`, lancez `sads token show` (un nouveau est créé), puis reconnectez-vous au tableau de bord.

## Signaler une vulnérabilité

Merci de signaler les problèmes de sécurité en privé par « Report a vulnerability » de GitHub (onglet Security du dépôt), et non dans des tickets publics.
