"""Sauvegarde quotidienne (base + éditions) et restauration vérifiée (TD 8).

    python -m gazette.backup sauvegarder                     # job gazette-sauvegarde, 3 h 30
    python -m gazette.backup restaurer --source latest \\
        --cible-db gazette_restauration                       # job gazette-restauration
    python -m gazette.backup lister

Le schéma est entièrement décrit par migrations/ : une sauvegarde contient donc les
**données** de chaque table (``COPY`` au format texte de PostgreSQL, compressé), lues dans
**une seule transaction** (instantané cohérent), plus les pages HTML des éditions publiées et
un ``manifeste.json`` (lignes par table, empreintes, migrations, durée). Restaurer = appliquer
les migrations sur une base vide, recharger les tables dans l'ordre des clés étrangères,
recaler les séquences, puis comparer chaque table au manifeste : une restauration qui ne
retrouve pas le même nombre de lignes est un échec.

Pas de ``pg_dump`` : le client de Debian (v15) refuse un serveur v16, et l'image n'a pas à
embarquer un second client. La base managée garde en plus ses propres sauvegardes Azure
(restauration à un instant donné, 7 jours) : deux mécanismes indépendants.
"""

import argparse
import gzip
import hashlib
import json
import logging
import os
import shutil
import time
from datetime import UTC, datetime
from pathlib import Path

import httpx
from psycopg import sql

from gazette.db import connect, migrate

logger = logging.getLogger("gazette.sauvegarde")

# Ordre des clés étrangères : une table n'est rechargée qu'après celles qu'elle référence.
TABLES = [
    "sources",
    "articles_propres",
    "rejets",
    "controles_qualite",
    "embeddings",
    "runs",
    "themes",
    "articles_themes",
    "versions_modele",
    "promotions_modele",
    "relectures_modele",
    "editions",
]
RETENTION_DAYS = 14
FORMAT = "gazette-sauvegarde/1"


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def database_tables(conn) -> set[str]:
    rows = conn.execute(
        "SELECT tablename FROM pg_tables WHERE schemaname = 'public'"
        " AND tablename <> 'schema_migrations'"
    )
    return {row["tablename"] for row in rows}


def fetch_page(chemin: str, site_dir: Path | None) -> bytes:
    """Page publiée : sur le site public (Azure), sinon dans le dossier local du site."""
    public = os.environ.get("SITE_PUBLIC_URL", "")
    if public:
        response = httpx.get(f"{public.rstrip('/')}/{chemin}", timeout=30)
        response.raise_for_status()
        return response.content
    return ((site_dir or Path("/data/site")) / chemin).read_bytes()


def backup(conn, root: Path, site_dir: Path | None = None, now: datetime | None = None) -> dict:
    """Écrit root/AAAA-MM-JJ/ (remplacé s'il existe déjà) et renvoie le manifeste."""
    now = now or datetime.now(UTC)
    started = time.monotonic()
    final = root / now.strftime("%Y-%m-%d")
    work = root / f".{final.name}.en-cours"
    shutil.rmtree(work, ignore_errors=True)
    (work / "tables").mkdir(parents=True)
    missing = database_tables(conn) - set(TABLES)
    if missing:  # une table oubliée ne serait jamais sauvegardée : on refuse
        raise RuntimeError(f"Tables absentes de gazette.backup.TABLES : {sorted(missing)}")
    manifest = {"format": FORMAT, "cree_le": now.isoformat(), "tables": {}, "editions": []}
    with conn.transaction():
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        manifest["migrations"] = [
            r["version"]
            for r in conn.execute("SELECT version FROM schema_migrations ORDER BY version")
        ]
        for table in TABLES:
            path = work / "tables" / f"{table}.copy.gz"
            query = sql.SQL("COPY {} TO STDOUT").format(sql.Identifier(table))
            with gzip.open(path, "wb") as out, conn.cursor().copy(query) as copy:
                for data in copy:
                    out.write(data)
            count = conn.execute(
                sql.SQL("SELECT count(*) AS n FROM {}").format(sql.Identifier(table))
            ).fetchone()["n"]
            manifest["tables"][table] = {"lignes": count, "sha256": _sha256(path)}
        editions = conn.execute(
            "SELECT date_edition, chemin FROM editions"
            " WHERE statut = 'publiee' AND chemin IS NOT NULL ORDER BY date_edition"
        ).fetchall()
    (work / "editions").mkdir()
    for row in editions:
        page = fetch_page(row["chemin"], site_dir)
        target = work / "editions" / Path(row["chemin"]).name
        target.write_bytes(page)
        manifest["editions"].append(
            {"date": str(row["date_edition"]), "fichier": target.name, "sha256": _sha256(target)}
        )
    manifest["octets"] = sum(p.stat().st_size for p in work.rglob("*") if p.is_file())
    manifest["duree_s"] = round(time.monotonic() - started, 3)
    (work / "manifeste.json").write_text(json.dumps(manifest, indent=2, ensure_ascii=False))
    shutil.rmtree(final, ignore_errors=True)
    work.rename(final)  # la sauvegarde n'apparaît complète qu'à la toute fin
    manifest["dossier"] = str(final)
    return manifest


def prune(root: Path, keep: int = RETENTION_DAYS) -> list[str]:
    days = sorted(p for p in root.iterdir() if p.is_dir() and not p.name.startswith("."))
    removed = [p.name for p in days[:-keep]] if len(days) > keep else []
    for name in removed:
        shutil.rmtree(root / name)
    return removed


def resolve(root: Path, source: str) -> Path:
    if source != "latest":
        return Path(source) if Path(source).is_absolute() else root / source
    days = sorted(p for p in root.iterdir() if (p / "manifeste.json").exists())
    if not days:
        raise FileNotFoundError(f"Aucune sauvegarde complète dans {root}")
    return days[-1]


def restore(conn, folder: Path) -> dict:
    """Recharge une sauvegarde dans une base **vide** et vérifie chaque table."""
    started = time.monotonic()
    manifest = json.loads((folder / "manifeste.json").read_text())
    if manifest["format"] != FORMAT:
        raise ValueError(f"Format inconnu : {manifest['format']}")
    migrate(conn)
    for table in TABLES:
        n = conn.execute(
            sql.SQL("SELECT count(*) AS n FROM {}").format(sql.Identifier(table))
        ).fetchone()["n"]
        if n:
            raise RuntimeError(
                f"Base cible non vide ({table} : {n} lignes) : restauration refusée."
            )
    report = {"source": folder.name, "tables": {}, "ecarts": []}
    with conn.transaction():
        for table in TABLES:
            path = folder / "tables" / f"{table}.copy.gz"
            expected = manifest["tables"][table]
            if _sha256(path) != expected["sha256"]:
                raise ValueError(f"Fichier altéré : {path.name}")
            query = sql.SQL("COPY {} FROM STDIN").format(sql.Identifier(table))
            with gzip.open(path, "rb") as stream, conn.cursor().copy(query) as copy:
                while chunk := stream.read(1 << 20):
                    copy.write(chunk)
        # Séquences (bigserial) : repartir après le plus grand id restauré.
        for row in conn.execute(
            "SELECT table_name, column_name, pg_get_serial_sequence(table_name, column_name) AS seq"
            " FROM information_schema.columns WHERE table_schema = 'public'"
            " AND column_default LIKE 'nextval%%'"
        ).fetchall():
            conn.execute(
                sql.SQL(
                    "SELECT setval(%s, coalesce((SELECT max({}) FROM {}), 0) + 1, false)"
                ).format(sql.Identifier(row["column_name"]), sql.Identifier(row["table_name"])),
                (row["seq"],),
            )
    for table in TABLES:
        found = conn.execute(
            sql.SQL("SELECT count(*) AS n FROM {}").format(sql.Identifier(table))
        ).fetchone()["n"]
        expected = manifest["tables"][table]["lignes"]
        report["tables"][table] = found
        if found != expected:
            report["ecarts"].append(f"{table} : {found} lignes au lieu de {expected}")
    for edition in manifest["editions"]:
        if _sha256(folder / "editions" / edition["fichier"]) != edition["sha256"]:
            report["ecarts"].append(f"édition {edition['date']} altérée")
    report["editions"] = len(manifest["editions"])
    report["ok"] = not report["ecarts"]
    report["duree_s"] = round(time.monotonic() - started, 3)
    return report


def target_url(url: str, dbname: str) -> str:
    """Même serveur, autre base : postgresql://u:p@h:5432/gazette?x → …/<dbname>?x."""
    base, _, query = url.partition("?")
    head, _, _ = base.rpartition("/")
    return f"{head}/{dbname}" + (f"?{query}" if query else "")


def main(argv: list[str] | None = None) -> int:
    from gazette.observability import JobTimer, push_metrics, setup_logging

    parser = argparse.ArgumentParser(description="Sauvegarde et restauration de La Gazette.")
    parser.add_argument("action", choices=["sauvegarder", "restaurer", "lister"])
    parser.add_argument("--dossier", type=Path, default=Path("/data/sauvegardes"))
    parser.add_argument("--site", type=Path, default=Path("/data/site"))
    parser.add_argument("--source", default="latest", help="restaurer : AAAA-MM-JJ ou latest")
    parser.add_argument("--cible-db", help="restaurer : base vide du même serveur")
    args = parser.parse_args(argv)
    if args.action == "restaurer" and args.cible_db in (None, "gazette"):
        parser.error("restaurer exige --cible-db, différente de la base de production")
    setup_logging("sauvegarde" if args.action == "sauvegarder" else "restauration")
    timer = JobTimer(args.action)
    try:
        url = os.environ["DATABASE_URL"]
        if args.action == "lister":
            for path in sorted(args.dossier.iterdir()):
                logger.info("%s", path.name)
            return timer.finish(0)
        if args.action == "sauvegarder":
            args.dossier.mkdir(parents=True, exist_ok=True)
            with connect(url) as conn:
                manifest = backup(conn, args.dossier, args.site)
            removed = prune(args.dossier)
            push_metrics(
                "sauvegarde",
                dossier=manifest["dossier"],
                lignes=sum(t["lignes"] for t in manifest["tables"].values()),
                articles=manifest["tables"]["articles_propres"]["lignes"],
                editions=len(manifest["editions"]),
                octets=manifest["octets"],
                supprimees=removed,
                duree_s=manifest["duree_s"],
            )
            return timer.finish(0)
        folder = resolve(args.dossier, args.source)
        with connect(target_url(url, args.cible_db)) as conn:
            report = restore(conn, folder)
        push_metrics("restauration", cible=args.cible_db, **report)
        return timer.finish(0 if report["ok"] else 1, "; ".join(report["ecarts"]) or None)
    except Exception as exc:
        logger.exception("Échec : %s", exc)
        return timer.finish(1, f"{type(exc).__name__} : {exc}")


if __name__ == "__main__":
    raise SystemExit(main())
