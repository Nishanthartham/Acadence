CREATE EXTENSION IF NOT EXISTS vector;
CREATE TABLE course_resources (
    resource_id UUID PRIMARY KEY,
    offering_id BIGINT NOT NULL REFERENCES course_offerings(offering_id),
    owner_id BIGINT NOT NULL REFERENCES users(user_id),
    source_key TEXT NOT NULL,
    resource_type TEXT NOT NULL,
    title TEXT NOT NULL,
    source_url TEXT,
    canvas_course_id BIGINT,
    canvas_resource_id TEXT,
    source_updated_at TEXT,
    content_hash TEXT NOT NULL,
    embedding_model TEXT NOT NULL,
    sync_status TEXT NOT NULL CHECK (sync_status IN ('completed','failed')),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE(offering_id, owner_id, source_key)
);
CREATE TABLE resource_chunks (
    chunk_id UUID PRIMARY KEY,
    resource_id UUID NOT NULL REFERENCES course_resources(resource_id) ON DELETE CASCADE,
    chunk_index INTEGER NOT NULL,
    content TEXT NOT NULL,
    embedding VECTOR NOT NULL,
    page_number INTEGER,
    UNIQUE(resource_id, chunk_index)
);
CREATE INDEX idx_chunks_resource ON resource_chunks(resource_id);
CREATE INDEX idx_resource_scope ON course_resources(offering_id, owner_id);
CREATE TABLE resource_ingestion_jobs (
    job_id UUID PRIMARY KEY,
    offering_id BIGINT NOT NULL REFERENCES course_offerings(offering_id),
    owner_id BIGINT NOT NULL REFERENCES users(user_id),
    resource_id UUID REFERENCES course_resources(resource_id) ON DELETE SET NULL,
    status TEXT NOT NULL CHECK (status IN ('running','completed','failed')),
    attempts INTEGER NOT NULL DEFAULT 1,
    error_message TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    completed_at TIMESTAMPTZ
);
-- Exact search over authorized candidates; model/dimension is filtered before distance.
-- No fixed-dimension ANN index: re-ingest resources when changing the embedding model.
