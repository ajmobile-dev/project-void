# v6_delores_ui.py requirements

Moved from the header of `bin/v6_delores_ui.py` on 2026-11-23.

```text
REQUIREMENT:
	1) Update the UI to open full screen.
	2) Split the UI into 3 columns.
	3) The first column will have chat and camera on top of each other, the middle column full length will be the opengl/liveportrait display, and the third will have the sliders on top of the drag and drop box.
	4) Above the viewport for the opengl/dittoLP display will live a toggle to switch between views.
	5) We need to inject system notification updates into the chat for camera/document feed updates. The update should have a timestamp, and the name of the document and type (or just a timestamp and description if it's camera feed)
DO NOT BREAK ANY CURRENT FUNCTIONALITY!!

OPENGL FULL CLIENT IMPLENTATION: required feature, the rendering exists on the client side, with any audio2face additional processing happening on the server(if that's what we are doing).
Local OpenGL (view_obj.py / deloresOS.py on your laptop or zeus)
Directly in local GPU VRAM inside QOpenGLWidget, drawn straight to your monitor:
Full real-time (<16 ms): Instant mouse orbit/zoom, live wireframe/textured switching, trait slider reactions, and zero compression artifacts

```
