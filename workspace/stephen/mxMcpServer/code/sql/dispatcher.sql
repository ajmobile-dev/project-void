-- Apply to database void on Zeus. One namespace identifies one durable hub inbox history.
BEGIN;
CREATE TABLE IF NOT EXISTS void.dispatcher_position (
    hub text NOT NULL,
    actor text NOT NULL,
    cursor bigint NOT NULL CHECK (cursor >= 0),
    PRIMARY KEY (hub, actor)
);
CREATE TABLE IF NOT EXISTS void.dispatcher_answer (
    hub text NOT NULL,
    actor text NOT NULL,
    message_id uuid NOT NULL,
    cursor bigint NOT NULL CHECK (cursor > 0),
    payload jsonb NOT NULL,
    PRIMARY KEY (hub, actor, message_id),
    FOREIGN KEY (hub, actor) REFERENCES void.dispatcher_position (hub, actor)
);
CREATE TABLE IF NOT EXISTS void.dispatcher_failure (
    hub text NOT NULL,
    actor text NOT NULL,
    message_id uuid NOT NULL,
    cursor bigint NOT NULL,
    attempts integer NOT NULL CHECK (attempts > 0),
    retry_at double precision NOT NULL,
    reason text NOT NULL,
    message jsonb NOT NULL,
    quarantined boolean NOT NULL DEFAULT false,
    PRIMARY KEY (hub, actor, message_id),
    FOREIGN KEY (hub, actor) REFERENCES void.dispatcher_position (hub, actor)
);
COMMIT;
