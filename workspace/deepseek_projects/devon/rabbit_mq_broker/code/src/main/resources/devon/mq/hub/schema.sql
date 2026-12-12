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
