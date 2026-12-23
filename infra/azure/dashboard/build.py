"""Construit le tableau de bord Azure (Workbook) à partir des requêtes de ce dossier.

    python infra/azure/dashboard/build.py      # réécrit infra/azure/dashboard.workbook.json

Les requêtes sont ici, lisibles, une par bloc ; le JSON généré est commité et chargé par
infra/azure/dashboard.bicep. Vérification sur la vraie base de journaux :
    python3 bin/check-dashboard
"""

import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
OUT = HERE.parent / "dashboard.workbook.json"

# Préfixe commun : chaque ligne de journal est un objet JSON (colonne Log_s).
G = """let G = ContainerAppConsoleLogs_CL
| extend d = parse_json(Log_s)
| extend evenement = tostring(d.evenement), etape = tostring(d.etape),
         execution = coalesce(tostring(d.execution), ContainerGroupName_s);
"""

DAY = 86400000

AUJOURDHUI = (
    G
    + """let C = G | where TimeGenerated >= startofday(now()) and evenement == "source"
| summarize articles_collectes_aujourdhui = sum(toint(d.ecrits)),
            sources_repondantes = dcountif(tostring(d.source),
                                           tostring(d.statut) in ("ok", "inchange")),
            derniere_collecte = max(TimeGenerated)
| extend k = 1;
let E = G | where TimeGenerated >= startofday(now()) and evenement == "metriques"
    and etape == "edition" and tobool(d.essai) == false
| top 1 by TimeGenerated desc
| project edition = tostring(d.statut), heure_publication = tostring(d.heure_publication),
          themes = toint(d.themes), articles = toint(d.articles), sources = toint(d.sources),
          controles_ko = tostring(d.controles_ko), version_modele = tostring(d.version_modele),
          execution_edition = execution
| extend k = 1;
let J = G | where TimeGenerated > ago(1d) and evenement == "job_fin"
| summarize jobs_en_echec_24h = countif(tostring(d.statut) == "echec")
| extend k = 1;
print k = 1
| join kind=leftouter E on k
| join kind=leftouter C on k
| join kind=leftouter J on k
| extend edition = iff(isempty(edition), "pas encore publiée", edition)
| project-away k*"""
)

ETAPES = (
    G
    + """G | where TimeGenerated > ago(30d) and evenement == "metriques" and etape == "edition"
    and tobool(d.essai) == false
| project TimeGenerated,
          nettoyage = todouble(d.duree_nettoyage_s),
          regroupement = todouble(d.duree_regroupement_s),
          generation = todouble(d.duree_generation_s), controles = todouble(d.duree_controles_s),
          publication = todouble(d.duree_publication_s), total = todouble(d.duree_totale_s)
| order by TimeGenerated asc"""
)

JOBS = (
    G
    + """G | where TimeGenerated > ago(7d) and evenement == "job_fin"
| extend job = tostring(d.job), duree = todouble(d.duree_s), ok = tostring(d.statut) == "ok"
| summarize executions = count(), reussite_pct = round(100.0 * countif(ok) / count(), 1),
            duree_mediane_s = round(percentile(duree, 50), 1), duree_max_s = round(max(duree), 1),
            cpu_max_s = max(todouble(d.cpu_s)), memoire_max_mo = max(todouble(d.memoire_max_mo)),
            derniere = max(TimeGenerated) by job
| order by job asc"""
)

SOURCES = (
    G
    + """G | where TimeGenerated > ago(1d) and evenement == "source"
| extend source = tostring(d.source), statut_source = tostring(d.statut)
| summarize collectes = count(),
            reponses_ok = countif(statut_source in ("ok", "inchange")),
            echecs = countif(statut_source in ("echec", "indisponible", "sommeil")),
            articles_ecrits = sum(toint(d.ecrits)), items_recus = sum(toint(d.recus)),
            duree_mediane_ms = percentile(toint(d.duree_ms), 50),
            arg_max(TimeGenerated, statut_source) by source
| project source, dernier_statut = statut_source, derniere_reponse = TimeGenerated, collectes,
          reponses_ok, echecs, articles_ecrits, items_recus, duree_mediane_ms
| order by articles_ecrits desc"""
)

SOURCES_COURBE = (
    G
    + """G | where TimeGenerated > ago(7d) and evenement == "source"
| summarize articles = sum(toint(d.ecrits)) by source = tostring(d.source), bin(TimeGenerated, 6h)
| order by TimeGenerated asc"""
)

# Tarifs Consumption (paiement à l'usage) et franchises mensuelles gratuites.
COUT = (
    G
    + """let prix_vcpu_s = 0.000024; let prix_gib_s = 0.000003;
let gratuit_vcpu_s = 180000.0; let gratuit_gib_s = 360000.0;
let prix_go_journaux = 2.76; let gratuit_go_journaux = 5.0;
let taille = datatable(job: string, vcpu: real, gib: real) [
    "collecte", 0.5, 1.0, "edition", 2.0, 4.0, "edition-essai", 2.0, 4.0, "mlops", 2.0, 4.0];
let J = G | where TimeGenerated >= startofmonth(now()) and evenement == "job_fin"
| summarize secondes = sum(todouble(d.duree_s)) by job = tostring(d.job)
| join kind=inner taille on job
| summarize vcpu_s = sum(secondes * vcpu), gib_s = sum(secondes * gib)
| extend k = 1;
let U = Usage | where TimeGenerated >= startofmonth(now()) and IsBillable == true
| summarize go_journaux = sum(Quantity) / 1000.0
| extend k = 1;
print k = 1
| join kind=leftouter J on k
| join kind=leftouter U on k
| extend vcpu_s = coalesce(vcpu_s, 0.0), gib_s = coalesce(gib_s, 0.0),
         go_journaux = coalesce(go_journaux, 0.0)
| extend cout_jobs_usd = round(max_of(vcpu_s - gratuit_vcpu_s, 0.0) * prix_vcpu_s
                             + max_of(gib_s - gratuit_gib_s, 0.0) * prix_gib_s, 2),
         cout_journaux_usd = round(max_of(go_journaux - gratuit_go_journaux, 0.0)
                                   * prix_go_journaux, 2),
         franchise_vcpu_utilisee_pct = round(100.0 * vcpu_s / gratuit_vcpu_s, 1)
| project vcpu_s = round(vcpu_s), gib_s = round(gib_s), franchise_vcpu_utilisee_pct,
          cout_jobs_usd, go_journaux = round(go_journaux, 3), cout_journaux_usd"""
)

MODELE = (
    G
    + """G | where TimeGenerated > ago(30d) and evenement == "metriques" and etape == "modele"
    and isnotempty(d.silhouette)
| project TimeGenerated, silhouette = todouble(d.silhouette), part_bruit = todouble(d.part_bruit)
| order by TimeGenerated asc"""
)

MODELE_TABLE = (
    G
    + """G | where TimeGenerated > ago(30d) and evenement == "metriques" and etape == "modele"
| project TimeGenerated, mode = coalesce(tostring(d.mode), "quotidien"), run_id = toint(d.run_id),
          nb_articles = toint(d.nb_articles), themes = toint(d.themes),
          taille_mediane = todouble(d.taille_mediane), part_bruit = todouble(d.part_bruit),
          silhouette = todouble(d.silhouette), verdict = tostring(d.verdict),
          raisons = tostring(d.raisons), version = tostring(d.version), execution
| order by TimeGenerated desc"""
)

SLO = (
    G
    + """let debut = toscalar(G | where TimeGenerated > ago(30d) and evenement == "job_fin"
    | summarize min(TimeGenerated));
let fin = iff(now() > startofday(now()) + 6h + 30m, startofday(now()), startofday(now()) - 1d);
// Avant le premier job_fin (journaux JSON), aucun jour n'est compté : debut = demain.
let jours = range jour from startofday(coalesce(debut, now() + 1d)) to fin step 1d;
let publiees = G | where TimeGenerated > ago(31d) and evenement == "metriques"
    and etape == "edition"
    and tobool(d.essai) == false and tostring(d.statut) == "publiee"
    and totimespan(tostring(d.heure_publication)) <= 7h + 30m
| summarize by jour = startofday(TimeGenerated) | extend ok = 1;
let s1 = jours | join kind=leftouter publiees on jour
| summarize total = count(), bons = countif(ok == 1)
| extend slo = "Édition publiée avant 7 h 30, chaque jour", objectif = 95.0;
let s2 = G | where TimeGenerated > ago(30d) and evenement == "metriques" and etape == "collecte"
| summarize total = count(), bons = countif(toint(d.ok) >= 6)
| extend slo = "Collectes avec au moins 6 sources qui répondent", objectif = 95.0;
let s3 = G | where TimeGenerated > ago(30d) and evenement == "metriques" and etape == "edition"
    and tobool(d.essai) == false
| summarize total = count(), bons = countif(todouble(d.duree_totale_s) < 600)
| extend slo = "Enchaînement de 7 h en moins de 10 min", objectif = 99.0;
union s1, s2, s3
| extend mesure_pct = iff(total == 0, real(null), round(100.0 * bons / total, 1))
| extend statut = case(total == 0, "pas encore de données",
                       mesure_pct >= objectif, "respecté", "NON respecté")
| project slo, objectif, mesure_pct, bons, total, statut"""
)

SECURITE_JOURNAUX = (
    G
    + """G | where TimeGenerated > ago(7d)
| summarize lignes_error = countif(tostring(d.niveau) == "ERROR"),
            jobs_en_echec = countif(evenement == "job_fin" and tostring(d.statut) == "echec"),
            exceptions = countif(isnotempty(tostring(d.exception))),
            sources_mises_en_sommeil = countif(evenement == "source_mise_en_sommeil"),
            alertes_non_envoyees = countif(evenement == "alerte_non_envoyee"),
            images_en_service = dcount(ContainerImage_s),
            lignes_non_json = countif(isnull(d))"""
)

SECURITE_RESSOURCES = """resources
| where resourceGroup =~ "gazette-prod"
| where type in~ ("microsoft.storage/storageaccounts", "microsoft.dbforpostgresql/flexibleservers",
                  "microsoft.operationalinsights/workspaces")
| extend controle = case(
    type =~ "microsoft.storage/storageaccounts",
    strcat("HTTPS seul : ", tostring(properties.supportsHttpsTrafficOnly),
           " | TLS minimum : ", tostring(properties.minimumTlsVersion),
           " | accès anonyme aux blobs : ", tostring(properties.allowBlobPublicAccess)),
    type =~ "microsoft.dbforpostgresql/flexibleservers",
    strcat("Accès réseau public : ", tostring(properties.network.publicNetworkAccess),
           " | sauvegardes : ", tostring(properties.backup.backupRetentionDays), " j",
           " | géo-redondance : ", tostring(properties.backup.geoRedundantBackup)),
    strcat("Rétention des journaux : ", tostring(properties.retentionInDays), " j",
           " | plafond : ", tostring(properties.workspaceCapping.dailyQuotaGb), " Go/j"))
| project ressource = name, type, region = location, controle"""

SAUVEGARDES = (
    G
    + """G | where TimeGenerated > ago(30d) and evenement == "metriques"
    and etape in ("sauvegarde", "restauration")
| project TimeGenerated, etape, ok = coalesce(tostring(d.ok), "true"),
          lignes = toint(d.lignes), editions = toint(d.editions),
          mo = round(todouble(d.octets) / 1048576, 2), duree_s = todouble(d.duree_s),
          ecarts = tostring(d.ecarts), execution
| order by TimeGenerated desc"""
)

ROLES = """authorizationresources
| where type =~ "microsoft.authorization/roleassignments"
| where tostring(properties.scope) contains "/resourceGroups/gazette-prod"
| extend roleId = tolower(tostring(split(tostring(properties.roleDefinitionId), "/")[-1]))
| extend role = case(roleId == "b24988ac-6180-42a0-ab88-20f7382dd24c", "Contributeur",
                     roleId == "8e3af657-a8ff-443c-a75c-2fe8c4bcb635", "Propriétaire",
                     roleId == "acdd72a7-3385-48ef-bd42-f606fba81ae7", "Lecteur", roleId)
| project role, type_principal = tostring(properties.principalType),
          principal = tostring(properties.principalId), portee = tostring(properties.scope)"""


def text(markdown: str, name: str) -> dict:
    return {"type": 1, "name": name, "content": {"json": markdown}}


def log_query(name, title, query, viz="table", days=1, size=0, extra=None) -> dict:
    content = {
        "version": "KqlItem/1.0",
        "query": query,
        "size": size,
        "title": title,
        "timeContext": {"durationMs": days * DAY},
        "queryType": 0,
        "resourceType": "microsoft.operationalinsights/workspaces",
        "crossComponentResources": ["__WORKSPACE_ID__"],
        "visualization": viz,
    }
    content.update(extra or {})
    return {"type": 3, "name": name, "content": content}


def graph_query(name, title, query) -> dict:
    return {
        "type": 3,
        "name": name,
        "content": {
            "version": "KqlItem/1.0",
            "query": query,
            "size": 0,
            "title": title,
            "queryType": 1,
            "resourceType": "microsoft.resourcegraph/resources",
            "crossComponentResources": ["value::all"],
            "visualization": "table",
        },
    }


def db_metrics() -> dict:
    metric = "microsoft.dbforpostgresql/flexibleservers"
    return {
        "type": 10,
        "name": "machine-base",
        "content": {
            "version": "MetricsItem/2.0",
            "size": 0,
            "chartType": 2,
            "resourceType": metric,
            "metricScope": 0,
            "resourceIds": ["__DB_ID__"],
            "timeContext": {"durationMs": 7 * DAY},
            "metrics": [
                {"namespace": metric, "metric": f"{metric}--cpu_percent", "aggregation": 4},
                {"namespace": metric, "metric": f"{metric}--memory_percent", "aggregation": 4},
                {"namespace": metric, "metric": f"{metric}--storage_percent", "aggregation": 4},
            ],
            "title": "Base PostgreSQL B1ms : CPU, mémoire et disque (%, 7 jours)",
            "gridSettings": {"rowLimit": 10000},
        },
    }


def workbook() -> dict:
    items = [
        text(
            "# La Gazette — tableau de bord\n"
            "Production Azure (Spain Central). Données : journaux JSON des jobs "
            "(`ContainerAppConsoleLogs_CL`, catalogue dans `docs/supervision.md`), métriques "
            "Azure de la base, Resource Graph. Défini en code : `infra/azure/dashboard/`.",
            "titre",
        ),
        text("## 1. La gazette aujourd'hui", "t-aujourdhui"),
        log_query("aujourdhui", "Édition du jour et collecte depuis minuit (UTC)", AUJOURDHUI),
        text("## 2. Par étape", "t-etapes"),
        log_query(
            "etapes",
            "Durée de chaque étape de l'enchaînement de 7 h (s, 30 jours)",
            ETAPES,
            viz="barchart",
            days=30,
        ),
        log_query("jobs", "Exécutions par job (7 jours) : réussite et durée", JOBS, days=7),
        text("## 3. Par source", "t-sources"),
        log_query("sources", "Sources sur 24 h : réponses, échecs, articles écrits", SOURCES),
        log_query(
            "sources-courbe",
            "Articles écrits par source (tranches de 6 h, 7 jours)",
            SOURCES_COURBE,
            viz="timechart",
            days=7,
        ),
        text(
            "## 4. Machine et coût\n"
            "Estimation à partir des durées des jobs (hors démarrage des conteneurs) et des "
            "tarifs Consumption, franchises mensuelles déduites. Base PostgreSQL : 0 € pendant "
            "l'offre 12 mois (sinon ≈ 13 $/mois). Le **coût réel** est dans Gestion des coûts "
            "et relevé chaque semaine dans `docs/infra.md` ; budget de 20 $/mois avec alertes.",
            "t-machine",
        ),
        log_query("cout", "Consommation et coût estimé du mois en cours", COUT, days=31),
        db_metrics(),
        text("## 5. Modèle sur 30 jours", "t-modele"),
        log_query(
            "modele-courbe",
            "Silhouette et part de bruit des runs (30 jours)",
            MODELE,
            viz="linechart",
            days=30,
        ),
        log_query("modele-table", "Runs évalués : verdict et version", MODELE_TABLE, days=30),
        text(
            "## 6. SLO, sécurité et conformité\n"
            "Objectifs définis dans `docs/supervision.md` ; mesurés sur 30 jours glissants.",
            "t-slo",
        ),
        log_query("slo", "SLO sur 30 jours", SLO, days=31),
        log_query(
            "securite-journaux",
            "Indicateurs d'exploitation et de conformité des journaux (7 jours)",
            SECURITE_JOURNAUX,
            days=7,
        ),
        log_query(
            "sauvegardes",
            "Sauvegardes quotidiennes et restaurations testées (30 jours)",
            SAUVEGARDES,
            days=30,
        ),
        graph_query(
            "securite-ressources", "Réglages de sécurité des ressources", SECURITE_RESSOURCES
        ),
        graph_query("roles", "Qui a des droits sur gazette-prod", ROLES),
    ]
    return {
        "version": "Notebook/1.0",
        "items": items,
        "fallbackResourceIds": ["__WORKSPACE_ID__"],
        "$schema": "https://github.com/Microsoft/Application-Insights-Workbooks/blob/master/schema/workbook.json",
    }


if __name__ == "__main__":
    OUT.write_text(json.dumps(workbook(), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"Écrit : {OUT}")
