-- Tables as created by Crush's goose migrations (internal/db/migrations, "Up" sections), main @ e833ada.
-- 20250424200609_initial.sql
-- Sessions
CREATE TABLE IF NOT EXISTS sessions (
    id TEXT PRIMARY KEY,
    parent_session_id TEXT,
    title TEXT NOT NULL,
    message_count INTEGER NOT NULL DEFAULT 0 CHECK (message_count >= 0),
    prompt_tokens  INTEGER NOT NULL DEFAULT 0 CHECK (prompt_tokens >= 0),
    completion_tokens  INTEGER NOT NULL DEFAULT 0 CHECK (completion_tokens>= 0),
    cost REAL NOT NULL DEFAULT 0.0 CHECK (cost >= 0.0),
    updated_at INTEGER NOT NULL,  -- Unix timestamp in seconds
    created_at INTEGER NOT NULL   -- Unix timestamp in seconds
);

CREATE TRIGGER IF NOT EXISTS update_sessions_updated_at
AFTER UPDATE ON sessions
BEGIN
UPDATE sessions SET updated_at = strftime('%s', 'now')
WHERE id = new.id;
END;

-- Files
CREATE TABLE IF NOT EXISTS files (
    id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL,
    path TEXT NOT NULL,
    content TEXT NOT NULL,
    version INTEGER NOT NULL DEFAULT 0,
    created_at INTEGER NOT NULL,  -- Unix timestamp in seconds
    updated_at INTEGER NOT NULL,  -- Unix timestamp in seconds
    FOREIGN KEY (session_id) REFERENCES sessions (id) ON DELETE CASCADE,
    UNIQUE(path, session_id, version)
);

CREATE INDEX IF NOT EXISTS idx_files_session_id ON files (session_id);
CREATE INDEX IF NOT EXISTS idx_files_path ON files (path);

CREATE TRIGGER IF NOT EXISTS update_files_updated_at
AFTER UPDATE ON files
BEGIN
UPDATE files SET updated_at = strftime('%s', 'now')
WHERE id = new.id;
END;

-- Messages
CREATE TABLE IF NOT EXISTS messages (
    id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL,
    role TEXT NOT NULL,
    parts TEXT NOT NULL default '[]',
    model TEXT,
    created_at INTEGER NOT NULL,  -- Unix timestamp in seconds
    updated_at INTEGER NOT NULL,  -- Unix timestamp in seconds
    finished_at INTEGER,  -- Unix timestamp in seconds
    FOREIGN KEY (session_id) REFERENCES sessions (id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_messages_session_id ON messages (session_id);

CREATE TRIGGER IF NOT EXISTS update_messages_updated_at
AFTER UPDATE ON messages
BEGIN
UPDATE messages SET updated_at = strftime('%s', 'now')
WHERE id = new.id;
END;

CREATE TRIGGER IF NOT EXISTS update_session_message_count_on_insert
AFTER INSERT ON messages
BEGIN
UPDATE sessions SET
    message_count = message_count + 1
WHERE id = new.session_id;
END;

CREATE TRIGGER IF NOT EXISTS update_session_message_count_on_delete
AFTER DELETE ON messages
BEGIN
UPDATE sessions SET
    message_count = message_count - 1
WHERE id = old.session_id;
END;


-- 20250515105448_add_summary_message_id.sql
ALTER TABLE sessions ADD COLUMN summary_message_id TEXT;

-- 20250624000000_add_created_at_indexes.sql
-- Add indexes on created_at columns for better ORDER BY performance
CREATE INDEX IF NOT EXISTS idx_sessions_created_at ON sessions (created_at);
CREATE INDEX IF NOT EXISTS idx_messages_created_at ON messages (created_at);
CREATE INDEX IF NOT EXISTS idx_files_created_at ON files (created_at);

-- 20250627000000_add_provider_to_messages.sql
-- Add provider column to messages table
ALTER TABLE messages ADD COLUMN provider TEXT;

-- 20250810000000_add_is_summary_message.sql
ALTER TABLE messages ADD COLUMN is_summary_message INTEGER DEFAULT 0 NOT NULL;

-- 20250812000000_add_todos_to_sessions.sql
ALTER TABLE sessions ADD COLUMN todos TEXT;

-- 20260127000000_add_read_files_table.sql
CREATE TABLE IF NOT EXISTS read_files (
    session_id TEXT NOT NULL CHECK (session_id != ''),
    path TEXT NOT NULL CHECK (path != ''),
    read_at INTEGER NOT NULL,  -- Unix timestamp in seconds when file was last read
    FOREIGN KEY (session_id) REFERENCES sessions (id) ON DELETE CASCADE,
    PRIMARY KEY (path, session_id)
);

CREATE INDEX IF NOT EXISTS idx_read_files_session_id ON read_files (session_id);
CREATE INDEX IF NOT EXISTS idx_read_files_path ON read_files (path);

-- 20260902000000_add_prism_model_to_messages.sql
-- Add Prism model columns to messages table. Set on Hyper turns served
-- through a Prism model, from the X-Prism-* response headers and trailers.
ALTER TABLE messages ADD COLUMN prism_model_id TEXT;
ALTER TABLE messages ADD COLUMN prism_model_name TEXT;
ALTER TABLE messages ADD COLUMN prism_hypercredit_savings REAL;
ALTER TABLE messages ADD COLUMN prism_dollar_savings REAL;

-- 20260912000000_add_messages_role_index.sql
-- Prompt history reads every user message. Without this, SQLite walks the
-- whole messages table. role first so it can seek; created_at second so the
-- rows come back ordered and the ORDER BY needs no sort.
CREATE INDEX IF NOT EXISTS idx_messages_role_created_at ON messages (role, created_at);

-- 20260921000000_add_channel_to_sessions.sql
ALTER TABLE sessions ADD COLUMN channel TEXT;

-- 20260928000000_add_mcp_disabled_servers.sql
CREATE TABLE IF NOT EXISTS mcp_disabled_servers (
    name TEXT PRIMARY KEY
);

-- 20260928000001_add_mcp_enabled_servers.sql
CREATE TABLE IF NOT EXISTS mcp_enabled_servers (
    name TEXT PRIMARY KEY
);

-- 20261106000000_add_model_name_to_messages.sql
-- Add model name to messages table. Stores the resolved display name of
-- the model at the time the message was created, so the UI can still show
-- a friendly name after the model is renamed or removed from config.
ALTER TABLE messages ADD COLUMN model_name TEXT;

-- 20261109000000_add_skill_overrides.sql
CREATE TABLE IF NOT EXISTS disabled_skills (
    name TEXT PRIMARY KEY
);
CREATE TABLE IF NOT EXISTS enabled_skills (
    name TEXT PRIMARY KEY
);

-- 20261130000000_add_prism_model_effort_to_messages.sql
-- Add Prism reasoning effort columns to messages table. Set on Hyper turns
-- served through a Prism model, from the X-Prism-Model-Effort-* response
-- headers. They are only populated when the router reports an effort, so
-- they can be empty even when prism_model_id and prism_model_name are set.
ALTER TABLE messages ADD COLUMN prism_model_effort_id TEXT;
ALTER TABLE messages ADD COLUMN prism_model_effort_name TEXT;

-- 20261201000000_add_summary_cut_message_id.sql
ALTER TABLE sessions ADD COLUMN summary_cut_message_id TEXT;
ALTER TABLE sessions ADD COLUMN prev_summary_message_id TEXT;
ALTER TABLE sessions ADD COLUMN prev_summary_cut_message_id TEXT;

-- 20261201000001_add_compaction_ledger.sql
-- The ledger holds a session's distilled memory as append-only rows: what
-- happened, what was decided, and which entries were later retired. Compaction
-- renders a checkpoint from these rows without a model when any exist.
CREATE TABLE IF NOT EXISTS compaction_ledger (
    id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL,
    seq INTEGER NOT NULL CHECK (seq >= 0),
    kind TEXT NOT NULL,
    text TEXT NOT NULL,
    relevance INTEGER NOT NULL DEFAULT 0 CHECK (relevance >= 0),
    sources TEXT NOT NULL DEFAULT '[]',
    retires TEXT NOT NULL DEFAULT '[]',
    created_at INTEGER NOT NULL,  -- Unix timestamp in seconds
    FOREIGN KEY (session_id) REFERENCES sessions (id) ON DELETE CASCADE
);

-- One row per (session, seq): the seq is the ledger's only clock, so a
-- duplicate would fork history.
CREATE UNIQUE INDEX IF NOT EXISTS idx_compaction_ledger_session_seq
    ON compaction_ledger (session_id, seq);

