#!/usr/bin/env python3

'''

REQUIREMENTS:

I extracted this utility function from the script you generated for discovering cameras.

the object attached_cameras is a prepopulated list that generates at the start.
camera_list = get_webcams() -> list[tuple[str,int]]
    tuple->('C922_Webcam', 3)
    tuple->('BRIO_300', 5)
    tuple->('BRIO_4K', 7)

It's purpose:
    Each of the camera view panes will have a dropdown selection above it's window that will list the cameras (name, number).
    on_camera select will send the streaming feed of bytes from the selected camera to the viewport for which the camera was selected from the dropdown.
    this can be done using the :
            stream(device_index)->Generator[bytes, None, None] function that you created before, which I have exposed above.

    also include a pause button to pause the feed.
    MAKE ABSOLUTELY NO MODIFICATIONS TO ANY OF THE EXISTING CODE OUTSIDE OF THE SCOPE OF THIS REQUREMENT. THIS IS CURRENTLY FUNCTIONAL.

Code Submission: DO NOT RENDER YOUR SOLUTION TO THE PAGE. It's WAAAY to mych text that will render improperly making a cut and paste effort error proned.
                 ONLY GENERATE A DOWNLOADABLE .py FILE. RENAME IT opengl_interface_v[2-n].py (where N is the iteration of the revised script if any).


'''



from delores_paths import document
import sys
from webcam_discovery import get_webcams
from _webcam_utils import stream

camera_list:list[tuple[str,int]] = get_webcams()

for o in camera_list:
    print(o)



sys.exit(0)

import time
import math
import threading
import os
import json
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
    parser.add_argument("-ni", "--no_inference", action='store_true')
    parser.add_argument('-df', "--pre_filters_disabled", action='store_true')
    args = parser.parse_args()
    args.voice = args.voice.lower()

    return_audio: bool = True
    do_inference = not args.no_inference
    chat_enabled: bool = (not args.chat_disabled)
    clear_console()
except Exception as e:
    print(f"error parsing arguments: {e}")
    sys.exit(1)

def _load_instructions(instruction_path: str | Path) -> dict: return json.loads(
    open(instruction_path, "r").read().strip())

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
# Advanced Texture Atlas Font Engine Implementation
# ---------------------------------------------------------
class GLFontManager:
    """
    Rasters TrueType Font metrics using Pillow onto an active
    OpenGL 2D Texture Atlas. Eliminates legacy geometry quantization error
    and guarantees right-side-up layout transformations.
    """
    def __init__(self, size=24):
        self.texture_id = None
        self.size = size
        self.glyphs = {}
        self.atlas_width = 1024
        self.atlas_height = 1024
        self.init_font_atlas()

    def init_font_atlas(self):
        font_paths = [
            "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf",
            "/usr/share/fonts/dejavu-sans-mono-fonts/DejaVuSansMono.ttf",
            "/usr/share/fonts/truetype/freefont/FreeSans.ttf",
            "/usr/share/fonts/liberation-mono/LiberationMono-Regular.ttf",
            "Arial"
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
        glTexImage2D(GL_TEXTURE_2D, 0, GL_RGBA, self.atlas_width, self.atlas_height, 0, GL_RGBA, GL_UNSIGNED_BYTE, img_data)
        glBindTexture(GL_TEXTURE_2D, 0)

    def draw_text_string(self, text, x, y, scale=1.0, color=(1.0, 1.0, 1.0, 1.0)):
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
# Refactored Modern High-End UI Implementation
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
        
        # Dialogue Management Strategy
        self.text_content = ""
        self.text_lines = []         # Flattened render rows for layout engine
        self.dialogue_history = []   # Elements structural lists: [{"role": "user"|"assistant", "text": str}]
        
        self.scroll_offset = 0.0
        self.max_scroll = 0.0
        self.dropped_files = []
        self.text_contents = []

        # Real-time Visualizer context
        self.wave_buffer = np.zeros(512, dtype=np.float32)
        self.wave_lock = threading.Lock()
        
        # Custom Font Engine Allocation Slot
        self.font_engine = None
        
        # UI Element Color Palette (Cyberpunk/Dark Slate Obsidian Archetype)
        self.c_bg = (0.05, 0.06, 0.08, 1.00)
        self.c_panel = (0.09, 0.10, 0.14, 1.00)
        self.c_border = (0.16, 0.19, 0.26, 1.00)
        self.c_accent = (0.00, 0.75, 1.00, 1.00)      # Neon Cyber Blue
        self.c_accent_dim = (0.00, 0.75, 1.00, 0.15)
        self.c_purple = (0.63, 0.13, 0.94, 1.00)      # Assistant Accent Hex
        self.c_purple_dim = (0.63, 0.13, 0.94, 0.12)
        self.c_txt_main = (0.92, 0.94, 0.96, 1.00)
        self.c_txt_mut = (0.45, 0.50, 0.60, 1.00)
        self.c_slider_trk = (0.13, 0.15, 0.20, 1.00)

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
            return 2360, 1000
        return glfw.get_window_size(self.window)

    def get_chat_window_geometry(self):
        w_w, _ = self.get_window_metrics()
        return {"x": 30.0, "y": 40.0, "w": w_w - 60.0, "h": 260.0}

    def get_equalizer_geometry(self):
        chat_geo = self.get_chat_window_geometry()
        half_w = (chat_geo["w"] - 25.0) / 2.0
        return {"x": chat_geo["x"], "y": chat_geo["y"] + chat_geo["h"] + 25.0, "w": half_w, "h": 200.0}

    def get_slider_container_geometry(self):
        chat_geo = self.get_chat_window_geometry()
        eq_geo = self.get_equalizer_geometry()
        return {"x": eq_geo["x"] + eq_geo["w"] + 25.0, "y": eq_geo["y"], "w": eq_geo["w"], "h": eq_geo["h"]}

    def get_webcam_container_geometry(self):
        eq_geo = self.get_equalizer_geometry()
        w_w, w_h = self.get_window_metrics()
        # FIXED: Removed the accidental stray comma that turned this expression into a tuple tracking crash!
        avail_h = w_h - (eq_geo["y"] + eq_geo["h"] + 65.0)
        return {"x": eq_geo["x"], "y": eq_geo["y"] + eq_geo["h"] + 25.0, "w": eq_geo["w"], "h": max(180.0, avail_h)}

    def get_document_pane_geometry(self):
        web_geo = self.get_webcam_container_geometry()
        return {"x": web_geo["x"] + web_geo["w"] + 25.0, "y": web_geo["y"], "w": web_geo["w"], "h": web_geo["h"]}

    def wrap_text_lines(self):
        geo = self.get_chat_window_geometry()
        max_w = geo["w"] - 60.0
        char_w = 11.0
        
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
                    self.text_lines.append({"role": msg["role"], "text": current_line})
                    current_line = word
            if current_line:
                self.text_lines.append({"role": msg["role"], "text": current_line})
                    
        line_height = 28.0
        total_content_h = len(self.text_lines) * line_height
        self.max_scroll = max(0.0, total_content_h - (geo["h"] - 60.0))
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

    def draw_mock_webcam(self, x, y, w, h, feed_index):
        self.draw_rectangle(x, y, w, h, (0.04, 0.05, 0.07, 1.0))
        glEnable(GL_SCISSOR_TEST)
        _, w_h = self.get_window_metrics()
        glScissor(int(x), int(w_h - (y + h)), int(w), int(h))
        
        glLineWidth(1.0)
        if feed_index == 0:
            glColor4f(0.0, 0.6, 0.9, 0.2)
            glBegin(GL_LINES)
            for k in range(0, int(w), 15):
                glVertex2f(x + k, y)
                glVertex2f(x + w - k, y + h)
            glEnd()
        elif feed_index == 1:
            glColor4f(0.5, 0.2, 0.8, 0.15)
            glBegin(GL_TRIANGLES)
            glVertex2f(x + w*0.2, y + h*0.8)
            glVertex2f(x + w*0.5, y + h*0.2)
            glVertex2f(x + w*0.8, y + h*0.8)
            glEnd()
        else:
            glColor4f(0.2, 0.8, 0.5, 0.2)
            glBegin(GL_LINE_STRIP)
            for step in range(0, int(w), 5):
                amp = math.sin(step * 0.05) * (h * 0.3)
                glVertex2f(x + step, y + h*0.5 + amp)
            glEnd()
            
        glDisable(GL_SCISSOR_TEST)
        self.draw_outline(x, y, w, h, self.c_border, 1.0)

    def process_mouse_input(self):
        if not self.window or glfw.get_mouse_button(self.window, glfw.MOUSE_BUTTON_LEFT) != glfw.PRESS:
            self.active_slider = None
            return
        cursor_x, cursor_y = glfw.get_cursor_pos(self.window)

        d_geo = self.get_document_pane_geometry()
        if d_geo["x"] <= cursor_x <= d_geo["x"] + d_geo["w"]:

            for idx, filepath in enumerate(list(self.dropped_files)):
                item_y = d_geo["y"] + 55 + (idx * 35)
                if (d_geo["x"] + d_geo["w"] - 45) <= cursor_x <= (d_geo["x"] + d_geo["w"] - 15):
                    if item_y <= cursor_y <= (item_y + 25):
                        self.dropped_files.remove(filepath)
                        self.wrap_text_lines()
                        return

        sc_geo = self.get_slider_container_geometry()
        num_sliders = len(self.personality_data)
        avail_w = sc_geo["w"] - 40.0
        spacing_x = avail_w / max(1, num_sliders)
        slider_w = min(50.0, spacing_x * 0.75)
        track_h = sc_geo["h"] - 90.0
        track_y = sc_geo["y"] + 45.0

        if self.active_slider is None:
            for i, trait in enumerate(self.personality_data.keys()):
                sl_x = sc_geo["x"] + 20.0 + (i * spacing_x) + (spacing_x - slider_w)/2.0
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
                                     dtype='float32') as stream:
                    for start_idx in range(0, total_frames, block_size):
                        end_idx = min(start_idx + block_size, total_frames)
                        chunk = data_float[start_idx:end_idx]
                        if len(chunk) == 0:
                            break

                        if len(chunk) < block_size:
                            padded_chunk = np.zeros(block_size, dtype=np.float32)
                            padded_chunk[:len(chunk)] = chunk
                            chunk = padded_chunk

                        stream.write(chunk)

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
                                     dtype='float32') as stream:
                    for start_idx in range(0, total_frames, block_size):
                        end_idx = min(start_idx + block_size, total_frames)
                        chunk = data_float[start_idx:end_idx]
                        if len(chunk) == 0:
                            break

                        if len(chunk) < block_size:
                            padded_chunk = np.zeros(block_size, dtype=np.float32)
                            padded_chunk[:len(chunk)] = chunk
                            chunk = padded_chunk

                        stream.write(chunk)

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
        
        self.draw_rectangle(0, 0, w_w, w_h, self.c_bg)
        
        ch_geo = self.get_chat_window_geometry()
        self.draw_rectangle(ch_geo["x"], ch_geo["y"], ch_geo["w"], ch_geo["h"], self.c_panel)
        self.draw_outline(ch_geo["x"], ch_geo["y"], ch_geo["w"], ch_geo["h"], self.c_border, 1.0)
        self.font_engine.draw_text_string("INFERENCE CONTEXT BUILDER // SYSTEM DIALOGUE STREAM", ch_geo["x"] + 20, ch_geo["y"] + 12, scale=0.7, color=self.c_txt_mut)
        
        glEnable(GL_SCISSOR_TEST)
        glScissor(int(ch_geo["x"] + 10), int(w_h - (ch_geo["y"] + ch_geo["h"] - 15)), int(ch_geo["w"] - 20), int(ch_geo["h"] - 55))
        
        line_step = 28.0
        text_x = ch_geo["x"] + 25
        text_y_start = ch_geo["y"] + 45 - self.scroll_offset

        for idx, item in enumerate(self.text_lines):
            line_y = text_y_start + (idx * line_step)
            if line_y < ch_geo["y"] + 20: continue
            if line_y > ch_geo["y"] + ch_geo["h"]: break

            if item["role"] == "user":
                self.draw_rectangle(ch_geo["x"] + 15, line_y - 2, ch_geo["w"] - 30, line_step - 4, self.c_accent_dim)
                self.font_engine.draw_text_string(item["text"], text_x, line_y, scale=0.9, color=self.c_accent)
            else:
                self.draw_rectangle(ch_geo["x"] + 15, line_y - 2, ch_geo["w"] - 30, line_step - 4, self.c_purple_dim)
                self.font_engine.draw_text_string(item["text"], text_x, line_y, scale=0.9, color=self.c_txt_main)
        glDisable(GL_SCISSOR_TEST)

        eq_geo = self.get_equalizer_geometry()
        self.draw_rectangle(eq_geo["x"], eq_geo["y"], eq_geo["w"], eq_geo["h"], self.c_panel)
        self.draw_outline(eq_geo["x"], eq_geo["y"], eq_geo["w"], eq_geo["h"], self.c_border, 1.0)
        self.font_engine.draw_text_string("LIVE FORM EQUALIZER // AUDIO WAVEFORM MATRIX", eq_geo["x"] + 20, eq_geo["y"] + 12, scale=0.7, color=self.c_txt_mut)
        
        glEnable(GL_SCISSOR_TEST)
        glScissor(int(eq_geo["x"] + 2), int(w_h - (eq_geo["y"] + eq_geo["h"] - 2)), int(eq_geo["w"] - 4), int(eq_geo["h"] - 35))
        center_y = eq_geo["y"] + 35 + ((eq_geo["h"] - 35) / 2.0)
        self.draw_rectangle(eq_geo["x"], center_y - 0.5, eq_geo["w"], 1.0, (0.16, 0.19, 0.26, 0.4))
        
        with self.wave_lock:
            samples = self.wave_buffer.copy()
        num_points = len(samples)
        if num_points > 1:
            glLineWidth(2.5)
            glBegin(GL_LINE_STRIP)
            for i in range(num_points):
                pct = i / (num_points - 1)
                pt_x = eq_geo["x"] + 20.0 + (pct * (eq_geo["w"] - 40.0))
                amplitude = samples[i] * (eq_geo["h"] * 0.4)
                pt_y = center_y + amplitude
                glColor4f(0.0 + (pct * 0.63), 0.75 - (pct * 0.62), 1.0 - (pct * 0.06), 1.0)
                glVertex2f(pt_x, pt_y)
            glEnd()
        glDisable(GL_SCISSOR_TEST)

        sc_geo = self.get_slider_container_geometry()
        self.draw_rectangle(sc_geo["x"], sc_geo["y"], sc_geo["w"], sc_geo["h"], self.c_panel)
        self.draw_outline(sc_geo["x"], sc_geo["y"], sc_geo["w"], sc_geo["h"], self.c_border, 1.0)
        self.font_engine.draw_text_string("CORE PERSONA TRAIT EQUALIZATION MATRIX", sc_geo["x"] + 20, sc_geo["y"] + 12, scale=0.7, color=self.c_txt_mut)
        
        num_sliders = len(self.personality_data)
        avail_w = sc_geo["w"] - 40.0
        spacing_x = avail_w / max(1, num_sliders)
        slider_w = min(50.0, spacing_x * 0.75)
        track_h = sc_geo["h"] - 90.0
        track_y = sc_geo["y"] + 45.0
        
        for i, (trait, val) in enumerate(self.personality_data.items()):
            sl_x = sc_geo["x"] + 20.0 + (i * spacing_x) + (spacing_x - slider_w)/2.0
            mid_x = sl_x + (slider_w / 2.0)
            
            self.draw_rectangle(mid_x - 3, track_y, 6, track_h, self.c_slider_trk)
            fill_h = (val / 100.0) * track_h
            self.draw_rectangle(mid_x - 3, track_y + track_h - fill_h, 6, fill_h, self.c_accent_dim)
            
            thumb_y = track_y + track_h - fill_h - 6
            self.draw_rectangle(sl_x, thumb_y, slider_w, 12, self.c_border)
            self.draw_rectangle(sl_x + 2, thumb_y + 4, slider_w - 4, 4, self.c_accent)
            
            lbl_str = f"{val}%"
            self.font_engine.draw_text_string(lbl_str, mid_x - (len(lbl_str)*11.0)/2.0, track_y + track_h + 8, scale=0.7, color=self.c_txt_main)
            trait_short = trait.upper()[:4]
            self.font_engine.draw_text_string(trait_short, mid_x - (len(trait_short)*11.0)/2.0, track_y - 20, scale=0.7, color=self.c_txt_mut)

        web_geo = self.get_webcam_container_geometry()
        self.draw_rectangle(web_geo["x"], web_geo["y"], web_geo["w"], web_geo["h"], self.c_panel)
        self.draw_outline(web_geo["x"], web_geo["y"], web_geo["w"], web_geo["h"], self.c_border, 1.0)
        self.font_engine.draw_text_string("LIVE WEBCAM FEEDS // HARDWARE MULTI-CHANNEL STREAM", web_geo["x"] + 20, web_geo["y"] + 12, scale=0.7, color=self.c_txt_mut)
        
        cam_avail_w = web_geo["w"] - 40.0
        cam_w = (cam_avail_w - 30.0) / 3.0
        cam_h = web_geo["h"] - 65.0
        cam_y = web_geo["y"] + 45.0
        
        for cam_idx in range(3):
            c_x = web_geo["x"] + 20.0 + (cam_idx * (cam_w + 15.0))
            self.draw_mock_webcam(c_x, cam_y, cam_w, cam_h, cam_idx)
            cam_lbl = f"CAMERA-{cam_idx + 1:02d} // LIVE"
            self.font_engine.draw_text_string(cam_lbl, c_x + 12, cam_y + 12, scale=0.6, color=self.c_txt_main)

        doc_geo = self.get_document_pane_geometry()
        self.draw_rectangle(doc_geo["x"], doc_geo["y"], doc_geo["w"], doc_geo["h"], self.c_panel)
        self.draw_outline(doc_geo["x"], doc_geo["y"], doc_geo["w"], doc_geo["h"], self.c_border, 1.0)
        self.font_engine.draw_text_string("CONTEXT DOCS ARCHIVE RESOURCE TARGET", doc_geo["x"] + 20, doc_geo["y"] + 12, scale=0.7, color=self.c_txt_mut)
        
        glEnable(GL_SCISSOR_TEST)
        glScissor(int(doc_geo["x"] + 10), int(w_h - (doc_geo["y"] + doc_geo["h"] - 10)), int(doc_geo["w"] - 20), int(doc_geo["h"] - 50))

        if not self.dropped_files:
            self.draw_outline(doc_geo["x"] + 20, doc_geo["y"] + 45, doc_geo["w"] - 40, doc_geo["h"] - 65, self.c_slider_trk, thickness=1.0)
            drop_msg = "DRAG & DROP REFERENCE SYSTEM CONTEXT FILES HERE"
            self.font_engine.draw_text_string(drop_msg, doc_geo["x"] + doc_geo["w"]/2.0 - (len(drop_msg)*11.0)/2.0, doc_geo["y"] + doc_geo["h"]/2.0 - 5, scale=0.7, color=self.c_txt_mut)
        else:
            for idx, filepath in enumerate(self.dropped_files):
                filename = os.path.basename(filepath)
                item_y = doc_geo["y"] + 45 + (idx * 35)
                self.draw_rectangle(doc_geo["x"] + 20, item_y, doc_geo["w"] - 40, 26, self.c_accent_dim)
                self.draw_outline(doc_geo["x"] + 20, item_y, doc_geo["w"] - 40, 26, self.c_accent, 1.0)

                disp = filename if len(filename) <= 32 else filename[:29] + "..."
                self.font_engine.draw_text_string(f"DATASET >> {disp.upper()}", doc_geo["x"] + 32, item_y + 4, scale=0.65, color=self.c_txt_main)
                self.draw_rectangle(doc_geo["x"] + doc_geo["w"] - 45, item_y, 25, 26, (0.35, 0.08, 0.12, 1.0))
                self.font_engine.draw_text_string("X", doc_geo["x"] + doc_geo["w"] - 38, item_y + 4, scale=0.65, color=(1.0, 0.2, 0.2, 1.0))
        glDisable(GL_SCISSOR_TEST)

    def run(self):
        if not glfw.init():
            print("Failed to initialize GLFW", file=sys.stderr)
            return
        
        glfw.window_hint(glfw.CONTEXT_VERSION_MAJOR, 2)
        glfw.window_hint(glfw.CONTEXT_VERSION_MINOR, 1)
        
        w_width, w_height = 2360, 1000
        self.window = glfw.create_window(w_width, w_height, "INFERENCE ENGINE PARAMETER INTERFACE PLATFORM", None, None)
        
        if not self.window:
            print("CRITICAL RUNTIME ERROR: Failed to instantiate target graphical system window pipeline.", file=sys.stderr)
            glfw.terminate()
            return
            
        glfw.make_context_current(self.window)
        glfw.swap_interval(1)
        
        glfw.set_scroll_callback(self.window, lambda win, x, y: self.handle_scroll(x, y))
        glfw.set_window_size_callback(self.window, lambda win, w, h: self.wrap_text_lines())
        glfw.set_drop_callback(self.window, lambda win, paths: self.handle_file_drop(win, paths))
        
        glEnable(GL_BLEND)
        glBlendFunc(GL_SRC_ALPHA, GL_ONE_MINUS_SRC_ALPHA)
        
        # Instantiate Texture Font Object safely within bound context thread
        if self.font_engine is None:
            self.font_engine = GLFontManager(size=20)
            
        self.wrap_text_lines()
        
        while not glfw.window_should_close(self.window):
            glfw.poll_events()
            self.process_mouse_input()
            self.render()
            glfw.swap_buffers(self.window)
            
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
                print_blue("if not filter_system.should_discard_stt(user_input)")
                if not filter_system.should_discard_stt(user_input):

                    print_blue("if not filter_system.should_discard_stt(user_input)")
                    _payload_ = get_named_instructions_for(args.voice, args.instruction_path)
                    if Path(chat_history_file).is_file():
                        with open(chat_history_file, "r", encoding="utf-8") as file:
                            chat.clear()
                            chat.extend(json.load(file))

                    if len(chat) > 0:
                        _payload_.append({"role": "developer", "content": json.dumps({"current_time": get_llm_readable_timestamp_cleaned()})})
                        _payload_.append({"role": "developer", "content": json.dumps({"chat_history": chat})})
                        #_payload_.append({"role": "developer", "content": f'[your_source_code[{open("/python/bin/v4_gemma4_server-avi_optimized","r").read()}]]'})

                    print_blue("self.update_text(user_input)")
                    self.update_text(user_input)
                    user_input_json = user_message(user_input)
                    _payload_.append(user_input_json)
                    user_input_json = add_chat_entry("user", user_input_json)
                    print("if args.do_inference",do_inference)
                    if do_inference:


                        _i = time.time()

                        with Pyro5.api.Proxy(self.pyro_host) as proxy:

                            if args.return_audio:
                                audio_data, sample_rate, response = proxy.inference_and_get_response_and_voice_objects(_payload_,args.voice,args.max_output_tokens)
                                printTotalRuntime(_i, "inference_and_get_response_and_voice_objects")

                                response = response["choices"][0]["message"]
                                model_text_response = str(response["content"]).strip().lower()
                                if "-ignored-" in model_text_response.lower():
                                    add_chat_entry("background_noise", user_input_json)
                                    return
                                else:
                                    add_chat_entry("assistant", response)
                                    self.update_text(model_text_response)
                                    filter_system.register_tts_output(model_text_response)


                                    self.play_audio_tensor(audio_data if isinstance(audio_data,torch.Tensor) else torch.tensor(audio_data), sample_rate)

                            else:
                                response = proxy.inference_and_get_response_object(_payload_, args.max_output_tokens)
                                printTotalRuntime(_i, "inference_and_get_response_object")
                                response = response["choices"][0]["message"]
                                model_text_response = str(response["content"]).strip().lower()
                                if "-ignored-" in model_text_response.lower():
                                    add_chat_entry("background_noise", user_input_json)
                                    return
                                else:
                                    add_chat_entry("assistant", response)
                                    self.update_text(model_text_response)
                                    filter_system.register_tts_output(model_text_response)
                                    audio_data:tuple[Tensor|list,int,str] = getaudio_bytearray(model_text_response, args.voice)
                                    self.play_audio_tensor(audio_data[0], audio_data[1])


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
