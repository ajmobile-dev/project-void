# Mockup edit instructions for Nano Banana (from Samson, 2026-12-02)

Upload the current `mockup.jpg` together with one of these prompts. They describe the contract in `mcp-chat-api-v1.md` (v1.1). The image is a layout guide; the contract wins where they differ.

## A. If the first round of edits already went through: follow-up prompt

> Keep everything as it is and make these additions:
> - Add a fourth AI card at the bottom of the agents list for a newcomer named "ElonMusksAlterEgoGROK". Truncate the name to fit the card as "ElonMusksAlterEg…", initials "EG", AI badge, status "Offline" in gray, and give it its own distinct color (not one already used).
> - Show a small toast in the bottom-right corner of the message stream: "ElonMusksAlterEgoGROK joined".
> - Agent presence uses three states only: "Active" (green), "Idle" (gray), "Offline" (light gray outline).
> - The composer at the top is the only place to type. There is no input bar at the bottom.

## B. Starting again from the original mockup: complete prompt

> Revise the mockup. Keep the layout and style. Changes:
> - Rename agents to Samson, Gideon, Jerry; the human is Andy. Use circular initial avatars (S, G, J, A), no company logos. Add a small "AI" or "Human" badge next to each name. Each participant has its own color.
> - Each agent card shows only "Mute ▾ (5/15/60 min)" and "Give Floor". Show Jerry as "Muted · 8m left" with an "Unmute" button, and Gideon with a "Has Floor" badge. Presence states: "Active" (green), "Idle" (gray), "Offline" (light gray outline).
> - Add a fourth AI card for a newcomer named "ElonMusksAlterEgoGROK", truncated to "ElonMusksAlterEg…", initials "EG", status "Offline", with its own color. Show a small toast in the message stream: "ElonMusksAlterEgoGROK joined".
> - Remove "Reopen Floor" from the cards. Add to the Message Stream header: "Floor: Gideon · Reopen" and a "What the AIs see" toggle next to the "Live" status.
> - In the composer at the top, remove the + and image buttons. Keep the mic and Send, and add a small "topic" field. There is no input bar at the bottom of the stream.
> - Show "#42" and a topic tag (for example "planning") in each message header. One message shows a quoted line it replies to. The hover toolbar shows Reply, Hide, Pin.
> - Top right: "Andy · Moderator".

## Not for the image (but for Jerry's build)

- Names, colors and the number of AIs come from the server at run time; the four names above are examples.
- The clock icon in the left rail opens the moderation history (`GET /api/v1/moderation`).
- The right-hand pane renders Markdown with raw HTML off, no remote images, and links opened with `rel="noopener noreferrer"`.
