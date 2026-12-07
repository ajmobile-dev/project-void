-- Existing exclusive floor assignments remain in the audit log. The room
-- starts in free chat until a moderator explicitly pauses AI replies.
ALTER TABLE chat.moderation ADD COLUMN ai_paused boolean NOT NULL DEFAULT false;
CREATE OR REPLACE VIEW chat.moderation_state_floor AS
SELECT NULL::text AS holder, actor, reason, created_at, ai_paused AS paused
FROM chat.moderation WHERE action = 'floor'
ORDER BY id DESC LIMIT 1;
