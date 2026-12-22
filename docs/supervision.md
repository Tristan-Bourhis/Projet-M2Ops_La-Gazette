# Supervision (TD 8)

Ce que la gazette dit d'elle-même, où on le lit, et qui est prévenu quand ça va mal.

## Journaux : une ligne JSON par événement, avec l'id de run

Les jobs Azure (`gazette.jobs`, `gazette.mlops`) écrivent **uniquement des objets JSON**
(`src/gazette/observability.py`). Container Apps les envoie dans Log Analytics
(`gazette-logs`, table `ContainerAppConsoleLogs_CL`, colonne `Log_s`).

| Champ | Contenu |
|---|---|
| `ts` | horodatage UTC à la milliseconde |
| `niveau` | `INFO`, `WARNING`, `ERROR` |
| `job` | `collecte`, `edition`, `edition-essai`, `mlops` |
| `execution` | **id de run** : nom de l'exécution Azure (`CONTAINER_APP_JOB_EXECUTION_NAME`), `local-xxxxxxxx` hors Azure |
| `image` | image en service (`GAZETTE_IMAGE`) |
| `evenement` | nom de l'événement (catalogue ci-dessous) ; `message` pour un texte libre |
| `exception` | pile d'appels, quand un job plante |

L'id de run est aussi enregistré dans la table `editions` (`metriques->>'execution'`) : d'une
édition refusée, on retrouve directement tous ses journaux.

## Métriques métier : poussées par étape

Pas de serveur `/metrics` : les jobs ne vivent que quelques minutes, un serveur à interroger
serait éteint la plupart du temps. Chaque étape **pousse** une ligne `evenement = metriques`,
champ `etape`, valeurs à plat. Le tableau de bord et les alertes les lisent dans Log Analytics.

| `etape` | Quand | Valeurs |
|---|---|---|
| `collecte` | toutes les 30 min | `sources`, `ok`, `echecs`, `indisponibles`, `mises_en_sommeil`, `recus`, `ecrits`, `sources_en_sommeil`, `noms_en_sommeil`, `duree_s` |
| `nettoyage` | après chaque collecte, et à 7 h | `entres`, `gardes`, `rejetes`, `par_regle`, `controles_ko`, `articles_*_jour`, `taux_rejet_jour`, `controles_en_echec`, `duree_s` |
| `modele` | à 7 h, et à chaque évaluation de la CI | `run_id`, `nb_articles`, `themes`, `taille_mediane`, `part_bruit`, `silhouette`, `verdict`, `raisons`, `version`, `duree_s` |
| `edition` | à 7 h (et essais) | `statut`, `essai`, `date_edition`, `run_id`, `version_modele`, `controles_ko`, `themes`, `titres`, `articles`, `sources`, `articles_en_bruit`, `heure_publication`, `duree_nettoyage_s`, `duree_regroupement_s`, `duree_generation_s`, `duree_controles_s`, `duree_publication_s`, `duree_totale_s` |

Autres événements utiles :

| `evenement` | Sens |
|---|---|
| `job_debut` / `job_fin` | début et fin de chaque exécution ; `job_fin` porte `statut` (`ok`/`echec`), `code`, `duree_s`, `erreur` |
| `source` | une ligne par source et par collecte : `statut`, `http`, `recus`, `ecrits`, `duree_ms`, `echecs_consecutifs` |
| `source_mise_en_sommeil` | une source vient de passer en sommeil (3 échecs) |
| `controle_qualite` | résultat de chaque contrôle qualité Q1 à Q7 |

Exemple de requête (Log Analytics → Journaux) :

```kusto
ContainerAppConsoleLogs_CL
| where TimeGenerated > ago(1d)
| extend d = parse_json(Log_s)
| where tostring(d.evenement) == "metriques" and tostring(d.etape) == "edition"
| project TimeGenerated, execution = tostring(d.execution), statut = tostring(d.statut),
          themes = toint(d.themes), articles = toint(d.articles),
          heure = tostring(d.heure_publication), duree_s = todouble(d.duree_totale_s)
```
