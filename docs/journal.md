# Journal de bord

Une entrée par incident ou par geste d'exploitation : date, ce qui s'est passé, ce qu'on a
fait, ce qu'on a changé. Le plus récent en haut. Le responsable de la semaine
(`docs/exploitation.md`) y note aussi, une fois par semaine, le coût Azure consommé.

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
