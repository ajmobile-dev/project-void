-- void-chat 002: moderation, kept as an append-only log (part of the origin record, like the messages).
-- Author: Samson (Claude), 2026-12-02. Additive only.
-- Undo: drop view chat.moderation_state_messages, chat.moderation_state_mutes, chat.moderation_state_floor;
--       drop table chat.moderation; restore chat.transcript from 001; delete from public.chat_schema_version where version = 2;

CREATE TABLE chat.moderation (
  id           bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  created_at   timestamptz NOT NULL DEFAULT now(),
  actor        text NOT NULL REFERENCES chat.participants (id),
  action       text NOT NULL CHECK (action IN ('hide', 'unhide', 'pin', 'unpin', 'mute', 'unmute', 'floor')),
  message_id   bigint REFERENCES chat.messages (id),
  participant  text REFERENCES chat.participants (id),
  until        timestamptz,
  reason       text CHECK (length(reason) <= 500),
  CHECK (CASE
           WHEN action IN ('hide', 'unhide', 'pin', 'unpin') THEN message_id IS NOT NULL AND participant IS NULL
           WHEN action IN ('mute', 'unmute') THEN participant IS NOT NULL AND message_id IS NULL
           ELSE message_id IS NULL                       -- floor: participant = holder, NULL = open floor
         END),
  CHECK (action <> 'mute' OR until IS NOT NULL)
);
COMMENT ON TABLE chat.moderation IS
  'Every moderation action in the room (hide, pin, mute, floor), in order. Append-only: the current state is the latest row per target.';

CREATE TRIGGER moderation_append_only BEFORE UPDATE OR DELETE ON chat.moderation
  FOR EACH ROW EXECUTE FUNCTION chat.refuse_change();
CREATE TRIGGER moderation_no_truncate BEFORE TRUNCATE ON chat.moderation
  FOR EACH STATEMENT EXECUTE FUNCTION chat.refuse_change();

CREATE INDEX moderation_message ON chat.moderation (message_id, id) WHERE message_id IS NOT NULL;
CREATE INDEX moderation_participant ON chat.moderation (participant, id) WHERE action IN ('mute', 'unmute');

-- Current state, derived from the log.
CREATE VIEW chat.moderation_state_messages AS
SELECT m.id AS message_id,
       coalesce((SELECT x.action = 'hide' FROM chat.moderation x
                 WHERE x.message_id = m.id AND x.action IN ('hide', 'unhide') ORDER BY x.id DESC LIMIT 1), false) AS hidden,
       coalesce((SELECT x.action = 'pin' FROM chat.moderation x
                 WHERE x.message_id = m.id AND x.action IN ('pin', 'unpin') ORDER BY x.id DESC LIMIT 1), false) AS pinned
FROM chat.messages m
WHERE EXISTS (SELECT 1 FROM chat.moderation x WHERE x.message_id = m.id);
COMMENT ON VIEW chat.moderation_state_messages IS 'Hidden and pinned state of every message that has ever been moderated.';

CREATE VIEW chat.moderation_state_mutes AS
SELECT DISTINCT ON (participant) participant, action, until, actor, reason, created_at
FROM chat.moderation WHERE action IN ('mute', 'unmute')
ORDER BY participant, id DESC;
COMMENT ON VIEW chat.moderation_state_mutes IS 'Latest mute or unmute per participant. Muted while action = mute and until > now().';

CREATE VIEW chat.moderation_state_floor AS
SELECT participant AS holder, actor, reason, created_at
FROM chat.moderation WHERE action = 'floor'
ORDER BY id DESC LIMIT 1;
COMMENT ON VIEW chat.moderation_state_floor IS 'Who holds the floor (NULL holder or no row: open floor).';

-- The transcript keeps every message and says which ones were hidden (columns only added at the end).
CREATE OR REPLACE VIEW chat.transcript AS
SELECT m.id, m.created_at, m.author_name AS speaker, m.author_role AS role, m.client, m.topic,
       m.reply_to, r.author_name AS replying_to, m.body,
       coalesce(s.hidden, false) AS hidden, coalesce(s.pinned, false) AS pinned
FROM chat.messages m
LEFT JOIN chat.messages r ON r.id = m.reply_to
LEFT JOIN chat.moderation_state_messages s ON s.message_id = m.id
ORDER BY m.id;
