PRAGMA journal_mode = WAL;
PRAGMA synchronous = FULL;
PRAGMA foreign_keys = ON;
CREATE TABLE IF NOT EXISTS runs(
    id TEXT PRIMARY KEY, created REAL NOT NULL, status TEXT NOT NULL, root TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS agents(
    id TEXT PRIMARY KEY, run TEXT REFERENCES runs, pod TEXT NOT NULL, parent TEXT,
    name TEXT NOT NULL, provider TEXT NOT NULL, program TEXT NOT NULL,
    state TEXT NOT NULL DEFAULT 'idle', wait_id TEXT UNIQUE, checkpoint TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS members ON agents(run);
CREATE TABLE IF NOT EXISTS inbox(
    id INTEGER PRIMARY KEY AUTOINCREMENT, agent TEXT REFERENCES agents ON DELETE CASCADE,
    input TEXT NOT NULL, started REAL
);
CREATE INDEX IF NOT EXISTS mailbox ON inbox(agent,id);
CREATE TABLE IF NOT EXISTS events(
    seq INTEGER PRIMARY KEY, ts REAL NOT NULL, run TEXT NOT NULL, agent TEXT NOT NULL,
    pod TEXT NOT NULL, turn INTEGER, kind TEXT NOT NULL, data TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS trace ON events(run,seq);
CREATE INDEX IF NOT EXISTS history ON events(agent,seq);
CREATE VIRTUAL TABLE IF NOT EXISTS search USING fts5(kind,data,content='events',content_rowid='seq');
CREATE TRIGGER IF NOT EXISTS index_event AFTER INSERT ON events BEGIN
    INSERT INTO search(rowid,kind,data) VALUES(new.seq,new.kind,new.data);
END;
CREATE TRIGGER IF NOT EXISTS immutable_update BEFORE UPDATE ON events BEGIN
    SELECT RAISE(ABORT,'immutable event');
END;
CREATE TRIGGER IF NOT EXISTS immutable_delete BEFORE DELETE ON events BEGIN
    SELECT RAISE(ABORT,'immutable event');
END;
