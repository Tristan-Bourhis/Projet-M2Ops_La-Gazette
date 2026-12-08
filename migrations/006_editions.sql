-- Migration 006 : éditions de 7 h (TD 7). Une ligne par tentative, publiée ou refusée.
-- Les refus restent tracés : « quelqu'un doit le savoir » (le TD 8 fera sonner l'alerte).
CREATE TABLE editions (
    id              bigserial PRIMARY KEY,
    date_edition    date NOT NULL,                  -- date de Paris de la génération
    run_id          bigint REFERENCES runs (id),    -- run de thèmes utilisé (NULL : aucun)
    statut          text NOT NULL CHECK (statut IN ('publiee', 'refusee')),
    genere_le       timestamptz NOT NULL,           -- début de la génération
    publie_le       timestamptz,                    -- NULL si refusée
    version_modele  text,
    schema          text NOT NULL,                  -- version du contrat de sortie
    controles       jsonb NOT NULL,                 -- E01…E07 : ok, valeur, seuil, détail
    couverture      jsonb NOT NULL,                 -- articles, sources PQR/PQN, thèmes
    metriques       jsonb NOT NULL,                 -- durées par étape (s), volumes
    chemin          text                            -- fichier d'archive publié
);
CREATE INDEX editions_date ON editions (date_edition DESC, id DESC);

COMMENT ON TABLE editions IS
    'Éditions de 7 h (TD 7) : publiées ou refusées par les contrôles en sortie. Rétention : 1 an.';
