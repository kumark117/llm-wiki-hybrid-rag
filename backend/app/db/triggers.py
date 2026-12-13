"""Database triggers that enforce append-only audit rows and immutable versions."""
from __future__ import annotations

from sqlalchemy import text
from sqlalchemy.engine import Connection

SQLITE = [
    """CREATE TRIGGER IF NOT EXISTS wiki_audit_no_update BEFORE UPDATE ON wiki_audit
       BEGIN SELECT RAISE(ABORT, 'wiki_audit is append-only'); END""",
    """CREATE TRIGGER IF NOT EXISTS wiki_audit_no_delete BEFORE DELETE ON wiki_audit
       BEGIN SELECT RAISE(ABORT, 'wiki_audit is append-only'); END""",
    """CREATE TRIGGER IF NOT EXISTS wiki_version_immutable BEFORE UPDATE ON wiki_document_versions
       WHEN OLD.content != NEW.content OR OLD.title != NEW.title OR OLD.content_hash != NEW.content_hash
       BEGIN SELECT RAISE(ABORT, 'wiki versions are immutable'); END""",
    """CREATE TRIGGER IF NOT EXISTS golden_item_frozen_update BEFORE UPDATE ON golden_dataset_items
       WHEN (SELECT frozen FROM golden_dataset_versions WHERE id = OLD.version_id) = 1
       BEGIN SELECT RAISE(ABORT, 'golden dataset version is frozen'); END""",
    """CREATE TRIGGER IF NOT EXISTS golden_item_frozen_delete BEFORE DELETE ON golden_dataset_items
       WHEN (SELECT frozen FROM golden_dataset_versions WHERE id = OLD.version_id) = 1
       BEGIN SELECT RAISE(ABORT, 'golden dataset version is frozen'); END""",
    """CREATE TRIGGER IF NOT EXISTS golden_item_frozen_insert BEFORE INSERT ON golden_dataset_items
       WHEN (SELECT frozen FROM golden_dataset_versions WHERE id = NEW.version_id) = 1
       BEGIN SELECT RAISE(ABORT, 'golden dataset version is frozen'); END""",
]

POSTGRES = [
    """CREATE OR REPLACE FUNCTION forbid_change() RETURNS trigger AS $$
       BEGIN RAISE EXCEPTION 'append-only table'; END; $$ LANGUAGE plpgsql""",
    """CREATE OR REPLACE FUNCTION wiki_version_guard() RETURNS trigger AS $$
       BEGIN IF OLD.content <> NEW.content OR OLD.title <> NEW.title OR OLD.content_hash <> NEW.content_hash
       THEN RAISE EXCEPTION 'wiki versions are immutable'; END IF; RETURN NEW; END; $$ LANGUAGE plpgsql""",
    """CREATE OR REPLACE FUNCTION golden_guard() RETURNS trigger AS $$
       DECLARE v uuid; f boolean; BEGIN
       SELECT frozen INTO f FROM golden_dataset_versions WHERE id = COALESCE(NEW.version_id, OLD.version_id);
       IF f THEN RAISE EXCEPTION 'golden dataset version is frozen'; END IF;
       RETURN COALESCE(NEW, OLD); END; $$ LANGUAGE plpgsql""",
    "DROP TRIGGER IF EXISTS wiki_audit_guard ON wiki_audit",
    "CREATE TRIGGER wiki_audit_guard BEFORE UPDATE OR DELETE ON wiki_audit FOR EACH ROW EXECUTE FUNCTION forbid_change()",
    "DROP TRIGGER IF EXISTS wiki_version_guard ON wiki_document_versions",
    "CREATE TRIGGER wiki_version_guard BEFORE UPDATE ON wiki_document_versions FOR EACH ROW EXECUTE FUNCTION wiki_version_guard()",
    "DROP TRIGGER IF EXISTS golden_guard ON golden_dataset_items",
    "CREATE TRIGGER golden_guard BEFORE INSERT OR UPDATE OR DELETE ON golden_dataset_items FOR EACH ROW EXECUTE FUNCTION golden_guard()",
]


def install_triggers(conn: Connection) -> None:
    """Create the triggers for the connection's dialect (PostgreSQL SQL is untested here)."""
    stmts = SQLITE if conn.dialect.name == "sqlite" else POSTGRES
    for s in stmts:
        conn.execute(text(s))
