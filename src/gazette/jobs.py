"""Points d'entrée des jobs planifiés en production (Azure Container Apps, TD 7).

En production, pas de serveur Prefect permanent (il coûterait un conteneur allumé jour et
nuit) : chaque job est une commande qui démarre, travaille, s'arrête. L'historique est en
base (runs, controles_qualite, editions) et dans les journaux du job.

    python -m gazette.jobs collecte            # toutes les 30 min
    python -m gazette.jobs edition             # cron à 5 h et 6 h UTC : ne part qu'à 7 h à Paris
    python -m gazette.jobs edition --essai     # à la main : tout de suite, E06 non applicable

Le cron de Container Apps est en UTC : 7 h à Paris = 6 h UTC en hiver, 5 h UTC en été. Le job
est donc déclenché aux deux heures et ne travaille que si l'heure locale est 7 h : le
changement d'heure n'a besoin d'aucun geste humain.

Journaux en JSON avec l'id de run (``execution``) et métriques métier poussées par étape
(``evenement = metriques``) : voir ``gazette.observability`` et ``docs/supervision.md``.
"""

import argparse
import logging
import os
import time
from datetime import UTC, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from gazette.clean import run_cleaning
from gazette.collect import run_collection
from gazette.observability import JobTimer, execution_id, push_metrics, setup_logging

logger = logging.getLogger("gazette.jobs")
PARIS = ZoneInfo("Europe/Paris")
EDITION_HOUR = 7


class JobFailed(RuntimeError):
    """Le job se termine en échec (code 1) : visible dans l'historique des exécutions."""


def collecte(sources: Path, output: Path, rapports: Path) -> dict:
    """Mêmes règles que le flow Prefect `collecte` (src/gazette/flows.py)."""
    t0 = time.monotonic()
    summary = run_collection(sources, output)
    t1 = time.monotonic()
    cleaning = run_cleaning(output, rapports, sources)
    t2 = time.monotonic()
    push_metrics(
        "collecte",
        **{k: v for k, v in summary.items() if k != "en_sommeil"},
        sources_en_sommeil=len(summary["en_sommeil"]),
        noms_en_sommeil=summary["en_sommeil"],
        duree_s=round(t1 - t0, 3),
    )
    push_metrics(
        "nettoyage",
        entres=cleaning["entres"],
        gardes=cleaning["gardes"],
        rejetes=cleaning["rejetes"],
        par_regle=cleaning.get("par_regle", {}),
        controles_ko=[c["id"] for c in cleaning.get("controles", []) if not c["ok"]],
        **cleaning.get("metriques", {}),
        duree_s=round(t2 - t1, 3),
    )
    if not summary["sources"] and not summary["en_sommeil"]:
        raise JobFailed("Aucune source active : vérifier sources.csv.")
    if summary["sources"] and not summary["ok"]:
        raise JobFailed("Aucune source n'a répondu (réseau ?) : exécution en échec.")
    if summary["en_sommeil"]:
        raise JobFailed(
            f"Source(s) en sommeil après 3 échecs : {', '.join(summary['en_sommeil'])}."
        )
    failed = [check["id"] for check in cleaning["controles"] if not check["ok"]]
    if failed:
        raise JobFailed(f"Contrôle(s) qualité en échec : {', '.join(failed)}.")
    return summary


def is_edition_time(now: datetime) -> bool:
    return now.astimezone(PARIS).hour == EDITION_HOUR


def edition(
    sources: Path,
    output: Path,
    rapports: Path,
    site: Path,
    refusees: Path,
    essai: bool = False,
    now: datetime | None = None,
) -> dict | None:
    """Nettoyage → regroupement évalué → édition → contrôles → publication."""
    now = now or datetime.now(UTC)
    if not essai and not is_edition_time(now):
        logger.info(
            "Il est %s à Paris : pas l'heure de l'édition.", f"{now.astimezone(PARIS):%H:%M}"
        )
        return None
    from gazette.edition import run_daily_edition
    from gazette.themes import run_daily_themes  # PyTorch : chargé seulement ici

    t0 = time.monotonic()
    run_cleaning(output, rapports, sources)
    t1 = time.monotonic()
    try:
        themes = run_daily_themes()
        logger.info("Run %s : verdict %s", themes["run_id"], themes["evaluation"]["verdict"])
        evaluation = themes.get("evaluation", {})
        push_metrics(
            "modele",
            run_id=themes.get("run_id"),
            nb_articles=themes.get("nb_articles"),
            **themes.get("metriques", {}),
            verdict=evaluation.get("verdict"),
            raisons=evaluation.get("raisons", []),
            version=evaluation.get("version"),
            duree_s=round(time.monotonic() - t1, 3),
        )
    except Exception as exc:  # l'édition le dira (E07) et sera tracée en table editions
        logger.exception("Regroupement en échec : %s", exc)
        push_metrics("modele", verdict="echec", erreur=str(exc))
    t2 = time.monotonic()
    durees = {"duree_nettoyage_s": round(t1 - t0, 3), "duree_regroupement_s": round(t2 - t1, 3)}
    # Image en service (tag GHCR horodaté + commit) : mesure du délai commit → édition.
    durees["image"] = os.environ.get("GAZETTE_IMAGE")
    # Id de run des journaux : relie la ligne de la table editions à ses journaux.
    durees["execution"] = execution_id()
    result = run_daily_edition(site, refusees, deadline=not essai, durees=durees)
    failed = [c["id"] for c in result.get("controles", []) if not c["ok"]]
    couverture = result.get("couverture") or {}
    push_metrics(
        "edition",
        statut=result["statut"],
        essai=essai,
        date_edition=result.get("date_edition"),
        run_id=result.get("run_id"),
        version_modele=result.get("version_modele"),
        controles_ko=failed,
        sources=len(couverture.get("sources", [])),
        articles_en_bruit=couverture.get("articles_en_bruit"),
        **{k: v for k, v in (result.get("metriques") or {}).items() if k != "execution"},
        duree_totale_s=round(time.monotonic() - t0, 3),
    )
    if result["statut"] != "publiee":
        raise JobFailed(f"Édition refusée par les contrôles : {', '.join(failed)}.")
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Jobs planifiés de La Gazette.")
    parser.add_argument("job", choices=["collecte", "edition"])
    parser.add_argument("--sources", type=Path, default=Path("sources.csv"))
    parser.add_argument("--output", type=Path, default=Path("/data/articles_bruts"))
    parser.add_argument("--rapports", type=Path, default=Path("/data/rapports"))
    parser.add_argument("--site", type=Path, default=Path("/data/site"))
    parser.add_argument("--refusees", type=Path, default=Path("/data/editions-refusees"))
    parser.add_argument("--essai", action="store_true", help="édition : tout de suite, E06 ignoré")
    args = parser.parse_args(argv)
    name = "edition-essai" if args.job == "edition" and args.essai else args.job
    setup_logging(name)
    timer = JobTimer(name)
    try:
        if args.job == "collecte":
            collecte(args.sources, args.output, args.rapports)
        else:
            edition(args.sources, args.output, args.rapports, args.site, args.refusees, args.essai)
    except JobFailed as exc:
        logger.error("%s", exc)
        return timer.finish(1, str(exc))
    except Exception as exc:  # panne imprévue : tracée en JSON, avec la pile
        logger.exception("Job en échec : %s", exc)
        return timer.finish(1, f"{type(exc).__name__} : {exc}")
    return timer.finish(0)


if __name__ == "__main__":
    raise SystemExit(main())
