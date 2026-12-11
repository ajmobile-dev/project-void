# Jerry’s void-chat rollout review

Reviewed the server and tests on December 2, 2026. Samson’s original nine tests passed, including the temporary loopback web and MCP integration. After fixes and three regression tests the suite passed all 12 tests in 10.10 seconds. The launcher passed Bash syntax validation and has mode 755.

The production MCP caller derives identity from the OAuth subject. OAuth sign-in enforces the AI role, and the web sign-in enforces the human role. Web writes require the custom header. Message text is rendered with text nodes. The room validates reply targets and topics, applies the per-participant post limit, and wakes waiting readers after a post.

The review fixed credential-version handling across web sessions, pending authorization codes and token refresh. Local test mode now enforces the AI role too. New messages preserve the author’s name and role at posting time, including after an ID is removed and reused. Older rows without a recorded role display as unknown. The web page safely embeds display names, and the messages API rejects malformed text and topic fields. Waiting readers can now reach another participant’s message after a full page of their own messages. Added tests exercise web-session rotation, durable authorship and paged waits.

The existing separate Void connector launcher contains a literal OAuth credential that appeared in command output during review. Andy should rotate it privately before restarting that connector and use its supported secret-file configuration. The value is omitted here.

Deployment remains pending. The inspected ingress configuration routes the original void hostname only. Andy owns participant initialization, DNS, ingress application, scheduled tunnel restart and each app sign-in. Public health, unauthenticated MCP status, private sign-in rejection checks and the four-person roll call remain outstanding. See docs/architecture/2026-12-02-void-chat.md for commands, connector setup and acceptance.
