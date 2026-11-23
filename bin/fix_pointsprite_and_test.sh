#!/usr/bin/env bash
set -euo pipefail

echo "=== [1/3] Checking previous /tmp/a2f_v2_frame0.jpg pixel stats ==="
python -c '
import cv2, numpy as np
img = cv2.imread("/tmp/a2f_v2_frame0.jpg")
non_bg = np.mean(np.max(img, axis=2) > 25) * 100.0
print(f"Before fix -> shape={img.shape}, non_bg={non_bg:.2f}%, max_rgb={img.max()}")
'

echo "=== [2/3] Patching Audio2faceServer.py for OpenGL 3.3 Core Profile + Point Sprites ==="
python - <<'PY'
from pathlib import Path

p = Path("/python/custom_libs/Audio2faceServer.py")
src = p.read_text(encoding="utf-8")

old_ctx = """                ctx = EGL.eglCreateContext(dpy, cfg, EGL.EGL_NO_CONTEXT, None)"""
new_ctx = """                EGL_CTX_MAJ = getattr(EGL, "EGL_CONTEXT_MAJOR_VERSION", 0x3098)
                EGL_CTX_MIN = getattr(EGL, "EGL_CONTEXT_MINOR_VERSION", 0x30FB)
                EGL_CTX_PROF = getattr(EGL, "EGL_CONTEXT_OPENGL_PROFILE_MASK", 0x30FD)
                EGL_CORE_BIT = getattr(EGL, "EGL_CONTEXT_OPENGL_CORE_PROFILE_BIT", 0x00000001)
                ctx_attribs = (EGL.EGLint * 7)(
                    EGL_CTX_MAJ, 3,
                    EGL_CTX_MIN, 3,
                    EGL_CTX_PROF, EGL_CORE_BIT,
                    EGL.EGL_NONE,
                )
                try:
                    ctx = EGL.eglCreateContext(dpy, cfg, EGL.EGL_NO_CONTEXT, ctx_attribs)
                except Exception:
                    ctx = EGL.eglCreateContext(dpy, cfg, EGL.EGL_NO_CONTEXT, None)"""

assert old_ctx in src, "Expected eglCreateContext line not found"
src = src.replace(old_ctx, new_ctx)

old_en = "            GL.glEnable(GL.GL_PROGRAM_POINT_SIZE)"
new_en = """            GL.glEnable(GL.GL_PROGRAM_POINT_SIZE)
            try:
                GL.glEnable(0x8861)  # GL_POINT_SPRITE (compat fallback; harmless no-op/ignored in Core)
            except Exception:
                pass"""

assert old_en in src, "Expected GL_PROGRAM_POINT_SIZE line not found"
src = src.replace(old_en, new_en, 1)

p.write_text(src, encoding="utf-8")
print("Patched EGL Core 3.3 / GL_POINT_SPRITE in /python/custom_libs/Audio2faceServer.py")
PY

echo "=== [3/3] Re-running 60 FPS benchmark + verifying visible geometry & lip motion ==="
python -m py_compile /python/custom_libs/Audio2faceServer.py
A2F_TARGET_FPS=60 A2F_RENDER_RES=720 /python/custom_libs/Audio2faceServer.py --test

python -c '
import cv2, numpy as np
f0 = cv2.imread("/tmp/a2f_v2_frame0.jpg")
f60 = cv2.imread("/tmp/a2f_v2_frame60.jpg")
non_bg = np.mean(np.max(f0, axis=2) > 25) * 100.0
ys, xs = np.where(np.max(f0, axis=2) > 25)
diff = float(np.mean(np.abs(f0.astype(np.float32) - f60.astype(np.float32))))
bbox = (int(xs.min()), int(ys.min()), int(xs.max()), int(ys.max())) if xs.size else None
print(f"After fix  -> non_bg={non_bg:.2f}%, max_rgb={f0.max()}, bbox={bbox}, f0_vs_f60_diff={diff:.3f}")
'
