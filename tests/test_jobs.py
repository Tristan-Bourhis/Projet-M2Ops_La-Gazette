"""Jobs de production : heure de l'édition (hiver/été) et codes de sortie."""

import sys
import types
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest

from gazette import jobs
from gazette.edition import BlobSite, Publisher

P = Path("x")


@pytest.mark.parametrize(
    ("utc", "expected"),
    [
        (datetime(2027, 1, 15, 6, 0, tzinfo=UTC), True),  # hiver : 7 h à Paris
        (datetime(2027, 1, 15, 5, 0, tzinfo=UTC), False),  # hiver : 6 h
        (datetime(2027, 7, 15, 5, 0, tzinfo=UTC), True),  # été : 7 h à Paris
        (datetime(2027, 7, 15, 6, 0, tzinfo=UTC), False),  # été : 8 h
    ],
)
def test_edition_runs_only_at_7_in_paris_whatever_the_season(utc, expected):
    assert jobs.is_edition_time(utc) is expected


@pytest.fixture
def fake_pipeline(monkeypatch):
    calls = []
    monkeypatch.setattr(jobs, "run_cleaning", lambda *a: calls.append("nettoyage"))
    themes = types.ModuleType("gazette.themes")
    themes.run_daily_themes = lambda: (
        calls.append("themes")
        or {
            "run_id": 1,
            "evaluation": {"verdict": "candidat"},
        }
    )
    monkeypatch.setitem(sys.modules, "gazette.themes", themes)
    state = {"statut": "publiee"}

    def fake_edition(site, refused, deadline, durees):
        calls.append(("edition", deadline, sorted(durees)))
        return {"statut": state["statut"], "controles": [{"id": "E07_themes_du_jour", "ok": False}]}

    monkeypatch.setattr("gazette.edition.run_daily_edition", fake_edition)
    return calls, state


def test_wrong_hour_does_nothing(fake_pipeline):
    calls, _ = fake_pipeline
    assert jobs.edition(P, P, P, P, P, now=datetime(2027, 1, 15, 5, 0, tzinfo=UTC)) is None
    assert calls == []


def test_edition_chain_runs_in_order_and_traces_durations(fake_pipeline):
    calls, _ = fake_pipeline
    jobs.edition(P, P, P, P, P, now=datetime(2027, 1, 15, 6, 0, tzinfo=UTC))
    durees = ["duree_nettoyage_s", "duree_regroupement_s", "execution", "image"]
    assert calls == ["nettoyage", "themes", ("edition", True, durees)]


def test_edition_records_the_image_in_service(fake_pipeline, monkeypatch):
    calls, _ = fake_pipeline
    seen = {}
    monkeypatch.setenv("GAZETTE_IMAGE", "ghcr.io/x/gazette:20270115-abc1234")

    def capture(site, refused, deadline, durees):
        seen.update(durees)
        return {"statut": "publiee", "controles": []}

    monkeypatch.setattr("gazette.edition.run_daily_edition", capture)
    jobs.edition(P, P, P, P, P, essai=True)
    assert seen["image"] == "ghcr.io/x/gazette:20270115-abc1234"


def test_manual_trial_runs_now_without_the_7_30_check(fake_pipeline):
    calls, _ = fake_pipeline
    jobs.edition(P, P, P, P, P, essai=True, now=datetime(2027, 1, 15, 14, 0, tzinfo=UTC))
    assert calls[-1][:2] == ("edition", False)


def test_refused_edition_fails_the_job(fake_pipeline, monkeypatch):
    _, state = fake_pipeline
    state["statut"] = "refusee"
    with pytest.raises(jobs.JobFailed, match="E07_themes_du_jour"):
        jobs.edition(P, P, P, P, P, essai=True)
    monkeypatch.setattr(jobs, "edition", lambda *a: (_ for _ in ()).throw(jobs.JobFailed("x")))
    assert jobs.main(["edition", "--essai"]) == 1


def test_collecte_fails_when_no_source_answered(monkeypatch):
    summary = {"sources": 8, "ok": 0, "en_sommeil": []}
    monkeypatch.setattr(jobs, "run_collection", lambda *a: summary)
    cleaning = {"entres": 0, "gardes": 0, "rejetes": 0, "controles": []}
    monkeypatch.setattr(jobs, "run_cleaning", lambda *a: cleaning)
    with pytest.raises(jobs.JobFailed, match="Aucune source"):
        jobs.collecte(P, P, P)
    summary["ok"] = 8
    assert jobs.collecte(P, P, P) is summary


def test_blob_site_puts_html_with_the_sas_and_retries_server_errors(monkeypatch):
    monkeypatch.setattr("gazette.edition.clock_time.sleep", lambda s: None)
    seen = []

    def handler(request):
        seen.append(request)
        return httpx.Response(503 if len(seen) == 1 else 201)

    site = BlobSite(
        "https://acct.blob.core.windows.net/$web",
        "?sv=2022&sig=abc",
        "https://acct.z6.web.core.windows.net",
        client=httpx.Client(transport=httpx.MockTransport(handler)),
    )
    site.write("index.html", "<p>é</p>", cache_seconds=300)
    assert len(seen) == 2
    request = seen[-1]
    assert str(request.url) == "https://acct.blob.core.windows.net/$web/index.html?sv=2022&sig=abc"
    assert request.method == "PUT" and request.content == "<p>é</p>".encode()
    assert request.headers["x-ms-blob-type"] == "BlockBlob"
    assert request.headers["x-ms-blob-content-type"] == "text/html; charset=utf-8"
    assert site.url("index.html") == "https://acct.z6.web.core.windows.net/index.html"


def test_blob_site_raises_on_refused_upload():
    client = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(403)))
    with pytest.raises(httpx.HTTPStatusError):
        BlobSite("https://a/$web", "sig=x", client=client).write("index.html", "x", 300)


def test_archives_list_comes_from_the_published_days(tmp_path):
    written = {}

    class FakeSite:
        def write(self, path, text, cache_seconds):
            written[path] = (text, cache_seconds)

    from datetime import date

    Publisher(FakeSite(), tmp_path).publish(
        date(2027, 2, 9), '<a href="archives.html">', [date(2027, 2, 8)]
    )
    assert list(written) == ["editions/2027-02-09.html", "index.html", "archives.html"]
    archives = written["archives.html"][0]
    assert archives.index("2027-02-09") < archives.index("2027-02-08")
    assert written["editions/2027-02-09.html"][0] == '<a href="../archives.html">'
    assert written["index.html"][1] == 300 and written["editions/2027-02-09.html"][1] == 86400
