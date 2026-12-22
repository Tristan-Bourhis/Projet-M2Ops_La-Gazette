"""Journaux JSON et métriques métier des jobs (TD 8).

Chaque ligne écrite sur la sortie standard est **un objet JSON** qui porte :

- ``execution`` : l'id de run, le nom de l'exécution Azure (variable
  ``CONTAINER_APP_JOB_EXECUTION_NAME``, posée par Container Apps), ou ``local-<hasard>`` hors
  Azure. Toutes les lignes d'un même passage partagent cet id ; il est aussi enregistré en
  base (``editions.metriques->>'execution'``), ce qui relie une édition à ses journaux ;
- ``job``, ``niveau``, ``logger``, ``ts`` (UTC) et l'image en service ;
- ``evenement`` : le nom de l'événement (``source``, ``nettoyage_termine``, ``metriques``…).

Les **métriques métier** sont *poussées* : un événement ``metriques`` par étape, avec les
valeurs à plat. Container Apps envoie la sortie standard dans Log Analytics, où le tableau de
bord et les alertes les lisent (catalogue dans ``docs/supervision.md``). Pas de serveur
``/metrics`` à garder allumé : les jobs ne vivent que quelques minutes.
"""

import json
import logging
import os
import resource
import secrets
import sys
import time
from datetime import UTC, datetime

_STATE = {"job": "", "execution": ""}
metrics_logger = logging.getLogger("gazette.metriques")


def execution_id() -> str:
    if not _STATE["execution"]:
        _STATE["execution"] = (
            os.environ.get("CONTAINER_APP_JOB_EXECUTION_NAME") or f"local-{secrets.token_hex(4)}"
        )
    return _STATE["execution"]


class JsonFormatter(logging.Formatter):
    """Une ligne = un objet JSON. Un message déjà en JSON (log_event) est fusionné tel quel."""

    def format(self, record: logging.LogRecord) -> str:
        line = {
            "ts": datetime.fromtimestamp(record.created, UTC).isoformat(timespec="milliseconds"),
            "niveau": record.levelname,
            "logger": record.name,
            "job": _STATE["job"],
            "execution": execution_id(),
            "image": os.environ.get("GAZETTE_IMAGE", ""),
        }
        message = record.getMessage()
        data = None
        if message.startswith("{"):
            try:
                data = json.loads(message)
            except ValueError:
                data = None
        if isinstance(data, dict):
            data.pop("ts", None)  # l'horodatage de la ligne fait foi
            line |= {"evenement": "message"} | data
        else:
            line |= {"evenement": "message", "message": message}
        if record.exc_info:
            line["exception"] = self.formatException(record.exc_info)
        return json.dumps(line, ensure_ascii=False, default=str)


def setup_logging(job: str, stream=None) -> None:
    """Remplace la configuration des journaux du processus : tout passe en JSON."""
    _STATE["job"] = job
    handler = logging.StreamHandler(stream or sys.stdout)
    handler.setFormatter(JsonFormatter())
    root = logging.getLogger()
    for old in list(root.handlers):
        root.removeHandler(old)
    root.addHandler(handler)
    root.setLevel(logging.INFO)
    logging.getLogger("httpx").setLevel(logging.WARNING)


def push_metrics(etape: str, **values) -> dict:
    """Pousse les métriques métier d'une étape (une ligne ``evenement = metriques``)."""
    record = {"evenement": "metriques", "etape": etape, **values}
    metrics_logger.info(json.dumps(record, ensure_ascii=False, default=str))
    return record


class JobTimer:
    """Encadre un job : ``job_debut`` puis ``job_fin`` (statut, durée, code de sortie)."""

    def __init__(self, job: str):
        self.job = job
        self.started = time.monotonic()
        metrics_logger.info(json.dumps({"evenement": "job_debut"}))

    def finish(self, code: int, erreur: str | None = None) -> int:
        record = {
            "evenement": "job_fin",
            "statut": "ok" if code == 0 else "echec",
            "code": code,
            "duree_s": round(time.monotonic() - self.started, 3),
        }
        # Mesures pour justifier les limites CPU/mémoire des jobs (docs/infra.md).
        usage = resource.getrusage(resource.RUSAGE_SELF)
        record["cpu_s"] = round(usage.ru_utime + usage.ru_stime, 2)
        record["memoire_max_mo"] = round(usage.ru_maxrss / 1024, 1)  # Linux : en Kio
        if erreur:
            record["erreur"] = erreur
        level = logging.INFO if code == 0 else logging.ERROR
        metrics_logger.log(level, json.dumps(record, ensure_ascii=False))
        return code
