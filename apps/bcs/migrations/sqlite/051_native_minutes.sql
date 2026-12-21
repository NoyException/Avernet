ALTER TABLE bcs_group_sessions ADD COLUMN minutes_policy VARCHAR(512) DEFAULT NULL;
-- statement

CREATE TABLE bcs_minutes_jobs (
    env VARCHAR(32) NOT NULL,
    view_key CHAR(64) NOT NULL,
    session_id VARCHAR(128) NOT NULL,
    owner_json TEXT NOT NULL,
    progress_json TEXT NOT NULL,
    generation BIGINT NOT NULL,
    observe_until BIGINT NOT NULL,
    lease_until BIGINT NOT NULL,
    due_ms BIGINT NOT NULL,
    PRIMARY KEY (env, view_key)
);
-- statement
CREATE INDEX idx_minutes_due ON bcs_minutes_jobs(env, due_ms, lease_until);
-- statement
CREATE INDEX idx_minutes_session ON bcs_minutes_jobs(env, session_id);
-- statement

CREATE TABLE bcs_minutes_rows (
    env VARCHAR(32) NOT NULL,
    view_key CHAR(64) NOT NULL,
    kind CHAR(1) NOT NULL,
    pos BIGINT NOT NULL,
    identity_hash CHAR(64) NOT NULL,
    lane_hash CHAR(64) NOT NULL,
    readers TEXT NOT NULL,
    payload TEXT NOT NULL,
    PRIMARY KEY (env, view_key, kind, pos),
    UNIQUE (env, view_key, kind, identity_hash),
    FOREIGN KEY (env, view_key) REFERENCES bcs_minutes_jobs(env, view_key) ON DELETE CASCADE
);
-- statement
CREATE INDEX idx_minutes_lane ON bcs_minutes_rows(env, view_key, kind, lane_hash, pos);
-- statement

CREATE TABLE bcs_minutes_joins (
    env VARCHAR(32) NOT NULL,
    join_id CHAR(36) NOT NULL,
    session_id VARCHAR(128) NOT NULL,
    bot_id VARCHAR(256) NOT NULL,
    policy VARCHAR(512) NOT NULL,
    membership_json VARCHAR(256) NOT NULL,
    history_policy VARCHAR(256) NOT NULL,
    phase VARCHAR(16) NOT NULL,
    view_key CHAR(64) NOT NULL,
    cutoff BIGINT NOT NULL,
    created_ms BIGINT NOT NULL,
    due_ms BIGINT NOT NULL,
    PRIMARY KEY (env, join_id)
);
-- statement
CREATE INDEX idx_minutes_join_due ON bcs_minutes_joins(env, history_policy, due_ms);
-- statement
CREATE INDEX idx_minutes_member ON bcs_minutes_joins(env, session_id, bot_id);
-- statement

CREATE TABLE bcs_minutes_epochs (
    env VARCHAR(64) NOT NULL,
    session_id VARCHAR(512) NOT NULL,
    source_seq BIGINT NOT NULL,
    epoch BIGINT NOT NULL DEFAULT 0,
    cancelled BIGINT NOT NULL DEFAULT 0,
    live_targets BIGINT NOT NULL DEFAULT 0,
    PRIMARY KEY (env, session_id, source_seq)
);
-- statement
CREATE TABLE bcs_minutes_ranges (
    env VARCHAR(64) NOT NULL,
    session_id VARCHAR(512) NOT NULL,
    shift_bits INT NOT NULL,
    block_no BIGINT NOT NULL,
    edits BIGINT NOT NULL,
    visibility BIGINT NOT NULL,
    PRIMARY KEY (env, session_id, shift_bits, block_no)
);
-- statement
CREATE TRIGGER bcs_minutes_changed AFTER UPDATE ON bcs_messages FOR EACH ROW
BEGIN
INSERT INTO bcs_minutes_epochs (env, session_id, source_seq, epoch)
VALUES (OLD.env, OLD.session_id, OLD.session_seq, 1)
ON CONFLICT(env, session_id, source_seq) DO UPDATE SET epoch = epoch + 1;
END;
-- statement
CREATE TRIGGER bcs_minutes_removed AFTER DELETE ON bcs_messages FOR EACH ROW
BEGIN
INSERT INTO bcs_minutes_epochs (env, session_id, source_seq, epoch)
VALUES (OLD.env, OLD.session_id, OLD.session_seq, 1)
ON CONFLICT(env, session_id, source_seq) DO UPDATE SET epoch = epoch + 1;
END;
-- statement
CREATE TRIGGER bcs_minutes_delivery_added AFTER INSERT ON bcs_message_deliveries FOR EACH ROW
BEGIN
INSERT INTO bcs_minutes_epochs (env, session_id, source_seq, cancelled, live_targets)
VALUES (NEW.env, NEW.session_id, NEW.source_session_seq,
    (NEW.status = 'cancelled'), (NEW.may_have_been_sent <> 0 OR NEW.status NOT IN ('cancelled','expired','rejected_capacity','discarded_context')))
ON CONFLICT(env, session_id, source_seq) DO UPDATE SET cancelled = cancelled + (NEW.status = 'cancelled'),
    live_targets = live_targets + (NEW.may_have_been_sent <> 0 OR NEW.status NOT IN ('cancelled','expired','rejected_capacity','discarded_context'));
END;
-- statement
CREATE TRIGGER bcs_minutes_delivery_changed AFTER UPDATE ON bcs_message_deliveries FOR EACH ROW
BEGIN
UPDATE bcs_minutes_epochs
SET cancelled = cancelled + (NEW.status = 'cancelled') - (OLD.status = 'cancelled'),
    live_targets = live_targets + (NEW.may_have_been_sent <> 0 OR NEW.status NOT IN ('cancelled','expired','rejected_capacity','discarded_context')) - (OLD.may_have_been_sent <> 0 OR OLD.status NOT IN ('cancelled','expired','rejected_capacity','discarded_context'))
WHERE env = NEW.env AND session_id = NEW.session_id AND source_seq = NEW.source_session_seq
    AND (((NEW.status = 'cancelled') - (OLD.status = 'cancelled')) <> 0 OR ((NEW.may_have_been_sent <> 0 OR NEW.status NOT IN ('cancelled','expired','rejected_capacity','discarded_context')) - (OLD.may_have_been_sent <> 0 OR OLD.status NOT IN ('cancelled','expired','rejected_capacity','discarded_context'))) <> 0);
END;
-- statement
CREATE TRIGGER bcs_minutes_delivery_removed AFTER DELETE ON bcs_message_deliveries FOR EACH ROW
BEGIN
UPDATE bcs_minutes_epochs
SET cancelled = cancelled + -(OLD.status = 'cancelled'),
    live_targets = live_targets + -(OLD.may_have_been_sent <> 0 OR OLD.status NOT IN ('cancelled','expired','rejected_capacity','discarded_context'))
WHERE env = OLD.env AND session_id = OLD.session_id AND source_seq = OLD.source_session_seq;
END;
-- statement
CREATE TRIGGER bcs_minutes_version_initial AFTER INSERT ON bcs_minutes_epochs FOR EACH ROW
BEGIN
INSERT INTO bcs_minutes_ranges (env, session_id, shift_bits, block_no, edits, visibility)
SELECT NEW.env, NEW.session_id, bits, (NEW.source_seq - 1) >> bits, NEW.epoch, (NEW.cancelled > 0 AND NEW.live_targets = 0)
FROM (SELECT 0 AS bits UNION ALL SELECT 4 UNION ALL SELECT 8 UNION ALL SELECT 12
      UNION ALL SELECT 16 UNION ALL SELECT 20 UNION ALL SELECT 24 UNION ALL SELECT 28
      UNION ALL SELECT 32 UNION ALL SELECT 36 UNION ALL SELECT 40 UNION ALL SELECT 44
      UNION ALL SELECT 48 UNION ALL SELECT 52 UNION ALL SELECT 56 UNION ALL SELECT 60) AS levels
WHERE NEW.source_seq > 0 AND (NEW.epoch OR (NEW.cancelled > 0 AND NEW.live_targets = 0))
ON CONFLICT(env, session_id, shift_bits, block_no) DO UPDATE SET edits = edits + NEW.epoch,
    visibility = visibility + (NEW.cancelled > 0 AND NEW.live_targets = 0);
END;
-- statement
CREATE TRIGGER bcs_minutes_version_change AFTER UPDATE ON bcs_minutes_epochs FOR EACH ROW
BEGIN
INSERT INTO bcs_minutes_ranges (env, session_id, shift_bits, block_no, edits, visibility)
SELECT NEW.env, NEW.session_id, bits, (NEW.source_seq - 1) >> bits, (NEW.epoch <> OLD.epoch), ((NEW.cancelled > 0 AND NEW.live_targets = 0) <> (OLD.cancelled > 0 AND OLD.live_targets = 0))
FROM (SELECT 0 AS bits UNION ALL SELECT 4 UNION ALL SELECT 8 UNION ALL SELECT 12
      UNION ALL SELECT 16 UNION ALL SELECT 20 UNION ALL SELECT 24 UNION ALL SELECT 28
      UNION ALL SELECT 32 UNION ALL SELECT 36 UNION ALL SELECT 40 UNION ALL SELECT 44
      UNION ALL SELECT 48 UNION ALL SELECT 52 UNION ALL SELECT 56 UNION ALL SELECT 60) AS levels
WHERE NEW.source_seq > 0 AND ((NEW.epoch <> OLD.epoch) OR ((NEW.cancelled > 0 AND NEW.live_targets = 0) <> (OLD.cancelled > 0 AND OLD.live_targets = 0)))
ON CONFLICT(env, session_id, shift_bits, block_no) DO UPDATE SET edits = edits + (NEW.epoch <> OLD.epoch),
    visibility = visibility + ((NEW.cancelled > 0 AND NEW.live_targets = 0) <> (OLD.cancelled > 0 AND OLD.live_targets = 0));
END;
-- statement
INSERT INTO bcs_minutes_epochs (env, session_id, source_seq, cancelled, live_targets)
SELECT env, session_id, source_session_seq, SUM(status = 'cancelled'), SUM((may_have_been_sent <> 0 OR status NOT IN ('cancelled','expired','rejected_capacity','discarded_context')))
FROM bcs_message_deliveries
GROUP BY env, session_id, source_session_seq;
-- statement
CREATE TRIGGER bcs_minutes_purge_ranges AFTER DELETE ON bcs_group_sessions FOR EACH ROW
BEGIN
DELETE FROM bcs_minutes_ranges WHERE env = OLD.env AND session_id = OLD.session_id;
END;
-- statement
CREATE TRIGGER bcs_minutes_purge_jobs AFTER DELETE ON bcs_group_sessions FOR EACH ROW
BEGIN
DELETE FROM bcs_minutes_jobs WHERE env = OLD.env AND session_id = OLD.session_id;
END;
-- statement
CREATE TRIGGER bcs_minutes_purge_epochs AFTER DELETE ON bcs_group_sessions FOR EACH ROW
BEGIN
DELETE FROM bcs_minutes_epochs WHERE env = OLD.env AND session_id = OLD.session_id;
END;
-- statement
CREATE TRIGGER bcs_minutes_purge_joins AFTER DELETE ON bcs_group_sessions FOR EACH ROW
BEGIN
DELETE FROM bcs_minutes_joins WHERE env = OLD.env AND session_id = OLD.session_id;
END;
-- statement
CREATE TRIGGER bcs_minutes_leave AFTER DELETE ON bcs_session_participants FOR EACH ROW
BEGIN
DELETE FROM bcs_minutes_joins WHERE env = OLD.env AND session_id = OLD.session_id AND bot_id = OLD.bot_uuid;
END;
-- statement
CREATE TRIGGER bcs_minutes_purge_rows AFTER DELETE ON bcs_minutes_jobs FOR EACH ROW
BEGIN
DELETE FROM bcs_minutes_rows WHERE env = OLD.env AND view_key = OLD.view_key;
END;
