# MANDATORY REQUIREMENTS & COMPLIANCE CONTRACT — `vulkan_window.py`

**Document Status:** STRICT & BINDING  
**Target Implementer:** Claude Opus 5.5 (**Sandra**)  
**Issuing Authority:** User + Gemini (Gideon)  
**Target Entry Point:** `/python/workspace/vulkan_window.py`  
**Target Runtime:** Fedora 44 · KDE Plasma (Wayland / KWin) · `/python/.venv/bin/python` · `PySide6` + `PySide6.QtWebEngineWidgets` (Chromium/Vulkan) + Vulkan 3D Renderer  

> **COMPLIANCE DIRECTIVE:**  
> The keywords **MUST**, **MUST NOT**, **SHALL**, **SHALL NOT**, and **REQUIRED** in this document are **binding architectural constraints**, not suggestions. Sandra **SHALL NOT** silently alter, simplify, omit, substitute, or "improve away" any requirement below. If a technical conflict arises on Wayland/KWin or Vulkan, Sandra **MUST** stop, report the exact conflict with logs, and request explicit user approval before deviating.

---

## 1. Non-Negotiable Hard Invariants (Zero-Regression Lock)

Sandra **MUST** preserve every invariant below across all edits and refactors:

1. **NO OS/KWin Title Bar:** The window **MUST** remain frameless (`Qt.FramelessWindowHint`) and translucent (`Qt.WA_TranslucentBackground`). Server-side decorations **SHALL NOT** appear.
2. **EXACT IMAX Framing Ratio:** Top and bottom matte-black letterbox bars **MUST** remain strictly **`1/16` (`0.0625`)** of window height each, leaving the center **`7/8` (`87.5%`)** vertical band for active content. Sandra **MUST NOT** revert to `1/4` (`0.25`) or remove the framing.
3. **EXACT Tab Roster:** The left sidebar **MUST** contain exactly three tabs in this exact order: **`Dashboard`**, **`Filesystem`**, **`Instruction Sets`**. Sandra **MUST NOT** re-add `Cameras` or `Persona Traits`.
4. **EXACT Per-Tab Opacity:** Selected tab **MUST** render at **100% opacity (`alpha = 255`)**; unselected tabs (idle and hovered) **MUST** render at **75% opacity (`alpha = 191`)**; left sidebar column background **MUST** render at **`0.825` alpha** (+50% over base `0.55`). Tab pills **MUST** replace (not stack onto) the sidebar alpha (`CompositionMode_Source`).
5. **EXACT Tab Transition:** Tab switches **MUST** use a sequential **fade-out → fade-in** transition. Sandra **MUST NOT** reintroduce slide-in animations.
6. **NO External File Opening:** In the `Filesystem` view, files **MUST** be selectable only and **MUST NEVER** launch external OS applications.
7. **RIGHTMOST COLUMN RESERVED FOR VULKAN MESHY MODEL:** The rightmost column (`x = width // 2 + 1 .. width`, full height of the active transparent viewport) **MUST** display the rendered **Vulkan 3D model from Meshy** over the transparent background, remaining live and unobstructed across all tab switches.
8. **NO X11-Only Hacks:** Sandra **MUST NOT** rely on X11-only window positioning APIs (`move()`, `set_window_pos()`) that fail on Wayland/KWin.

---

## 2. Window Shell, Framing & Global Visual Contract

| Parameter | Mandatory Specification |
| :--- | :--- |
| **Startup State** | **MUST** open maximized (`showMaximized()`). Restored size **MUST** be `960 × 600`. |
| **Window Flags** | `Qt.WindowType.FramelessWindowHint` + `Qt.WidgetAttribute.WA_TranslucentBackground = True`. |
| **Base Overlay Fill** | Semi-transparent slate `rgba(20, 26, 41, 140)` (`~0.55` alpha) inside the center `7/8` band. |
| **IMAX Top & Bottom Bars** | `IMAX_BAR_RATIO = 1 / 16` (`0.0625`). Solid matte-black `QColor(4, 5, 8, 255)` from `y = 0..bar_h` and `y = h - bar_h..h`, bordered on the inner edges by a `1 px` hairline `QColor(255, 255, 255, 55)`. |
| **Proportional Scaling** | All middle-band UI elements (tab heights/fonts/icons, WebView zoom factor, filesystem density) **MUST** scale proportionally with the active `7/8` height (`_mid_scale()`). |
| **Window Controls** | Custom top-right control bar rendered inside the top frame with clickable **Minimize (`—`)**, **Maximize / Restore (`❐` / `□`)**, and **Close (`×`, red hover/press)** buttons. Pressing `Esc` **MUST** close the application. |
| **WebEngine GPU Flags** | `QTWEBENGINE_CHROMIUM_FLAGS` **MUST** default to `--enable-features=Vulkan --ignore-gpu-blocklist --no-sandbox` before `QApplication` initialization. |

---

## 3. Three-Column Spatial Layout (Strict Coordinate Boundaries)

All vertical columns and separators **MUST** be vertically bounded within the active `7/8` band (`y = bar_h` to `y = h - bar_h`, height `mid_h = h - 2 * bar_h`):

1. **Column 1 — Left Navigation Tabs (`x = 0 .. 298`)**
   * **Background:** `rgba(20, 26, 41, 210)` (`0.825` alpha — strictly +50% opacity relative to the `0.55` base overlay).
   * **Right Boundary:** `2 px` solid white vertical separator (`#FFFFFF`, `alpha = 255`) centered at `x = 298` (`TAB_SEPARATOR_X = 298`, aligned with the background browser's vertical-tab divider).

2. **Column 2 — Middle Active Tab Stage (`x = 299 .. width // 2 - 1`)**
   * **Container:** Clipping `center_stage` spanning `QRect(TAB_SEPARATOR_X + 1, mid_y, (w - 2) // 2 - (TAB_SEPARATOR_X + 1), mid_h)`.
   * **Right Boundary:** `2 px` solid white vertical separator (`#FFFFFF`, `alpha = 255`) dead center at `x = (width - 2) // 2`.

3. **Column 3 — Rightmost Vulkan Meshy 3D Model Column (`x = width // 2 + 1 .. width`)**
   * **Geometry:** Full height of the active rightmost transparent space (`x = (w + SEPARATOR_WIDTH) // 2`, `y = mid_y`, `width = w - x`, `height = mid_h`), flush against the center white separator on the left and framed by the `1/16` top and bottom IMAX bars.
   * **Mandatory Function:** Displays the **rendered Vulkan 3D model from Meshy** (see Section 6 for full rendering, transparency, and asset requirements).

---

## 4. Left Column Static Tabs & Transition Specification

### 4.1 Tab Roster & Visual Styling
* **Exact Tabs:** `("Dashboard", "Filesystem", "Instruction Sets")`.
* **Visual Style:** Styled to match Chrome's vertical tabs—rounded pill containers (`TAB_RADIUS = 8`, scaled), minimal monochrome left icon per tab, `Noto Sans` text, charcoal foreground (`#202124`).
* **Opacity Enforcement (REQUIRED):**
  * **Selected Tab:** `TAB_ACTIVE_BG = QColor(205, 210, 218, 255)` (**100%**), `TAB_ACTIVE_FG = QColor(32, 33, 36, 255)` (**100%**).
  * **Unselected Tab (Idle):** `TAB_INACTIVE_BG = QColor(180, 186, 196, 191)` (**75%**), `TAB_INACTIVE_FG = QColor(32, 33, 36, 191)` (**75%**).
  * **Unselected Tab (Hover):** `TAB_HOVER_BG = QColor(194, 200, 210, 191)` (**75%** with brighter tint).
  * Pill fills **MUST** use `QPainter.CompositionMode.CompositionMode_Source` so the pill alpha replaces the `0.825` column alpha rather than compounding with it.

### 4.2 Tab Switch Animation
* Clicking a different tab **MUST** execute a sequential `QSequentialAnimationGroup`:
  1. **Fade-Out (`150 ms`, `OutCubic`):** Outgoing view is snapshotted into a mouse-transparent overlay (`QGraphicsOpacityEffect`, `1.0 → 0.0`).
  2. **Fade-In (`180 ms`, `InOutCubic`):** Incoming view fades in (`0.0 → 1.0`).
* **WebEngine Flicker Prevention:** When leaving `Dashboard`, its grabbed pixmap **MUST** be cached (`_chat_snapshot`) and used for the fade-in overlay upon return, then swapped cleanly to the live `QWebEngineView` on completion. The cached snapshot **MUST** be invalidated on window resize or theme toggle.
* Any in-flight transition **MUST** be cleanly stopped and deleted if the user clicks another tab mid-animation.

---

## 5. Middle Column View Specifications

### 5.1 Tab 0 — `Dashboard` (Embedded AI Chat WebView)
* **Engine:** `QWebEngineView` (Chromium with Vulkan enabled) filling `center_stage` full height, with transparent page background (`QColor(0, 0, 0, 0)`).
* **Required UI Elements (Gemini-style layout):**
  * **Header Bar:** Brand sparkle mark + title, `Dashboard` pill badge, and sleek monochrome Sun/Moon theme toggle button.
  * **Conversation Thread:** Scrollable thread with right-aligned rounded user prompt bubbles (displaying attached file tags when present) and left-aligned model responses with sparkle icon and copy-to-clipboard action.
  * **Sticky Bottom Composer:** Rounded pill input bar containing:
    1. Auto-expanding `<textarea>` (`Enter` submits, `Shift+Enter` inserts newline).
    2. **Add Attachment (`+`) button:** **MUST** open a native Qt file picker (`ChatWebPage.chooseFiles` → `QFileDialog`) supporting single and multi-file selection, rendering removable attachment chips above the textarea.
    3. **Microphone button:** **MUST** toggle a visible listening/recording state and grant `MediaAudioCapture` permission in `ChatWebPage`.
    4. **Submit button:** Enabled whenever text or attachments are present; appends user message + triggers model response.

### 5.2 Tab 1 — `Filesystem` (50/50 Split Browser + Drag & Drop Staging)
* **Layout:** Vertical `QSplitter` split **dead center (50% top / 50% bottom)**, kept balanced on resize.
* **Top Half — Filesystem Browser:**
  * **MUST** open to **`/` (root filesystem)** by default.
  * **Toolbar:** Up-directory (`↑`) button, monospace current-path label, **three minimal monochrome view-mode toggle icons** (**Tree View**, **List View**, **Thumb View** with cached image thumbnails), and sleek Sun/Moon theme toggle button.
  * **Mandatory Interaction Rules:**
    * Files **MUST NOT** be openable externally; they are selectable only.
    * **Double-clicking a file** **MUST** add that file directly to the bottom Drag & Drop staging area.
    * **Double-clicking a folder** **MUST** open/navigate into that folder inside the top browser (never collapse/expand instead of navigating, and never launch an external file manager).
    * **Dragging a file or folder** from any of the three views into the bottom half **MUST** stage it in the Drag & Drop area.
* **Bottom Half — FileZilla-Style Drag & Drop Staging Tree (`DropStagingTree`):**
  * **MUST** accept dropped local files and folders (preventing duplicate top-level paths) with visual drag-over feedback.
  * **Expandable Folder Trees:** Dropped folders **MUST** appear as expandable tree nodes representing the folder and its contents (FileZilla-style). Subdirectories **MUST** populate lazily on expand so large directory trees never freeze the UI.
  * **Per-Row Remove Icon:** **Every row**—both top-level staged items and every nested child file/folder inside an expanded folder—**MUST** display a clickable **`×` remove icon** on the right.
  * Header **MUST** show a live staged item count and a **Clear** button.

### 5.3 Tab 2 — `Instruction Sets`
* Clean themed panel matching the `Dashboard` and `Filesystem` visual language, containing a header row with the sleek Sun/Moon theme toggle button, divider, and workspace body for managing system prompts and instruction profiles.

---

## 6. Rightmost Column Specification — Rendered Vulkan Meshy 3D Model

This requirement is **MANDATORY** and **BINDING**:

### 6.1 Viewport Placement & Transparency
* **Location:** Rightmost column (`x = (width + SEPARATOR_WIDTH) // 2` to `x = width`), spanning the **full height** of the active middle `7/8` IMAX band (`y = bar_h` to `y = height - bar_h`).
* **Transparent Background Preservation (CRITICAL):** The Vulkan renderer **MUST** render the Meshy 3D model over the **transparent rightmost space** (clearing the Vulkan color attachment with alpha `0.0` or premultiplied `CLEAR_RGBA` alpha so the background remains semi-transparent and the desktop/browser underneath stays visible around the 3D model). An opaque solid rectangle blocking transparency in Column 3 is a **compliance violation**.
* **Persistence:** The rightmost Vulkan 3D model viewport **MUST** remain continuously rendered and visible regardless of which tab (`Dashboard`, `Filesystem`, or `Instruction Sets`) is active in Column 2.

### 6.2 Vulkan Rendering Architecture
* Rendering **MUST** use **Vulkan** (hardware GPU preferred over `llvmpipe`, e.g., discrete/integrated GPU on the host).
* **Qt / Wayland Integration Options (choose the cleanest stable path on KDE Plasma Wayland):**
  * **Preferred (Offscreen Vulkan → Alpha-Composited Qt Surface):** Render the Meshy model into a Vulkan offscreen color image (`VK_FORMAT_B8G8R8A8_UNORM` / `VK_FORMAT_R8G8B8A8_UNORM`, premultiplied alpha, depth-buffered) and present/blit the resulting RGBA frame into Column 3 inside the Qt window (via `QImage` / `QPainter` or `QRhi`/Vulkan texture). This guarantees **zero Wayland subsurface clipping bugs**, preserves exact transparency behind the model, and never conflicts with the `1/16` IMAX bars or top-right window controls.
  * **Alternative (Embedded `QVulkanWindow`):** Permitted **only if** Wayland alpha compositing (`VK_COMPOSITE_ALPHA_PRE_MULTIPLIED_BIT_KHR` / translucent clear) is verified live on KWin without creating an opaque black box or stealing input/z-order from the top-right window controls.
* **Frame Loop:** Must run cleanly without blocking Qt's event loop (e.g., `QTimer` / dedicated render thread with double-buffered readback or swapchain synchronization) and clean up all Vulkan handles (`vkDeviceWaitIdle`, buffers, images, pipelines, device, instance) cleanly on `closeEvent`.

### 6.3 Meshy Model Asset & Coordinate Guardrails
* **Asset Source (MANDATORY):** Load the rigged Meshy GLB asset directly from **`/python/workspace/meshy_handoff/rigged/cyborg_avatar_rigged.glb`** (30 MB) via a configurable `MESHY_MODEL_PATH` constant defaulting strictly to `/python/workspace/meshy_handoff/rigged/cyborg_avatar_rigged.glb`.
* **STRICT PROHIBITION:** Sandra **MUST NOT** substitute the older `/python/opengl_mesh_designs/eve/` assets or attempt to load `/python/Downloads/Meshy_AI_Female_Head_OpenEyes_Ultra4K_20261122_generate.zip` at runtime.
* **Coordinate Orientation, Skinning & Framing:** Respect glTF/GLB node transforms, bind-pose hierarchy, and embedded PBR textures/materials in `cyborg_avatar_rigged.glb` so the model renders upright (Y-up, facing forward toward the viewer), centered in Column 3, properly depth-tested, lit with clean directional/rim shading, and scaled to fit Column 3 cleanly without clipping against the center white separator or IMAX bars.
* **Resize Handling:** When the window resizes or toggles Maximize/Restore, the Vulkan viewport, projection aspect ratio, and offscreen/swapchain extent **MUST** update cleanly without distortion or crash.

---

## 7. Synchronized Light / Dark Theme Contract

* All three middle-column views (`Dashboard`, `Filesystem`, `Instruction Sets`) **MUST** display the minimal monochrome **Sun / Moon** theme toggle button in their top header/toolbar.
* Clicking the toggle in **any** view **MUST** synchronously switch **all three views** between Light and Dark themes:
  * **Light Theme:** Soft off-white translucent canvas (`rgba(248, 250, 253, 0.94)`), white surfaces, charcoal text (`#1f1f1f`), muted grey secondary text (`#5f6368`), blue accents (`#1a73e8`).
  * **Dark Theme:** Gemini-style charcoal canvas (`rgba(19, 19, 20, 0.94)`), elevated dark surfaces (`#1e1f20`), light text (`#e3e3e3`), muted grey (`#9aa0a6`), soft blue accents (`#8ab4f8`).
* Toggling the theme **MUST** invalidate `_chat_snapshot` and refresh all dynamic icons (including per-row remove buttons in `DropStagingTree`).

---

## 8. Mandatory Execution Workflow for Claude Opus 5.5 (Sandra)

Sandra **MUST** execute these 5 phases in strict order on every task affecting `/python/workspace/vulkan_window.py`:

### Phase 1 — Inspect & Audit (Before Any Edit)
1. Read the relevant sections of `/python/workspace/vulkan_window.py` and inspect `/python/workspace/meshy_handoff/rigged/cyborg_avatar_rigged.glb` (confirming exact mesh/primitive layout, node transforms, rig/skinning hierarchy, and embedded textures before writing Vulkan loader code).
2. Check for running instances of `vulkan_window.py` without killing the active shell.

### Phase 2 — Invariant Pre-Check
Before writing a single line of code, verify the planned diff against **all 8 Hard Invariants in Section 1**. If any change risks violating an invariant, stop and confirm with the user first.

### Phase 3 — Modular, Clean Implementation
1. Keep `/python/workspace/vulkan_window.py` as the runnable entry point. (Extracting the Vulkan Meshy renderer into a clean sibling module such as `/python/workspace/vulkan_meshy_renderer.py` imported by `vulkan_window.py` is encouraged to keep the file maintainable, provided `vulkan_window.py` runs standalone with a single command.)
2. Preserve `.bak` backups or clean git diffs before major structural edits.
3. Ensure zero unhandled exceptions if a model file is missing—log a clear error and degrade gracefully without crashing the overlay window.

### Phase 4 — Live Wayland Smoke Test (Mandatory After Every Edit)
Terminate prior `vulkan_window.py` instances safely (never use `pkill -f` with a pattern that can match the calling bash subshell) and launch against the active Wayland display:

```bash
for p in $(pgrep -x python || true); do
  if tr '\0' ' ' < "/proc/$p/cmdline" 2>/dev/null | grep -q 'vulkan_window\.py'; then
    kill "$p" 2>/dev/null || true
  fi
done
sleep 0.4

export XDG_RUNTIME_DIR="${XDG_RUNTIME_DIR:-/run/user/$(id -u)}"
sock=$(ls -1 "$XDG_RUNTIME_DIR"/wayland-* 2>/dev/null | grep -v '\.lock$' | head -n 1 || true)
[ -n "$sock" ] && export WAYLAND_DISPLAY="$(basename "$sock")"

nohup /python/.venv/bin/python /python/workspace/vulkan_window.py >/tmp/vulkan_window.log 2>&1 </dev/null &
PID=$!
sleep 2.5
kill -0 "$PID" && cat /tmp/vulkan_window.log
```

### Phase 5 — Mandatory Compliance Verification Gate
Sandra **SHALL NOT** report a task complete until **every item below is verified PASS**:

- [ ] Process stays alive after `2.5 s`, logs `platform=wayland`, and outputs **zero** Python tracebacks or Vulkan validation/device errors.
- [ ] Window opens **maximized**, **frameless** (no KWin title bar), with **`1/16` top and bottom IMAX bars** and working top-right Minimize / Maximize-Restore / Close controls (`Esc` exits).
- [ ] Left column (`x = 0..298`) renders at `0.825` alpha with exactly **`Dashboard`**, **`Filesystem`**, **`Instruction Sets`** at **100% selected / 75% unselected** opacity.
- [ ] Both `2 px` white vertical separators (`x = 298` and `x = width // 2`) are crisp and bounded strictly inside the middle `7/8` band.
- [ ] Tab switches use **fade-out → fade-in** cleanly with zero WebEngine flicker.
- [ ] `Dashboard` WebView renders Gemini-style chat with working `+` attachment picker, microphone toggle, submit button, and synchronized Sun/Moon theme toggle.
- [ ] `Filesystem` splits 50/50 dead center, starts at `/`, switches cleanly across Tree / List / Thumb views, never opens files externally, stages files on double-click, opens folders on double-click, stages expandable FileZilla-style folder trees on drag-and-drop, and shows a working `×` remove icon on every row.
- [ ] **Rightmost column (`x = width // 2 + 1 .. width`, full `7/8` height)** renders **`/python/workspace/meshy_handoff/rigged/cyborg_avatar_rigged.glb`** via Vulkan upright, properly lit, smoothly composited over the transparent background (no opaque box), and stays live across all tab switches and window resizes.
- [ ] Light/dark theme toggle in any view updates all three middle-column views simultaneously.
