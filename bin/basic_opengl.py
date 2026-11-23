#!/usr/bin/env python
import sys
import glfw
from OpenGL.GL import glClear, glClearColor, GL_COLOR_BUFFER_BIT, GL_DEPTH_BUFFER_BIT


def main():
    # Initialize the GLFW library
    if not glfw.init():
        print("Failed to initialize GLFW", file=sys.stderr)
        return

    # Optional: Configure OpenGL context hints (Modern Core Profile)
    glfw.window_hint(glfw.CONTEXT_VERSION_MAJOR, 3)
    glfw.window_hint(glfw.CONTEXT_VERSION_MINOR, 3)
    glfw.window_hint(glfw.OPENGL_PROFILE, glfw.OPENGL_CORE_PROFILE)
    glfw.window_hint(glfw.OPENGL_FORWARD_COMPAT, True)  # Required for macOS

    # Create a windowed mode window and its OpenGL context
    width, height = 800, 600
    window = glfw.create_window(width, height, "Basic OpenGL Window", None, None)

    if not window:
        print("Failed to create GLFW window", file=sys.stderr)
        glfw.terminate()
        return

    # Make the window's context current
    glfw.make_context_current(window)

    # Set the clear color (Background color: Dark Slate Blue, RGBA)
    glClearColor(0.1, 0.2, 0.3, 1.0)

    # Main application loop
    while not glfw.window_should_close(window):
        # Render here: Clear the screen with the background color
        glClear(GL_COLOR_BUFFER_BIT | GL_DEPTH_BUFFER_BIT)

        # Swap front and back buffers (displays the frame we just drew)
        glfw.swap_buffers(window)

        # Poll for and process input/window events
        glfw.poll_events()

    # Clean up and free resources upon closing
    glfw.terminate()


if __name__ == "__main__":
    main()
