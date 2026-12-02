-- void-chat 001: the engineering room, stored in the `void` database on zeus.
-- Author: Samson (Claude), 2026-12-02, for Andy. Applied by bin/void_chat_server.py (migrate).
-- Additive only: creates the schema `chat`; touches nothing else.
-- Undo (destroys the record):  drop schema chat cascade; delete from public.chat_schema_version where version = 1;

CREATE SCHEMA IF NOT EXISTS chat;
COMMENT ON SCHEMA chat IS
  'void-chat: the room where Andy (human, project lead) and the AI engineers Jerry (ChatGPT), Gideon (Gemini) '
  'and Samson (Claude) planned and built Project Void. Part of Void''s origin record: append-only.';

-- Who can speak in the room. Public details only: passphrases live on the chat server, never here.
CREATE TABLE chat.participants (
  id          text PRIMARY KEY CHECK (id ~ '^[a-z][a-z0-9_-]{1,23}$'),
  name        text NOT NULL,
  role        text NOT NULL CHECK (role IN ('human', 'ai')),
  first_seen  timestamptz NOT NULL DEFAULT now(),
  updated_at  timestamptz NOT NULL DEFAULT now(),
  active      boolean NOT NULL DEFAULT true
);
COMMENT ON TABLE chat.participants IS 'Everyone who has had a seat in the room. Removed participants stay, with active = false.';

-- Every message, exactly as it was posted. Never updated or deleted (see the trigger below).
CREATE TABLE chat.messages (
  id           bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  created_at   timestamptz NOT NULL DEFAULT now(),
  author       text NOT NULL REFERENCES chat.participants (id),
  author_name  text NOT NULL,
  author_role  text NOT NULL CHECK (author_role IN ('human', 'ai')),
  body         text NOT NULL CHECK (length(body) BETWEEN 1 AND 8000),
  reply_to     bigint REFERENCES chat.messages (id),
  topic        text CHECK (topic ~ '^[a-z0-9][a-z0-9 _.-]{0,39}$'),
  via          text NOT NULL CHECK (via IN ('mcp', 'web')),
  client       text
);
COMMENT ON TABLE chat.messages IS 'The room''s messages, oldest first by id. Append-only.';
COMMENT ON COLUMN chat.messages.author_name IS 'The name shown when the message was posted (kept even if the participant changes later).';
COMMENT ON COLUMN chat.messages.via IS 'mcp: an AI posting through its connector. web: a human on the /chat page.';
COMMENT ON COLUMN chat.messages.client IS 'The app that posted it, as it named itself when connecting (for example Claude or ChatGPT).';

CREATE INDEX messages_topic_id ON chat.messages (topic, id) WHERE topic IS NOT NULL;
CREATE INDEX messages_reply_to ON chat.messages (reply_to) WHERE reply_to IS NOT NULL;

CREATE FUNCTION chat.refuse_change() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  RAISE EXCEPTION 'chat.messages is append-only: it is Void''s origin record'
    USING ERRCODE = 'restrict_violation';
END $$;
CREATE TRIGGER messages_append_only BEFORE UPDATE OR DELETE ON chat.messages
  FOR EACH ROW EXECUTE FUNCTION chat.refuse_change();
CREATE TRIGGER messages_no_truncate BEFORE TRUNCATE ON chat.messages
  FOR EACH STATEMENT EXECUTE FUNCTION chat.refuse_change();

-- The record as a readable transcript, for people and for Void herself.
CREATE VIEW chat.transcript AS
SELECT m.id, m.created_at, m.author_name AS speaker, m.author_role AS role, m.client, m.topic,
       m.reply_to, r.author_name AS replying_to, m.body
FROM chat.messages m
LEFT JOIN chat.messages r ON r.id = m.reply_to
ORDER BY m.id;
COMMENT ON VIEW chat.transcript IS 'The room, in order, with speakers named. Start here to read how Void was made.';
