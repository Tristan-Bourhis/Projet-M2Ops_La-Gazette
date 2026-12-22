"""TD 8 : le tableau de bord est en code, à jour, et couvre ce que demande la consigne."""

import importlib.util
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
JSON_PATH = ROOT / "infra/azure/dashboard.workbook.json"


def load_builder():
    spec = importlib.util.spec_from_file_location(
        "dashboard_build", ROOT / "infra/azure/dashboard/build.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_committed_json_is_the_built_one():
    built = load_builder().workbook()
    assert json.loads(JSON_PATH.read_text(encoding="utf-8")) == built, (
        "Relancer : python infra/azure/dashboard/build.py"
    )


def test_sections_required_by_the_td_are_present():
    titles = " ".join(
        item["content"].get("json", "") + item["content"].get("title", "")
        for item in load_builder().workbook()["items"]
    )
    for expected in (
        "aujourd'hui",
        "Par étape",
        "Par source",
        "Machine et coût",
        "Modèle sur 30 jours",
        "SLO",
        "sécurité",
    ):
        assert expected in titles


def test_log_queries_read_the_json_logs_and_have_a_title():
    workbook = load_builder().workbook()
    queries = [i["content"] for i in workbook["items"] if i["type"] == 3]
    assert len(queries) >= 10
    names = [i["name"] for i in workbook["items"]]
    assert len(names) == len(set(names))
    for content in queries:
        assert content["title"]
        if content["queryType"] == 0:
            assert "parse_json(Log_s)" in content["query"]
            assert content["crossComponentResources"] == ["__WORKSPACE_ID__"]
            # chaque champ lu dans d.* est un champ réellement émis par les jobs
            fields = set(re.findall(r"\bd\.(\w+)", content["query"]))
            assert fields <= EMITTED, fields - EMITTED


EMITTED = {
    # observability.JsonFormatter
    "evenement", "etape", "execution", "niveau", "job", "exception",
    # job_fin
    "statut", "duree_s", "cpu_s", "memoire_max_mo",
    # source (collect.py)
    "source", "ecrits", "recus", "duree_ms",
    # metriques collecte
    "ok",
    # metriques edition
    "essai", "heure_publication", "themes", "articles", "sources", "controles_ko",
    "version_modele", "duree_nettoyage_s", "duree_regroupement_s", "duree_generation_s",
    "duree_controles_s", "duree_publication_s", "duree_totale_s",
    # metriques modele
    "mode", "run_id", "nb_articles", "taille_mediane", "part_bruit", "silhouette", "verdict",
    "raisons", "version",
    # metriques sauvegarde / restauration (backup.py)
    "lignes", "editions", "octets", "ecarts",
}  # fmt: skip


def test_bicep_loads_the_json_and_replaces_the_placeholders():
    bicep = (ROOT / "infra/azure/dashboard.bicep").read_text()
    assert "loadTextContent('dashboard.workbook.json')" in bicep
    text = JSON_PATH.read_text()
    assert "__WORKSPACE_ID__" in text and "__DB_ID__" in text
    assert "'__WORKSPACE_ID__'" in bicep and "'__DB_ID__'" in bicep


def test_two_real_alerts_with_recipients_and_a_runbook():
    bicep = (ROOT / "infra/azure/alerts.bicep").read_text()
    queries = sorted((ROOT / "infra/azure/alerts").glob("*.kql"))
    assert len(queries) >= 2
    for path in queries:
        assert f"loadTextContent('alerts/{path.name}')" in bicep
        assert "docs/runbook.md" in path.read_text()
    assert "emailReceivers" in bicep and "param alertEmails array" in bicep
    runbook = (ROOT / "docs/runbook.md").read_text()
    for name in ("edition-non-publiee", "collecte-silencieuse"):
        assert f"gazette-{name}" in runbook
