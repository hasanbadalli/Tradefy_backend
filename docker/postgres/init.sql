-- Runs once, the first time the postgres volume is initialised.
--
-- Extensions are per-database and require superuser, so this is the natural
-- place for them: the entrypoint runs as the superuser before the app ever
-- connects.

-- Vector similarity search. Needed for the RAG step later; enabling it now
-- costs nothing and means the extension is never the thing blocking us.
CREATE EXTENSION IF NOT EXISTS vector;

-- Trigram indexes, for fuzzy product-name search ("iphon" -> "iPhone").
-- PostgreSQL's LIKE cannot use a normal B-tree index for a leading wildcard;
-- pg_trgm can.
CREATE EXTENSION IF NOT EXISTS pg_trgm;

-- Server-side UUID generation, so the database can own primary keys.
CREATE EXTENSION IF NOT EXISTS "uuid-ossp";
