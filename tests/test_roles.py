"""TD 8 : un rôle de base par usage, vérifié sur un vrai PostgreSQL."""

import os

import pytest

psycopg = pytest.importorskip("psycopg")
from psycopg.conninfo import conninfo_to_dict, make_conninfo  # noqa: E402

from gazette import roles  # noqa: E402
from gazette.db import connect, migrate  # noqa: E402

URL = os.environ.get("TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not URL, reason="TEST_DATABASE_URL non défini")
PASSWORDS = {role: f"mdp-{role}" for role in roles.LIMITS}


@pytest.fixture
def admin():
    if not conninfo_to_dict(URL).get("dbname", "").endswith("_test"):
        pytest.fail("TEST_DATABASE_URL doit viser une base dont le nom finit par _test.")
    with connect(URL) as conn:
        conn.execute("DROP SCHEMA public CASCADE; CREATE SCHEMA public")
        migrate(conn)
        roles.apply(conn, PASSWORDS)
        yield conn


def as_role(role):
    return connect(make_conninfo(URL, user=role, password=PASSWORDS[role]))


def test_collecte_writes_its_tables_only(admin):
    with as_role("gazette_collecte") as conn:
        assert migrate(conn) == []  # schéma à jour : simple lecture, pas de CREATE
        conn.execute("INSERT INTO sources (nom, type, url_flux) VALUES ('A', 'PQR', 'u')")
        conn.execute("UPDATE sources SET echecs_consecutifs = 1")
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute(
                "INSERT INTO editions (date_edition, statut, genere_le, schema, controles,"
                " couverture, metriques) VALUES (now(), 'refusee', now(), 's', '[]', '{}', '{}')"
            )
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute("DELETE FROM sources")
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute("CREATE TABLE pirate (x int)")


def test_edition_publishes_but_cannot_touch_sources(admin):
    with as_role("gazette_edition") as conn:
        conn.execute(
            "INSERT INTO editions (date_edition, statut, genere_le, schema, controles,"
            " couverture, metriques) VALUES (now(), 'refusee', now(), 's', '[]', '{}', '{}')"
        )
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute("UPDATE sources SET actif = false")


@pytest.mark.parametrize("role", ["gazette_lecture", "gazette_sauvegarde"])
def test_read_only_roles_read_every_table_and_write_none(admin, role):
    tables = [
        r["tablename"]
        for r in admin.execute("SELECT tablename FROM pg_tables WHERE schemaname = 'public'")
    ]
    with as_role(role) as conn:
        for table in tables:  # une nouvelle table sans droits ferait échouer ce test
            conn.execute(f"SELECT count(*) FROM {table}")
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute("INSERT INTO sources (nom, type, url_flux) VALUES ('B', 'PQN', 'u')")


def test_limits_are_set_on_each_role(admin):
    with as_role("gazette_lecture") as conn:
        assert conn.execute("SHOW statement_timeout").fetchone()["statement_timeout"] == "30s"
    row = admin.execute(
        "SELECT rolconnlimit FROM pg_roles WHERE rolname = 'gazette_collecte'"
    ).fetchone()
    assert row["rolconnlimit"] == 3


def test_app_role_stops_clearly_when_migrations_are_pending(admin, tmp_path):
    (tmp_path / "001_x.sql").write_text("CREATE TABLE x (i int);")
    from gazette.db import MigrationsPending

    with as_role("gazette_collecte") as conn, pytest.raises(MigrationsPending):
        migrate(conn, tmp_path)
