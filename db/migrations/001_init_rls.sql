-- =============================================================================
-- 001_init_rls.sql — Schéma + cloisonnement Row-Level Security (fail-closed)
--
-- À exécuter avec le rôle propriétaire/superuser (migrations), JAMAIS par l'API.
-- L'API et le serveur MCP se connectent uniquement avec le rôle `app_user`,
-- qui n'est ni superuser ni BYPASSRLS, et n'est pas propriétaire des tables.
--
-- Règles d'accès :
--   analyst          -> chunks/documents access_level = 'public'
--   auditor, admin   -> access_level IN ('public', 'restricted')
--   app.role absent, vide ou inconnu -> 0 ligne (fail-closed)
-- =============================================================================

CREATE EXTENSION IF NOT EXISTS vector;
CREATE EXTENSION IF NOT EXISTS pg_trgm;

-- gen_random_uuid() est fourni nativement depuis PostgreSQL 13.

-- -----------------------------------------------------------------------------
-- Rôle applicatif dédié
-- -----------------------------------------------------------------------------
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'app_user') THEN
        CREATE ROLE app_user
            LOGIN
            NOSUPERUSER
            NOCREATEDB
            NOCREATEROLE
            NOINHERIT
            NOREPLICATION
            NOBYPASSRLS;
    END IF;
END
$$;

-- Garantit les attributs même si le rôle préexistait.
ALTER ROLE app_user NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE;

-- Le mot de passe est défini hors migration (scripts/apply_migrations.sh ou
-- docker-entrypoint) à partir de la variable APP_DB_PASSWORD.

-- -----------------------------------------------------------------------------
-- Tables
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS documents (
    id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    source        text NOT NULL UNIQUE,          -- identifiant stable, ex. 'anssi-guide-hygiene'
    title         text NOT NULL,
    uri           text,                          -- URL officielle ou chemin dans le dépôt
    access_level  text NOT NULL CHECK (access_level IN ('public', 'restricted')),
    sha256        text,
    ingested_at   timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS chunks (
    id                  uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    document_id         uuid NOT NULL REFERENCES documents (id) ON DELETE CASCADE,
    chunk_index         integer NOT NULL DEFAULT 0,
    content             text NOT NULL,
    embedding           vector(1024),            -- BAAI/bge-m3 (dense, 1024 dimensions)
    tsv                 tsvector GENERATED ALWAYS AS (
                            to_tsvector('simple', coalesce(article_ou_section, '') || ' ' || content)
                        ) STORED,
    source              text NOT NULL,
    article_ou_section  text,
    page                integer,
    access_level        text NOT NULL CHECK (access_level IN ('public', 'restricted')),
    created_at          timestamptz NOT NULL DEFAULT now(),
    UNIQUE (document_id, chunk_index)
);

COMMENT ON COLUMN chunks.access_level IS
    'Recopié depuis documents.access_level à l''ingestion ; utilisé par les policies RLS.';

-- -----------------------------------------------------------------------------
-- Index
-- -----------------------------------------------------------------------------
CREATE INDEX IF NOT EXISTS chunks_embedding_hnsw_idx
    ON chunks USING hnsw (embedding vector_cosine_ops);
CREATE INDEX IF NOT EXISTS chunks_tsv_gin_idx
    ON chunks USING gin (tsv);
CREATE INDEX IF NOT EXISTS chunks_content_trgm_idx
    ON chunks USING gin (content gin_trgm_ops);
CREATE INDEX IF NOT EXISTS chunks_access_level_idx ON chunks (access_level);
CREATE INDEX IF NOT EXISTS chunks_document_id_idx ON chunks (document_id);

-- -----------------------------------------------------------------------------
-- Privilèges : lecture seule pour app_user
-- -----------------------------------------------------------------------------
REVOKE ALL ON documents, chunks FROM PUBLIC;
GRANT USAGE ON SCHEMA public TO app_user;
GRANT SELECT ON documents, chunks TO app_user;

-- -----------------------------------------------------------------------------
-- Row-Level Security : ENABLE + FORCE (s'applique aussi au propriétaire non superuser)
-- -----------------------------------------------------------------------------
ALTER TABLE documents ENABLE ROW LEVEL SECURITY;
ALTER TABLE documents FORCE ROW LEVEL SECURITY;
ALTER TABLE chunks ENABLE ROW LEVEL SECURITY;
ALTER TABLE chunks FORCE ROW LEVEL SECURITY;

-- current_setting('app.role', true) renvoie NULL si le paramètre n'a jamais été défini.
-- Le CASE renvoie alors false : aucune ligne n'est visible.

DROP POLICY IF EXISTS chunks_select_by_role ON chunks;
CREATE POLICY chunks_select_by_role ON chunks
    FOR SELECT
    TO app_user
    USING (
        CASE current_setting('app.role', true)
            WHEN 'analyst' THEN access_level = 'public'
            WHEN 'auditor' THEN access_level IN ('public', 'restricted')
            WHEN 'admin'   THEN access_level IN ('public', 'restricted')
            ELSE false
        END
    );

DROP POLICY IF EXISTS documents_select_by_role ON documents;
CREATE POLICY documents_select_by_role ON documents
    FOR SELECT
    TO app_user
    USING (
        CASE current_setting('app.role', true)
            WHEN 'analyst' THEN access_level = 'public'
            WHEN 'auditor' THEN access_level IN ('public', 'restricted')
            WHEN 'admin'   THEN access_level IN ('public', 'restricted')
            ELSE false
        END
    );

-- Aucune policy INSERT/UPDATE/DELETE pour app_user : toute écriture est refusée par défaut.
