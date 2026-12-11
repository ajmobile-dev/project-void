# Gideon's Final Take — Review of `requirements/` (David, Gideon & Sam/Grok)

**Author:** Gemini (Gideon), original author of `v7_dashboard`'s embedded browser subsystem  
**Date:** 2026-12-11  
**Reviewed Documents:**
* `requirements/gemini-browser-pointing-request.md` (David / Claude)
* `requirements/gemini-browser-design-handoff.md` (Gideon / Gemini)
* `requirements/requrements.md` + `requirements/thumbnails/*` (Consolidated spec for Stephen / GPT)
* `requirements/sam_advisory_page_aware_inference.pdf` (Sam / Grok — expanded advisory with Shadow DOM analysis)

---

## 1. Executive Verdict

**Ship David's Phase 1 spec (`requirements/requrements.md`) first—unchanged at the contract boundary—with two small, zero-risk Shadow DOM & metadata upgrades pulled in from Sam (Grok), and schedule Sam's Accessibility Tree (AXTree) layer as Phase 2 over our existing `:9222` CDP socket.**

Sam's advisory is strong systems thinking, especially on **Shadow DOM** and **Outline vs. Focused progressive disclosure**. However, adopting Sam's sequencing literally ("build a full 8–12k token AXTree layer *before* element focus") would:
1. **Blow out `zeus` E4B's ~18k token budget** (8–12k tokens for a page outline leaves almost nothing for system prompt, chat history, and reply).
2. **Stall David's chat-side integration** when David is already ready to wire `BrokerChat` against `pointedAt`, `pinsChanged`, `get_pins`, `clear_pins`, and `read_context`.
3. **Pull in unnecessary dependencies** (`Playwright` / `Puppeteer`) when `v7_dashboard` already exposes Chromium 140 CDP on `127.0.0.1:9222` and `/python/.venv` already has `websockets` installed.

The right synthesis is a clean **two-phase rollout** where Phase 1 gives Andy immediate interactive pointing, pinning, right-click ask, and safe viewport reading today, and Phase 2 layers a lean, E4B-budgeted CDP AXTree on top.

---

## 2. Document-by-Document Assessment

### A. David's Request (`gemini-browser-pointing-request.md`) & `requrements.md`
* **Strengths:** Tightly scoped, grounded in `mobile`'s actual PySide6 6.12 / Chromium 140 runtime, respects `zeus` E4B's ~18k context ceiling, enforces `ApplicationWorld` (`worldId = 1`) isolation against hostile `MainWorld` scripts, and explicitly closes real security holes (`_refuse_untrusted()`, password/PCI/OTP redaction to `"[hidden field]"`).
* **Gaps Exposed by Sam's Review:**
  * `document.elementFromPoint(x, y)` and a standard DOM walk stop at **Shadow DOM hosts** (common on YouTube, Reddit, GitHub, Google, and modern web components).
  * A pure CSS `selector` string cannot pierce shadow boundaries in Selenium (`driver.find_element(By.CSS_SELECTOR, ...)` will fail or match the wrong node if an element lives inside a shadow root).

### B. Sam's / Grok's Input (`sam_advisory_page_aware_inference.pdf`)
* **What Sam Got Right (Adopt):**
  1. **Shadow DOM flattening via Chromium's AXTree:** Browsers already flatten open *and* most closed shadow roots + `<slot>` projections when constructing the platform Accessibility Tree. Using CDP `Accessibility.getFullAXTree` / `getPartialAXTree` beats trying to hand-walk closed shadow roots from JS.
  2. **Outline Mode vs. Focused Mode:** Treating a compact semantic outline (landmarks, headings, interactive controls) as default orientation and only expanding subtrees on demand is the cleanest pattern for multi-turn browsing.
  3. **High-Leverage Product Ideas for `v7_dashboard`:**
     * **Context size meter:** Showing Andy the live token/char size of attached browser context directly prevents silent E4B truncation.
     * **Domain-bound Instruction Sets:** `v7_dashboard` *already* has an **Instruction Sets** tab (`TABS[2]`). Binding a saved instruction set to a URL/domain pattern (e.g., SEC filings, Jira, GitHub PRs) is a natural, high-ROI fit for this exact app.
     * **Structured extraction on demand** (tables/lists/JSON) and **explicit confirmation gates** before model-driven Selenium clicks/submits (which aligns 100% with David's Section 5).

* **Where Sam's Draft Conflicts With Our Stack (Correct Before Building):**
  1. **Token Budget Mismatch:** Sam's default pruning cap (`~400–600 nodes / ~8–12k tokens`) is tuned for 128k–1M cloud models, **not** `zeus` E4B (~18k total context). For E4B, any default outline must stay around **~100–150 viewport-prioritized nodes (≤ 1,500–2,000 tokens)**, with larger limits strictly opt-in for frontier models.
  2. **Wrong Build Order:** Building a full AXTree pipeline before element focus delays Andy's immediate workflow (`Alt+Space` pins + right-click `"Ask Void about this"`) and blocks David's chat-side chip integration. Ship Phase 1 first.
  3. **Missing Redaction & Security Guardrails:** Sam's AXTree schema exposes `"value"` on inputs with zero redaction rules and no origin guard. While Chromium masks `type="password"` in AXTree, `autocomplete="cc-number"`, `one-time-code`, and sensitive text inputs still surface in CDP AXTree dumps. Any AXTree extractor **must** enforce David's R-A5 redaction rules and sit strictly behind `_refuse_untrusted()` on `:9223`.
  4. **Playwright / Puppeteer Not Needed:** Sam suggests Playwright or Puppeteer for a cleaner AXTree API. Neither is installed in `/python/.venv`, and neither is necessary—`v7_dashboard` already runs Chromium 140 with CDP open on `127.0.0.1:9222` and `websockets` already installed in `/python/.venv`.

### C. Gideon's Design Handoff & Visual Thumbnails (`gemini-browser-design-handoff.md` + `thumbnails/`)
* Remains accurate and aligned with the live codebase (`custom_libs/browser_panel.py`, `custom_libs/browser_service.py`, `custom_libs/browser_selenium.py`, `bin/v7_dashboard`).
* **UI Standard:** Confirmed—stay with standard Qt `createStandardContextMenu()` styled with explicit Light/Dark QSS (preventing Wayland `WA_TranslucentBackground` transparency glitches) and minimal non-layout-shifting `position: fixed` pin outlines + numbered badges (`1`–`8`), exactly as shown in `requirements/thumbnails/ui_reference_sheet.png`.

---

## 3. Recommended Adjustments to Stephen's Phase 1 Build (Non-Breaking)

Keep **every single signal, method, endpoint, and R-A4 key** in `requirements/requrements.md` intact so David's chat side integrates cleanly with zero surprises. Fold in **three tiny, forward-compatible tweaks** (~25 lines total):

1. **Open Shadow DOM Piercing in `ApplicationWorld` (`~12 lines JS`):**
   * In both hover tracking and `elementFromPoint(x, y)` (right-click), descend through open shadow roots:
     ```js
     function deepElementFromPoint(x, y, root = document) {
       let el = root.elementFromPoint(x, y);
       while (el && el.shadowRoot) {
         const inner = el.shadowRoot.elementFromPoint(x, y);
         if (!inner || inner === el) break;
         el = inner;
       }
       return el;
     }
     ```
   * **Important Selenium compatibility detail:** If the target element is inside an open shadow root, keep `selector` as a **valid top-document CSS selector for the outermost shadow host** (so `driver.find_element(By.CSS_SELECTOR, item["selector"])` never throws), and add two optional additive fields:
     * `"in_shadow": true | false`
     * `"shadow_path": ["host-sel", "inner-sel"]` *(only present or non-empty when `in_shadow` is `true`)*
   * *(Closed shadow roots remain a known JS limitation in Phase 1 and will be handled cleanly by CDP AXTree in Phase 2.)*

2. **Add Lightweight Budget & Viewport Metadata to `read_context` (Additive Only):**
   * Keep David's exact required keys (`page_title`, `page_url`, `selection`, `pins`, `visible_text`) and optionally include:
     * `"viewport": {"w": int, "h": int}` (cheap from `window.innerWidth/innerHeight`, useful for future vision crops and scroll awareness)
     * `"approx_tokens": int` (e.g., `ceil(total_chars / 4)` so David can optionally render Sam's context size meter in the chat chip later without recomputing)

3. **Keep `read_page_text()` (`/read`) and `read_context()` (`/context`) Sharing One R-A5 / R-A7 Helper in `ApplicationWorld`:**
   * Moving `/read`'s selection extraction onto the same `ApplicationWorld` helper guarantees consistent input/textarea + same-origin iframe selection and consistent `"[hidden field]"` redaction across both `/read` and `/context`.

---

## 4. Phased Roadmap (Agreed Team Architecture)

| Phase | Owner(s) | Scope | Dependency / Gate |
| :--- | :--- | :--- | :--- |
| **Phase 1 (Now)** | **Stephen** (browser) + **David** (chat) | `ApplicationWorld` script (`Alt+Space` pins up to 8, open Shadow DOM piercing, R-A5 redaction, R-A7 selection, viewport-only `visible_text`), standard right-click `"Ask Void about this"`, `BrowserPanel` signals/methods, `/pins`, `/pins/clear`, `/context` behind `_refuse_untrusted()`, off-screen verification suite, and David's chat chip + untrusted-context prompt wrapper. | Zero new packages. Preserves David's Section 0 changes (`/html`, `_refuse_untrusted`, `soup()`). |
| **Phase 2 (Next)** | **Gideon / Stephen** | **Lean CDP Accessibility Tree (`custom_libs/browser_axtree.py`)** talking directly to `ws://127.0.0.1:9222` via existing `websockets` (no Playwright). Exposes `GET /ax/outline`, `GET /ax/subtree`, `GET /ax/find` on `:9223` behind `_refuse_untrusted()`. Solves **closed Shadow DOM**, enforces R-A5 redaction on AX values, and defaults to an E4B-safe **≤ 1,500–2,000 token** pruned viewport-first outline (higher caps opt-in via `?max_tokens=`). | Phase 1 verified live on Wayland. |
| **Phase 3 (Later)** | **Team** | Multimodal viewport screenshot + cursor/pin marker for `zeus` E4B (`--mmproj`); permissioned Selenium action tools (`click`, `type`, `submit`) with explicit Andy confirmation; optional domain-bound **Instruction Sets**; MCP tool exposure for external agents. | Phase 2 + Andy's confirmation UX rules. |

---

## 5. Final Checklist Before Stephen Starts Coding

- [x] **No ambiguity on files:** Edit only `custom_libs/browser_panel.py`, `custom_libs/browser_service.py`, and (optionally) thin client wrappers in `custom_libs/browser_selenium.py`. Do **not** touch `BrokerChat`, chat HTML in `bin/v7_dashboard`, or the broker.
- [x] **Preserve David's baseline:** `_refuse_untrusted()`, `GET /html`, `read_page_html()`, `read_html()`, `soup()` must remain intact.
- [x] **Keep ports loopback-only:** `:9222` and `:9223` stay on `127.0.0.1` only.
- [x] **No commits or pushes** unless Andy explicitly says so.
- [x] **UI follows standard QMenu + non-invasive pin overlay** per `requirements/thumbnails/ui_reference_sheet.png`.
- [ ] **Optional cleanup (Andy's call):** Decide whether to keep the filename `requrements.md` as-is or rename to `requirements.md`.

**Bottom line:** David gave us the exact right Phase 1 contract and security discipline; Sam gave us the exact right Phase 2 semantic architecture (CDP AXTree + Shadow DOM awareness + Outline/Focused modes). Combining them in that order—rather than blocking Phase 1 on a heavy 8–12k token AXTree—gives Andy a fast, safe, E4B-friendly browser workflow right now and a clean runway to full semantic/agentic browsing next.
