"""Orchestration Prefect : collecte et nettoyage toutes les 30 min ; édition à 7 h.

L'enchaînement de 7 h : nettoyage → regroupement évalué → édition → contrôles → publication.
"""

import logging
import time
from pathlib import Path

from prefect import flow, get_run_logger, serve, task
from prefect.artifacts import create_markdown_artifact, create_table_artifact
from prefect.schedules import Cron

from gazette.clean import run_cleaning
from gazette.collect import run_collection
from gazette.edition import run_daily_edition
from gazette.themes import run_daily_themes, themes_markdown

INTERVAL_SECONDS = 30 * 60
logging.basicConfig(level=logging.INFO, format="%(message)s")
logging.getLogger("gazette").setLevel(logging.INFO)
logging.getLogger("httpx").setLevel(logging.WARNING)


@task(name="nettoyage-et-controles")
def nettoyage(bruts: str, rapports: str, sources: str) -> dict:
    """Après chaque collecte : articles_propres, rejets, rapport, contrôles, alerte."""
    result = run_cleaning(Path(bruts), Path(rapports), Path(sources))
    # Chiffres publiés dans l'orchestrateur : onglet « Artifacts » du run.
    create_markdown_artifact(
        key="rapport-qualite", markdown=result["rapport_markdown"], description="Rapport du jour"
    )
    create_table_artifact(
        key="controles-qualite", table=result["controles"], description="Contrôles du passage"
    )
    create_table_artifact(
        key="metriques-qualite",
        table=[{"metrique": k, "valeur": v} for k, v in result["metriques"].items()],
        description="Métriques du passage",
    )
    return result


# Pas de retries : un échec compterait deux fois ; le run suivant (30 min) sert de reprise.
@flow(name="collecte")
def collecte(
    sources: str = "sources.csv",
    output: str = "/data/articles_bruts",
    rapports: str = "/data/rapports",
) -> dict:
    summary = run_collection(Path(sources), Path(output))
    get_run_logger().info("Bilan de la collecte : %s", summary)
    # Le nettoyage tourne même si une source a échoué : les autres articles comptent.
    cleaning = nettoyage(output, rapports, sources)
    get_run_logger().info(
        "Bilan du nettoyage : %s",
        {k: cleaning[k] for k in ("entres", "gardes", "rejetes", "par_regle")},
    )
    if not summary["sources"] and not summary["en_sommeil"]:
        raise RuntimeError("Aucune source active : vérifier sources.csv.")
    if summary["sources"] and not summary["ok"]:
        raise RuntimeError(
            "Aucune source n'a répondu (réseau de la machine ?) : run marqué en échec."
        )
    if summary["en_sommeil"]:
        # Run en rouge tant qu'une source dort : l'alerte reste visible dans Prefect
        # jusqu'à la réparation (corriger l'URL dans sources.csv).
        raise RuntimeError(
            f"Source(s) en sommeil après 3 échecs : {', '.join(summary['en_sommeil'])}."
            " Vérifier l'URL dans sources.csv."
        )
    failed = [check["id"] for check in cleaning["controles"] if not check["ok"]]
    if failed:
        raise RuntimeError(f"Contrôle(s) qualité en échec : {', '.join(failed)}.")
    return summary | {"nettoyage": {k: cleaning[k] for k in ("entres", "gardes", "rejetes")}}


@task(name="regroupement-thematique")
def regroupement() -> dict:
    """Embeddings, BERTopic, nommage ; le run est tracé dans la table runs."""
    result = run_daily_themes()
    create_markdown_artifact(
        key="themes-du-jour", markdown=themes_markdown(result), description="Thèmes du jour"
    )
    create_table_artifact(
        key="metriques-themes",
        table=[{"metrique": k, "valeur": v} for k, v in result["metriques"].items()],
        description=f"Métriques du run {result['run_id']}",
    )
    return result


@flow(name="themes-du-jour")
def themes_du_jour(
    sources: str = "sources.csv",
    output: str = "/data/articles_bruts",
    rapports: str = "/data/rapports",
) -> dict:
    # Nettoyage d'abord (il ne traite que les nouveaux bruts) : on regroupe des données à jour.
    nettoyage(output, rapports, sources)
    result = regroupement()
    get_run_logger().info(
        "Run %s : %s articles, %s", result["run_id"], result["nb_articles"], result["metriques"]
    )
    return {k: result[k] for k in ("run_id", "nb_articles", "metriques", "evaluation")}


@task(name="edition-controles-publication")
def edition(site: str, refusees: str, controle_horaire: bool, durees: dict) -> dict:
    """Génère l'édition, applique les contrôles E01-E07, publie ou met de côté (table editions)."""
    result = run_daily_edition(Path(site), Path(refusees), controle_horaire, durees)
    create_table_artifact(
        key="controles-edition", table=result["controles"], description="Contrôles en sortie"
    )
    create_table_artifact(
        key="metriques-edition",
        table=[{"metrique": k, "valeur": v} for k, v in result["metriques"].items()],
        description=f"Édition du {result['date_edition']} : {result['statut']}",
    )
    return result


@flow(name="edition-du-matin")
def edition_du_matin(
    sources: str = "sources.csv",
    output: str = "/data/articles_bruts",
    rapports: str = "/data/rapports",
    site: str = "/data/site",
    refusees: str = "/data/editions-refusees",
    controle_horaire: bool = True,
) -> dict:
    """Sans geste humain chaque matin ; à la main : controle_horaire=False (essai, E06 ignoré)."""
    logger = get_run_logger()
    t0 = time.monotonic()
    nettoyage(output, rapports, sources)
    t1 = time.monotonic()
    try:
        themes = regroupement()
        logger.info("Run %s : verdict %s", themes["run_id"], themes["evaluation"]["verdict"])
    except Exception as exc:  # l'édition le dira (E07) et sera tracée
        logger.error("Regroupement en échec : %s", exc)
    t2 = time.monotonic()
    durees = {
        "duree_nettoyage_s": round(t1 - t0, 3),
        "duree_regroupement_s": round(t2 - t1, 3),
    }
    result = edition(site, refusees, controle_horaire, durees)
    if result["statut"] != "publiee":
        failed = [c["id"] for c in result["controles"] if not c["ok"]]
        # Run en rouge dans Prefect : la trace dit pourquoi (le TD 8 fera sonner l'alerte).
        raise RuntimeError(f"Édition refusée par les contrôles : {', '.join(failed)}.")
    return {k: result[k] for k in ("date_edition", "statut", "chemin", "metriques")}


if __name__ == "__main__":
    serve(
        collecte.to_deployment(name="collecte-toutes-les-30-min", interval=INTERVAL_SECONDS),
        # Une fois par jour, sans geste humain : regroupement, édition, contrôles, publication.
        edition_du_matin.to_deployment(
            name="edition-7h", schedule=Cron("0 7 * * *", timezone="Europe/Paris")
        ),
        # Sans planification : relancer les thèmes seuls depuis l'interface si besoin.
        themes_du_jour.to_deployment(name="themes-a-la-demande"),
    )
