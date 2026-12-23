"""TD 8 : sauvegarde puis restauration réelle sur PostgreSQL, vérifiée table par table."""

import os
from datetime import UTC, datetime
from pathlib import Path

import pytest

from gazette import backup

psycopg = pytest.importorskip("psycopg")
from psycopg.conninfo import conninfo_to_dict  # noqa: E402

from gazette.db import connect, migrate  # noqa: E402

URL = os.environ.get("TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not URL, reason="TEST_DATABASE_URL non défini")
NOW = datetime(2027, 2, 8, 2, 30, tzinfo=UTC)
TARGET_DB = "gazette_restauration_test"


@pytest.fixture
def source():
    if not conninfo_to_dict(URL).get("dbname", "").endswith("_test"):
        pytest.fail("TEST_DATABASE_URL doit viser une base dont le nom finit par _test.")
    with connect(URL) as conn:
        conn.execute("DROP SCHEMA public CASCADE; CREATE SCHEMA public")
        migrate(conn)
        conn.execute(
            "INSERT INTO sources (nom, type, url_flux) VALUES ('Ouest-France', 'PQR', 'https://o/rss'),"
            " ('Le Monde', 'PQN', 'https://m/rss')"
        )
        conn.execute(
            "INSERT INTO articles_propres (id, source, lien, titre, extrait, publie_le, cle_titre,"
            " brut, traite_le) VALUES ('a1', 'Le Monde', 'https://m/1', 'Titre « é » ; tab\tok',"
            " 'ligne\nsuivante', %s, 'titre', 'b', %s)",
            (NOW, NOW),
        )
        conn.execute("INSERT INTO embeddings VALUES ('a1', 'm@1', '{0.25,-1.5,3}', %s)", (NOW,))
        run = conn.execute(
            "INSERT INTO runs (lance_le, fenetre_debut, fenetre_fin, nb_articles, hash_entree,"
            " modele, parametres) VALUES (%s, %s, %s, 1, 'h', 'm@1', '{\"graine\": 42}')"
            " RETURNING id",
            (NOW, NOW, NOW),
        ).fetchone()["id"]
        theme = conn.execute(
            "INSERT INTO themes (run_id, nom, mots_cles, taille) VALUES (%s, 'T', '{a,b}', 1)"
            " RETURNING id",
            (run,),
        ).fetchone()["id"]
        conn.execute("INSERT INTO articles_themes VALUES (%s, 'a1', %s, 0.9)", (run, theme))
        conn.execute(
            "INSERT INTO editions (date_edition, run_id, statut, genere_le, publie_le, schema,"
            " controles, couverture, metriques, chemin) VALUES ('2027-02-08', %s, 'publiee',"
            " %s, %s, 'edition-html/1', '[]', '{}', '{}', 'editions/2027-02-08.html')",
            (run, NOW, NOW),
        )
        yield conn


@pytest.fixture
def target(source):
    source.execute(f"DROP DATABASE IF EXISTS {TARGET_DB}")
    source.execute(f"CREATE DATABASE {TARGET_DB}")
    with connect(backup.target_url(URL, TARGET_DB)) as conn:
        yield conn
    source.execute(f"DROP DATABASE IF EXISTS {TARGET_DB} WITH (FORCE)")


@pytest.fixture
def site(tmp_path, monkeypatch):
    monkeypatch.delenv("SITE_PUBLIC_URL", raising=False)
    (tmp_path / "site" / "editions").mkdir(parents=True)
    (tmp_path / "site" / "editions" / "2027-02-08.html").write_text("<h1>Édition</h1>")
    return tmp_path / "site"


def test_every_table_of_the_schema_is_backed_up(source):
    assert backup.database_tables(source) == set(backup.TABLES)


def test_backup_then_restore_gives_the_same_rows(source, target, site, tmp_path):
    root = tmp_path / "sauvegardes"
    manifest = backup.backup(source, root, site, NOW)
    folder = Path(manifest["dossier"])
    assert folder.name == "2027-02-08" and (folder / "editions/2027-02-08.html").exists()
    assert manifest["tables"]["articles_propres"]["lignes"] == 1
    assert manifest["editions"][0]["date"] == "2027-02-08"

    report = backup.restore(target, backup.resolve(root, "latest"))
    assert report["ok"], report["ecarts"]
    assert report["tables"]["embeddings"] == 1 and report["editions"] == 1
    row = target.execute("SELECT titre, extrait FROM articles_propres").fetchone()
    assert row == {"titre": "Titre « é » ; tab\tok", "extrait": "ligne\nsuivante"}
    vector = target.execute("SELECT vecteur FROM embeddings").fetchone()["vecteur"]
    assert vector == [0.25, -1.5, 3.0]
    # Séquences recalées : une nouvelle édition ne heurte pas un id restauré.
    new_id = target.execute(
        "INSERT INTO editions (date_edition, statut, genere_le, schema, controles, couverture,"
        " metriques) VALUES ('2027-02-09', 'refusee', now(), 's', '[]', '{}', '{}') RETURNING id"
    ).fetchone()["id"]
    assert new_id == 2


def test_restore_refuses_a_non_empty_database_and_a_tampered_file(source, target, site, tmp_path):
    manifest = backup.backup(source, tmp_path, site, NOW)
    folder = Path(manifest["dossier"])
    with pytest.raises(RuntimeError, match="non vide"):
        backup.restore(source, folder)  # la production elle-même : jamais écrasée
    (folder / "tables/sources.copy.gz").write_bytes(b"x")
    with pytest.raises(ValueError, match="altéré"):
        backup.restore(target, folder)


def test_a_forgotten_table_blocks_the_backup(source, site, tmp_path):
    source.execute("CREATE TABLE nouvelle (x int)")
    with pytest.raises(RuntimeError, match="nouvelle"):
        backup.backup(source, tmp_path, site, NOW)
    assert not any(tmp_path.glob("2027-*"))


def test_retention_keeps_the_last_14_days(tmp_path):
    for day in range(1, 21):
        (tmp_path / f"2027-01-{day:02d}").mkdir()
    removed = backup.prune(tmp_path)
    assert removed == [f"2027-01-{d:02d}" for d in range(1, 7)]
    assert len(list(tmp_path.iterdir())) == 14


def test_target_url_keeps_the_options():
    url = "postgresql://u:p%40@h:5432/gazette?sslmode=require"
    assert backup.target_url(url, "gazette_restauration") == (
        "postgresql://u:p%40@h:5432/gazette_restauration?sslmode=require"
    )


def test_cli_refuses_to_restore_onto_production(monkeypatch, capsys):
    monkeypatch.setenv("DATABASE_URL", "postgresql://u@h/gazette")
    with pytest.raises(SystemExit):
        backup.main(["restaurer", "--cible-db", "gazette"])
    assert "différente de la base de production" in capsys.readouterr().err
