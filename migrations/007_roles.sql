-- Migration 007 : un rôle de base par usage (TD 8). Rôles de groupe créés sans connexion ;
-- `python -m gazette.mlops roles` (rôle administrateur) leur donne un mot de passe et leurs
-- limites. Seul l'administrateur crée ou modifie des tables (migrations).
--   gazette_collecte   : job de collecte (sources, nettoyage, contrôles qualité)
--   gazette_edition    : job de 7 h (nettoyage, regroupement, édition)
--   gazette_sauvegarde : job de sauvegarde (lecture seule)
--   gazette_lecture    : consultation humaine, tableaux, requêtes d'exploitation
-- Toute nouvelle table devra recevoir ses droits dans sa propre migration
-- (tests/test_roles.py le vérifie).
DO $$
DECLARE
    r text;
BEGIN
    FOREACH r IN ARRAY ARRAY['gazette_collecte', 'gazette_edition', 'gazette_sauvegarde',
                             'gazette_lecture'] LOOP
        IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = r) THEN
            EXECUTE format('CREATE ROLE %I NOLOGIN', r);
        END IF;
        EXECUTE format('GRANT CONNECT ON DATABASE %I TO %I', current_database(), r);
        EXECUTE format('GRANT USAGE ON SCHEMA public TO %I', r);
        EXECUTE format('GRANT SELECT ON ALL TABLES IN SCHEMA public TO %I', r);
    END LOOP;
END $$;

-- Collecte : état des sources, articles nettoyés, rejets, contrôles qualité.
GRANT INSERT, UPDATE ON sources TO gazette_collecte;
GRANT INSERT ON articles_propres, rejets, controles_qualite TO gazette_collecte, gazette_edition;
GRANT USAGE ON SEQUENCE controles_qualite_id_seq TO gazette_collecte, gazette_edition;

-- Édition : runs tracés et évalués, thèmes, embeddings, éditions.
GRANT INSERT, UPDATE ON runs TO gazette_edition;
GRANT INSERT ON embeddings, themes, articles_themes, editions TO gazette_edition;
GRANT USAGE ON SEQUENCE runs_id_seq, themes_id_seq, editions_id_seq TO gazette_edition;
