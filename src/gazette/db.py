"""PostgreSQL : migrations versionnées et état des sources (table sources)."""

import csv
from pathlib import Path

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from gazette.collect import SLEEP_AFTER_FAILURES, Source

MIGRATIONS = Path("migrations")
MIGRATION_LOCK = 20261022  # verrou : deux conteneurs ne migrent jamais en même temps


def connect(url: str) -> psycopg.Connection:
    return psycopg.connect(url, autocommit=True, row_factory=dict_row)


class MigrationsPending(RuntimeError):
    """Un rôle applicatif (sans droit CREATE) trouve des migrations à appliquer."""


def pending_migrations(conn: psycopg.Connection, directory: Path = MIGRATIONS) -> list[str]:
    files = [path.name for path in sorted(directory.glob("*.sql"))]
    if not conn.execute("SELECT to_regclass('schema_migrations') AS t").fetchone()["t"]:
        return files
    applied = {row["version"] for row in conn.execute("SELECT version FROM schema_migrations")}
    return [name for name in files if name not in applied]


def migrate(conn: psycopg.Connection, directory: Path = MIGRATIONS) -> list[str]:
    """Applique, dans l'ordre et une seule fois, les fichiers NNN_*.sql.

    Schéma à jour : simple lecture, possible avec un rôle applicatif (TD 8, migration 007).
    Sinon, seul le rôle administrateur (job gazette-mlops, lancé en premier par le
    déploiement continu) peut migrer : un rôle applicatif s'arrête avec un message clair.
    """
    if not pending_migrations(conn, directory):
        return []
    try:
        return _apply_migrations(conn, directory)
    except psycopg.errors.InsufficientPrivilege as error:
        raise MigrationsPending(
            "Migrations en attente : à appliquer avec le rôle administrateur"
            " (sh bin/azure-mlops status)."
        ) from error


def _apply_migrations(conn: psycopg.Connection, directory: Path) -> list[str]:
    conn.execute("SELECT pg_advisory_lock(%s)", (MIGRATION_LOCK,))
    try:
        conn.execute(
            "CREATE TABLE IF NOT EXISTS schema_migrations ("
            " version text PRIMARY KEY, appliquee_le timestamptz NOT NULL DEFAULT now())"
        )
        applied = {row["version"] for row in conn.execute("SELECT version FROM schema_migrations")}
        done = []
        for path in sorted(directory.glob("*.sql")):
            if path.name in applied:
                continue
            with conn.transaction():
                conn.execute(path.read_text(encoding="utf-8"))
                conn.execute("INSERT INTO schema_migrations (version) VALUES (%s)", (path.name,))
            done.append(path.name)
        return done
    finally:
        conn.execute("SELECT pg_advisory_unlock(%s)", (MIGRATION_LOCK,))


class PostgresSources:
    """Même interface que MemorySources, mais l'état survit entre deux collectes."""

    def __init__(self, conn: psycopg.Connection):
        self.conn = conn

    def active_sources(self) -> list[Source]:
        rows = self.conn.execute("SELECT * FROM sources WHERE actif ORDER BY nom")
        return [Source(**row) for row in rows]

    def record_success(self, nom, at, etag, last_modified):
        self.conn.execute(
            "UPDATE sources SET derniere_reussite = %s, echecs_consecutifs = 0,"
            " etag = %s, last_modified = %s WHERE nom = %s",
            (at, etag, last_modified, nom),
        )

    def record_failure(self, nom):
        row = self.conn.execute(
            "UPDATE sources SET echecs_consecutifs = echecs_consecutifs + 1,"
            " actif = echecs_consecutifs + 1 < %s WHERE nom = %s RETURNING *",
            (SLEEP_AFTER_FAILURES, nom),
        ).fetchone()
        return Source(**row)

    def sleeping_sources(self):
        rows = self.conn.execute(
            "SELECT nom FROM sources WHERE NOT actif AND echecs_consecutifs >= %s ORDER BY nom",
            (SLEEP_AFTER_FAILURES,),
        )
        return [row["nom"] for row in rows]


def sync_sources(conn: psycopg.Connection, csv_path: Path) -> None:
    """sources.csv fait foi pour la liste : ajoute les nouvelles, garde l'état des autres.

    Changer l'URL d'une source dans le CSV la réveille (actif, compteur et ETag remis à zéro).
    Une source retirée du CSV est désactivée, pas supprimée : son historique reste.
    """
    with csv_path.open(encoding="utf-8-sig", newline="") as stream:
        rows = list(csv.DictReader(stream))
    with conn.transaction():
        for row in rows:
            conn.execute(
                """
                INSERT INTO sources (nom, type, url_flux) VALUES (%s, %s, %s)
                ON CONFLICT (nom) DO UPDATE SET
                    type = EXCLUDED.type,
                    url_flux = EXCLUDED.url_flux,
                    actif = sources.actif OR sources.url_flux <> EXCLUDED.url_flux,
                    echecs_consecutifs = CASE WHEN sources.url_flux <> EXCLUDED.url_flux
                        THEN 0 ELSE sources.echecs_consecutifs END,
                    etag = CASE WHEN sources.url_flux <> EXCLUDED.url_flux
                        THEN NULL ELSE sources.etag END,
                    last_modified = CASE WHEN sources.url_flux <> EXCLUDED.url_flux
                        THEN NULL ELSE sources.last_modified END
                """,
                (row["nom"], row["type"], row["acces"].strip()),
            )
        conn.execute(
            "UPDATE sources SET actif = false WHERE NOT (nom = ANY(%s))",
            ([row["nom"] for row in rows],),
        )


class PostgresCleanStore:
    """Tables articles_propres, rejets et controles_qualite (migration 002)."""

    def __init__(self, conn: psycopg.Connection):
        self.conn = conn

    def known_ids(self):
        rows = self.conn.execute("SELECT id FROM articles_propres UNION ALL SELECT id FROM rejets")
        return {row["id"] for row in rows}

    def recent_keys(self, since):
        rows = self.conn.execute(
            "SELECT id, cle_titre FROM articles_propres WHERE publie_le >= %s", (since,)
        )
        return [(row["id"], row["cle_titre"]) for row in rows]

    def save(self, kept, rejected, at):
        with self.conn.transaction(), self.conn.cursor() as cursor:
            cursor.executemany(
                "INSERT INTO articles_propres (id, source, lien, titre, extrait, publie_le,"
                " recupere_le, rubrique, cle_titre, brut, traite_le) VALUES (%(id)s, %(source)s,"
                " %(lien)s, %(titre)s, %(extrait)s, %(publie_le)s, %(recupere_le)s, %(rubrique)s,"
                " %(cle_titre)s, %(brut)s, %(traite_le)s) ON CONFLICT (id) DO NOTHING",
                [row | {"traite_le": at} for row in kept],
            )
            cursor.executemany(
                "INSERT INTO rejets (id, source, lien, titre, publie_le, regle, doublon_de, brut,"
                " traite_le) VALUES (%(id)s, %(source)s, %(lien)s, %(titre)s, %(publie_le)s,"
                " %(regle)s, %(doublon_de)s, %(brut)s, %(traite_le)s) ON CONFLICT (id) DO NOTHING",
                [row | {"traite_le": at} for row in rejected],
            )

    def day_rows(self, day):
        rows = self.conn.execute(
            "SELECT id, source, titre, NULL::text AS regle FROM articles_propres"
            " WHERE (traite_le AT TIME ZONE 'UTC')::date = %(day)s"
            " UNION ALL SELECT id, source, titre, regle FROM rejets"
            " WHERE (traite_le AT TIME ZONE 'UTC')::date = %(day)s",
            {"day": day},
        )
        return list(rows)

    def clean_since(self, since):
        rows = self.conn.execute(
            "SELECT id, source, titre, publie_le, traite_le FROM articles_propres"
            " WHERE traite_le >= %s",
            (since,),
        )
        return list(rows)

    def record_checks(self, checks, at, alerted):
        with self.conn.cursor() as cursor:
            cursor.executemany(
                "INSERT INTO controles_qualite (execute_le, controle, ok, valeur, seuil, detail,"
                " alerte_envoyee) VALUES (%s, %s, %s, %s, %s, %s, %s)",
                [(at, c.id, c.ok, c.valeur, c.seuil, c.detail, c.id in alerted) for c in checks],
            )

    def alerted_checks(self):
        rows = self.conn.execute(
            "SELECT DISTINCT ON (controle) controle, ok, alerte_envoyee FROM controles_qualite"
            " ORDER BY controle, execute_le DESC, id DESC"
        )
        return {r["controle"] for r in rows if not r["ok"] and r["alerte_envoyee"]}


class PostgresThemeStore:
    """Tables du TD 5 (migration 004) : fenêtre, cache des embeddings, runs et thèmes."""

    def __init__(self, conn: psycopg.Connection):
        self.conn = conn

    def window_articles(self, start, end):
        rows = self.conn.execute(
            "SELECT id, source, titre, extrait, lien, publie_le FROM articles_propres"
            " WHERE publie_le > %s AND publie_le <= %s ORDER BY publie_le, id",
            (start, end),
        )
        return list(rows)

    def cached_embeddings(self, ids, modele):
        rows = self.conn.execute(
            "SELECT article_id, vecteur FROM embeddings WHERE modele = %s AND article_id = ANY(%s)",
            (modele, ids),
        )
        return {row["article_id"]: row["vecteur"] for row in rows}

    def save_embeddings(self, vectors, modele, at):
        with self.conn.transaction(), self.conn.cursor() as cursor:
            cursor.executemany(
                "INSERT INTO embeddings (article_id, modele, vecteur, calcule_le)"
                " VALUES (%s, %s, %s, %s) ON CONFLICT DO NOTHING",
                [(article_id, modele, vector, at) for article_id, vector in vectors.items()],
            )

    def evaluation_history(self):
        return list(
            self.conn.execute(
                "SELECT fenetre_fin, metriques FROM runs WHERE termine_le IS NOT NULL"
                " AND evaluation IS NOT NULL AND evaluation->>'mode' = 'quotidien'"
                " ORDER BY fenetre_fin, id"
            )
        )

    def record_evaluation(self, run_id, evaluation, published):
        self.conn.execute(
            "UPDATE runs SET evaluation = %s WHERE id = %s", (Jsonb(evaluation), run_id)
        )

    def start_run(self, run):
        row = self.conn.execute(
            "INSERT INTO runs (lance_le, fenetre_debut, fenetre_fin, nb_articles, hash_entree,"
            " modele, parametres) VALUES (%(lance_le)s, %(fenetre_debut)s, %(fenetre_fin)s,"
            " %(nb_articles)s, %(hash_entree)s, %(modele)s, %(parametres)s) RETURNING id",
            run | {"parametres": Jsonb(run["parametres"])},
        ).fetchone()
        return row["id"]

    def finish_run(self, run_id, themes, affectations, metriques, at):
        """Thèmes, affectations et fin du run en une transaction : tout ou rien."""
        with self.conn.transaction():
            theme_ids = [
                self.conn.execute(
                    "INSERT INTO themes (run_id, nom, mots_cles, taille)"
                    " VALUES (%s, %s, %s, %s) RETURNING id",
                    (run_id, t["nom"], t["mots_cles"], t["taille"]),
                ).fetchone()["id"]
                for t in themes
            ]
            with self.conn.cursor() as cursor:
                cursor.executemany(
                    "INSERT INTO articles_themes (run_id, article_id, theme_id, probabilite)"
                    " VALUES (%s, %s, %s, %s)",
                    [
                        (
                            run_id,
                            a["article_id"],
                            None if a["theme"] is None else theme_ids[a["theme"]],
                            a["probabilite"],
                        )
                        for a in affectations
                    ],
                )
            self.conn.execute(
                "UPDATE runs SET termine_le = %s, metriques = %s, publie = %s WHERE id = %s",
                (at, Jsonb(metriques), bool(themes), run_id),
            )


class PostgresEditionStore:
    """Lecture du dernier run publié et table editions (migration 006)."""

    def __init__(self, conn: psycopg.Connection):
        self.conn = conn

    def latest_published_run(self):
        # publie = vrai seulement pour un run quotidien accepté (jamais un essai CI).
        return self.conn.execute(
            "SELECT id, fenetre_debut, fenetre_fin, evaluation->>'version' AS version FROM runs"
            " WHERE publie AND termine_le IS NOT NULL ORDER BY id DESC LIMIT 1"
        ).fetchone()

    def theme_rows(self, run_id):
        themes = list(
            self.conn.execute(
                "SELECT id, nom, mots_cles, taille FROM themes WHERE run_id = %s", (run_id,)
            )
        )
        articles = list(
            self.conn.execute(
                "SELECT at.theme_id, at.probabilite, a.titre, a.lien, a.source, a.publie_le"
                " FROM articles_themes at JOIN articles_propres a ON a.id = at.article_id"
                " WHERE at.run_id = %s",
                (run_id,),
            )
        )
        return themes, articles

    def source_types(self):
        return {
            row["nom"]: row["type"] for row in self.conn.execute("SELECT nom, type FROM sources")
        }

    def published_days(self):
        rows = self.conn.execute(
            "SELECT DISTINCT date_edition FROM editions WHERE statut = 'publiee'"
        )
        return sorted(row["date_edition"] for row in rows)

    def record_edition(self, row):
        self.conn.execute(
            "INSERT INTO editions (date_edition, run_id, statut, genere_le, publie_le,"
            " version_modele, schema, controles, couverture, metriques, chemin) VALUES"
            " (%(date_edition)s, %(run_id)s, %(statut)s, %(genere_le)s, %(publie_le)s,"
            " %(version_modele)s, %(schema)s, %(controles)s, %(couverture)s, %(metriques)s,"
            " %(chemin)s)",
            row
            | {
                "controles": Jsonb(row["controles"]),
                "couverture": Jsonb(row["couverture"]),
                "metriques": Jsonb(row["metriques"]),
            },
        )
