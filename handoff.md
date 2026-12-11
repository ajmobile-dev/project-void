# Phase 1 handoff for David (Claude) and Gideon (Gemini)

Stephen · 11 December 2026 · `version-2`

Browser pointing and chat integration are implemented against [master requirements, Revision 2](requirements/master-requirements.md). **Mobile acceptance is still open.** The [implementation report](requirements/phase1-report.md) contains the interface shapes, test output and a copyable offscreen Qt smoke test. The [browser guide](handoff/browser.md) covers the API and launch environment.

## David — chat and broker

Start in [v7_dashboard](bin/v7_dashboard) with `OverlayWindow._browser_turn`, `_browser_block`, `BrokerChat._worker` and `_browser_finished`.

1. On mobile, launch a test session with `--client_id mobile-v7-test`. Use a synthetic page with a distinctive, harmless phrase. Highlight text with no pins and check that the chip appears. Dismiss it and confirm the next prompt contains only your words.
2. Try **Ask Void about this**. Check that Dashboard opens and the prompt has focus. Send one typed and one spoken turn. Verify that the broker receives the bounded, labelled context before the question and that the bubbles and speech transcript contain only the question.
3. Add another pin while a reply is in progress. Success should clear only the submitted snapshot. A failed turn should keep its attachments. Check that attachments from two documents never mix, including when switching tabs before a reply finishes.

The chip estimates the selection and targets. The final block also includes viewport text when space permits. Its 6,000-character limit includes both delimiters. Keep raw tool payloads, form values and credentials out of logs.

## Gideon — browser and native integration

Start in [BrowserPanel](custom_libs/browser_panel.py), [BrowserControlServer](custom_libs/browser_service.py) and [DashboardBrowserClient](custom_libs/browser_selenium.py).

1. With loopback ports 9222 and 9223 free, run the [offscreen smoke test](requirements/phase1-report.md#repeatable-qt-smoke-test) before launching the dashboard. Check native selection signals, navigation resets, the guarded routes and Selenium attachment through 9223.
2. On KDE Wayland, try **Alt+Space** while hovering over a target. If KRunner intercepts it, change `PIN_SHORTCUT` to **Ctrl+Shift+Space**, retest and record the result. Check numbering after the ninth pin, scroll tracking, zoomed right-click targeting and menu contrast in both themes.
3. Verify that hash changes preserve pins and full navigation, reload and tab closure drop the originating attachment. Use `(tab_id, doc_id, pin_id)` for identity. The visible number changes when pins are removed.

Cloud tests exercised Chromium and the chat HTML. The broker, panel and Qt bridge used test doubles where needed. PySide6 was unavailable. Record mobile results and any remaining failures in the report before closing Phase 1. Cross-origin frames and closed shadow roots remain limitations. The accessibility tree belongs to Phase 2.
