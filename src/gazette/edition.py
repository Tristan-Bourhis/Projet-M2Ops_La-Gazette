"""Édition de 7 h (TD 7) : génération, contrôles en sortie, publication et archive.

Format unique en v1 : une page HTML statique. Sa structure est un contrat versionné
(SCHEMA, décrit dans docs/donnees.md) : un consommateur peut lire la page sans deviner.
Une édition qui échoue à un seul contrôle n'est pas publiée ; elle est gardée à part et
tracée en table editions, avec le contrôle en cause.
"""

import argparse
import html
import logging
import os
import tempfile
import time as clock_time
from dataclasses import dataclass, field
from datetime import UTC, datetime, time, timedelta
from pathlib import Path
from typing import Protocol
from zoneinfo import ZoneInfo

import httpx
import yaml

from gazette.quality import Check

logger = logging.getLogger("gazette.edition")
SCHEMA = "edition-html/1"
CONFIG = Path("config/edition.yaml")
PARIS = ZoneInfo("Europe/Paris")
JOURS = ["lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi", "dimanche"]
MOIS = [
    "janvier",
    "février",
    "mars",
    "avril",
    "mai",
    "juin",
    "juillet",
    "août",
    "septembre",
    "octobre",
    "novembre",
    "décembre",
]


def load_config(path: Path = CONFIG) -> dict:
    return yaml.safe_load(path.read_text(encoding="utf-8"))


class EditionStore(Protocol):
    def latest_published_run(self) -> dict | None: ...
    def theme_rows(self, run_id: int) -> tuple[list[dict], list[dict]]: ...
    def source_types(self) -> dict[str, str]: ...
    def record_edition(self, row: dict) -> None: ...
    def published_days(self) -> list: ...


@dataclass
class MemoryEditionStore:
    """Pour les tests : même interface que PostgresEditionStore."""

    run: dict | None = None
    themes: list[dict] = field(default_factory=list)
    articles: list[dict] = field(default_factory=list)
    types: dict[str, str] = field(default_factory=dict)
    editions: list[dict] = field(default_factory=list)

    def latest_published_run(self):
        return self.run

    def theme_rows(self, run_id):
        return self.themes, self.articles

    def source_types(self):
        return self.types

    def record_edition(self, row):
        self.editions.append(row)

    def published_days(self):
        return sorted({e["date_edition"] for e in self.editions if e["statut"] == "publiee"})


# --- Génération -------------------------------------------------------------------------


def build_edition(
    run: dict | None,
    themes: list[dict],
    articles: list[dict],
    types: dict[str, str],
    now: datetime,
    config: dict,
) -> dict:
    """Contenu de l'édition : thèmes du run classés par taille, 3 à 5 titres récents chacun.

    Les titres sont les articles les plus représentatifs du thème (probabilité HDBSCAN),
    parmi ceux publiés depuis moins de age_max_heures. La couverture compte tout le run,
    bruit compris : c'est ce que le modèle a lu, pas seulement ce qui est affiché."""
    limit = now - timedelta(hours=config["controles"]["age_max_heures"])
    per_theme: dict = {}
    for a in articles:
        if a["theme_id"] is not None:
            per_theme.setdefault(a["theme_id"], []).append(a)
    blocs = []
    for t in sorted(themes, key=lambda t: (-t["taille"], t["id"])):
        members = sorted(
            per_theme.get(t["id"], []),
            key=lambda a: (-(a["probabilite"] or 0), -a["publie_le"].timestamp(), a["lien"]),
        )
        recent = [a for a in members if a["publie_le"] > limit]
        blocs.append(
            {
                "nom": t["nom"],
                "taille": t["taille"],
                "mots_cles": list(t["mots_cles"]),
                "titres": [
                    {
                        "titre": a["titre"],
                        "source": a["source"],
                        "type": types.get(a["source"], "?"),
                        "lien": a["lien"],
                        "publie_le": a["publie_le"],
                    }
                    for a in recent[: config["titres_par_theme"]["max"]]
                ],
            }
        )
    for rang, bloc in enumerate(blocs, 1):
        bloc["rang"] = rang
    sources = sorted({a["source"] for a in articles})
    return {
        "schema": SCHEMA,
        "date": now.astimezone(PARIS).date(),
        "genere_le": now,
        "run_id": run["id"] if run else None,
        "version_modele": run.get("version") if run else None,
        "fenetre": (run["fenetre_debut"], run["fenetre_fin"]) if run else None,
        "themes": blocs,
        "couverture": {
            "articles": len(articles),
            "articles_en_bruit": sum(1 for a in articles if a["theme_id"] is None),
            "themes": len(blocs),
            "sources": sources,
            "sources_pqr": sum(1 for s in sources if types.get(s) == "PQR"),
            "sources_pqn": sum(1 for s in sources if types.get(s) == "PQN"),
        },
    }


# --- Contrôles en sortie ----------------------------------------------------------------


def _hours(delta: timedelta) -> float:
    return round(delta.total_seconds() / 3600, 2)


def check_edition(
    edition: dict, finished_at: datetime, config: dict, deadline: bool = True
) -> list[Check]:
    """Les sept contrôles bloquants. finished_at = fin de la génération (pour E06)."""
    c = config["controles"]
    now = edition["genere_le"]
    titres = [a for t in edition["themes"] for a in t["titres"]]

    oldest = max((now - a["publie_le"] for a in titres), default=timedelta(0))
    too_old = [
        a["titre"][:60]
        for a in titres
        if now - a["publie_le"] > timedelta(hours=c["age_max_heures"])
    ]

    minimum = config["titres_par_theme"]["min"]
    short = [
        f"#{t['rang']} ({len(t['titres'])})"
        for t in edition["themes"]
        if len(t["titres"]) < minimum
    ]

    liens = [a["lien"] for a in titres]
    doubles = sorted({lien for lien in liens if liens.count(lien) > 1})

    cov = edition["couverture"]
    hh, mm = (int(x) for x in c["heure_limite"].split(":"))
    local_end = finished_at.astimezone(PARIS)
    end_hours = round(local_end.hour + local_end.minute / 60 + local_end.second / 3600, 3)
    limit_hours = hh + mm / 60
    late = local_end.time() > time(hh, mm) or local_end.date() != edition["date"]

    fenetre = edition["fenetre"]
    run_age = _hours(now - fenetre[1]) if fenetre else None

    return [
        Check(
            "E01_fraicheur",
            not too_old,
            _hours(oldest),
            c["age_max_heures"],
            ", ".join(too_old[:3]) or "aucun article affiché de plus de 24 h",
        ),
        Check(
            "E02_aucun_theme_vide",
            bool(edition["themes"]) and not short,
            len(short),
            0,
            "aucun thème" if not edition["themes"] else ", ".join(short) or "aucun",
        ),
        Check(
            "E03_aucun_doublon_lien",
            not doubles,
            len(doubles),
            0,
            ", ".join(doubles[:3]) or "aucun",
        ),
        Check(
            "E04_articles_min",
            cov["articles"] >= c["articles_min"],
            cov["articles"],
            c["articles_min"],
            f"{cov['articles']} articles dans le run",
        ),
        Check(
            "E05_sources_min",
            len(cov["sources"]) >= c["sources_min"],
            len(cov["sources"]),
            c["sources_min"],
            ", ".join(cov["sources"]) or "aucune source",
        ),
        Check(
            "E06_avant_heure_limite",
            not deadline or not late,
            end_hours,
            limit_hours,
            f"génération terminée à {local_end:%H:%M:%S}"
            if deadline
            else "non applicable : édition d'essai lancée à la main",
        ),
        Check(
            "E07_themes_du_jour",
            run_age is not None and run_age <= c["fraicheur_run_heures"],
            run_age if run_age is not None else 0,
            c["fraicheur_run_heures"],
            f"run {edition['run_id']}, fenêtre close il y a {run_age} h"
            if fenetre
            else "aucun run de thèmes publié",
        ),
    ]


# --- Rendu HTML ------------------------------------------------------------------------


def date_fr(d) -> str:
    return f"{JOURS[d.weekday()]} {d.day} {MOIS[d.month - 1]} {d.year}"


def _heure(d: datetime) -> str:
    local = d.astimezone(PARIS)
    return f"{local.hour} h {local.minute:02d}"


STYLE = """
  :root { --encre:#1b1b1b; --gris:#6b6b6b; --filet:#d9d4c7; --papier:#faf8f2; --accent:#9b2c1f; }
  * { box-sizing:border-box; }
  body { margin:0; background:var(--papier); color:var(--encre);
         font:17px/1.5 Georgia, "Times New Roman", serif; }
  main { max-width:760px; margin:0 auto; padding:2.5rem 1.25rem 3rem; }
  .une { text-align:center; border-bottom:3px double var(--encre); padding-bottom:1rem; }
  .une h1 { font-size:3rem; letter-spacing:.04em; margin:0; }
  .une p { margin:.3rem 0 0; color:var(--gris); font-style:italic; }
  .bandeau { display:flex; justify-content:space-between; font:13px/1.4 system-ui, sans-serif;
             color:var(--gris); border-bottom:1px solid var(--filet); padding:.4rem 0 .6rem;
             margin:.4rem 0 1.5rem; }
  .theme { border-bottom:1px solid var(--filet); padding:1.1rem 0; }
  .theme header { display:flex; gap:.9rem; align-items:flex-start; }
  .rang { font:700 1.6rem/1 Georgia, serif; color:var(--accent); min-width:2rem; text-align:right; }
  h2 { font-size:1.2rem; line-height:1.3; margin:0; }
  .meta { margin:.25rem 0 0; font:13px/1.4 system-ui, sans-serif; color:var(--gris); }
  .mots { font-style:italic; }
  ol { list-style:none; margin:.7rem 0 0 2.9rem; padding:0; }
  li { margin:.45rem 0; }
  li a { color:var(--encre); text-decoration:none; border-bottom:1px solid var(--filet); }
  li a:hover { color:var(--accent); border-color:var(--accent); }
  .src { display:block; font:12px/1.4 system-ui, sans-serif; color:var(--gris); margin-top:.1rem; }
  .tag { border:1px solid var(--filet); border-radius:3px; padding:0 .3rem; font-size:11px; }
  footer { margin-top:2rem; border-top:3px double var(--encre); padding-top:1rem;
           font:13px/1.6 system-ui, sans-serif; color:var(--gris); }
  footer dl { display:grid; grid-template-columns:max-content 1fr; gap:.15rem 1rem; margin:0; }
  footer dt { font-weight:600; color:var(--encre); }
  footer dd { margin:0; word-break:break-all; }
  footer a { color:var(--gris); }
"""


def render_html(edition: dict) -> str:
    """Page HTML autonome (aucune ressource externe). Structure : voir docs/donnees.md."""
    e = html.escape
    cov = edition["couverture"]
    blocs = []
    for t in edition["themes"]:
        items = "".join(
            f'<li class="titre" data-source="{e(a["source"])}" data-type="{e(a["type"])}"'
            f' data-publie-le="{a["publie_le"].astimezone(UTC).isoformat()}">'
            f'<a href="{e(a["lien"])}">{e(a["titre"])}</a>'
            f'<span class="src">{e(a["source"])} <span class="tag">{e(a["type"])}</span>'
            "</span></li>"
            for a in t["titres"]
        )
        blocs.append(
            f'\n  <section class="theme" id="theme-{t["rang"]}" data-rang="{t["rang"]}"'
            f' data-taille="{t["taille"]}">\n    <header><span class="rang">{t["rang"]}</span><div>'
            f'<h2>{e(t["nom"])}</h2><p class="meta">{t["taille"]} articles · '
            f'<span class="mots">{" · ".join(e(m) for m in t["mots_cles"])}</span></p></div>'
            f"</header>\n    <ol>{items}</ol>\n  </section>"
        )
    fenetre = edition["fenetre"]
    periode = (
        f"du {date_fr(fenetre[0].astimezone(PARIS))} {_heure(fenetre[0])}"
        f" au {date_fr(fenetre[1].astimezone(PARIS))} {_heure(fenetre[1])} (heure de Paris)"
        if fenetre
        else "aucun run"
    )
    version = edition["version_modele"] or "inconnue"
    jour = date_fr(edition["date"])
    return f"""<!DOCTYPE html>
<html lang="fr">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="gazette:schema" content="{SCHEMA}">
<meta name="gazette:date" content="{edition["date"].isoformat()}">
<meta name="gazette:genere-le" content="{edition["genere_le"].astimezone(UTC).isoformat()}">
<meta name="gazette:run" content="{edition["run_id"] or ""}">
<meta name="gazette:version-modele" content="{e(version)}">
<title>La Gazette — {jour}</title>
<style>{STYLE}</style>
</head>
<body>
<main>
  <div class="une"><h1>La Gazette</h1><p>Les thèmes du jour dans la presse française</p></div>
  <div class="bandeau"><span>Édition du {jour}</span>
    <span>{cov["themes"]} thèmes · {cov["articles"]} articles</span></div>
{"".join(blocs)}
  <footer>
    <dl id="couverture" data-articles="{cov["articles"]}" data-sources-pqr="{cov["sources_pqr"]}"
        data-sources-pqn="{cov["sources_pqn"]}">
      <dt>Couverture</dt><dd>{cov["articles"]} articles, dont {cov["articles_en_bruit"]} hors
        thème · {cov["sources_pqr"]} sources PQR · {cov["sources_pqn"]} sources PQN</dd>
      <dt>Période</dt><dd>{periode}</dd>
      <dt>Générée le</dt><dd>{jour} à {_heure(edition["genere_le"])}</dd>
      <dt>Version du modèle</dt><dd>{e(version[:12])} · run {edition["run_id"] or "—"}</dd>
      <dt>Archives</dt><dd><a href="archives.html">toutes les éditions</a></dd>
    </dl>
  </footer>
</main>
</body>
</html>
"""


# --- Publication et archive ------------------------------------------------------------


def _write_atomic(path: Path, text: str) -> None:
    """Écrit à côté puis renomme : un lecteur ne voit jamais une page à moitié écrite."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(
        "w", encoding="utf-8", dir=path.parent, delete=False, suffix=".tmp"
    ) as stream:
        stream.write(text)
    os.replace(stream.name, path)


class LocalSite:
    """Site statique dans un dossier (poste local, tests)."""

    def __init__(self, root: Path):
        self.root = root

    def write(self, path: str, text: str, cache_seconds: int) -> None:
        _write_atomic(self.root / path, text)

    def url(self, path: str) -> str:
        return str(self.root / path)


class BlobSite:
    """Site statique d'un compte de stockage Azure (conteneur $web), écrit par l'API REST.

    container_url : https://<compte>.blob.core.windows.net/$web ; sas : jeton SAS du
    conteneur (écriture seule, secret du job). Un dépôt de blob est atomique : un lecteur
    voit l'ancienne ou la nouvelle page, jamais un mélange."""

    def __init__(self, container_url: str, sas: str, public_url: str = "", client=None):
        self.container_url = container_url.rstrip("/")
        self.sas = sas.lstrip("?")
        self.public_url = public_url.rstrip("/")
        self.client = client or httpx.Client(timeout=30)

    def write(self, path: str, text: str, cache_seconds: int) -> None:
        headers = {
            "x-ms-blob-type": "BlockBlob",
            "x-ms-blob-content-type": "text/html; charset=utf-8",
            "x-ms-blob-cache-control": f"public, max-age={cache_seconds}",
        }
        url = f"{self.container_url}/{path}?{self.sas}"
        for attempt in range(4):  # 1, 2, 4 s : même politesse que la collecte
            try:
                response = self.client.put(url, content=text.encode("utf-8"), headers=headers)
            except httpx.TransportError:
                if attempt == 3:
                    raise
            else:
                if response.status_code < 500 or attempt == 3:
                    response.raise_for_status()
                    return
            clock_time.sleep(2**attempt)

    def url(self, path: str) -> str:
        return f"{self.public_url}/{path}" if self.public_url else path


class Publisher:
    """index.html (URL stable), editions/AAAA-MM-JJ.html (archive), archives.html (liste,
    tirée de la table editions). Les éditions refusées vont dans un dossier jamais publié."""

    def __init__(self, site, refused: Path):
        self.site, self.refused = site, refused

    def publish(self, day, page: str, days) -> str:
        relative = f"editions/{day.isoformat()}.html"
        archived = page.replace('href="archives.html"', 'href="../archives.html"')
        # Archive d'abord : si l'index échoue ensuite, rien n'est perdu.
        self.site.write(relative, archived, cache_seconds=86400)
        self.site.write("index.html", page, cache_seconds=300)
        links = "".join(
            f'<li><a href="editions/{d.isoformat()}.html">{d.isoformat()}</a></li>'
            for d in sorted(set(days) | {day}, reverse=True)
        )
        self.site.write(
            "archives.html",
            '<!DOCTYPE html><html lang="fr"><head><meta charset="utf-8">'
            "<title>La Gazette — archives</title></head><body><h1>Archives de La Gazette</h1>"
            f'<p><a href="index.html">Édition du jour</a></p><ul>{links}</ul></body></html>\n',
            cache_seconds=300,
        )
        return relative

    def keep_refused(self, day, page: str, at: datetime) -> str:
        path = self.refused / f"{day.isoformat()}-{at.astimezone(UTC):%H%M%S}.html"
        _write_atomic(path, page)
        return str(path)


def LocalPublisher(site: Path, refused: Path) -> Publisher:  # noqa: N802 - nom historique
    return Publisher(LocalSite(site), refused)


# --- Enchaînement ----------------------------------------------------------------------


def run_edition(
    store: EditionStore,
    publisher,
    config: dict,
    clock=lambda: datetime.now(UTC),
    deadline: bool = True,
    durees: dict | None = None,
) -> dict:
    """Génère, contrôle, puis publie ou met de côté ; trace tout en table editions."""
    started = clock()
    run = store.latest_published_run()
    themes, articles = store.theme_rows(run["id"]) if run else ([], [])
    edition = build_edition(run, themes, articles, store.source_types(), started, config)
    page = render_html(edition)
    generated = clock()
    checks = check_edition(edition, generated, config, deadline)
    checked = clock()
    published = all(check.ok for check in checks)
    if published:
        chemin = publisher.publish(edition["date"], page, store.published_days())
    else:
        chemin = publisher.keep_refused(edition["date"], page, started)
    done = clock()
    metriques = dict(durees or {}) | {
        "duree_generation_s": round((generated - started).total_seconds(), 3),
        "duree_controles_s": round((checked - generated).total_seconds(), 3),
        "duree_publication_s": round((done - checked).total_seconds(), 3),
        "themes": len(edition["themes"]),
        "titres": sum(len(t["titres"]) for t in edition["themes"]),
        "articles": edition["couverture"]["articles"],
        "heure_publication": done.astimezone(PARIS).strftime("%H:%M:%S") if published else None,
    }
    row = {
        "date_edition": edition["date"],
        "run_id": edition["run_id"],
        "statut": "publiee" if published else "refusee",
        "genere_le": started,
        "publie_le": done if published else None,
        "version_modele": edition["version_modele"],
        "schema": SCHEMA,
        "controles": [check.as_dict() for check in checks],
        "couverture": edition["couverture"],
        "metriques": metriques,
        "chemin": chemin if published else None,
    }
    store.record_edition(row)
    failed = [check.id for check in checks if not check.ok]
    if failed:
        logger.warning(
            "Édition du %s REFUSÉE : %s (gardée dans %s)", edition["date"], failed, chemin
        )
    else:
        logger.info("Édition du %s publiée : %s", edition["date"], chemin)
    return row | {"chemin": chemin}


def site_from_env(local: Path):
    """SITE_BLOB_URL + SITE_BLOB_SAS (production Azure) ; sinon le dossier local."""
    url, sas = os.environ.get("SITE_BLOB_URL"), os.environ.get("SITE_BLOB_SAS")
    if url and sas:
        return BlobSite(url, sas, os.environ.get("SITE_PUBLIC_URL", ""))
    return LocalSite(local)


def run_daily_edition(
    site: Path, refused: Path, deadline: bool = True, durees: dict | None = None
) -> dict:
    """Édition du pipeline : lit le dernier run publié en base (DATABASE_URL requis)."""
    database_url = os.environ.get("DATABASE_URL")
    if not database_url:
        raise RuntimeError("DATABASE_URL non défini : l'édition se génère depuis la base.")
    from gazette.db import PostgresEditionStore, connect, migrate

    with connect(database_url) as conn:
        migrate(conn)
        return run_edition(
            PostgresEditionStore(conn),
            Publisher(site_from_env(site), refused),
            load_config(),
            deadline=deadline,
            durees=durees,
        )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Générer, contrôler et publier l'édition.")
    parser.add_argument("--site", type=Path, default=Path("/data/site"))
    parser.add_argument("--refusees", type=Path, default=Path("/data/editions-refusees"))
    parser.add_argument(
        "--essai", action="store_true", help="édition lancée à la main : E06 (7 h 30) ignoré"
    )
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    result = run_daily_edition(args.site, args.refusees, deadline=not args.essai)
    for check in result["controles"]:
        print(f"{'OK ' if check['ok'] else 'KO '} {check['id']:<26} {check['detail']}")
    print(f"Statut : {result['statut']} ({result['chemin']})")
    return 0 if result["statut"] == "publiee" else 1


if __name__ == "__main__":
    raise SystemExit(main())
