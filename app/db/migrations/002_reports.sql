-- 002_reports: report versions and the review audit trail.
--
-- Integrity is enforced HERE, not only in application code, so a buggy code path cannot
-- violate it:
--   * only a 'draft' version's content may change; submitted/approved/rejected/withdrawn versions are immutable
--   * status may only move along draft -> submitted -> approved | rejected | withdrawn
--   * versions and audit events can never be deleted; audit events can never be updated

CREATE TABLE reports (
    report_id       TEXT PRIMARY KEY,
    analysis_id     TEXT NOT NULL REFERENCES analysis_runs(analysis_id),
    dataset_id      TEXT NOT NULL,
    title           TEXT NOT NULL,
    request_id      TEXT UNIQUE,                 -- client idempotency key for creation (nullable)
    created_by      TEXT NOT NULL,
    created_at      TEXT NOT NULL,
    current_version INTEGER NOT NULL CHECK (current_version >= 1)
);

CREATE TABLE report_versions (
    report_id           TEXT NOT NULL REFERENCES reports(report_id),
    version             INTEGER NOT NULL CHECK (version >= 1),
    status              TEXT NOT NULL CHECK (status IN ('draft', 'submitted', 'approved', 'rejected', 'withdrawn')),
    revision            INTEGER NOT NULL DEFAULT 0 CHECK (revision >= 0),   -- edit counter; ETag = v<version>-r<revision>
    content_json        TEXT NOT NULL,
    content_hash        TEXT NOT NULL,
    created_by          TEXT NOT NULL,
    created_at          TEXT NOT NULL,
    updated_at          TEXT NOT NULL,
    submitted_by        TEXT,
    submitted_at        TEXT,
    expires_at          TEXT,                    -- review deadline: undecided after this => expired, never auto-approved
    decided_by          TEXT,
    decided_at          TEXT,
    decision_comment    TEXT,
    approval_expires_at TEXT,                    -- export authority lapses after this
    PRIMARY KEY (report_id, version),
    CHECK (status = 'draft' OR (submitted_by IS NOT NULL AND submitted_at IS NOT NULL AND expires_at IS NOT NULL)),
    CHECK ((status IN ('approved', 'rejected')) =
           (decided_by IS NOT NULL AND decided_at IS NOT NULL AND decision_comment IS NOT NULL)),
    CHECK (status != 'approved' OR approval_expires_at IS NOT NULL)
);

CREATE TABLE review_events (
    event_id    INTEGER PRIMARY KEY AUTOINCREMENT,
    report_id   TEXT NOT NULL REFERENCES reports(report_id),
    version     INTEGER NOT NULL,
    event_type  TEXT NOT NULL CHECK (event_type IN
                ('created', 'edited', 'draft_created', 'submitted', 'approved', 'rejected', 'withdrawn', 'exported')),
    actor       TEXT NOT NULL,
    comment     TEXT,
    at          TEXT NOT NULL
);
CREATE INDEX idx_events_report ON review_events(report_id, event_id);

CREATE TRIGGER report_versions_immutable BEFORE UPDATE ON report_versions
WHEN OLD.status != 'draft' AND (NEW.content_json != OLD.content_json OR NEW.content_hash != OLD.content_hash
                                OR NEW.revision != OLD.revision OR NEW.version != OLD.version
                                OR NEW.report_id != OLD.report_id)
BEGIN SELECT RAISE(ABORT, 'report versions are immutable once submitted'); END;

CREATE TRIGGER report_versions_transitions BEFORE UPDATE OF status ON report_versions
WHEN NEW.status != OLD.status AND NOT (
        (OLD.status = 'draft' AND NEW.status = 'submitted') OR
        (OLD.status = 'submitted' AND NEW.status IN ('approved', 'rejected', 'withdrawn')))
BEGIN SELECT RAISE(ABORT, 'illegal report status transition'); END;

CREATE TRIGGER report_versions_no_delete BEFORE DELETE ON report_versions
BEGIN SELECT RAISE(ABORT, 'report versions cannot be deleted'); END;

CREATE TRIGGER review_events_no_update BEFORE UPDATE ON review_events
BEGIN SELECT RAISE(ABORT, 'review events are append-only'); END;

CREATE TRIGGER review_events_no_delete BEFORE DELETE ON review_events
BEGIN SELECT RAISE(ABORT, 'review events are append-only'); END;
