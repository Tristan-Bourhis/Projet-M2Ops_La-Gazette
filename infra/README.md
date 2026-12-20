# Infrastructure de développement

> Production (TD 7) : Azure, décrite en Bicep dans `azure/` (voir `azure/README.md`).

La définition exécutable est `../docker-compose.yml`, à la racine pour permettre
`docker compose up` sans option supplémentaire.

| Service | Rôle | Persistance | Démarrage |
|---|---|---|---|
| app | Traitement ponctuel : `python -m gazette` (TD 2) ou `python -m gazette.collect` | volume gazette-output, `/data` | après PostgreSQL sain |
| collecteur | Flow Prefect `collecte`, toutes les 30 min | volume gazette-output, `/data/articles_bruts` | après PostgreSQL et Prefect sains ; `restart: unless-stopped` |
| prefect-server | Planning, historique et logs des runs ; UI sur `127.0.0.1:4200` | volume prefect-data | test `/api/health` |
| postgres | Table `sources` (état des flux) | volume postgres-data | test pg_isready |
| tests | Ruff et pytest | aucune | profil `test`, réseau coupé |

L'application et le collecteur s'exécutent avec UID/GID 10001, sans privilèges
supplémentaires, racine en lecture seule (écriture uniquement dans `/data` et `/tmp`).
Le conteneur final contient Python et les seules dépendances d'exécution ; les outils
de test restent dans la cible `test`.

Le compte PostgreSQL `gazette` et son mot de passe sont locaux au réseau Compose.
La base n'est pas publiée sur un port hôte ; l'interface Prefect n'écoute que sur
`127.0.0.1`. Aucun secret de production n'est configuré. Les volumes sont conservés
lors d'un simple `down`.

Le schéma de la base évolue par migrations SQL versionnées (`../migrations/`),
appliquées au début de chaque collecte, une seule fois chacune (table
`schema_migrations`, verrou consultatif contre les applications concurrentes).

En attendant l'infrastructure de production (TD 4 ou 6), la collecte tourne sur le
poste d'un membre de l'équipe, qui doit rester allumé : voir `ETAT_PROJET.md`.
Le déploiement, les métriques et les tableaux de bord viendront aux prochains TD.

## Runner CI local (TD 6)

Le runner officiel est préparé dans `output/runner` (non versionné). Après
l'authentification GitHub du propriétaire, son enregistrement doit utiliser les
labels `self-hosted,gazette-production` et le dépôt `Tristan-Bourhis/Projet-M2Ops_La-Gazette`.
Le modèle d'unité utilisateur `gazette-runner.service.in` est prévu pour maintenir
le processus actif ; remplacer `@RUNNER_DIR@` par le chemin absolu avant installation.
Le runner ne doit pas être annoncé opérationnel tant que GitHub ne le voit pas
`online` et que le workflow n'a pas réellement tourné.

L'évaluation utilise un clone PostgreSQL jetable ; seul le résumé numérique
est exporté vers GitHub. La branche par défaut déploie sur les volumes `projetm2ops`
existants. Les PR de forks ne peuvent pas satisfaire l'évaluation locale : les
changements approuvés doivent être repris sur une branche interne.

## Poste Windows avec WSL 2

Installer WSL 2, Ubuntu 24.04 et Docker Desktop (conteneurs Linux), puis redémarrer
Windows si l'installation le demande. Initialiser Ubuntu et activer son intégration
dans Docker Desktop. Vérifier depuis Ubuntu : `docker info` et `docker compose version`.
Le runner doit être la version Linux, installée dans Ubuntu : les jobs utilisent
`sh`, `python3` et les scripts Linux du dépôt.

Depuis la racine du projet, dans Ubuntu, utiliser toujours le même nom de projet :

```sh
docker compose -p projetm2ops up -d --build --wait postgres prefect-server collecteur
docker compose -p projetm2ops exec -T collecteur python -c 'from gazette.flows import collecte; collecte()'
```

Prefect est accessible à `http://localhost:4200`. Le collecteur programme ensuite
la collecte toutes les 30 minutes. Sur une base neuve, le regroupement quotidien
reste bloqué tant qu'aucune version de production n'a été initialisée selon
`docs/mlops.md`. Ne pas considérer les anciennes traces de rollback d'un autre
poste comme des événements présents dans cette nouvelle base.

Enregistrer le runner pour ce dépôt avec le label `gazette-production`, puis
vérifier son état en ligne avant de relancer la CI. L'évaluation utilise les
articles datés de la veille UTC : démarrer la collecte ne garantit pas qu'un
corpus suffisant soit immédiatement disponible. Conserver les seuils et la
fenêtre d'évaluation ; laisser la collecte constituer le corpus si nécessaire.

Le poste doit rester allumé, connecté, avec Docker et le runner actifs, pour
assurer les exécutions planifiées. Les volumes Docker conservent les données
entre deux redémarrages ; ne pas utiliser `docker compose down -v`.

Sur le poste Home, le runner `gazette-home-wsl` est installé dans
`/home/gazette/actions-runner`, sous le compte Linux `gazette`, membre du groupe
`docker` avec l'accord du propriétaire. Le service systemd créé par `svc.sh`
supervise le runner. La tâche Windows `Gazette-WSL-Runner`, déclenchée à
l'ouverture de session, lance `infra/start-runner-windows.ps1` pour maintenir
Ubuntu actif. Conserver ce fichier à son emplacement lors de l'utilisation
de la tâche ; mettre à jour son chemin si le dépôt est déplacé.
