#!/usr/bin/env bash
set -euo pipefail

python - <<'PY'
from pathlib import Path

p = Path("/python/custom_libs/Audio2faceServer.py")
src = p.read_text(encoding="utf-8")

if "import ctypes" not in src:
    src = src.replace("import argparse\n", "import argparse\nimport ctypes\n", 1)

old_block = """            cfg_attribs = (EGL.EGLint * 13)(
                EGL.EGL_SURFACE_TYPE, EGL.EGL_PBUFFER_BIT,
                EGL.EGL_BLUE_SIZE, 8,
                EGL.EGL_GREEN_SIZE, 8,
                EGL.EGL_RED_SIZE, 8,
                EGL.EGL_DEPTH_SIZE, 24,
                EGL.EGL_RENDERABLE_TYPE, EGL.EGL_OPENGL_BIT,
                EGL.EGL_NONE,
            )
            num_cfg = EGL.EGLint()
            cfg = EGL.EGLConfig()
            EGL.eglChooseConfig(dpy, cfg_attribs, cfg, 1, num_cfg)
            EGL.eglBindAPI(EGL.EGL_OPENGL_API)

            pb_attribs = (EGL.EGLint * 5)(
                EGL.EGL_WIDTH, self.width,
                EGL.EGL_HEIGHT, self.height,
                EGL.EGL_NONE,
            )
            surf = EGL.eglCreatePbufferSurface(dpy, cfg, pb_attribs)
            ctx = EGL.eglCreateContext(dpy, cfg, EGL.EGL_NO_CONTEXT, None)
            EGL.eglMakeCurrent(dpy, surf, surf, ctx)"""

new_block = """            cfg_attribs = (EGL.EGLint * 13)(
                EGL.EGL_SURFACE_TYPE, EGL.EGL_PBUFFER_BIT,
                EGL.EGL_BLUE_SIZE, 8,
                EGL.EGL_GREEN_SIZE, 8,
                EGL.EGL_RED_SIZE, 8,
                EGL.EGL_DEPTH_SIZE, 24,
                EGL.EGL_RENDERABLE_TYPE, EGL.EGL_OPENGL_BIT,
                EGL.EGL_NONE,
            )
            num_cfg = EGL.EGLint()
            configs = (EGL.EGLConfig * 1)()
            EGL.eglChooseConfig(dpy, cfg_attribs, configs, 1, ctypes.byref(num_cfg))
            EGL.eglBindAPI(EGL.EGL_OPENGL_API)

            fbo = None
            if num_cfg.value >= 1:
                cfg = configs[0]
                pb_attribs = (EGL.EGLint * 5)(
                    EGL.EGL_WIDTH, self.width,
                    EGL.EGL_HEIGHT, self.height,
                    EGL.EGL_NONE,
                )
                surf = EGL.eglCreatePbufferSurface(dpy, cfg, pb_attribs)
                ctx = EGL.eglCreateContext(dpy, cfg, EGL.EGL_NO_CONTEXT, None)
                EGL.eglMakeCurrent(dpy, surf, surf, ctx)
            else:
                # Surfaceless EGL 1.5 + offscreen OpenGL FBO fallback
                min_attribs = (EGL.EGLint * 3)(
                    EGL.EGL_RENDERABLE_TYPE, EGL.EGL_OPENGL_BIT,
                    EGL.EGL_NONE,
                )
                EGL.eglChooseConfig(dpy, min_attribs, configs, 1, ctypes.byref(num_cfg))
                if num_cfg.value < 1:
                    raise RuntimeError("No valid EGL OpenGL config found")
                cfg = configs[0]
                surf = EGL.EGL_NO_SURFACE
                ctx = EGL.eglCreateContext(dpy, cfg, EGL.EGL_NO_CONTEXT, None)
                EGL.eglMakeCurrent(dpy, surf, surf, ctx)
                fbo = GL.glGenFramebuffers(1)
                GL.glBindFramebuffer(GL.GL_FRAMEBUFFER, fbo)
                rb_col, rb_dep = GL.glGenRenderbuffers(2)
                GL.glBindRenderbuffer(GL.GL_RENDERBUFFER, rb_col)
                GL.glRenderbufferStorage(GL.GL_RENDERBUFFER, GL.GL_RGB8, self.width, self.height)
                GL.glFramebufferRenderbuffer(GL.GL_FRAMEBUFFER, GL.GL_COLOR_ATTACHMENT0, GL.GL_RENDERBUFFER, rb_col)
                GL.glBindRenderbuffer(GL.GL_RENDERBUFFER, rb_dep)
                GL.glRenderbufferStorage(GL.GL_RENDERBUFFER, GL.GL_DEPTH_COMPONENT24, self.width, self.height)
                GL.glFramebufferRenderbuffer(GL.GL_FRAMEBUFFER, GL.GL_DEPTH_ATTACHMENT, GL.GL_RENDERBUFFER, rb_dep)

            renderer_str = (GL.glGetString(GL.GL_RENDERER) or b"unknown").decode(errors="ignore")
            print(f"[A2F-3D] EGL OpenGL Renderer: {renderer_str}")"""

assert old_block in src, "Expected EGL config block not found"
src = src.replace(old_block, new_block, 1)

src = src.replace(
    "EGL.eglDestroySurface(dpy, surf)",
    "if surf != EGL.EGL_NO_SURFACE:\n                EGL.eglDestroySurface(dpy, surf)",
)

p.write_text(src, encoding="utf-8")
print("Patched EGL config in /python/custom_libs/Audio2faceServer.py")
PY

python -m py_compile /python/custom_libs/Audio2faceServer.py
A2F_TARGET_FPS=60 A2F_RENDER_RES=720 /python/custom_libs/Audio2faceServer.py --test
