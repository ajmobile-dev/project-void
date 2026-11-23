#!/usr/bin/env python

import threading
import time
from typing import Optional
import io
import ctypes
import numpy as np
import glfw
from OpenGL.GL import *
from OpenGL.GL.shaders import compileProgram, compileShader
from PIL import Image

# Modern Minimalist GLSL Shaders (Core Profile compliant)
VERTEX_SHADER_SOURCE = """
#version 330 core
layout (location = 0) in vec2 aPos;
layout (location = 1) in vec2 aTexCoord;

out vec2 TexCoord;

void main() {
    gl_Position = vec4(aPos, 0.0, 1.0);
    // Corrected: Natively map texture coordinates to display the frame right-side up
    TexCoord = vec2(aTexCoord.x, aTexCoord.y);
}
"""

FRAGMENT_SHADER_SOURCE = """
#version 330 core
out vec4 FragColor;

in vec2 TexCoord;
uniform sampler2D ourTexture;

void main() {
    FragColor = texture(ourTexture, TexCoord);
}
"""


class Viewport(threading.Thread):
    """
    Background Modern OpenGL Core Profile Viewport thread optimized for Wayland.
    Eliminates legacy fixed-function pipeline artifacts to avoid driver exceptions.
    """

    def __init__(self, width: int = 1920,  height: int = 1080):
        super().__init__()
        self.width = width
        self.height = height

        self.daemon = True
        self._running = False
        self._initialized = threading.Event()

        self._buffer_lock = threading.Lock()
        self._pending_bytes: Optional[bytes] = None
        self._new_frame_available = False

        # Pipeline Object Buffers
        self._shader_program = None
        self._texture_id = None
        self._vao = None
        self._vbo = None

        self.start()
        self._initialized.wait(timeout=5.0)

    def run(self) -> None:
        """Main rendering runtime lifecycle execution loop."""
        glfw.init_hint(glfw.PLATFORM, glfw.PLATFORM_WAYLAND)
        if not glfw.init():
            raise RuntimeError("Failed to initialize GLFW layer infrastructure.")

        # Request absolute Core Profile Compliance
        glfw.window_hint(glfw.CONTEXT_VERSION_MAJOR, 3)
        glfw.window_hint(glfw.CONTEXT_VERSION_MINOR, 3)
        glfw.window_hint(glfw.OPENGL_PROFILE, glfw.OPENGL_CORE_PROFILE)

        window = glfw.create_window(self.width, self.height,"", None, None)
        if not window:
            glfw.terminate()
            raise RuntimeError("Failed to construct GLFW surface handle window container.")

        glfw.make_context_current(window)
        glfw.swap_interval(1)  # V-Sync
        glfw.set_framebuffer_size_callback(window, self._framebuffer_size_callback)

        # Compile and Link Modern Hardware Shader Program
        self._shader_program = compileProgram(
            compileShader(VERTEX_SHADER_SOURCE, GL_VERTEX_SHADER),
            compileShader(FRAGMENT_SHADER_SOURCE, GL_FRAGMENT_SHADER)
        )

        # Initialize Geometry Buffer Mappings (Normalized Screen Coordinates mapped to Texture UVs)
        # Format: X, Y, U, V
        vertices = np.array([
            -1.0, -1.0, 0.0, 0.0,  # Bottom-Left
            1.0, -1.0, 1.0, 0.0,  # Bottom-Right
            1.0, 1.0, 1.0, 1.0,  # Top-Right

            -1.0, -1.0, 0.0, 0.0,  # Bottom-Left
            1.0, 1.0, 1.0, 1.0,  # Top-Right
            -1.0, 1.0, 0.0, 1.0  # Top-Left
        ], dtype=np.float32)

        # Generate Core Array Reference structures
        self._vao = glGenVertexArrays(1)
        self._vbo = glGenBuffers(1)

        glBindVertexArray(self._vao)
        glBindBuffer(GL_ARRAY_BUFFER, self._vbo)
        glBufferData(GL_ARRAY_BUFFER, vertices.nbytes, vertices, GL_STATIC_DRAW)

        # Attribute Pointer 0: Position Coordinates (Vec2)
        glVertexAttribPointer(0, 2, GL_FLOAT, GL_FALSE, 4 * vertices.itemsize, ctypes.c_void_p(0))
        glEnableVertexAttribArray(0)

        # Attribute Pointer 1: Texture UV Vectors (Vec2)
        glVertexAttribPointer(1, 2, GL_FLOAT, GL_FALSE, 4 * vertices.itemsize, ctypes.c_void_p(2 * vertices.itemsize))
        glEnableVertexAttribArray(1)

        # Generate Pure Texture Handle Container
        self._texture_id = glGenTextures(1)
        glBindTexture(GL_TEXTURE_2D, self._texture_id)
        glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MIN_FILTER, GL_LINEAR)
        glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MAG_FILTER, GL_LINEAR)
        glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_WRAP_S, GL_CLAMP_TO_EDGE)
        glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_WRAP_T, GL_CLAMP_TO_EDGE)

        glBindVertexArray(0)
        glBindTexture(GL_TEXTURE_2D, 0)

        self._running = True
        self._initialized.set()

        # Core Rendering Loop
        while self._running and not glfw.window_should_close(window):
            glClearColor(0.05, 0.05, 0.05, 1.0)
            glClear(GL_COLOR_BUFFER_BIT)

            # Safely ingest thread-buffered incoming camera payloads
            self._upload_pending_texture()

            if self._texture_id is not None:
                # Bind modern shader mapping pipelines
                glUseProgram(self._shader_program)
                glBindVertexArray(self._vao)
                glBindTexture(GL_TEXTURE_2D, self._texture_id)

                # Execute hardware drawing call
                glDrawArrays(GL_TRIANGLES, 0, 6)

                glBindTexture(GL_TEXTURE_2D, 0)
                glBindVertexArray(0)
                glUseProgram(0)

            glfw.swap_buffers(window)
            glfw.poll_events()
            time.sleep(0.001)

        # Context Cleanup Execution Blocks
        glDeleteVertexArrays(1, [self._vao])
        glDeleteBuffers(1, [self._vbo])
        glDeleteTextures([self._texture_id])
        glDeleteProgram(self._shader_program)

        glfw.destroy_window(window)
        glfw.terminate()
        self._running = False

    def update_image(self, frame_bytes: bytes) -> None:
        """Thread-safe interface to drop byte streams straight into the UI."""
        if not self._running:
            return
        with self._buffer_lock:
            self._pending_bytes = frame_bytes
            self._new_frame_available = True

    def _upload_pending_texture(self) -> None:
        """Unpacks streaming JPEG matrices safely inside the GL context thread-space."""
        if not self._new_frame_available:
            return

        with self._buffer_lock:
            if self._pending_bytes is None:
                return
            data = self._pending_bytes
            self._new_frame_available = False
            self._pending_bytes = None

        try:
            with io.BytesIO(data) as stream_buffer:
                with Image.open(stream_buffer) as img:
                    img = img.convert("RGB")
                    width, height = img.size
                    img_data = img.tobytes("raw", "RGB", 0, -1)

            glBindTexture(GL_TEXTURE_2D, self._texture_id)
            glTexImage2D(
                GL_TEXTURE_2D, 0, GL_RGB, width, height, 0,
                GL_RGB, GL_UNSIGNED_BYTE, img_data
            )
            glBindTexture(GL_TEXTURE_2D, 0)
        except Exception:
            pass

    def _framebuffer_size_callback(self, window, width: int, height: int) -> None:
        """Ensures modern viewport scaling maps accurately inside Wayland layout boxes."""
        glViewport(0, 0, width, height)
        self.width = width
        self.height = height
