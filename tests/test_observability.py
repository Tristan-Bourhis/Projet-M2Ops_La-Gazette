"""TD 8 : journaux JSON avec id de run, métriques métier poussées par étape."""

import io
import json
import logging
import sys
import types
from datetime import UTC, datetime
from pathlib import Path

import pytest

from gazette import jobs, observability

P = Path("x")


@pytest.fixture
def lines(monkeypatch):
    """Capture la sortie JSON comme Log Analytics la reçoit."""
    monkeypatch.setitem(observability._STATE, "execution", "")
    monkeypatch.setenv("CONTAINER_APP_JOB_EXECUTION_NAME", "gazette-edition-abc12")
    monkeypatch.setenv("GAZETTE_IMAGE", "ghcr.io/x/gazette:20270208-abc1234")
    stream = io.StringIO()
    root = logging.getLogger()
    saved = (list(root.handlers), root.level)
    observability.setup_logging("edition", stream=stream)
    yield lambda: [json.loads(line) for line in stream.getvalue().splitlines()]
    root.handlers[:] = saved[0]
    root.setLevel(saved[1])


def test_every_line_is_json_with_the_run_id(lines):
    logging.getLogger("gazette.x").info("texte libre : %s", 3)
    logging.getLogger("gazette.x").warning(json.dumps({"evenement": "source", "source": "Ouest"}))
    try:
        raise ValueError("boum")
    except ValueError:
        logging.getLogger("gazette.x").exception("plantage")
    texte, source, erreur = lines()
    for line in (texte, source, erreur):
        assert line["execution"] == "gazette-edition-abc12"
        assert line["job"] == "edition" and line["image"].endswith("abc1234")
    assert texte["evenement"] == "message" and texte["message"] == "texte libre : 3"
    assert source["evenement"] == "source" and source["niveau"] == "WARNING"
    assert "ValueError: boum" in erreur["exception"]


def test_local_run_id_without_azure(monkeypatch):
    monkeypatch.setitem(observability._STATE, "execution", "")
    monkeypatch.delenv("CONTAINER_APP_JOB_EXECUTION_NAME", raising=False)
    first = observability.execution_id()
    assert first.startswith("local-") and observability.execution_id() == first


def test_collecte_pushes_business_metrics(lines, monkeypatch):
    summary = {"sources": 8, "ok": 7, "echecs": 1, "recus": 90, "ecrits": 12, "en_sommeil": []}
    monkeypatch.setattr(jobs, "run_collection", lambda *a: summary)
    cleaning = {
        "entres": 12,
        "gardes": 10,
        "rejetes": 2,
        "par_regle": {"R03": 2},
        "controles": [{"id": "Q1", "ok": True}, {"id": "Q2", "ok": False}],
        "metriques": {"taux_rejet_jour": 0.1},
    }
    monkeypatch.setattr(jobs, "run_cleaning", lambda *a: cleaning)
    with pytest.raises(jobs.JobFailed):
        jobs.collecte(P, P, P)
    metrics = {m["etape"]: m for m in lines() if m["evenement"] == "metriques"}
    assert metrics["collecte"]["ecrits"] == 12 and metrics["collecte"]["sources_en_sommeil"] == 0
    assert metrics["nettoyage"]["controles_ko"] == ["Q2"]
    assert metrics["nettoyage"]["taux_rejet_jour"] == 0.1
    assert metrics["collecte"]["duree_s"] >= 0


def test_edition_pushes_model_and_edition_metrics_and_records_the_run_id(lines, monkeypatch):
    monkeypatch.setattr(jobs, "run_cleaning", lambda *a: None)
    themes = types.ModuleType("gazette.themes")
    themes.run_daily_themes = lambda: {
        "run_id": 4,
        "nb_articles": 533,
        "metriques": {"themes": 26, "silhouette": 0.15, "part_bruit": 0.3},
        "evaluation": {"verdict": "candidat", "version": "283e984d1bf5"},
    }
    monkeypatch.setitem(sys.modules, "gazette.themes", themes)
    seen = {}

    def fake_edition(site, refused, deadline, durees):
        seen.update(durees)
        return {
            "statut": "publiee",
            "date_edition": "2027-02-08",
            "run_id": 4,
            "controles": [{"id": "E01_fraicheur", "ok": True}],
            "couverture": {"sources": ["A", "B"], "articles_en_bruit": 5},
            "metriques": durees | {"themes": 26, "heure_publication": "07:01:47"},
        }

    monkeypatch.setattr("gazette.edition.run_daily_edition", fake_edition)
    jobs.edition(P, P, P, P, P, now=datetime(2027, 2, 8, 6, 0, tzinfo=UTC))
    assert seen["execution"] == "gazette-edition-abc12"  # relie la table editions aux journaux
    metrics = {m["etape"]: m for m in lines() if m["evenement"] == "metriques"}
    assert metrics["modele"]["silhouette"] == 0.15 and metrics["modele"]["verdict"] == "candidat"
    edition = metrics["edition"]
    assert edition["statut"] == "publiee" and edition["sources"] == 2
    assert edition["heure_publication"] == "07:01:47" and edition["controles_ko"] == []
    assert "duree_regroupement_s" in edition and "duree_totale_s" in edition


def test_job_end_is_logged_with_status_and_duration(monkeypatch, capsys):
    monkeypatch.setitem(observability._STATE, "execution", "")
    root = logging.getLogger()
    saved = list(root.handlers)
    monkeypatch.setattr(jobs, "edition", lambda *a: (_ for _ in ()).throw(RuntimeError("base")))
    try:
        assert jobs.main(["edition", "--essai"]) == 1
    finally:
        root.handlers[:] = saved
    out = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert out[0]["evenement"] == "job_debut" and out[0]["job"] == "edition-essai"
    fin = out[-1]
    assert fin["evenement"] == "job_fin" and fin["statut"] == "echec" and fin["code"] == 1
    assert "RuntimeError" in fin["erreur"]
    assert any("exception" in line for line in out)  # la pile est dans les journaux
