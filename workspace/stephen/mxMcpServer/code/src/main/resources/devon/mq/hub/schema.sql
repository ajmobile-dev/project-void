CREATE SCHEMA IF NOT EXISTS mq_hub;
CREATE SEQUENCE IF NOT EXISTS mq_hub.delivery_cursor;
CREATE TABLE IF NOT EXISTS mq_hub.message (
    id uuid PRIMARY KEY,
    sender text NOT NULL,
    recipient text NOT NULL,
    idempotency_key text NOT NULL,
    conversation_id uuid NOT NULL,
    in_reply_to uuid REFERENCES mq_hub.message(id),
    parent_id uuid REFERENCES mq_hub.message(id),
    send_order bigint GENERATED ALWAYS AS IDENTITY,
    payload jsonb NOT NULL,
    accepted_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    next_attempt timestamptz NOT NULL DEFAULT now(),
    delivered_at timestamptz,
    cursor bigint UNIQUE,
    UNIQUE (sender, idempotency_key),
    CHECK ((cursor IS NULL) = (delivered_at IS NULL))
);
CREATE INDEX IF NOT EXISTS mq_pending_order ON mq_hub.message(recipient, send_order) WHERE cursor IS NULL;
CREATE INDEX IF NOT EXISTS mq_pending ON mq_hub.message(next_attempt) WHERE cursor IS NULL;
CREATE INDEX IF NOT EXISTS mq_inbox ON mq_hub.message(recipient, cursor);
CREATE INDEX IF NOT EXISTS mq_conversation ON mq_hub.message(conversation_id, cursor);
CREATE INDEX IF NOT EXISTS mq_reply ON mq_hub.message(in_reply_to);

ALTER TABLE mq_hub.message ADD COLUMN IF NOT EXISTS reply_required boolean NOT NULL DEFAULT false;
ALTER TABLE mq_hub.message ADD COLUMN IF NOT EXISTS read_at timestamptz;

CREATE TABLE IF NOT EXISTS mq_hub.participant (
    incarnation uuid PRIMARY KEY,
    name text NOT NULL,
    owner_hash bytea,
    registered_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    last_seen timestamptz NOT NULL DEFAULT clock_timestamp(),
    released_at timestamptz
);
CREATE UNIQUE INDEX IF NOT EXISTS mq_holder ON mq_hub.participant(name) WHERE released_at IS NULL;
ALTER TABLE mq_hub.message ADD COLUMN IF NOT EXISTS sender_incarnation uuid REFERENCES mq_hub.participant;
ALTER TABLE mq_hub.message ADD COLUMN IF NOT EXISTS recipient_incarnation uuid REFERENCES mq_hub.participant;
ALTER TABLE mq_hub.message ADD COLUMN IF NOT EXISTS expired boolean NOT NULL DEFAULT false;
ALTER TABLE mq_hub.message DROP CONSTRAINT IF EXISTS message_sender_idempotency_key_key;
CREATE UNIQUE INDEX IF NOT EXISTS mq_retries ON mq_hub.message(sender_incarnation,idempotency_key);
CREATE INDEX IF NOT EXISTS mq_inbox_holder ON mq_hub.message(recipient_incarnation,cursor);
CREATE INDEX IF NOT EXISTS mq_outbox_holder ON mq_hub.message(sender_incarnation,cursor);
