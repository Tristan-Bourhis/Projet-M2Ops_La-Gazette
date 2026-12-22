"""Un rôle de base par usage, avec ses limites (TD 8). Lancé par le rôle administrateur :

    python -m gazette.mlops roles       # job gazette-mlops (sh bin/azure-mlops roles)

Les rôles et leurs droits sont créés par migrations/007_roles.sql ; ici, on leur donne la
connexion (mot de passe lu dans ROLE_PASSWORD_<USAGE>, secrets des jobs Azure) et des
limites qui protègent la base partagée (B1ms : 1 vCore, 2 Gio, ≈ 50 connexions).
"""

import os

from psycopg import sql

# rôle : (connexions max, durée max d'une requête, durée max d'une transaction inactive)
LIMITS = {
    "gazette_collecte": (3, "60s", "60s"),  # passage ≈ 10 s ; requêtes courtes
    "gazette_edition": (3, "300s", "120s"),  # regroupement ≈ 50 s, lectures de 24 h d'articles
    "gazette_sauvegarde": (2, "900s", "900s"),  # COPY de toutes les tables, une transaction
    "gazette_lecture": (5, "30s", "300s"),  # consultation : jamais de requête qui bloque
}


def apply(conn, passwords: dict[str, str]) -> list[str]:
    done = []
    for role, (connections, statement, idle) in LIMITS.items():
        password = passwords.get(role)
        login = (
            sql.SQL("LOGIN PASSWORD {}").format(sql.Literal(password))
            if password
            else (sql.SQL("NOLOGIN"))
        )
        conn.execute(
            sql.SQL("ALTER ROLE {} WITH {} CONNECTION LIMIT {}").format(
                sql.Identifier(role), login, sql.Literal(connections)
            )
        )
        for setting, value in (
            ("statement_timeout", statement),
            ("idle_in_transaction_session_timeout", idle),
        ):
            conn.execute(
                sql.SQL("ALTER ROLE {} SET {} = {}").format(
                    sql.Identifier(role), sql.Identifier(setting), sql.Literal(value)
                )
            )
        done.append(f"{role} ({'connexion' if password else 'sans connexion'})")
    return done


def passwords_from_env() -> dict[str, str]:
    return {
        role: os.environ[f"ROLE_PASSWORD_{role.removeprefix('gazette_').upper()}"]
        for role in LIMITS
        if os.environ.get(f"ROLE_PASSWORD_{role.removeprefix('gazette_').upper()}")
    }
