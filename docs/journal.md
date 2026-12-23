# Journal de bord

Une entrée par incident ou par geste d'exploitation : date, ce qui s'est passé, ce qu'on a
fait, ce qu'on a changé. Le plus récent en haut. Le responsable de la semaine
(`docs/exploitation.md`) y note aussi, une fois par semaine, le coût Azure consommé.

## 2026-12-23 (soir) — TD 8 en production : rôles, sauvegarde, restauration testée (Riad, Tristan)

- **Ce qui s'est passé** : PR nº 12 (TD 8) approuvée par Tristan et fusionnée ; CI nº 82
  verte (11 min), nouvelle image `20261223184258-5b10dd7` déployée automatiquement. Journaux
  JSON et métriques métier actifs.
- **Ce qu'on a fait** : `deploy.sh` (tâches `gazette-sauvegarde` et `gazette-restauration`,
  un rôle de base par usage posé par `gazette-mlops roles` en 45 s, alertes vers Riad et
  Tristan, adresse de Tristan vérifiée) ; collecte relancée avec son rôle `gazette_collecte` :
  réussie ; première sauvegarde (7 427 lignes, 4 éditions, 5,0 Mo, 4,8 s) ; **restauration
  testée** dans une base vide : réussie, aucun écart, 46 s (test complet 92 s), base de test
  supprimée ; pics de mémoire relevés (collecte 59 Mo, réévaluation du modèle 1 505 Mo).
- **Ce qu'on a changé** : `bin/test-restauration` (option `--name` de la CLI Azure, l'ancienne
  `-d` refusée) ; tableaux de restauration (`docs/supervision.md`) et des limites
  (`docs/infra.md`) remplis avec les mesures.

## 2026-12-23 — Panne simulée : collecte arrêtée 23 h, alerte déclenchée mais jamais reçue (Riad)

- **Ce qui s'est passé** : panne volontaire le 22/12 à 12 h 46 UTC (planification de la
  collecte cassée). L'alerte « collecte silencieuse » s'est déclenchée à 14 h 59 (+ 2 h 13),
  puis à chaque évaluation (42 fois), mais **aucun mail n'est arrivé** : l'adresse du groupe
  d'actions n'avait pas été vérifiée (code Azure reçu le 22/12 à 13 h 25, expiré au bout de
  30 min). Panne constatée le 23/12 à la reprise. L'édition du 23/12 est parue à 7 h 01
  (26 h de collecte manquante évitées de justesse : articles encore < 24 h).
- **Ce qu'on a fait** : runbook, alerte 2 : cron remis à `*/30 * * * *` et collecte relancée
  à 11 h 44 UTC, réussie (panne totale : 22 h 58) ; diagnostic (`az graph query` sur les
  alertes, groupe d'actions) ; adresse retirée et remise, vérifiée ; alerte de test créée à
  11 h 54 UTC, mail reçu à 12 h 02 (≈ 7 min), test supprimé.
- **Ce qu'on a changé** : runbook (vérification obligatoire de chaque adresse, test de bout
  en bout, requête « l'alerte a-t-elle sonné ? ») ; compte rendu chronométré dans
  `docs/supervision.md`. Reste à faire : ajouter Tristan comme second destinataire.

## 2026-12-22 — Supervision en place : tableau de bord et deux alertes (Riad)

- **Ce qui s'est passé** : 2e édition automatique d'affilée (7 h 01). Tableau de bord
  (Azure Workbook) et deux alertes déployés en code ; toutes leurs requêtes vérifiées sur la
  production (`python3 bin/check-dashboard`).
- **Ce qu'on a fait** : relevé des tables de Log Analytics (`ContainerAppConsoleLogs_CL`,
  colonne `Log_s`, déjà en JSON) ; correction d'une requête SLO refusée (comparaison d'heures
  en texte).
- **Ce qu'on a changé** : `infra/azure/dashboard.bicep`, `infra/azure/alerts.bicep`,
  `docs/runbook.md`.

## 2026-12-21 — Première édition de 7 h publiée sans geste humain (Riad)

- **Ce qui s'est passé** : l'édition planifiée a démarré à 7 h 00 (Paris) et a été
  **publiée** à 7 h 01 47 (id 4) : 26 thèmes, 130 titres, 533 articles, les 7 contrôles
  passés. Durées : nettoyage 0,6 s, regroupement 46,8 s, génération 0,02 s, contrôles
  < 0,01 s, publication 0,06 s ; tâche complète 1 min 53 s (démarrage du conteneur
  compris), soit 28 min de marge sur la limite de 7 h 30. L'exécution de 6 h (heure d'hiver)
  s'est terminée sans rien faire, comme prévu.
- **Ce qu'on a fait** : vérification en base (table `editions`) et sur l'URL stable ;
  mesure du délai commit → édition sur le commit `4ab2122` : **11 h 20 min**, dont
  9 min 21 s de CI et de déploiement (`docs/ci-cd.md`).
- **Ce qu'on a changé** : rien. L'édition a embarqué l'image `20261220184337-4ab2122`,
  déployée automatiquement la veille.

## 2026-12-20 — Fusion de la PR nº 10, premier déploiement automatique sur Azure (Riad, Tristan)

- **Ce qui s'est passé** : PR nº 10 (TD 7) approuvée par Tristan et fusionnée à 19 h 41
  (commit `4ab2122`). CI nº 70 sur `main` : lint et tests, image GHCR, puis « Promotion et
  déploiement » réussi en 4 min 50 s, **sans runner sur un poste personnel** (OIDC vers
  Azure).
- **Ce qu'on a fait** : contrôle des 4 tâches Azure : toutes modifiées entre 18 h 49 et
  18 h 50 UTC par l'identité `gazette-ci`, avec la nouvelle image.
- **Ce qu'on a changé** : la production suit désormais `main` automatiquement. Demande à
  Tristan d'arrêter la collecte Docker de son poste pour éviter deux productions.

## 2026-12-20 — Première PR évaluée sur Azure : connexion OIDC refusée (Riad)

- **Ce qui s'est passé** : PR nº 10 (TD 7). Le job « Calcul des métriques sur les données
  d'hier » échoue en 10 s à `azure/login` : `AADSTS700213: No matching federated identity
  record`. GitHub présente le sujet `repo:Tristan-Bourhis@76966382/Projet-M2Ops_La-Gazette@1426681833:pull_request`
  (identifiants immuables du propriétaire et du dépôt), l'identité Azure attendait la forme
  sans identifiants.
- **Ce qu'on a fait** : sujet relevé dans le journal du job (ligne « subject claim »).
- **Ce qu'on a changé** : `githubSubject` dans `infra/azure/main.bicep` (les deux
  confiances, PR et déploiement) ; redéploiement, puis relance des jobs de la PR.

## 2026-12-20 — Modèle initialisé sur Azure, première édition publiée (Riad)

- **Ce qui s'est passé** : la collecte a tourné seule toute la nuit (762 articles, 8 sources
  le 20/12 à 16 h 50). L'édition planifiée de 7 h a bien été générée sans geste humain
  (7 h 01 55 à Paris), puis **refusée** par E07 : aucune version du modèle n'était encore en
  production sur la base neuve. Comportement attendu, tracé en table `editions` (id 2).
- **Ce qu'on a fait** : ajout du job manuel `gazette-mlops` ; amorçage avec
  `evaluate --window latest --promote --actor riad:amorcage-azure` : run 1, 546 articles,
  30 thèmes, silhouette 0,153, verdict `candidat` ; version `283e984d1bf5` promue en
  production (même configuration « B » que sur le poste de Tristan, TD 6). Essai de
  l'enchaînement (`gazette-edition-essai`) : **édition publiée**, 30 thèmes, 559 articles,
  sur l'URL stable https://gazettevvly5wbdxgfzg.z43.web.core.windows.net/.
- **Ce qu'on a changé** : rien dans les seuils. Prochaine édition attendue demain à 7 h,
  sans geste humain.

## 2026-12-19 — Mise en service Azure ; premier essai d'édition en échec (Riad)

- **Ce qui s'est passé** : déploiement complet réussi (`infra/azure/deploy.sh`, image
  `20261219182439-5e5fe0a`). URL stable : https://gazettevvly5wbdxgfzg.z43.web.core.windows.net/.
  Première collecte lancée à la main : réussie en 1 min 14 s (19:08:57 → 19:10:11 UTC,
  téléchargement de l'image compris), 8 sources, 295 articles propres. Premier essai de
  l'enchaînement d'édition (`gazette-edition-essai`) : exécution en échec, aucune ligne dans la
  table `editions` (plantage avant l'édition, pas un refus des contrôles).
- **Ce qu'on a fait** : comparaison des deux jobs : seul l'édition passe par `bin/start-model`,
  qui copie le cache Hugging Face (liens symboliques) vers le partage Azure Files (SMB), qui
  ne les accepte pas. Journaux Log Analytics pas encore disponibles au moment du diagnostic.
- **Ce qu'on a changé** : les jobs d'édition lisent l'encodeur dans l'image, sans
  `start-model` (`infra/azure/main.bicep`) ; ajout du job manuel `gazette-edition-essai`
  (changer les arguments d'un job planifié au lancement oblige à redécrire tout le conteneur).

## 2026-12-19 — Premier déploiement Azure en échec : environnement « express » (Riad)

- **Ce qui s'est passé** : `deploy.sh` crée le budget et le groupe `gazette-prod`, puis échoue
  à l'étape 4/5 : `ExpressEnvironmentResourceNotSupported`, « 'Storage' resources are not
  supported on express environments ». Sans profil de charge déclaré, Azure a créé un
  environnement Container Apps « express », qui ne monte pas encore de partage Azure Files.
- **Ce qu'on a fait** : diagnostic à partir du message d'erreur et de la documentation
  Container Apps express.
- **Ce qu'on a changé** : premier correctif (profil `Consumption` déclaré) insuffisant :
  l'environnement recréé avait bien le profil, mais restait en mode express, invisible avec
  l'API 2024-03-01. Correctif : API `2026-07-01` et `environmentMode: 'WorkloadProfiles'`
  dans `infra/azure/main.bicep`, suppression de l'environnement, redéploiement. Leçon : lire
  la liste des opérations en échec (`az deployment operation group list`) avant de corriger.

## 2026-12-19 — Abonnement Azure ouvert, région choisie (Riad)

- **Ce qui s'est passé** : abonnement Azure for Students activé (100 $, valable jusqu'au
  19/12/2027, coût consommé : 0 $). Seules cinq régions sont autorisées par la stratégie de
  l'abonnement ; PostgreSQL flexible est bloqué en Germany West Central (`OfferRestricted`).
- **Ce qu'on a fait** : enregistrement des fournisseurs `Microsoft.App`,
  `Microsoft.DBforPostgreSQL`, `Microsoft.OperationalInsights`, `Microsoft.CloudShell` ;
  vérification région par région de Container Apps et de PostgreSQL B1ms.
- **Ce qu'on a changé** : région retenue **Spain Central** (repli : Austria East), notée dans
  `docs/infra.md`. Aucune ressource créée pour l'instant.

## 2026-12-08 — Édition de 7 h : générateur, contrôles et choix d'infrastructure (Riad)

- **Ce qui s'est passé** : début du TD 7. Export du dernier run publié (run 6) depuis la
  base du poste de Tristan pour la maquette (`docs/maquette-edition.html`).
- **Ce qu'on a fait** : générateur, contrôles E01-E07, archive et flow `edition-du-matin`
  poussés sur `feat/td7-edition` (CI #52 verte, 131 tests) ; essai de bout en bout sur les
  thèmes du run 6 rejoués : publiée en mode essai, refusée par E06 en mode normal (19 h 50),
  comme attendu. Proposition d'infrastructure Azure dans `docs/infra.md`.
- **Ce qu'on a changé** : rien en production ; la mise en service suivra la validation de
  l'équipe et l'ouverture de l'abonnement Azure for Students (demande en cours de
  validation par GitHub Education).

## 2026-12-07 — CI #50 annulée après 24 h d'attente (Riad)

- **Ce qui s'est passé** : fusion de la PR nº 9 (TD 6). Sur `main`, « Lint et tests » et
  « Build et publication GHCR » réussissent, mais « Promotion et déploiement » attend le
  runner self-hosted du poste de Tristan, éteint ; GitHub annule le job après 1 j 0 h 5 min.
- **Ce qu'on a fait** : diagnostic dans l'onglet Actions ; pas de relance tant que le poste
  est éteint (le job attendrait encore 24 h).
- **Ce qu'on a changé** : à relancer (« Re-run failed jobs ») quand le runner est en ligne.
  La dépendance à un poste personnel est l'un des arguments de `docs/infra.md`.

## 2026-12-06 → 2026-12-08 — Aucune édition, aucun run de thèmes (Riad)

- **Ce qui s'est passé** : le dernier run publié est le run 6 (fenêtre close le 6/12 à
  13 h 27, lancé à la main). Aucun run les 7 et 8/12 : poste de collecte éteint pendant la
  période en entreprise. Pas de collecte non plus pendant ces jours.
- **Ce qu'on a fait** : constat lors de la reprise du TD 7.
- **Ce qu'on a changé** : rien pour l'instant ; la mise en production sur Azure supprime la
  dépendance au poste. Les articles de ces jours ne sont pas récupérables (flux RSS courts :
  10 à 100 items).
