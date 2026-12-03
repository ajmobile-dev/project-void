# Void Moderator

Run `mcp.chat-dash` from a terminal or open **Void Moderator** from the applications menu. The native window starts the local chat server and opens Andy’s dashboard. Closing the last window stops the chat server. The workspace shell uses a separate local service.

The default chat port is 8010. Set `VOID_CHAT_PORT` to override it or `VOID_MODERATOR_URL` to open a different server. Public MCP clients use the chat hostname with `/mcp/<participant>` and select no authentication.

## Build on mobile (Fedora 44)

1. Development headers (one time):
```bash
sudo dnf install webkit2gtk4.1-devel gtk3-devel libsoup3-devel javascriptcoregtk4.1-devel librsvg2-devel
```
2. Tauri CLI (one time; compiles for a few minutes):
```bash
cargo install tauri-cli --version "^2" --locked
```
3. Run it during development:
```bash
cd /python/void_moderator/src-tauri && cargo tauri dev
```
4. Build an installable package (RPM and AppImage, in `src-tauri/target/release/bundle/`):
```bash
cd /python/void_moderator/src-tauri && cargo tauri build
```

## To verify on the first build

- **Links in messages** use `target="_blank"`. `on_navigation` sends non-chat URLs to the system browser, but WebKitGTK may raise *new-window* requests instead, which `on_navigation` doesn't see. If clicking a link does nothing in the app, add a new-window handler that opens the URL with the opener plugin (the UI can't call Tauri: it has no IPC, by design).
- The window isn't blank on the NVIDIA driver (`WEBKIT_DISABLE_DMABUF_RENDERER=1` is set automatically).
- Sign-in survives an app restart (the HttpOnly cookie is kept in the app's WebKit data directory).

## Not supported, on purpose

- **Swapping WebKitGTK for Chromium/CEF on Linux.** Tauri doesn't support that, so the stack document's "Chromium detection" is dropped. If WebKitGTK ever misbehaves, use the UI in Chrome at the same URL.
- **Bundling the UI inside the app.** The UI would then be a different origin from the API, which would need CORS and a stored token. Serving it from `/ui/` avoids both.
