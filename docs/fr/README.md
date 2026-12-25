# Documentation de SADS en français

SADS (Sarakata Agentic Development System) est une plateforme locale qui confie le développement logiciel à des agents d'IA, sous votre contrôle. Vous décrivez un objectif. SADS le découpe en tâches, les fait réaliser par des agents dans des branches séparées, vérifie chaque résultat avec vos propres tests et une revue indépendante, et ne touche à votre branche principale qu'après votre approbation.

![Le tableau de bord de SADS : agents au travail, frise des exécutions en direct et exécutions des dernières 24 heures](../images/dashboard-overview.png)

*Capture du vrai tableau de bord, avec des données de démonstration.*

## Par où commencer

| Document | Pour |
|---|---|
| [Tutoriel : un site vitrine pas à pas](tutoriel-site-vitrine.md) | Tout faire une première fois, de l'installation à la livraison, avec chaque commande expliquée |
| [Tutoriel : une application desktop en C++](tutoriel-app-stock-cpp.md) | Un second projet, compilé : gates CMake, architecture donnée aux agents, essai du programme avant livraison |
| [Intégration](integration.md) | Faire entrer un dépôt existant, lancer les contrôles de SADS en CI (`sads project check`), piloter SADS par des scripts, prévenir Slack, Teams, Discord ou tout programme (webhooks) |
| [Graphiques, Prometheus, Alertmanager et Grafana](observabilite.md) | La page Graphiques, le point d'accès Prometheus, le tableau de bord Grafana prêt à l'emploi, et les alertes envoyées à votre équipe |
| [Guide d'utilisation](guide-utilisateur.md) | Comprendre les notions et le cycle d'une mission, et retrouver les commandes courantes |

## Démarrage en cinq commandes

```powershell
git clone https://github.com/sarakata64/SADS.git
cd SADS
powershell -ExecutionPolicy Bypass -File scripts\install.ps1
sads provider init-claude          # puis : sads provider test claude
sads up                            # démarre tout et ouvre le tableau de bord, déjà connecté
```

En cas de doute, lancez `sads doctor` : il dit ce qui bloque et comment le corriger.

## Documentation de référence

- [Installation](installation.md) : prérequis, installation sous Windows, Linux et Docker.
- [Configuration](configuration.md) : toutes les variables d'environnement et tous les fichiers de configuration.
- [Fournisseurs](fournisseurs.md) : déclarer les fournisseurs de modèles, depuis le fichier ou le tableau de bord.
- [Agents, skills et prompts](agents.md) : les rôles, les skills et la construction des prompts.
- [Exploitation](exploitation.md) : services, sauvegardes, mises à jour, dépannage.
- [Sécurité](securite.md) : modèle de sécurité, politique des agents, secrets.
- [API](api.md) : l'API HTTP.
- [Préparation à la production](preparation-production.md) : ce que l'on peut confier à SADS aujourd'hui, et ce qui manque.

Chaque page renvoie à sa version anglaise. L'[architecture](../architecture/ARCHITECTURE.md) et les [rapports de phase](../phase-reports/) restent en anglais.

Le tableau de bord est disponible en français : choisissez **Français** en bas à gauche.
