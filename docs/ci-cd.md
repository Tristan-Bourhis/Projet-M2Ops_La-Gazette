1. GitHub Actions exécute `.github/workflows/ci.yml` à chaque push et pull request.
2. Python 3.12 et les dépendances figées alignent CI et environnement Docker.
3. Ruff contrôle le code et son format ; une erreur arrête le job.
4. Pytest teste le parseur, la CLI et les erreurs HTTP avec fixture et réseau simulé.
5. Le job image dépend du succès complet du job lint/tests.
6. Docker construit une image multi-étapes, exécutée par l'utilisateur 10001.
7. Un test de l'image vérifie l'utilisateur et l'export JSON hors réseau.
8. Chaque push publie cette même image sur GHCR avec GITHUB_TOKEN ; les PR ne publient pas.
9. Le tag UTC YYYYMMDDHHMMSS-sha et les labels OCI identifient le commit exact.
10. Aucun déploiement au TD 2 ; main nécessite revue et CI verte, puis déploiement aux TD suivants.

Depuis le cycle modèle, deux jobs complètent ce circuit : `Évaluation hier` sur les
PR, et `Promotion et déploiement` après merge sur la branche par défaut. Voir
`docs/mlops.md` pour les secrets, le runner, les données CI et les commandes de
retour arrière. Le point 10 ci-dessus décrit l'état historique du TD 2.

Le job d'évaluation TD 6 utilise désormais le runner local : copie jetable de
PostgreSQL à chaque PR interne, évaluation de la veille, puis destruction du clone.
Aucune base distante ni secret de connexion n'est nécessaire. Seul le résumé
numérique est publié dans les artefacts GitHub. La mise en service du runner exige
une authentification GitHub disposant du droit d'administration du dépôt.

## Depuis le TD 7 : déploiement continu sur Azure

La production a quitté le poste de collecte pour Azure (`docs/infra.md`, `infra/azure/`).
Les deux jobs du TD 6 gardent leur nom (protection de `main` inchangée) mais tournent sur
les machines de GitHub et pilotent Azure ; le runner local n'est plus utilisé par la CI
(`bin/deploy-model` et `bin/evaluate-ci` restent pour un poste local).

| Événement | Job | Ce qu'il fait |
|---|---|---|
| pull request interne | `Calcul des métriques sur les données d’hier` | retrouve l'image publiée au push du même commit, l'évalue sur la veille de la production (`bin/evaluate-azure`) : run tracé non publié, version candidate jamais promue |
| pull request | `Évaluation hier` | contrôle final : échoue si l'évaluation a échoué, a été annulée ou ignorée |
| push sur `main` | `Promotion et déploiement` | `bin/deploy-azure` : réévalue la veille avec la nouvelle image et promeut si elle passe ; **seulement alors** met l'image dans les jobs `gazette-*` ; sinon la production garde son image et sa version |

**Connexion à Azure sans secret.** GitHub présente un jeton OIDC signé ; l'identité
`gazette-ci` ne l'accepte que pour ce dépôt, dans l'environnement `azure-production` (push
sur `main`) ou pour une pull request (`ciTrust*` dans `main.bicep`). Rôle : contributeur sur
le seul groupe `gazette-prod`. Les identifiants publics sont dans
`infra/azure/ci-identity.env`.

**Aucune étape manuelle entre le commit et l'édition** : fusion sur `main` → lint et tests
→ image GHCR → réévaluation et promotion → image dans les jobs Azure → l'édition planifiée
de 7 h (ou l'édition d'essai) tourne avec cette image. Chaque édition enregistre l'image qui
l'a produite (`editions.metriques->>'image'`, variable `GAZETTE_IMAGE` des jobs).

### Délai commit → édition (mesuré le 21/12/2026)

C'est un autre chiffre que la durée de la CI : du commit jusqu'à la première édition qui
embarque son image. Mesure faite sur la fusion de la PR nº 10 (commit `4ab2122`, CI nº 70) :

| Étape | Horodatage (UTC) | Écart depuis le commit | Source |
|---|---|---|---|
| commit fusionné `4ab2122` | 20/12 18:41:06 | — | `git log -1 --format=%cI 4ab2122` |
| début du job image | 20/12 18:43:37 | + 2 min 31 s | tag `20261220184337-4ab2122` |
| image dans la tâche `gazette-edition` | 20/12 18:49:28 | + 8 min 22 s | `systemData.lastModifiedAt` (identité `gazette-ci`) |
| déploiement terminé (4 tâches, fin de `Promotion et déploiement`, 4 min 50 s) | 20/12 18:50:27 | **+ 9 min 21 s** | `az containerapp job list` + onglet Actions |
| démarrage de l'édition planifiée | 21/12 06:00:00 | + 11 h 18 min 54 s | `az containerapp job execution list` |
| **première édition qui embarque l'image** (id 4, publiée) | **21/12 06:01:47** | **+ 11 h 20 min 41 s** | requête ci-dessous |

**Délai commit → édition : 11 h 20 min.** La partie technique (CI, image, réévaluation,
promotion, déploiement) prend **9 min 21 s** ; le reste (près de 11 h) est l'attente de
l'édition planifiée de 7 h. Un commit fusionné juste après 7 h attendrait presque 24 h. Si
une correction doit paraître plus tôt, on lance `gazette-edition-essai` après le
déploiement (délai minimal ≈ 9 min + 2 min d'édition).

Commandes de la mesure :

```bash
git log -1 --format='%h %cI' <sha7>
az containerapp job list -g gazette-prod \
  --query "[].{tache:name, modifiee:systemData.lastModifiedAt, par:systemData.lastModifiedBy}" -o table
az containerapp job execution list -n gazette-edition -g gazette-prod \
  --query "[].{statut:properties.status, debut:properties.startTime, fin:properties.endTime}" -o table
```

```sql
SELECT id, genere_le, statut, metriques->>'image' AS image
FROM editions WHERE metriques->>'image' LIKE '%-<sha7>' ORDER BY id LIMIT 1;
```

