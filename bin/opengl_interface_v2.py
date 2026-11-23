#!/usr/bin/env python3

from delores_paths import document
import sys
import time
import math
import threading
import os
import json
import io
import re
import argparse
from pathlib import Path
import numpy as np
import sounddevice as sd
import glfw
import torch
from OpenGL.GL import *
from PIL import Image, ImageDraw, ImageFont

# Pre-existing system imports preserved as environment stubs
from _shell import *
from text2speech import *
import Pyro5.api
from inference_utils import *
from speech2textListener import TranscriptionEndpoint, SentenceIsolatedTranscriber, AudioData

from webcam_discovery import get_webcams
from _webcam_utils import stream

# ---------------------------------------------------------
# Argument and Initialization Boilerplate
# ---------------------------------------------------------
try:
    text = "SYSTEM,. what time is it?"
    pattern = r"^system[^\w]*"
    re.search(pattern.lower(), text.lower())
    text = re.sub(pattern.lower(), "", text.lower())

    parser = argparse.ArgumentParser()
    parser.add_argument('-a', "--return_audio", action='store_true')
    parser.add_argument("-v", "--voice", type=str, default="alba", help="system voice")
    parser.add_argument("-u", "--pyro_host", type=str, required=True, help="pyro url")
    parser.add_argument("-i", "--instruction_path", type=str, required=True, help="pyro instruction path")
    parser.add_argument("-mxt", "--max_output_tokens", type=int, default=75, help="max_output_tokens")
    parser.add_argument("-cd", "--chat_disabled", action='store_true')
    parser.add_argument("-no_inference", "--no_inference", action='store_true')
    parser.add_argument('-df', "--pre_filters_disabled", action='store_true')
    args = parser.parse_args()
    args.voice = args.voice.lower()

    return_audio: bool = True
    do_inference: bool = not args.no_inference
    chat_enabled: bool = (not args.chat_disabled)
    clear_console()
except Exception as e:
    print(f"error parsing arguments: {e}")
    sys.exit(1)


def _load_instructions(instruction_path: str | Path) -> dict:
    return json.loads(open(instruction_path, "r").read().strip())


def get_named_instructions_for(ai_name: str, instruction_path: str | Path) -> list[dict]:
    _s = _load_instructions(instruction_path)
    _s.setdefault("your_designation", args.voice)
    _s.setdefault("max_output_tokens", args.max_output_tokens)
    _s.setdefault("current_time", get_llm_readable_timestamp_cleaned())
    return system_instruction(_s)


filter_system = AudioEchoFilter(similarity_threshold=0.8)
name_detector_instructions_path: str = document("name_detector_consice.json")
name_detector_instructions = _load_instructions(name_detector_instructions_path)
name_detector_instructions.setdefault("target_name", args.voice)
name_detector_instructions = system_instruction(name_detector_instructions)

messagingInProgress: bool = False
chat_history_file = "/python/chat_history/history_0.json"


# ---------------------------------------------------------
# Monospace Terminal Font Engine Implementation
# ---------------------------------------------------------
class GLFontManager:
    """
    Rasters monospace fonts onto an active OpenGL 2D Texture Atlas
    to match standard terminal typography.
    """

    def __init__(self, size=18):
        self.texture_id = None
        self.size = size
        self.glyphs = {}
        self.atlas_width = 1024
        self.atlas_height = 1024
        self.init_font_atlas()

    def init_font_atlas(self):
        font_paths = [
            "/usr/share/fonts/dejavu-sans-mono-fonts/DejaVuSansMono.ttf",
            "/usr/share/fonts/liberation-mono-fonts/LiberationMono-Regular.ttf",
            "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf",
            "/usr/share/fonts/truetype/liberation/LiberationMono-Regular.ttf",
            "/usr/share/fonts/google-noto/NotoSansMono-Regular.ttf",
            "/usr/share/fonts/truetype/freefont/FreeMono.ttf",
            "monospace"
        ]
        font = None
        for path in font_paths:
            try:
                if os.path.exists(path):
                    font = ImageFont.truetype(path, self.size)
                    break
            except Exception:
                continue
        if font is None:
            try:
                font = ImageFont.load_default()
            except Exception:
                raise RuntimeError("CRITICAL ERROR: No valid typography assets available.")

        atlas_img = Image.new("RGBA", (self.atlas_width, self.atlas_height), (0, 0, 0, 0))
        draw = ImageDraw.Draw(atlas_img)
        current_x = 2
        current_y = 2
        max_row_h = 0

        for i in range(32, 127):
            char = chr(i)
            bbox = draw.textbbox((0, 0), char, font=font)
            w = bbox[2] - bbox[0] + 4
            h = bbox[3] - bbox[1] + 4
            if current_x + w >= self.atlas_width:
                current_x = 2
                current_y += max_row_h + 4
                max_row_h = 0

            draw.text((current_x - bbox[0] + 2, current_y - bbox[1] + 2), char, font=font, fill=(255, 255, 255, 255))
            self.glyphs[char] = {
                "x1": current_x / self.atlas_width,
                "y1": current_y / self.atlas_height,
                "x2": (current_x + w) / self.atlas_width,
                "y2": (current_y + h) / self.atlas_height,
                "width": float(w),
                "height": float(h)
            }
            current_x += w + 4
            if h > max_row_h:
                max_row_h = h

        img_data = np.array(atlas_img, dtype=np.uint8)
        self.texture_id = glGenTextures(1)
        glBindTexture(GL_TEXTURE_2D, self.texture_id)
        glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MIN_FILTER, GL_LINEAR)
        glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MAG_FILTER, GL_LINEAR)
        glTexImage2D(GL_TEXTURE_2D, 0, GL_RGBA, self.atlas_width, self.atlas_height, 0, GL_RGBA, GL_UNSIGNED_BYTE,
                     img_data)
        glBindTexture(GL_TEXTURE_2D, 0)

    def draw_text_string(self, text, x, y, scale=1.0, color=(0.92, 0.92, 0.92, 1.0)):
        glColor4f(*color)
        glEnable(GL_TEXTURE_2D)
        glBindTexture(GL_TEXTURE_2D, self.texture_id)
        glBegin(GL_QUADS)
        curr_x = x
        for char in str(text):
            if char not in self.glyphs:
                char = ' '
            g = self.glyphs[char]
            w = g["width"] * scale
            h = g["height"] * scale

            glTexCoord2f(g["x1"], g["y1"])
            glVertex2f(curr_x, y)
            glTexCoord2f(g["x2"], g["y1"])
            glVertex2f(curr_x + w, y)
            glTexCoord2f(g["x2"], g["y2"])
            glVertex2f(curr_x + w, y + h)
            glTexCoord2f(g["x1"], g["y2"])
            glVertex2f(curr_x, y + h)
            curr_x += w - (2.0 * scale)
        glEnd()
        glDisable(GL_TEXTURE_2D)


# ---------------------------------------------------------
# UI Implementation (Terminal Dark Aesthetics)
# ---------------------------------------------------------
class UIModelClient(TranscriptionEndpoint):
    def __init__(self, json_path: str, pyro_host: str):
        self.json_path = os.path.abspath(json_path)
        self.pyro_host = pyro_host

        self.json_data = None
        self.personality_data = {}
        self.load_data()

        self.active_slider = None
        self.window = None
        self.ui_lock = threading.Lock()

        # Fixed Window Metrics
        self.win_width = 1385
        self.win_height = 946

        # Dialogue Management Strategy
        self.text_content = ""
        self.text_lines = []
        self.dialogue_history = []

        self.scroll_offset = 0.0
        self.max_scroll = 0.0
        self.dropped_files = []
        self.text_contents = []

        # Real-time Visualizer context
        self.wave_buffer = np.zeros(512, dtype=np.float32)
        self.wave_lock = threading.Lock()

        self.font_engine = None

        # Terminal Monochromatic Color Palette (Pure Black & Shades of Grey)
        self.c_bg = (0.00, 0.00, 0.00, 1.00)  # Black backdrop
        self.c_panel = (0.02, 0.02, 0.02, 1.00)  # Dark panel base
        self.c_border = (0.20, 0.20, 0.20, 1.00)  # Clean dark grey outline
        self.c_accent = (0.88, 0.88, 0.88, 1.00)  # Off-white terminal text
        self.c_accent_dim = (0.10, 0.10, 0.10, 1.00)  # Subtle grey
        self.c_txt_main = (0.92, 0.92, 0.92, 1.00)  # Off-white / white
        self.c_txt_mut = (0.45, 0.45, 0.45, 1.00)  # Muted grey
        self.c_slider_trk = (0.12, 0.12, 0.12, 1.00)  # Dark track fill

        # Single Camera Viewport State (-1 indicates OFF)
        self.camera_list: list[tuple[str, int]] = get_webcams()
        self.active_stream = None
        self.stream_active_index = -1
        self.stream_paused = False
        self.stream_dropdown_open = False
        self.stream_latest_frame = None
        self.stream_gl_texture = None

    def get_dropdown_options(self) -> list[tuple[str, int]]:
        return [("OFF", -1)] + self.camera_list

    def load_data(self):
        if not os.path.exists(self.json_path):
            self.personality_data = {
                "verbosity": 50, "openness": 50, "concientiousness": 50,
                "extraversion": 50, "agreeableness": 50, "neuroticism": 50, "aggression": 50,
            }
            self.save_data()
            return
        try:
            with open(self.json_path, 'r') as f:
                content = f.read()
            self.json_data = json.loads(content)
            raw_traits = self.json_data.get("personality", {}).get("adopt", {}).get("traits", {})
            self.personality_data = {
                "verbosity": int(float(raw_traits.get("verbosity", 50))),
                "openness": int(float(raw_traits.get("openness", 0))),
                "concientiousness": int(float(raw_traits.get("concientiousness", 0))),
                "extraversion": int(float(raw_traits.get("extraversion", 0))),
                "agreeableness": int(float(raw_traits.get("agreeableness", 0))),
                "neuroticism": int(float(raw_traits.get("neuroticism", 0))),
                "aggression": int(float(raw_traits.get("aggression", 50)))
            }
        except Exception as e:
            raise e

    def save_data(self):
        if self.json_data is None:
            self.json_data = {"personality": {"adopt": {}}}
        if "personality" not in self.json_data:
            self.json_data["personality"] = {"adopt": {}}
        if "adopt" not in self.json_data["personality"]:
            self.json_data["personality"]["adopt"] = {}
        self.json_data["personality"]["adopt"]["traits"] = self.personality_data
        try:
            with open(self.json_path, 'w') as f:
                json.dump(self.json_data, f, indent=4)
        except IOError as e:
            print(f"Failed to update file: {e}", file=sys.stderr)

    def update_text(self, text: str):
        self.text_contents.append(text)
        self.text_content = "\n".join(self.text_contents)
        current_role = "assistant" if messagingInProgress else "user"
        self.dialogue_history.append({"role": current_role, "text": text})
        self.wrap_text_lines()

    def clear_text(self):
        self.text_contents.clear()
        self.text_content = ""
        self.dialogue_history.clear()
        self.wrap_text_lines()

    def get_contents(self) -> list:
        return list(self.dropped_files)

    def clear_documents(self):
        self.dropped_files.clear()

    def get_window_metrics(self):
        if not self.window:
            return self.win_width, self.win_height
        return glfw.get_window_size(self.window)

    def get_chat_window_geometry(self):
        w_w, _ = self.get_window_metrics()
        return {"x": 30.0, "y": 40.0, "w": w_w - 60.0, "h": 260.0}

    def get_equalizer_geometry(self):
        chat_geo = self.get_chat_window_geometry()
        half_w = (chat_geo["w"] - 25.0) / 2.0
        return {"x": chat_geo["x"], "y": chat_geo["y"] + chat_geo["h"] + 25.0, "w": half_w, "h": 200.0}

    def get_slider_container_geometry(self):
        eq_geo = self.get_equalizer_geometry()
        return {"x": eq_geo["x"] + eq_geo["w"] + 25.0, "y": eq_geo["y"], "w": eq_geo["w"], "h": eq_geo["h"]}

    def get_webcam_container_geometry(self):
        eq_geo = self.get_equalizer_geometry()
        w_w, w_h = self.get_window_metrics()
        avail_h = w_h - (eq_geo["y"] + eq_geo["h"] + 65.0)
        return {"x": eq_geo["x"], "y": eq_geo["y"] + eq_geo["h"] + 25.0, "w": eq_geo["w"], "h": max(180.0, avail_h)}

    def get_document_pane_geometry(self):
        web_geo = self.get_webcam_container_geometry()
        return {"x": web_geo["x"] + web_geo["w"] + 25.0, "y": web_geo["y"], "w": web_geo["w"], "h": web_geo["h"]}

    def wrap_text_lines(self):
        geo = self.get_chat_window_geometry()
        max_w = geo["w"] - 40.0
        char_w = 10.5

        self.text_lines = []

        for msg in self.dialogue_history:
            prefix = "[USER]: " if msg["role"] == "user" else "[SYSTEM]: "
            full_raw_text = prefix + msg["text"]

            words = full_raw_text.split(' ')
            current_line = ""
            for word in words:
                test_line = current_line + (" " if current_line else "") + word
                if len(test_line) * char_w <= max_w:
                    current_line = test_line
                else:
                    self.text_lines.append(current_line)
                    current_line = word
            if current_line:
                self.text_lines.append(current_line)

        line_height = 24.0
        total_content_h = len(self.text_lines) * line_height
        self.max_scroll = max(0.0, total_content_h - (geo["h"] - 50.0))
        self.scroll_offset = self.max_scroll

    def draw_rectangle(self, x, y, width, height, color):
        glColor4f(*color)
        glBegin(GL_QUADS)
        glVertex2f(x, y)
        glVertex2f(x + width, y)
        glVertex2f(x + width, y + height)
        glVertex2f(x, y + height)
        glEnd()

    def draw_outline(self, x, y, width, height, color, thickness=1.0):
        glColor4f(*color)
        glLineWidth(thickness)
        glBegin(GL_LINE_LOOP)
        glVertex2f(x, y)
        glVertex2f(x + width, y)
        glVertex2f(x + width, y + height)
        glVertex2f(x, y + height)
        glEnd()

    def _camera_stream_worker(self, device_index: int):
        try:
            generator = stream(device_index)
            for frame_bytes in generator:
                if self.stream_active_index != device_index:
                    break
                if not self.stream_paused:
                    self.stream_latest_frame = frame_bytes
                time.sleep(0.01)
        except Exception as e:
            print(f"Webcam stream ingestion error: {e}", file=sys.stderr)

    def trigger_camera_switch(self, device_index: int):
        self.stream_active_index = device_index
        self.stream_latest_frame = None
        self.stream_paused = False

        if device_index != -1:
            t = threading.Thread(target=self._camera_stream_worker, args=(device_index,), daemon=True)
            self.active_stream = t
            t.start()
        else:
            self.active_stream = None

    def draw_single_webcam_viewport(self, x, y, w, h):
        self.draw_rectangle(x, y, w, h, (0.01, 0.01, 0.01, 1.0))

        active_idx = self.stream_active_index
        frame_bytes = self.stream_latest_frame

        if active_idx != -1 and frame_bytes is not None:
            try:
                with io.BytesIO(frame_bytes) as s:
                    with Image.open(s) as img:
                        img = img.convert("RGB")
                        width, height = img.size
                        img_data = img.tobytes()

                if self.stream_gl_texture is None:
                    self.stream_gl_texture = glGenTextures(1)

                glBindTexture(GL_TEXTURE_2D, self.stream_gl_texture)
                glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MIN_FILTER, GL_LINEAR)
                glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MAG_FILTER, GL_LINEAR)
                glTexImage2D(GL_TEXTURE_2D, 0, GL_RGB, width, height, 0, GL_RGB, GL_UNSIGNED_BYTE, img_data)
                glBindTexture(GL_TEXTURE_2D, 0)
            except Exception:
                pass

        if active_idx != -1 and self.stream_gl_texture is not None and frame_bytes is not None:
            glEnable(GL_TEXTURE_2D)
            glBindTexture(GL_TEXTURE_2D, self.stream_gl_texture)
            glColor4f(1.0, 1.0, 1.0, 1.0)
            glBegin(GL_QUADS)
            glTexCoord2f(0.0, 0.0);
            glVertex2f(x, y)
            glTexCoord2f(1.0, 0.0);
            glVertex2f(x + w, y)
            glTexCoord2f(1.0, 1.0);
            glVertex2f(x + w, y + h)
            glTexCoord2f(0.0, 1.0);
            glVertex2f(x, y + h)
            glEnd()
            glDisable(GL_TEXTURE_2D)
        else:
            glEnable(GL_SCISSOR_TEST)
            _, w_h = self.get_window_metrics()
            glScissor(int(x), int(w_h - (y + h)), int(w), int(h))
            glLineWidth(1.0)
            glColor4f(0.18, 0.18, 0.18, 0.4)
            glBegin(GL_LINES)
            for k in range(0, int(w + h), 25):
                glVertex2f(x + k, y)
                glVertex2f(x, y + k)
            glEnd()
            glDisable(GL_SCISSOR_TEST)

            if active_idx == -1:
                off_msg = "[FEED OFF]"
                self.font_engine.draw_text_string(off_msg, x + (w / 2.0) - (len(off_msg) * 10.0 * 0.7) / 2.0,
                                                  y + (h / 2.0) - 8, scale=0.7, color=self.c_txt_mut)

        self.draw_outline(x, y, w, h, self.c_border, 1.0)

        # Pause / Resume Interactive Button
        if active_idx != -1:
            btn_w, btn_h = 75, 22
            btn_x = x + w - btn_w - 12
            btn_y = y + 12
            p_color = (0.28, 0.10, 0.10, 0.9) if self.stream_paused else (0.12, 0.12, 0.12, 0.9)
            self.draw_rectangle(btn_x, btn_y, btn_w, btn_h, p_color)
            self.draw_outline(btn_x, btn_y, btn_w, btn_h, self.c_border, 1.0)
            p_txt = "RESUME" if self.stream_paused else "PAUSE"
            self.font_engine.draw_text_string(p_txt, btn_x + 10, btn_y + 4, scale=0.55, color=self.c_txt_main)

        # Camera selection dropdown trigger bar
        dd_w, dd_h = 160, 24
        dd_x = x + 12
        dd_y = y + h - dd_h - 12
        self.draw_rectangle(dd_x, dd_y, dd_w, dd_h, (0.05, 0.05, 0.05, 0.95))
        self.draw_outline(dd_x, dd_y, dd_w, dd_h, self.c_border, 1.0)

        if active_idx == -1:
            current_label = "SELECT CAM: OFF ▾"
            label_col = (0.75, 0.35, 0.35, 1.0)
        else:
            current_label = f"DEV {active_idx} ▾"
            for name, idx in self.camera_list:
                if idx == active_idx:
                    current_label = f"{name[:12]} ▾"
                    break
            label_col = self.c_txt_main
        self.font_engine.draw_text_string(current_label, dd_x + 8, dd_y + 4, scale=0.55, color=label_col)

    def process_mouse_input(self):
        if not self.window or glfw.get_mouse_button(self.window, glfw.MOUSE_BUTTON_LEFT) != glfw.PRESS:
            self.active_slider = None
            return
        cursor_x, cursor_y = glfw.get_cursor_pos(self.window)

        # 1. Document Panel Hits
        d_geo = self.get_document_pane_geometry()
        if d_geo["x"] <= cursor_x <= d_geo["x"] + d_geo["w"]:
            for idx, filepath in enumerate(list(self.dropped_files)):
                item_y = d_geo["y"] + 55 + (idx * 35)
                if (d_geo["x"] + d_geo["w"] - 45) <= cursor_x <= (d_geo["x"] + d_geo["w"] - 15):
                    if item_y <= cursor_y <= (item_y + 25):
                        self.dropped_files.remove(filepath)
                        self.wrap_text_lines()
                        return

        # 2. Single Camera Viewport Hits
        web_geo = self.get_webcam_container_geometry()
        cam_x = web_geo["x"] + 20.0
        cam_y = web_geo["y"] + 45.0
        cam_w = web_geo["w"] - 40.0
        cam_h = web_geo["h"] - 65.0
        dropdown_opts = self.get_dropdown_options()

        dd_w, dd_h = 160, 24
        dd_x = cam_x + 12
        dd_y = cam_y + cam_h - dd_h - 12

        if self.stream_dropdown_open:
            for opt_idx, (name, idx) in enumerate(dropdown_opts):
                opt_y = dd_y - ((opt_idx + 1) * dd_h)
                if dd_x <= cursor_x <= (dd_x + dd_w) and opt_y <= cursor_y <= (opt_y + dd_h):
                    self.trigger_camera_switch(idx)
                    self.stream_dropdown_open = False
                    time.sleep(0.15)
                    return

            if not (dd_x <= cursor_x <= dd_x + dd_w and (
                    dd_y - (len(dropdown_opts) * dd_h)) <= cursor_y <= dd_y + dd_h):
                self.stream_dropdown_open = False

        if self.stream_active_index != -1:
            btn_w, btn_h = 75, 22
            btn_x = cam_x + cam_w - btn_w - 12
            btn_y = cam_y + 12
            if btn_x <= cursor_x <= (btn_x + btn_w) and btn_y <= cursor_y <= (btn_y + btn_h):
                self.stream_paused = not self.stream_paused
                time.sleep(0.15)
                return

        if dd_x <= cursor_x <= (dd_x + dd_w) and dd_y <= cursor_y <= (dd_y + dd_h):
            self.stream_dropdown_open = not self.stream_dropdown_open
            time.sleep(0.15)
            return

        # 3. Traits Sliders
        sc_geo = self.get_slider_container_geometry()
        num_sliders = len(self.personality_data)
        avail_w = sc_geo["w"] - 40.0
        spacing_x = avail_w / max(1, num_sliders)
        slider_w = min(50.0, spacing_x * 0.75)
        track_h = sc_geo["h"] - 90.0
        track_y = sc_geo["y"] + 45.0

        if self.active_slider is None:
            for i, trait in enumerate(self.personality_data.keys()):
                sl_x = sc_geo["x"] + 20.0 + (i * spacing_x) + (spacing_x - slider_w) / 2.0
                if sl_x <= cursor_x <= sl_x + slider_w:
                    if track_y <= cursor_y <= track_y + track_h:
                        self.active_slider = trait
                        break

        if self.active_slider is not None:
            relative_y = cursor_y - track_y
            percentage = 100 - int((relative_y / track_h) * 100)
            percentage = max(0, min(100, percentage))
            if self.personality_data[self.active_slider] != percentage:
                self.personality_data[self.active_slider] = percentage
                self.save_data()

    def handle_scroll(self, xoffset, yoffset):
        cursor_x, cursor_y = glfw.get_cursor_pos(self.window)
        t_geo = self.get_chat_window_geometry()
        if t_geo["x"] <= cursor_x <= t_geo["x"] + t_geo["w"]:
            if t_geo["y"] <= cursor_y <= t_geo["y"] + t_geo["h"]:
                self.scroll_offset -= yoffset * 24.0
                self.scroll_offset = max(0.0, min(self.scroll_offset, self.max_scroll))

    def handle_file_drop(self, window, paths):
        for path in paths:
            normalized_path = os.path.abspath(path)
            if normalized_path not in self.dropped_files:
                self.dropped_files.append(normalized_path)
        self.wrap_text_lines()

    def play_audio(self, audio_arr: np.ndarray, sample_rate: int):
        def _playback_pipeline():
            try:
                if audio_arr.dtype != np.float32:
                    data_float = audio_arr.astype(np.float32)
                else:
                    data_float = audio_arr

                block_size = 256
                total_frames = len(data_float)

                with sd.OutputStream(samplerate=sample_rate, channels=1, blocksize=block_size,
                                     dtype='float32') as stream_out:
                    for start_idx in range(0, total_frames, block_size):
                        end_idx = min(start_idx + block_size, total_frames)
                        chunk = data_float[start_idx:end_idx]
                        if len(chunk) == 0:
                            break

                        if len(chunk) < block_size:
                            padded_chunk = np.zeros(block_size, dtype=np.float32)
                            padded_chunk[:len(chunk)] = chunk
                            chunk = padded_chunk

                        stream_out.write(chunk)

                        with self.wave_lock:
                            self.wave_buffer = chunk.copy()

                with self.wave_lock:
                    self.wave_buffer = np.zeros(block_size, dtype=np.float32)
            except Exception as ex:
                print(f"[Audio Processing Engine Exception]: {ex}", file=sys.stderr)
                raise ex

        threading.Thread(target=_playback_pipeline, daemon=True).start()

    def play_audio_tensor(self, audio_tensor: torch.Tensor, sample_rate: int):
        def _playback_pipeline():
            try:
                audio_arr = audio_tensor.detach().cpu().numpy().flatten()

                if audio_arr.dtype != np.float32:
                    data_float = audio_arr.astype(np.float32)
                else:
                    data_float = audio_arr

                block_size = 256
                total_frames = len(data_float)

                with sd.OutputStream(samplerate=sample_rate, channels=1, blocksize=block_size,
                                     dtype='float32') as stream_out:
                    for start_idx in range(0, total_frames, block_size):
                        end_idx = min(start_idx + block_size, total_frames)
                        chunk = data_float[start_idx:end_idx]
                        if len(chunk) == 0:
                            break

                        if len(chunk) < block_size:
                            padded_chunk = np.zeros(block_size, dtype=np.float32)
                            padded_chunk[:len(chunk)] = chunk
                            chunk = padded_chunk

                        stream_out.write(chunk)

                        with self.wave_lock:
                            self.wave_buffer = chunk.copy()

                with self.wave_lock:
                    self.wave_buffer = np.zeros(block_size, dtype=np.float32)
            except Exception as ex:
                print(f"[Audio Processing Engine Exception]: {ex}", file=sys.stderr)

        threading.Thread(target=_playback_pipeline, daemon=True).start()

    def render(self):
        if not self.window: return
        w_w, w_h = self.get_window_metrics()

        glViewport(0, 0, w_w, w_h)
        glClear(GL_COLOR_BUFFER_BIT | GL_DEPTH_BUFFER_BIT)
        glMatrixMode(GL_PROJECTION)
        glLoadIdentity()
        glOrtho(0, w_w, w_h, 0, -1, 1)
        glMatrixMode(GL_MODELVIEW)
        glLoadIdentity()

        # Black backdrop
        self.draw_rectangle(0, 0, w_w, w_h, self.c_bg)

        # 1. Dialogue / Inference Context Box
        ch_geo = self.get_chat_window_geometry()
        self.draw_rectangle(ch_geo["x"], ch_geo["y"], ch_geo["w"], ch_geo["h"], self.c_panel)
        self.draw_outline(ch_geo["x"], ch_geo["y"], ch_geo["w"], ch_geo["h"], self.c_border, 1.0)
        self.font_engine.draw_text_string("INFERENCE CONTEXT BUILDER // SYSTEM DIALOGUE STREAM", ch_geo["x"] + 15,
                                          ch_geo["y"] + 12, scale=0.65, color=self.c_txt_mut)

        glEnable(GL_SCISSOR_TEST)
        glScissor(int(ch_geo["x"] + 10), int(w_h - (ch_geo["y"] + ch_geo["h"] - 15)), int(ch_geo["w"] - 20),
                  int(ch_geo["h"] - 50))

        line_step = 24.0
        text_x = ch_geo["x"] + 20
        text_y_start = ch_geo["y"] + 45 - self.scroll_offset

        # Terminal style text rendering: off-white text, no purple/blue highlight background
        for idx, line_text in enumerate(self.text_lines):
            line_y = text_y_start + (idx * line_step)
            if line_y < ch_geo["y"] + 20: continue
            if line_y > ch_geo["y"] + ch_geo["h"]: break

            self.font_engine.draw_text_string(line_text, text_x, line_y, scale=0.85, color=self.c_txt_main)
        glDisable(GL_SCISSOR_TEST)

        # 2. Audio Equalizer Pane
        eq_geo = self.get_equalizer_geometry()
        self.draw_rectangle(eq_geo["x"], eq_geo["y"], eq_geo["w"], eq_geo["h"], self.c_panel)
        self.draw_outline(eq_geo["x"], eq_geo["y"], eq_geo["w"], eq_geo["h"], self.c_border, 1.0)
        self.font_engine.draw_text_string("LIVE FORM EQUALIZER // AUDIO WAVEFORM MATRIX", eq_geo["x"] + 15,
                                          eq_geo["y"] + 12, scale=0.65, color=self.c_txt_mut)

        glEnable(GL_SCISSOR_TEST)
        glScissor(int(eq_geo["x"] + 2), int(w_h - (eq_geo["y"] + eq_geo["h"] - 2)), int(eq_geo["w"] - 4),
                  int(eq_geo["h"] - 35))
        center_y = eq_geo["y"] + 35 + ((eq_geo["h"] - 35) / 2.0)
        self.draw_rectangle(eq_geo["x"], center_y - 0.5, eq_geo["w"], 1.0, (0.15, 0.15, 0.15, 0.5))

        with self.wave_lock:
            samples = self.wave_buffer.copy()
        num_points = len(samples)
        if num_points > 1:
            glLineWidth(1.8)
            glBegin(GL_LINE_STRIP)
            glColor4f(0.85, 0.85, 0.85, 0.9)  # Monochrome terminal waveform
            for i in range(num_points):
                pct = i / (num_points - 1)
                pt_x = eq_geo["x"] + 20.0 + (pct * (eq_geo["w"] - 40.0))
                amplitude = samples[i] * (eq_geo["h"] * 0.4)
                pt_y = center_y + amplitude
                glVertex2f(pt_x, pt_y)
            glEnd()
        glDisable(GL_SCISSOR_TEST)

        # 3. Sliders Pane
        sc_geo = self.get_slider_container_geometry()
        self.draw_rectangle(sc_geo["x"], sc_geo["y"], sc_geo["w"], sc_geo["h"], self.c_panel)
        self.draw_outline(sc_geo["x"], sc_geo["y"], sc_geo["w"], sc_geo["h"], self.c_border, 1.0)
        self.font_engine.draw_text_string("CORE PERSONA TRAIT EQUALIZATION MATRIX", sc_geo["x"] + 15, sc_geo["y"] + 12,
                                          scale=0.65, color=self.c_txt_mut)

        num_sliders = len(self.personality_data)
        avail_w = sc_geo["w"] - 40.0
        spacing_x = avail_w / max(1, num_sliders)
        slider_w = min(50.0, spacing_x * 0.75)
        track_h = sc_geo["h"] - 90.0
        track_y = sc_geo["y"] + 45.0

        for i, (trait, val) in enumerate(self.personality_data.items()):
            sl_x = sc_geo["x"] + 20.0 + (i * spacing_x) + (spacing_x - slider_w) / 2.0
            mid_x = sl_x + (slider_w / 2.0)

            # Dark grey track
            self.draw_rectangle(mid_x - 2, track_y, 4, track_h, self.c_slider_trk)
            fill_h = (val / 100.0) * track_h
            self.draw_rectangle(mid_x - 2, track_y + track_h - fill_h, 4, fill_h, (0.35, 0.35, 0.35, 1.0))

            # Thumb handle
            thumb_y = track_y + track_h - fill_h - 5
            self.draw_rectangle(sl_x, thumb_y, slider_w, 10, (0.12, 0.12, 0.12, 1.0))
            self.draw_outline(sl_x, thumb_y, slider_w, 10, self.c_border, 1.0)
            self.draw_rectangle(sl_x + 2, thumb_y + 4, slider_w - 4, 2, self.c_txt_main)

            lbl_str = f"{val}%"
            self.font_engine.draw_text_string(lbl_str, mid_x - (len(lbl_str) * 10.0) / 2.0, track_y + track_h + 8,
                                              scale=0.65, color=self.c_txt_main)
            trait_short = trait.upper()[:4]
            self.font_engine.draw_text_string(trait_short, mid_x - (len(trait_short) * 10.0) / 2.0, track_y - 18,
                                              scale=0.65, color=self.c_txt_mut)

        # 4. Single Camera Container
        web_geo = self.get_webcam_container_geometry()
        self.draw_rectangle(web_geo["x"], web_geo["y"], web_geo["w"], web_geo["h"], self.c_panel)
        self.draw_outline(web_geo["x"], web_geo["y"], web_geo["w"], web_geo["h"], self.c_border, 1.0)
        self.font_engine.draw_text_string("LIVE WEBCAM FEED // HARDWARE STREAM", web_geo["x"] + 15, web_geo["y"] + 12,
                                          scale=0.65, color=self.c_txt_mut)

        cam_x = web_geo["x"] + 20.0
        cam_y = web_geo["y"] + 45.0
        cam_w = web_geo["w"] - 40.0
        cam_h = web_geo["h"] - 65.0

        self.draw_single_webcam_viewport(cam_x, cam_y, cam_w, cam_h)

        status_txt = "OFF" if self.stream_active_index == -1 else "ACTIVE"
        cam_lbl = f"VIEWPORT // {status_txt}"
        self.font_engine.draw_text_string(cam_lbl, cam_x + 12, cam_y + 12, scale=0.55, color=self.c_txt_main)

        if self.stream_dropdown_open:
            dropdown_opts = self.get_dropdown_options()
            dd_w, dd_h = 160, 24
            dd_x = cam_x + 12
            base_dd_y = cam_y + cam_h - dd_h - 12

            for opt_idx, (name, idx) in enumerate(dropdown_opts):
                opt_y = base_dd_y - ((opt_idx + 1) * dd_h)
                self.draw_rectangle(dd_x, opt_y, dd_w, dd_h, (0.05, 0.05, 0.05, 0.98))
                self.draw_outline(dd_x, opt_y, dd_w, dd_h, self.c_border, 1.0)
                lbl = "OFF" if idx == -1 else f"{name[:14]} ({idx})"
                opt_color = (0.75, 0.35, 0.35, 1.0) if idx == -1 else self.c_txt_main
                self.font_engine.draw_text_string(lbl, dd_x + 8, opt_y + 4, scale=0.55, color=opt_color)

        # 5. Context Documents Pane
        doc_geo = self.get_document_pane_geometry()
        self.draw_rectangle(doc_geo["x"], doc_geo["y"], doc_geo["w"], doc_geo["h"], self.c_panel)
        self.draw_outline(doc_geo["x"], doc_geo["y"], doc_geo["w"], doc_geo["h"], self.c_border, 1.0)
        self.font_engine.draw_text_string("CONTEXT DOCS ARCHIVE RESOURCE TARGET", doc_geo["x"] + 15, doc_geo["y"] + 12,
                                          scale=0.65, color=self.c_txt_mut)

        glEnable(GL_SCISSOR_TEST)
        glScissor(int(doc_geo["x"] + 10), int(w_h - (doc_geo["y"] + doc_geo["h"] - 10)), int(doc_geo["w"] - 20),
                  int(doc_geo["h"] - 50))

        if not self.dropped_files:
            self.draw_outline(doc_geo["x"] + 20, doc_geo["y"] + 45, doc_geo["w"] - 40, doc_geo["h"] - 65, self.c_border,
                              thickness=1.0)
            drop_msg = "DRAG & DROP REFERENCE FILES HERE"
            self.font_engine.draw_text_string(drop_msg,
                                              doc_geo["x"] + doc_geo["w"] / 2.0 - (len(drop_msg) * 10.0 * 0.65) / 2.0,
                                              doc_geo["y"] + doc_geo["h"] / 2.0 - 5, scale=0.65, color=self.c_txt_mut)
        else:
            for idx, filepath in enumerate(self.dropped_files):
                filename = os.path.basename(filepath)
                item_y = doc_geo["y"] + 45 + (idx * 35)
                self.draw_rectangle(doc_geo["x"] + 20, item_y, doc_geo["w"] - 40, 26, (0.05, 0.05, 0.05, 1.0))
                self.draw_outline(doc_geo["x"] + 20, item_y, doc_geo["w"] - 40, 26, self.c_border, 1.0)

                disp = filename if len(filename) <= 32 else filename[:29] + "..."
                self.font_engine.draw_text_string(f">> {disp.upper()}", doc_geo["x"] + 32, item_y + 4, scale=0.65,
                                                  color=self.c_txt_main)
                self.draw_rectangle(doc_geo["x"] + doc_geo["w"] - 45, item_y, 25, 26, (0.18, 0.06, 0.06, 1.0))
                self.font_engine.draw_text_string("X", doc_geo["x"] + doc_geo["w"] - 38, item_y + 4, scale=0.65,
                                                  color=(0.85, 0.35, 0.35, 1.0))
        glDisable(GL_SCISSOR_TEST)

    def run(self):
        if not glfw.init():
            print("Failed to initialize GLFW", file=sys.stderr)
            return

        glfw.window_hint(glfw.CONTEXT_VERSION_MAJOR, 2)
        glfw.window_hint(glfw.CONTEXT_VERSION_MINOR, 1)
        glfw.window_hint(glfw.RESIZABLE, glfw.FALSE)

        w_width, w_height = self.win_width, self.win_height
        self.window = glfw.create_window(w_width, w_height, "INFERENCE ENGINE PARAMETER INTERFACE PLATFORM", None, None)

        if not self.window:
            print("CRITICAL RUNTIME ERROR: Failed to instantiate target graphical system window pipeline.",
                  file=sys.stderr)
            glfw.terminate()
            return

        glfw.set_window_size_limits(self.window, w_width, w_height, w_width, w_height)
        glfw.make_context_current(self.window)
        glfw.swap_interval(1)

        glfw.set_scroll_callback(self.window, lambda win, x, y: self.handle_scroll(x, y))
        glfw.set_drop_callback(self.window, lambda win, paths: self.handle_file_drop(win, paths))

        glEnable(GL_BLEND)
        glBlendFunc(GL_SRC_ALPHA, GL_ONE_MINUS_SRC_ALPHA)

        if self.font_engine is None:
            self.font_engine = GLFontManager(size=18)

        self.wrap_text_lines()

        while not glfw.window_should_close(self.window):
            glfw.poll_events()
            self.process_mouse_input()
            self.render()
            glfw.swap_buffers(self.window)

        if self.stream_gl_texture is not None:
            glDeleteTextures([self.stream_gl_texture])
        glfw.terminate()

    @staticmethod
    def instance_of(profile_file_path, pyro_host: str) -> tuple:
        app = UIModelClient(profile_file_path, pyro_host)

        def simulated_llm_polling_engine(ui_app):
            while True:
                time.sleep(4)
                if ui_app.window and glfw.window_should_close(ui_app.window):
                    break
                try:
                    tracked_files = ui_app.get_contents()
                    if tracked_files:
                        print(f"[LLM Core Polling Loop] Active context tracks ready for execution: {tracked_files}")
                except Exception:
                    break

        threading.Thread(target=simulated_llm_polling_engine, args=(app,), daemon=True).start()
        main_thread = threading.Thread(target=app.run)
        return main_thread, app

    def process(self, user_input: str, audio_data: AudioData) -> None:
        global chat_enabled, do_inference, messagingInProgress
        user_input = user_input.lower().strip()
        print_blue("user_input = user_input.lower().strip()")

        while messagingInProgress:
            time.sleep(1)
        messagingInProgress = True
        mute(True)
        try:
            if len(user_input.strip()) > 0:
                if remove_punctuations(user_input).lower().strip() == "exit":
                    os._exit(0)

                if remove_punctuations(user_input) == "clear chat history":
                    chat.clear()
                    rm(chat_history_file)
                    speak("Confirmed... the chat history has been cleared", args.voice, 0.035)
                    return
                print("if not filter_system.should_discard_stt(user_input)")
                if not filter_system.should_discard_stt(user_input):

                    print("if not filter_system.should_discard_stt(user_input)")
                    _payload_ = get_named_instructions_for(args.voice, args.instruction_path)
                    if do_inference and Path(chat_history_file).is_file():
                        with open(chat_history_file, "r", encoding="utf-8") as file:
                            chat.clear()
                            chat.extend(json.load(file))

                    if len(chat) > 0:
                        _payload_.append({"role": "developer", "content": json.dumps(
                            {"current_time": get_llm_readable_timestamp_cleaned()})})
                        _payload_.append({"role": "developer", "content": json.dumps({"chat_history": chat})})

                    self.update_text(user_input)
                    user_input_json = user_message(user_input)
                    _payload_.append(user_input_json)
                    if do_inference: user_input_json = add_chat_entry("user", user_input_json)
                    print("if args.do_inference", do_inference)

                    if do_inference:
                        _i = time.time()

                        with Pyro5.api.Proxy(self.pyro_host) as proxy:
                            if args.return_audio:
                                audio_data, sample_rate, response = proxy.inference_and_get_response_and_voice_objects(
                                    _payload_, args.voice, args.max_output_tokens)
                                printTotalRuntime(_i, "inference_and_get_response_and_voice_objects")

                                response = response["choices"]["message"]
                                model_text_response = str(response["content"]).strip().lower()
                                if "-ignored-" in model_text_response.lower():
                                    add_chat_entry("background_noise", user_input_json)
                                    return
                                else:
                                    add_chat_entry("assistant", response)
                                    self.update_text(model_text_response)
                                    filter_system.register_tts_output(model_text_response)

                                    self.play_audio_tensor(
                                        audio_data if isinstance(audio_data, torch.Tensor) else torch.tensor(
                                            audio_data), sample_rate)

                            else:
                                response = proxy.inference_and_get_response_object(_payload_, args.max_output_tokens)
                                printTotalRuntime(_i, "inference_and_get_response_object")
                                response = response["choices"]["message"]
                                model_text_response = str(response["content"]).strip().lower()
                                if "-ignored-" in model_text_response.lower():
                                    add_chat_entry("background_noise", user_input_json)
                                    return
                                else:
                                    add_chat_entry("assistant", response)
                                    self.update_text(model_text_response)
                                    filter_system.register_tts_output(model_text_response)
                                    audio_data: tuple[Tensor | list, int, str] = getaudio_bytearray(model_text_response,
                                                                                                    args.voice)
                                    self.play_audio_tensor(audio_data, audio_data)

                        if len(chat) > 0:
                            mkdir(Path(chat_history_file).parent)
                            print(json.dumps(chat, indent=4), file=open(chat_history_file, "w"))
                else:
                    print(in_red(f"[system echo <<{user_input}>> is ignored]."))
        except Exception as e:
            raise e
        finally:
            mute(False)
            messagingInProgress = False


# ---------------------------------------------------------
# Orchestration Execution Context
# ---------------------------------------------------------
if __name__ == "__main__":
    _app_thread, _app = UIModelClient.instance_of(args.instruction_path, args.pyro_host)
    transcriber = SentenceIsolatedTranscriber(model_name="tiny.en", endpoint=_app)

    _app_thread.start()
    mute(False)
    transcriber.start()