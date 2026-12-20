"""Édition de 7 h : génération, contrôles bloquants (un test par contrôle), publication."""

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from gazette.edition import (
    SCHEMA,
    LocalPublisher,
    MemoryEditionStore,
    build_edition,
    check_edition,
    load_config,
    render_html,
    run_edition,
)

CONFIG = load_config(Path(__file__).parents[1] / "config" / "edition.yaml")
NOW = datetime(2026, 12, 9, 6, 2, tzinfo=UTC)  # 7 h 02 à Paris
END = datetime(2026, 12, 9, 6, 0, tzinfo=UTC)  # regroupement de 7 h
TYPES = {
    "La Dépêche du Midi": "PQR",
    "Ouest-France": "PQR",
    "Dernières Nouvelles d’Alsace": "PQR",
    "Midi Libre": "PQR",
    "Le Monde": "PQN",
    "Le Figaro": "PQN",
    "Libération": "PQN",
    "La Croix": "PQN",
}
SOURCES = sorted(TYPES)


def dataset(n_articles=120, run_end=END):
    """3 thèmes (30, 20 et 10 articles), le reste en bruit, 8 sources."""
    run = {"id": 42, "fenetre_debut": run_end - timedelta(days=1), "fenetre_fin": run_end}
    run["version"] = "283e984d1bf56dae3a40745054e8de515ddb04ee3fb74cfaa868717761865b1d"
    themes = [
        {"id": 1, "nom": "Tempête", "mots_cles": ["tempête", "vent"], "taille": 20},
        {"id": 2, "nom": "Biathlon", "mots_cles": ["biathlon"], "taille": 30},
        {"id": 3, "nom": "Budget", "mots_cles": ["budget"], "taille": 10},
    ]
    sizes = {1: 20, 2: 30, 3: 10}
    articles, i = [], 0
    for theme_id, size in sizes.items():
        for _ in range(size):
            articles.append(article(i, theme_id, probabilite=1 - i / 1000))
            i += 1
    while i < n_articles:
        articles.append(article(i, None))
        i += 1
    return run, themes, articles


def article(i, theme_id, probabilite=None, age=timedelta(hours=2)):
    return {
        "theme_id": theme_id,
        "probabilite": probabilite,
        "titre": f"Titre {i}",
        "lien": f"https://exemple.fr/{i}",
        "source": SOURCES[i % len(SOURCES)],
        "publie_le": NOW - age - timedelta(minutes=i),
    }


def good_edition():
    run, themes, articles = dataset()
    return build_edition(run, themes, articles, TYPES, NOW, CONFIG)


def by_id(checks):
    return {check.id: check for check in checks}


def test_good_edition_passes_every_check_and_is_ordered():
    edition = good_edition()
    checks = check_edition(edition, NOW, CONFIG)
    assert [c.id for c in checks if not c.ok] == []
    assert len(checks) == 7
    assert [t["nom"] for t in edition["themes"]] == ["Biathlon", "Tempête", "Budget"]
    assert [t["rang"] for t in edition["themes"]] == [1, 2, 3]
    assert all(len(t["titres"]) == 5 for t in edition["themes"])
    # Les titres affichés sont les plus représentatifs (probabilité décroissante).
    assert edition["themes"][0]["titres"][0]["titre"] == "Titre 20"
    cov = edition["couverture"]
    assert (cov["articles"], cov["articles_en_bruit"], cov["themes"]) == (120, 60, 3)
    assert (cov["sources_pqr"], cov["sources_pqn"]) == (4, 4)


def test_old_articles_are_not_displayed():
    run, themes, articles = dataset()
    old = article(999, 2, probabilite=1.0, age=timedelta(hours=25))
    edition = build_edition(run, themes, articles + [old], TYPES, NOW, CONFIG)
    assert all(a["titre"] != "Titre 999" for t in edition["themes"] for a in t["titres"])


def test_e01_refuses_an_article_older_than_24_hours():
    edition = good_edition()
    edition["themes"][0]["titres"][0]["publie_le"] = NOW - timedelta(hours=25)
    check = by_id(check_edition(edition, NOW, CONFIG))["E01_fraicheur"]
    assert not check.ok and check.valeur == 25.0


def test_e02_refuses_a_theme_without_enough_titles():
    edition = good_edition()
    edition["themes"][2]["titres"] = edition["themes"][2]["titres"][:2]
    check = by_id(check_edition(edition, NOW, CONFIG))["E02_aucun_theme_vide"]
    assert not check.ok and check.detail == "#3 (2)"


def test_e02_refuses_an_edition_without_theme():
    run, _, articles = dataset()
    edition = build_edition(run, [], articles, TYPES, NOW, CONFIG)
    check = by_id(check_edition(edition, NOW, CONFIG))["E02_aucun_theme_vide"]
    assert not check.ok and check.detail == "aucun thème"


def test_e03_refuses_a_duplicate_link():
    edition = good_edition()
    edition["themes"][1]["titres"][0]["lien"] = edition["themes"][0]["titres"][0]["lien"]
    check = by_id(check_edition(edition, NOW, CONFIG))["E03_aucun_doublon_lien"]
    assert not check.ok and check.valeur == 1


def test_e04_refuses_too_few_articles():
    run, themes, articles = dataset(n_articles=99)
    edition = build_edition(run, themes, articles, TYPES, NOW, CONFIG)
    check = by_id(check_edition(edition, NOW, CONFIG))["E04_articles_min"]
    assert not check.ok and (check.valeur, check.seuil) == (99, 100)


def test_e05_refuses_too_few_sources():
    run, themes, articles = dataset()
    for a in articles:
        if a["source"] in ("La Croix", "Le Figaro", "Libération"):
            a["source"] = "Le Monde"
    edition = build_edition(run, themes, articles, TYPES, NOW, CONFIG)
    check = by_id(check_edition(edition, NOW, CONFIG))["E05_sources_min"]
    assert not check.ok and check.valeur == 5


def test_e06_refuses_a_generation_finished_after_7_30():
    edition = good_edition()
    late = datetime(2026, 12, 9, 6, 31, tzinfo=UTC)  # 7 h 31 à Paris
    assert not by_id(check_edition(edition, late, CONFIG))["E06_avant_heure_limite"].ok
    # Essai lancé à la main : le contrôle horaire ne s'applique pas, il le dit.
    trial = by_id(check_edition(edition, late, CONFIG, deadline=False))["E06_avant_heure_limite"]
    assert trial.ok and "non applicable" in trial.detail


def test_e07_refuses_themes_from_an_old_run():
    run, themes, articles = dataset(run_end=END - timedelta(hours=30))
    edition = build_edition(run, themes, articles, TYPES, NOW, CONFIG)
    check = by_id(check_edition(edition, NOW, CONFIG))["E07_themes_du_jour"]
    assert not check.ok and check.valeur == 30.03


def test_e07_refuses_when_no_run_was_ever_published():
    edition = build_edition(None, [], [], TYPES, NOW, CONFIG)
    failed = {c.id for c in check_edition(edition, NOW, CONFIG) if not c.ok}
    assert {"E02_aucun_theme_vide", "E04_articles_min", "E07_themes_du_jour"} <= failed


def test_html_follows_the_contract_and_escapes_titles():
    run, themes, articles = dataset()
    articles[20]["titre"] = '<script>alert("x")</script>'
    page = render_html(build_edition(run, themes, articles, TYPES, NOW, CONFIG))
    assert f'<meta name="gazette:schema" content="{SCHEMA}">' in page
    assert '<meta name="gazette:date" content="2026-12-09">' in page
    assert page.count('<section class="theme"') == 3
    assert page.count('<li class="titre"') == 15
    assert 'id="couverture" data-articles="120"' in page
    assert "<script>" not in page and "&lt;script&gt;" in page
    assert "mercredi 9 décembre 2026" in page and "283e984d1bf5" in page


def store_with(run_end=END):
    run, themes, articles = dataset(run_end=run_end)
    return MemoryEditionStore(run, themes, articles, TYPES)


def test_published_edition_is_archived_with_a_stable_url(tmp_path):
    store = store_with()
    publisher = LocalPublisher(tmp_path / "site", tmp_path / "refusees")
    result = run_edition(store, publisher, CONFIG, clock=lambda: NOW, durees={"x_s": 1})
    assert result["statut"] == "publiee"
    assert result["chemin"] == "editions/2026-12-09.html"
    site = tmp_path / "site"
    assert (site / "index.html").read_text() == render_html(good_edition())
    assert 'href="../archives.html"' in (site / "editions" / "2026-12-09.html").read_text()
    assert "editions/2026-12-09.html" in (site / "archives.html").read_text()
    row = store.editions[0]
    assert (row["statut"], row["run_id"], row["metriques"]["x_s"]) == ("publiee", 42, 1)
    assert row["metriques"]["heure_publication"] == "07:02:00"


def test_refused_edition_is_kept_aside_and_never_replaces_the_published_one(tmp_path):
    publisher = LocalPublisher(tmp_path / "site", tmp_path / "refusees")
    run_edition(store_with(), publisher, CONFIG, clock=lambda: NOW)
    yesterday = (tmp_path / "site" / "index.html").read_text()

    tomorrow = NOW + timedelta(days=1)
    store = store_with()  # pas de nouveau run : thèmes d'hier
    result = run_edition(store, publisher, CONFIG, clock=lambda: tomorrow)
    assert result["statut"] == "refusee"
    assert (tmp_path / "site" / "index.html").read_text() == yesterday
    assert not (tmp_path / "site" / "editions" / "2026-12-10.html").exists()
    assert Path(result["chemin"]).parent == tmp_path / "refusees"
    failed = [c["id"] for c in store.editions[0]["controles"] if not c["ok"]]
    assert "E07_themes_du_jour" in failed and store.editions[0]["chemin"] is None


@pytest.mark.parametrize("deadline", [True, False])
def test_run_edition_records_the_check_mode(tmp_path, deadline):
    store = store_with()
    late = datetime(2026, 12, 9, 6, 45, tzinfo=UTC)
    run_edition(
        store, LocalPublisher(tmp_path / "s", tmp_path / "r"), CONFIG, lambda: late, deadline
    )
    assert store.editions[0]["statut"] == ("refusee" if deadline else "publiee")
