"""Tests sur un vrai PostgreSQL : lancés seulement si TEST_DATABASE_URL est défini."""

import json
import os
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest

from gazette.collect import collect_all

psycopg = pytest.importorskip("psycopg")
from psycopg.conninfo import conninfo_to_dict  # noqa: E402

from gazette.db import PostgresSources, connect, migrate, sync_sources  # noqa: E402

URL = os.environ.get("TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not URL, reason="TEST_DATABASE_URL non défini")
FIXTURE = Path(__file__).parent / "fixtures" / "ouest-france.xml"
MIGRATIONS = Path(__file__).parents[1] / "migrations"
NOW = datetime(2026, 10, 22, 8, tzinfo=UTC)


@pytest.fixture
def conn(tmp_path):
    # Ces tests suppriment les tables : jamais sur la base de la collecte.
    if not conninfo_to_dict(URL).get("dbname", "").endswith("_test"):
        pytest.fail("TEST_DATABASE_URL doit viser une base dont le nom finit par _test.")
    with connect(URL) as connection:
        connection.execute(
            "DROP TABLE IF EXISTS editions, relectures_modele, promotions_modele, versions_modele,"
            " articles_themes, themes, runs, embeddings, rejets,"
            " articles_propres, controles_qualite, sources, schema_migrations"
        )
        yield connection
        connection.execute(
            "DROP TABLE IF EXISTS editions, relectures_modele, promotions_modele, versions_modele,"
            " articles_themes, themes, runs, embeddings, rejets,"
            " articles_propres, controles_qualite, sources, schema_migrations"
        )


def write_csv(path, url="https://www.ouest-france.fr/rss/une"):
    path.write_text(f"nom,type,acces\nOuest-France,PQR,{url}\n", encoding="utf-8")
    return path


def test_migrations_are_applied_once(conn):
    assert migrate(conn, MIGRATIONS) == [
        "001_creer_table_sources.sql",
        "002_creer_tables_nettoyage.sql",
        "003_alerte_envoyee.sql",
        "004_creer_tables_themes.sql",
        "005_cycle_modele.sql",
        "006_editions.sql",
        "007_roles.sql",
    ]
    assert migrate(conn, MIGRATIONS) == []


def test_state_survives_between_runs(conn, tmp_path):
    migrate(conn, MIGRATIONS)
    sources = write_csv(tmp_path / "sources.csv")
    sync_sources(conn, sources)

    def down(request):
        return httpx.Response(404)

    for _ in range(3):
        collect_all(
            PostgresSources(conn),
            tmp_path / "out",
            transport=httpx.MockTransport(down),
            clock=lambda: NOW,
            sleep=lambda _s: None,
        )
    row = conn.execute("SELECT * FROM sources").fetchone()
    assert (row["actif"], row["echecs_consecutifs"]) == (False, 3)
    assert PostgresSources(conn).sleeping_sources() == ["Ouest-France"]

    # Corriger l'URL dans le CSV réveille la source.
    sync_sources(conn, write_csv(sources, "https://www.ouest-france.fr/rss/nouveau"))
    row = conn.execute("SELECT * FROM sources").fetchone()
    assert (row["actif"], row["echecs_consecutifs"]) == (True, 0)
    assert PostgresSources(conn).sleeping_sources() == []


def test_source_removed_from_csv_is_disabled_not_asleep(conn, tmp_path):
    migrate(conn, MIGRATIONS)
    sources = write_csv(tmp_path / "sources.csv")
    sync_sources(conn, sources)
    sources.write_text("nom,type,acces\nLe Monde,PQN,https://www.lemonde.fr/rss/une.xml\n")
    sync_sources(conn, sources)
    actifs = {row["nom"]: row["actif"] for row in conn.execute("SELECT nom, actif FROM sources")}
    assert actifs == {"Ouest-France": False, "Le Monde": True}
    assert PostgresSources(conn).sleeping_sources() == []


def test_success_is_recorded(conn, tmp_path):
    migrate(conn, MIGRATIONS)
    sync_sources(conn, write_csv(tmp_path / "sources.csv"))

    def ok(request):
        return httpx.Response(200, content=FIXTURE.read_bytes(), headers={"ETag": '"v1"'})

    collect_all(
        PostgresSources(conn),
        tmp_path / "out",
        transport=httpx.MockTransport(ok),
        clock=lambda: NOW,
        sleep=lambda _s: None,
    )
    row = conn.execute("SELECT * FROM sources").fetchone()
    assert row["derniere_reussite"] == NOW
    assert row["etag"] == '"v1"'


def test_clean_store_on_postgres(conn, tmp_path):
    import json

    from gazette.clean import process
    from gazette.db import PostgresCleanStore

    migrate(conn, MIGRATIONS)
    raw = tmp_path / "articles_bruts" / "le-monde"
    raw.mkdir(parents=True)
    for id_, titre in [("a1", "Tempête Austen : dix départements en vigilance"), ("a2", "Vidéo")]:
        item = {
            "id": id_,
            "source": "Le Monde",
            "lien": f"https://e.fr/{id_}",
            "titre": titre,
            "resume": "x",
            "publie_le": (NOW - timedelta(hours=1)).isoformat(),
            "recupere_le": NOW.isoformat(),
            "rubrique": None,
        }
        (raw / f"{id_}.json").write_text(json.dumps(item), encoding="utf-8")
    store = PostgresCleanStore(conn)
    result = process(store, tmp_path / "articles_bruts", tmp_path / "r", ["Le Monde"], NOW)
    assert (result["gardes"], result["rejetes"]) == (1, 1)
    assert conn.execute("SELECT regle FROM rejets").fetchone()["regle"] == "R06_titre_vide"
    assert store.alerted_checks() == set()
    assert process(store, tmp_path / "articles_bruts", tmp_path / "r", [], NOW)["entres"] == 0


def test_themes_schema_traces_which_run_produced_themes(conn):
    migrate(conn, MIGRATIONS)
    for id_ in ("a1", "a2"):
        conn.execute(
            "INSERT INTO articles_propres (id, source, lien, titre, extrait, publie_le,"
            " cle_titre, brut, traite_le)"
            " VALUES (%s, 'Le Monde', %s, 'Titre', '', %s, 't', 'b', %s)",
            (id_, f"https://e.fr/{id_}", NOW, NOW),
        )
    conn.execute("INSERT INTO embeddings VALUES ('a1', 'modele@rev', %s, %s)", ([0.1, 0.2], NOW))
    run_id = conn.execute(
        "INSERT INTO runs (lance_le, termine_le, fenetre_debut, fenetre_fin, nb_articles,"
        " hash_entree, modele, parametres, metriques)"
        " VALUES (%s, %s, %s, %s, 2, 'h', 'modele@rev', '{\"graine\": 42}', '{}') RETURNING id",
        (NOW, NOW, NOW, NOW),
    ).fetchone()["id"]
    theme_id = conn.execute(
        "INSERT INTO themes (run_id, nom, mots_cles, taille)"
        " VALUES (%s, 'Tempête', ARRAY['tempête', 'vigilance'], 1) RETURNING id",
        (run_id,),
    ).fetchone()["id"]
    conn.execute(
        "INSERT INTO articles_themes VALUES (%s, 'a1', %s, 0.9), (%s, 'a2', NULL, NULL)",
        (run_id, theme_id, run_id),
    )

    # Le bruit est gardé (theme_id vide) et chaque thème remonte à son run et ses paramètres.
    row = conn.execute(
        "SELECT r.parametres, count(*) FILTER (WHERE a.theme_id IS NULL) AS bruit"
        " FROM themes t JOIN runs r ON r.id = t.run_id"
        " JOIN articles_themes a ON a.run_id = r.id GROUP BY r.id"
    ).fetchone()
    assert (row["parametres"], row["bruit"]) == ({"graine": 42}, 1)

    # Supprimer un article (rétention) supprime son vecteur en cache et son affectation.
    conn.execute("DELETE FROM articles_propres WHERE id = 'a1'")
    assert conn.execute("SELECT count(*) AS n FROM embeddings").fetchone()["n"] == 0
    assert conn.execute("SELECT count(*) AS n FROM articles_themes").fetchone()["n"] == 1


def test_embeddings_cache_on_postgres(conn):
    from gazette.db import PostgresThemeStore
    from gazette.embed import embed_articles, window_articles

    migrate(conn, MIGRATIONS)
    for i in range(11):  # 10 articles dans la fenêtre, 1 publié il y a 30 h
        conn.execute(
            "INSERT INTO articles_propres (id, source, lien, titre, extrait, publie_le,"
            " cle_titre, brut, traite_le) VALUES (%s, 'Le Monde', %s, %s, 'Extrait', %s,"
            " 't', 'b', %s)",
            (
                f"a{i}",
                f"https://e.fr/{i}",
                f"Titre {i}",
                NOW - timedelta(hours=30 if i == 10 else 1),
                NOW,
            ),
        )
    store = PostgresThemeStore(conn)
    dix = window_articles(store, NOW)
    assert len(dix) == 10 and dix[0]["extrait"] == "Extrait"

    calls = []

    def encoder(textes):
        calls.extend(textes)
        return [[0.5, 0.25] for _ in textes]

    assert embed_articles(store, dix, "m@1", encoder, NOW)["a0"] == [0.5, 0.25]
    assert embed_articles(store, dix, "m@1", encoder, NOW)["a0"] == [0.5, 0.25]
    assert len(calls) == 10  # le second passage lit le cache en base


def test_run_themes_on_postgres(conn):
    from gazette.db import PostgresThemeStore
    from gazette.themes import run_themes

    migrate(conn, MIGRATIONS)
    for i in range(16):
        conn.execute(
            "INSERT INTO articles_propres (id, source, lien, titre, extrait, publie_le,"
            " cle_titre, brut, traite_le) VALUES (%s, 'Le Monde', %s, %s, 'Extrait', %s,"
            " 't', 'b', %s)",
            (f"a{i}", f"https://e.fr/{i}", f"Titre {i}", NOW - timedelta(minutes=i + 1), NOW),
        )
    labels = [0] * 6 + [1] * 6 + [-1] * 4
    config = {
        "modele": {"nom": "m", "revision": "1"},
        "graine": 42,
        "umap": {"n_neighbors": 15},
    }

    def encoder(textes):
        return [[1.0, 0.0] if i < 6 else [0.0, 1.0] for i in range(len(textes))]

    def cluster(textes, vecteurs, config):
        return labels, [0.8] * 16, {0: ["a", "b"], 1: ["c", "d"]}

    result = run_themes(PostgresThemeStore(conn), encoder, config, NOW, cluster=cluster)

    # « Quel run a produit les thèmes en base ? » : une requête.
    rows = conn.execute(
        "SELECT t.taille, t.mots_cles, r.parametres, r.metriques FROM themes t"
        " JOIN runs r ON r.id = t.run_id WHERE r.termine_le IS NOT NULL ORDER BY t.id"
    ).fetchall()
    assert [(r["taille"], r["mots_cles"]) for r in rows] == [(6, ["a", "b"]), (6, ["c", "d"])]
    assert rows[0]["parametres"]["graine"] == 42 and rows[0]["metriques"]["part_bruit"] == 0.25
    noise = conn.execute(
        "SELECT count(*) AS n FROM articles_themes WHERE run_id = %s AND theme_id IS NULL",
        (result["run_id"],),
    ).fetchone()["n"]
    assert noise == 4

    from gazette.evaluation import load_policy

    policy = load_policy()
    policy["seuils"]["silhouette_min"] = 1.1
    rejected = run_themes(
        PostgresThemeStore(conn), encoder, config, NOW, cluster=cluster, policy=policy
    )
    assert rejected["evaluation"]["verdict"] == "recale"
    assert conn.execute("SELECT count(*) AS n FROM themes").fetchone()["n"] == 2
    assert conn.execute("SELECT count(*) AS n FROM articles_themes").fetchone()["n"] == 16
    row = conn.execute(
        "SELECT publie, evaluation FROM runs WHERE id = %s", (rejected["run_id"],)
    ).fetchone()
    assert row["publie"] is False
    assert row["evaluation"]["verdict"] == "recale"


def test_registry_roundtrip_and_review(conn):
    import json
    import subprocess
    import sys

    from psycopg.types.json import Jsonb

    from gazette.evaluation import load_policy
    from gazette.registry import Registry

    migrate(conn, MIGRATIONS)
    registry = Registry(conn)
    policy = load_policy()

    def candidate(seed):
        config = {"graine": seed}
        evaluation = {
            "verdict": "candidat",
            "politique": policy,
            "echantillon": [{"article_id": str(i)} for i in range(10)],
        }
        run = conn.execute(
            "INSERT INTO runs(lance_le, termine_le, fenetre_debut, fenetre_fin, nb_articles,"
            " hash_entree, modele, parametres, evaluation)"
            " VALUES (%s, %s, %s, %s, 10, 'hash', 'm@1', %s, %s) RETURNING id",
            (NOW, NOW, NOW, NOW, Jsonb(config), Jsonb(evaluation)),
        ).fetchone()["id"]
        return registry.candidate(run, config, policy), run

    a, run = candidate(42)
    b, _ = candidate(43)
    registry.activate(a, "test-ci")
    registry.activate(b, "test-ci")
    assert registry.production()["version"] == b

    def rollback(actor):
        completed = subprocess.run(
            [sys.executable, "-m", "gazette.mlops", "rollback", "--actor", actor],
            env=os.environ | {"DATABASE_URL": URL},
            capture_output=True,
            text=True,
            check=True,
        )
        return json.loads(completed.stdout)

    assert rollback("test-rollback") == a
    assert registry.production()["parametres"] == {"graine": 42}
    assert rollback("test-retour") == b
    assert registry.production()["version"] == b
    assert conn.execute("SELECT count(*) AS n FROM promotions_modele").fetchone()["n"] == 4
    with pytest.raises(ValueError):
        registry.activate("inconnu", "test")
    assert registry.production()["version"] == b
    reviews = [
        {"article_id": str(i), "bien_place": True, "commentaire": "test synthétique"}
        for i in range(10)
    ]
    registry.review(run, "test-humain-simule", reviews)
    with pytest.raises(ValueError):
        registry.review(run, "test", reviews[:9])
    assert conn.execute("SELECT count(*) AS n FROM relectures_modele").fetchone()["n"] == 1


def test_edition_reads_the_last_published_run_and_is_traced(conn, tmp_path):
    from gazette.db import PostgresEditionStore
    from gazette.edition import LocalPublisher, load_config, run_edition

    migrate(conn, MIGRATIONS)
    sync_sources(conn, write_csv(tmp_path / "sources.csv"))
    run_end = NOW - timedelta(minutes=2)

    def add_run(publie, version):
        return conn.execute(
            "INSERT INTO runs (lance_le, termine_le, fenetre_debut, fenetre_fin, nb_articles,"
            " hash_entree, modele, parametres, metriques, evaluation, publie)"
            " VALUES (%s, %s, %s, %s, 0, 'h', 'm', '{}', '{}', %s, %s) RETURNING id",
            (
                run_end,
                run_end,
                run_end - timedelta(days=1),
                run_end,
                json.dumps({"version": version}),
                publie,
            ),
        ).fetchone()["id"]

    run_id = add_run(True, "v-production")
    theme_id = conn.execute(
        "INSERT INTO themes (run_id, nom, mots_cles, taille) VALUES (%s, 'Tempête',"
        " ARRAY['vent'], 3) RETURNING id",
        (run_id,),
    ).fetchone()["id"]
    for i in range(4):
        conn.execute(
            "INSERT INTO articles_propres (id, source, lien, titre, extrait, publie_le,"
            " cle_titre, brut, traite_le) VALUES (%s, 'Ouest-France', %s, %s, '', %s,"
            " 't', 'b', %s)",
            (f"a{i}", f"https://e.fr/{i}", f"Titre {i}", NOW - timedelta(hours=1), NOW),
        )
        conn.execute(
            "INSERT INTO articles_themes VALUES (%s, %s, %s, %s)",
            (run_id, f"a{i}", None if i == 3 else theme_id, None if i == 3 else 0.9),
        )
    add_run(False, "v-essai-ci")  # plus récent, mais jamais publié : ignoré

    store = PostgresEditionStore(conn)
    assert store.latest_published_run()["version"] == "v-production"
    config = load_config(Path(__file__).parents[1] / "config" / "edition.yaml")
    config["controles"] |= {"articles_min": 4, "sources_min": 1}
    publisher = LocalPublisher(tmp_path / "site", tmp_path / "refusees")
    result = run_edition(store, publisher, config, clock=lambda: NOW, deadline=False)

    assert result["statut"] == "publiee"
    row = conn.execute("SELECT * FROM editions").fetchone()
    assert (row["run_id"], row["statut"], row["version_modele"]) == (
        run_id,
        "publiee",
        "v-production",
    )
    assert row["couverture"]["articles"] == 4 and row["couverture"]["sources_pqr"] == 1
    assert len(row["controles"]) == 7 and row["chemin"] == "editions/2026-10-22.html"
    assert "Titre 0" in (tmp_path / "site" / "index.html").read_text()
