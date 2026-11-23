#!/python/.venv/bin/python
import ctypes
import io
import json
import math
import os
import shutil
import subprocess
import sys
import threading
import time
import wave
from dataclasses import dataclass, asdict
import numpy as np

from OpenGL.GL import (
    glClear, glClearColor, glEnable, glDisable, glDepthFunc,
    glPolygonOffset, glLineWidth, glBlendFunc, glViewport,
    glGenBuffers, glBindBuffer, glBufferData,
    glGenVertexArrays, glBindVertexArray,
    glEnableVertexAttribArray, glVertexAttribPointer,
    glUseProgram, glGetUniformLocation, glGetAttribLocation,
    glUniformMatrix4fv, glUniform4f, glUniform1f, glDrawElements,
    GL_COLOR_BUFFER_BIT, GL_DEPTH_BUFFER_BIT, GL_DEPTH_TEST,
    GL_LESS, GL_POLYGON_OFFSET_FILL, GL_BLEND, GL_SRC_ALPHA,
    GL_ONE_MINUS_SRC_ALPHA, GL_ARRAY_BUFFER, GL_ELEMENT_ARRAY_BUFFER,
    GL_STATIC_DRAW, GL_FLOAT, GL_FALSE, GL_TRUE, GL_TRIANGLES, GL_LINES,
    GL_UNSIGNED_INT, GL_VERTEX_SHADER, GL_FRAGMENT_SHADER
)
from OpenGL.GL.shaders import compileProgram, compileShader
from PyQt6.QtCore import Qt, QTimer, QPoint, pyqtSignal
from PyQt6.QtGui import QSurfaceFormat, QPainter, QColor, QFont
from PyQt6.QtOpenGLWidgets import QOpenGLWidget


VERT_SRC = """
#version 330 core
layout(location = 0) in vec3 a_pos;
uniform mat4 u_mvp;
uniform float u_mouth_open;
uniform float u_seam_y;
uniform float u_mouth_width;
uniform float u_jaw_drop;
uniform float u_upper_lift;
uniform float u_cavity_scale;

out vec3 v_orig_pos;
out vec3 v_def_pos;
out float v_seam_dist;

void main() {
    vec3 p = a_pos;
    v_orig_pos = a_pos;
    v_seam_dist = abs(p.y - u_seam_y);

    if (p.z > 0.10 && abs(p.x) < (u_mouth_width * 1.25) && p.y < (u_seam_y + 0.12) && p.y > (u_seam_y - 0.34)) {
        float x_falloff = max(0.0, 1.0 - pow(abs(p.x) / max(u_mouth_width, 0.01), 2.2));
        float z_falloff = clamp((p.z - 0.10) / 0.45, 0.0, 1.0);

        float inner_half_w = max(u_mouth_width * 0.72 * u_cavity_scale, 0.01);
        float cav_x = max(0.0, 1.0 - pow(abs(p.x) / inner_half_w, 2.2));
        float seam_prox = max(0.0, 1.0 - pow(abs(p.y - u_seam_y) / 0.032, 2.0));

        if (p.y < u_seam_y) {
            float lower_center = u_seam_y - 0.10;
            float y_norm = (p.y - lower_center) / 0.16;
            float y_falloff = max(0.0, 1.0 - y_norm * y_norm);
            float weight = x_falloff * y_falloff * z_falloff;
            p.y -= u_mouth_open * u_jaw_drop * weight;
            p.z -= u_mouth_open * (u_jaw_drop * 0.25) * weight;
        } else {
            float upper_center = u_seam_y + 0.035;
            float y_norm = (p.y - upper_center) / 0.065;
            float y_falloff = max(0.0, 1.0 - y_norm * y_norm);
            float weight = x_falloff * y_falloff * z_falloff;
            p.y += u_mouth_open * u_upper_lift * weight;
        }

        p.z -= cav_x * seam_prox * z_falloff * u_mouth_open * 0.09;
    }

    v_def_pos = p;
    gl_Position = u_mvp * vec4(p, 1.0);
}
"""

FRAG_SRC = """
#version 330 core
in vec3 v_orig_pos;
in vec3 v_def_pos;
in float v_seam_dist;

uniform vec4 u_color;
uniform float u_is_wireframe;
uniform float u_debug_seam;
uniform float u_mouth_open;
uniform float u_seam_y;
uniform float u_mouth_width;
uniform float u_jaw_drop;
uniform float u_upper_lift;
uniform float u_cavity_scale;

out vec4 fragColor;

void main() {
    if (u_debug_seam > 0.5 && v_seam_dist < 0.0035 && v_orig_pos.z > 0.10 && abs(v_orig_pos.x) < u_mouth_width) {
        fragColor = vec4(0.0, 1.0, 0.35, 1.0);
        return;
    }

    float cav = 0.0;
    float cav_half_w = max(u_mouth_width * 0.68 * u_cavity_scale, 0.01);

    if (v_orig_pos.z > 0.15 && abs(v_def_pos.x) < cav_half_w && u_mouth_open > 0.01) {
        float x_ratio = abs(v_def_pos.x) / cav_half_w;
        float arch = max(0.0, 1.0 - pow(x_ratio, 2.1));

        float upper_rim_y = u_seam_y + arch * (u_mouth_open * u_upper_lift * 0.78);
        float lower_rim_y = u_seam_y - arch * (u_mouth_open * u_jaw_drop * 0.78);

        float center_y = 0.5 * (upper_rim_y + lower_rim_y);
        float half_gap = max(0.5 * (upper_rim_y - lower_rim_y), 0.0005);
        float dy = abs(v_def_pos.y - center_y) / half_gap;

        if (dy < 1.0) {
            float vertical_lens = 1.0 - smoothstep(0.60, 1.0, dy);
            float corner_taper = 1.0 - smoothstep(0.75, 1.0, x_ratio);
            float open_fade = clamp(u_mouth_open * 3.5, 0.0, 1.0);
            cav = clamp(vertical_lens * corner_taper * open_fade, 0.0, 1.0);
        }
    }

    if (u_is_wireframe > 0.5) {
        vec3 col = mix(u_color.rgb, vec3(0.01, 0.02, 0.05), cav);
        float alpha = u_color.a * (1.0 - cav * 0.96);
        fragColor = vec4(col, alpha);
    } else {
        vec3 col = mix(u_color.rgb, vec3(0.003, 0.007, 0.018), smoothstep(0.0, 0.45, cav));
        fragColor = vec4(col, u_color.a);
    }
}
"""


@dataclass
class AvatarCalibrationConfig:
    """Stores all tunable lip-sync, camera, and visual parameters for a specific 3D mesh."""
    seam_y: float = -0.1850
    mouth_width: float = 0.220
    jaw_drop: float = 0.110
    upper_lift: float = 0.030
    cavity_scale: float = 1.00
    yaw: float = 0.00
    pitch: float = 5.00
    zoom: float = -2.50
    noise_gate: float = 0.015
    exponent: float = 1.35

    @classmethod
    def load(cls, path: str) -> "AvatarCalibrationConfig":
        if os.path.isfile(path):
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
            valid_keys = {k: v for k, v in data.items() if k in cls.__dataclass_fields__}
            return cls(**valid_keys)
        return cls()

    def save(self, path: str) -> str:
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(asdict(self), f, indent=2)
        return path


def _perspective_matrix(fov_deg: float, aspect: float, near: float, far: float) -> np.ndarray:
    f = 1.0 / math.tan(math.radians(fov_deg) * 0.5)
    m = np.zeros((4, 4), dtype=np.float32)
    m[0, 0] = f / max(aspect, 1e-5)
    m[1, 1] = f
    m[2, 2] = (far + near) / (near - far)
    m[2, 3] = (2.0 * far * near) / (near - far)
    m[3, 2] = -1.0
    return m


def _model_view_matrix(yaw_deg: float, pitch_deg: float, zoom: float) -> np.ndarray:
    ry, rx = math.radians(yaw_deg), math.radians(pitch_deg)
    cy, sy = math.cos(ry), math.sin(ry)
    cx, sx = math.cos(rx), math.sin(rx)

    rot_y = np.array([
        [ cy, 0.0,  sy, 0.0],
        [0.0, 1.0, 0.0, 0.0],
        [-sy, 0.0,  cy, 0.0],
        [0.0, 0.0, 0.0, 1.0],
    ], dtype=np.float32)

    rot_x = np.array([
        [1.0, 0.0, 0.0, 0.0],
        [0.0,  cx, -sx, 0.0],
        [0.0,  sx,  cx, 0.0],
        [0.0, 0.0, 0.0, 1.0],
    ], dtype=np.float32)

    trans = np.identity(4, dtype=np.float32)
    trans[2, 3] = zoom
    return trans @ rot_x @ rot_y


def load_obj_wireframe(filepath: str):
    raw_verts, tris, edge_set = [], [], set()
    with open(filepath, "r", encoding="utf-8", errors="ignore") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            parts = line.split()
            prefix = parts[0]
            if prefix == "v" and len(parts) >= 4:
                raw_verts.append((float(parts[1]), float(parts[2]), float(parts[3])))
            elif prefix == "f" and len(parts) >= 4:
                face_idxs = []
                for token in parts[1:]:
                    idx = int(token.split("/")[0])
                    face_idxs.append(idx - 1 if idx > 0 else len(raw_verts) + idx)
                n = len(face_idxs)
                for i in range(n):
                    a, b = face_idxs[i], face_idxs[(i + 1) % n]
                    if a != b:
                        edge_set.add((min(a, b), max(a, b)))
                for i in range(1, n - 1):
                    tris.append((face_idxs[0], face_idxs[i], face_idxs[i + 1]))

    verts = np.array(raw_verts, dtype=np.float32)
    vmin, vmax = verts.min(axis=0), verts.max(axis=0)
    center = (vmin + vmax) * 0.5
    span = float(np.max(vmax - vmin)) or 1.0
    verts = np.ascontiguousarray((verts - center) * (1.8 / span), dtype=np.float32)
    triangles = np.ascontiguousarray(np.array(tris, dtype=np.uint32).flatten(), dtype=np.uint32)
    edges = np.ascontiguousarray(np.array(list(edge_set), dtype=np.uint32).flatten(), dtype=np.uint32)
    return verts, triangles, edges


class WireframeAvatarWidget(QOpenGLWidget):
    """
    Plug-and-play PyQt6 OpenGL 3D Wireframe Avatar Widget.
    Can be embedded into any dashboard layout while retaining live calibration hotkeys.
    """
    calibrationSaved = pyqtSignal(str, dict)
    speechStarted = pyqtSignal()
    speechFinished = pyqtSignal()

    def __init__(
        self,
        obj_path: str,
        config_path: str = None,
        enable_edit_keys: bool = True,
        parent=None
    ):
        super().__init__(parent)
        self.obj_path = os.path.abspath(obj_path)
        self.config_path = config_path or f"{self.obj_path}.calibration.json"
        self.enable_edit_keys = enable_edit_keys

        # Accept keyboard focus when clicked inside a multi-panel dashboard
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

        self.cfg = AvatarCalibrationConfig.load(self.config_path)
        self.verts, self.triangles, self.edges = load_obj_wireframe(self.obj_path)

        self.aspect = 16.0 / 9.0
        self.auto_rotate = False
        self.debug_seam = False
        self.last_mouse_pos = QPoint()
        self._save_flash_until = 0.0

        self.mouth_open = 0.0
        self._env_fps = 60.0
        self._active_envelope = None
        self._speech_start_time = 0.0
        self._was_speaking = False
        self._audio_proc = None
        self._audio_lock = threading.Lock()
        self._last_wav_path = None

        self.timer = QTimer(self)
        self.timer.timeout.connect(self._tick)
        self.timer.start(16)

    # --- Public Plugin API ---

    def set_calibration(self, **kwargs):
        """Programmatically update any calibration parameter (e.g. from dashboard sliders)."""
        for k, v in kwargs.items():
            if hasattr(self.cfg, k):
                setattr(self.cfg, k, float(v))
        self.update()

    def save_calibration(self, target_path: str = None) -> str:
        """Saves current calibration to JSON (and optionally exports a standalone .py if path ends with .py)."""
        out = target_path or self.config_path
        if out.lower().endswith(".py"):
            self._export_standalone_py(out)
        else:
            self.cfg.save(out)
        self._save_flash_until = time.monotonic() + 2.0
        self.calibrationSaved.emit(out, asdict(self.cfg))
        print(f"[AVATAR PLUGIN] Saved calibration -> {out}", flush=True)
        return out

    def _export_standalone_py(self, py_out_path: str):
        """Writes a copy of this module with the dataclass defaults updated to current live values."""
        import re
        with open(os.path.abspath(__file__), "r", encoding="utf-8") as f:
            code = f.read()
        for k, v in asdict(self.cfg).items():
            pattern = rf"({k}\s*:\s*float\s*=\s*)[-+]?\d*\.?\d+"
            code = re.sub(pattern, rf"\g<1>{v:.4f}", code, count=1)
        os.makedirs(os.path.dirname(os.path.abspath(py_out_path)), exist_ok=True)
        with open(py_out_path, "w", encoding="utf-8") as f:
            f.write(code)
        os.chmod(py_out_path, 0o755)

    def play_audio_bytes(self, data: bytes, sample_rate: int = 24000):
        """Zero-disk-write audio + lip-sync streamer (supports raw PCM s16le/f32le and WAV headers)."""
        if not data:
            print("[AVATAR AUDIO] Empty audio buffer received.", file=sys.stderr)
            return

        try:
            pcm_s16le, sr, envelope = self._parse_pcm_and_envelope(data, sample_rate)
        except Exception as e:
            print(f"[AVATAR AUDIO PARSE ERROR] {e}", file=sys.stderr)
            return

        def _worker():
            with self._audio_lock:
                # Cleanly stop any active playback first
                if self._audio_proc and self._audio_proc.poll() is None:
                    try:
                        self._audio_proc.terminate()
                        self._audio_proc.wait(timeout=0.2)
                    except Exception:
                        pass

                if shutil.which("paplay"):
                    cmd = [
                        "paplay", "--raw",
                        f"--rate={sr}",
                        "--format=s16le",
                        "--channels=1",
                        "--latency-msec=25"
                    ]
                elif shutil.which("pw-play"):
                    cmd = [
                        "pw-play", "-",
                        f"--rate={sr}",
                        "--format=s16",
                        "--channels=1"
                    ]
                else:
                    cmd = [
                        "aplay", "-q",
                        "-t", "raw",
                        "-f", "S16_LE",
                        "-c", "1",
                        "-r", str(sr)
                    ]

                try:
                    proc = subprocess.Popen(
                        cmd,
                        stdin=subprocess.PIPE,
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.PIPE
                    )
                    self._audio_proc = proc
                    # Anchor lip-sync clock right as the audio pipe opens
                    self._speech_start_time = time.monotonic()
                    self._active_envelope = envelope
                except Exception as e:
                    print(f"[AVATAR AUDIO SPAWN ERROR] {e}", file=sys.stderr)
                    return

            try:
                if proc.stdin:
                    # Stream in 8KB chunks so rapid interruption stops cleanly without BrokenPipeError
                    mv = memoryview(pcm_s16le)
                    chunk_size = 8192
                    for offset in range(0, len(mv), chunk_size):
                        if proc.poll() is not None:
                            break
                        proc.stdin.write(mv[offset:offset + chunk_size])
                        proc.stdin.flush()
                    proc.stdin.close()
                proc.wait()
            except (BrokenPipeError, ValueError):
                # Expected when interrupted by a newer play_audio_bytes() call
                pass
            except Exception as e:
                print(f"[AVATAR AUDIO STREAM ERROR] {e}", file=sys.stderr)

        threading.Thread(target=_worker, daemon=True).start()

    def play_wav(self, wav_path: str):
        """Reads a .wav file into memory and delegates to play_audio_bytes() for lip-synced playback."""
        if not os.path.isfile(wav_path):
            print(f"[AVATAR PLUGIN] WAV not found: {wav_path}", file=sys.stderr)
            return
        self._last_wav_path = wav_path
        with open(wav_path, "rb") as f:
            wav_bytes = f.read()
        print(f"[AVATAR AUDIO] Playing WAV: {os.path.basename(wav_path)} ({len(wav_bytes):,} bytes)", flush=True)
        self.play_audio_bytes(wav_bytes)

    def _parse_pcm_and_envelope(self, data: bytes, sample_rate: int):
        """
        Parses RIFF/WAVE headers (including PCM int16/24/32 and IEEE Float32 format=3)
        or raw PCM bytes (int16 or float32), returning (pcm_s16le_bytes, sample_rate, envelope_60hz).
        """
        import struct
        channels = 1
        sampwidth = 2
        audio_fmt = 1  # 1 = PCM int, 3 = IEEE float
        raw_pcm = data

        if len(data) >= 44 and data[:4] == b"RIFF" and data[8:12] == b"WAVE":
            pos = 12
            while pos + 8 <= len(data):
                chunk_id = data[pos:pos + 4]
                chunk_sz = struct.unpack("<I", data[pos + 4:pos + 8])[0]
                chunk_data = data[pos + 8:pos + 8 + chunk_sz]
                if chunk_id == b"fmt " and len(chunk_data) >= 16:
                    audio_fmt, channels, sample_rate, _, _, bits_per_sample = struct.unpack("<HHIIHH", chunk_data[:16])
                    sampwidth = max(1, bits_per_sample // 8)
                elif chunk_id == b"data":
                    raw_pcm = chunk_data
                    break
                pos += 8 + chunk_sz + (chunk_sz & 1)

        # Trim trailing partial frame bytes if any
        frame_bytes = sampwidth * channels
        if frame_bytes > 1 and (len(raw_pcm) % frame_bytes) != 0:
            raw_pcm = raw_pcm[:-(len(raw_pcm) % frame_bytes)]

        if audio_fmt == 3 and sampwidth == 4:
            samples = np.frombuffer(raw_pcm, dtype=np.float32)
        elif sampwidth == 2:
            samples = np.frombuffer(raw_pcm, dtype=np.int16).astype(np.float32) / 32768.0
        elif sampwidth == 4:
            s_f32 = np.frombuffer(raw_pcm, dtype=np.float32)
            if len(s_f32) > 0 and np.nanmax(np.abs(s_f32)) <= 2.0:
                samples = np.nan_to_num(s_f32, nan=0.0, posinf=0.0, neginf=0.0)
            else:
                samples = np.frombuffer(raw_pcm, dtype=np.int32).astype(np.float32) / 2147483648.0
        elif sampwidth == 3:
            # 24-bit PCM unpacking
            b = np.frombuffer(raw_pcm, dtype=np.uint8).reshape(-1, 3)
            i32 = (b[:, 0].astype(np.int32) | (b[:, 1].astype(np.int32) << 8) | (b[:, 2].astype(np.int32) << 16))
            i32 = np.where(i32 & 0x800000, i32 - 0x1000000, i32)
            samples = i32.astype(np.float32) / 8388608.0
        else:
            samples = (np.frombuffer(raw_pcm, dtype=np.uint8).astype(np.float32) - 128.0) / 128.0

        if channels > 1 and len(samples) >= channels:
            samples = samples.reshape(-1, channels).mean(axis=1)

        pcm_s16le = np.clip(samples * 32767.0, -32768, 32767).astype(np.int16).tobytes()
        step = max(1, int(sample_rate / self._env_fps))
        n_frames = max(1, int(math.ceil(len(samples) / step)))
        padded = np.pad(samples, (0, n_frames * step - len(samples)), mode="constant")
        rms = np.sqrt(np.mean(padded.reshape(n_frames, step) ** 2, axis=1))

        peak = max(float(np.percentile(rms, 96)) if len(rms) > 0 else 1.0, 0.02)
        env = np.clip((rms - self.cfg.noise_gate) / peak, 0.0, 1.0) ** self.cfg.exponent

        smoothed = np.zeros_like(env)
        val = 0.0
        for i, target in enumerate(env):
            alpha = 0.70 if target > val else 0.42
            val += alpha * (float(target) - val)
            smoothed[i] = val

        return pcm_s16le, sample_rate, smoothed

    # --- OpenGL Lifecycle ---

    def _tick(self):
        if self.auto_rotate:
            self.cfg.yaw = (self.cfg.yaw + 0.4) % 360.0

        env = self._active_envelope
        if env is not None:
            if not self._was_speaking:
                self._was_speaking = True
                self.speechStarted.emit()
            idx = int((time.monotonic() - self._speech_start_time) * self._env_fps)
            if 0 <= idx < len(env):
                self.mouth_open = float(env[idx])
            else:
                self.mouth_open = 0.0
                self._active_envelope = None
                self._was_speaking = False
                self.speechFinished.emit()
        elif self.debug_seam:
            self.mouth_open = 0.55
        else:
            self.mouth_open *= 0.75

        self.update()

    def initializeGL(self):
        glClearColor(0.02, 0.05, 0.14, 1.0)
        glEnable(GL_DEPTH_TEST)
        glDepthFunc(GL_LESS)
        glEnable(GL_BLEND)
        glBlendFunc(GL_SRC_ALPHA, GL_ONE_MINUS_SRC_ALPHA)

        self.shader = compileProgram(
            compileShader(VERT_SRC, GL_VERTEX_SHADER),
            compileShader(FRAG_SRC, GL_FRAGMENT_SHADER),
            validate=False
        )
        self.u_mvp = glGetUniformLocation(self.shader, "u_mvp")
        self.u_color = glGetUniformLocation(self.shader, "u_color")
        self.u_mouth_open = glGetUniformLocation(self.shader, "u_mouth_open")
        self.u_is_wireframe = glGetUniformLocation(self.shader, "u_is_wireframe")
        self.u_seam_y = glGetUniformLocation(self.shader, "u_seam_y")
        self.u_mouth_width = glGetUniformLocation(self.shader, "u_mouth_width")
        self.u_jaw_drop = glGetUniformLocation(self.shader, "u_jaw_drop")
        self.u_upper_lift = glGetUniformLocation(self.shader, "u_upper_lift")
        self.u_cavity_scale = glGetUniformLocation(self.shader, "u_cavity_scale")
        self.u_debug_seam = glGetUniformLocation(self.shader, "u_debug_seam")

        pos_loc = max(0, glGetAttribLocation(self.shader, "a_pos"))
        self.vao = glGenVertexArrays(1)
        glBindVertexArray(self.vao)

        self.vbo = glGenBuffers(1)
        glBindBuffer(GL_ARRAY_BUFFER, self.vbo)
        glBufferData(GL_ARRAY_BUFFER, self.verts.nbytes, self.verts, GL_STATIC_DRAW)
        glEnableVertexAttribArray(pos_loc)
        glVertexAttribPointer(pos_loc, 3, GL_FLOAT, GL_FALSE, 0, ctypes.c_void_p(0))

        self.ebo_tris = glGenBuffers(1)
        glBindBuffer(GL_ELEMENT_ARRAY_BUFFER, self.ebo_tris)
        glBufferData(GL_ELEMENT_ARRAY_BUFFER, self.triangles.nbytes, self.triangles, GL_STATIC_DRAW)

        self.ebo_edges = glGenBuffers(1)
        glBindBuffer(GL_ELEMENT_ARRAY_BUFFER, self.ebo_edges)
        glBufferData(GL_ELEMENT_ARRAY_BUFFER, self.edges.nbytes, self.edges, GL_STATIC_DRAW)

        glBindVertexArray(0)

    def resizeGL(self, w: int, h: int):
        self.aspect = float(w) / float(max(h, 1))
        glViewport(0, 0, w, max(h, 1))

    def paintGL(self):
        glEnable(GL_DEPTH_TEST)
        glEnable(GL_BLEND)
        glBlendFunc(GL_SRC_ALPHA, GL_ONE_MINUS_SRC_ALPHA)
        glClear(GL_COLOR_BUFFER_BIT | GL_DEPTH_BUFFER_BIT)

        glUseProgram(self.shader)
        proj = _perspective_matrix(40.0, self.aspect, 0.1, 50.0)
        mv = _model_view_matrix(self.cfg.yaw, self.cfg.pitch, self.cfg.zoom)
        mvp = np.ascontiguousarray(proj @ mv, dtype=np.float32)

        glUniformMatrix4fv(self.u_mvp, 1, GL_TRUE, mvp)
        glUniform1f(self.u_mouth_open, self.mouth_open)
        glUniform1f(self.u_seam_y, self.cfg.seam_y)
        glUniform1f(self.u_mouth_width, self.cfg.mouth_width)
        glUniform1f(self.u_jaw_drop, self.cfg.jaw_drop)
        glUniform1f(self.u_upper_lift, self.cfg.upper_lift)
        glUniform1f(self.u_cavity_scale, self.cfg.cavity_scale)
        glUniform1f(self.u_debug_seam, 1.0 if self.debug_seam else 0.0)

        glBindVertexArray(self.vao)

        if len(self.triangles) > 0:
            glEnable(GL_POLYGON_OFFSET_FILL)
            glPolygonOffset(1.0, 1.0)
            glUniform1f(self.u_is_wireframe, 0.0)
            glUniform4f(self.u_color, 0.04, 0.10, 0.22, 1.0)
            glBindBuffer(GL_ELEMENT_ARRAY_BUFFER, self.ebo_tris)
            glDrawElements(GL_TRIANGLES, len(self.triangles), GL_UNSIGNED_INT, ctypes.c_void_p(0))
            glDisable(GL_POLYGON_OFFSET_FILL)

        if len(self.edges) > 0:
            glLineWidth(1.0)
            glUniform1f(self.u_is_wireframe, 1.0)
            glUniform4f(self.u_color, 0.45, 0.88, 1.0, 0.92)
            glBindBuffer(GL_ELEMENT_ARRAY_BUFFER, self.ebo_edges)
            glDrawElements(GL_LINES, len(self.edges), GL_UNSIGNED_INT, ctypes.c_void_p(0))

        glBindVertexArray(0)
        glUseProgram(0)

        # Draw on-screen calibration overlay if Debug Mode is on or recently saved
        if self.debug_seam or time.monotonic() < self._save_flash_until:
            self._draw_calibration_hud()

    def _draw_calibration_hud(self):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.fillRect(14, 14, 330, 145, QColor(4, 12, 28, 210))
        painter.setPen(QColor(0, 255, 120) if time.monotonic() < self._save_flash_until else QColor(90, 215, 255))
        painter.setFont(QFont("Monospace", 9, QFont.Weight.Bold))

        status = "SAVED TO DISK!" if time.monotonic() < self._save_flash_until else "LIVE CALIBRATION MODE [D]"
        lines = [
            f"=== {status} ===",
            f"seam_y       (Up/Dn) : {self.cfg.seam_y:+.4f}",
            f"mouth_width  (Lt/Rt) : {self.cfg.mouth_width:.3f}",
            f"jaw_drop     ([ / ]) : {self.cfg.jaw_drop:.3f}",
            f"cavity_scale (C / V) : {self.cfg.cavity_scale:.2f}",
            f"Press 'S' to Save | 'R' Replay WAV"
        ]
        for i, text in enumerate(lines):
            painter.drawText(24, 34 + i * 21, text)
        painter.end()

    # --- Input & Hotkey Handling (Active Whenever Widget Has Focus) ---

    def mousePressEvent(self, event):
        self.setFocus()
        self.last_mouse_pos = event.position().toPoint()
        if event.button() == Qt.MouseButton.RightButton:
            self.auto_rotate = not self.auto_rotate
        elif event.button() == Qt.MouseButton.LeftButton:
            self.auto_rotate = False

    def mouseMoveEvent(self, event):
        pos = event.position().toPoint()
        dx = pos.x() - self.last_mouse_pos.x()
        dy = pos.y() - self.last_mouse_pos.y()
        if event.buttons() & Qt.MouseButton.LeftButton:
            self.cfg.yaw += dx * 0.4
            self.cfg.pitch = max(-85.0, min(85.0, self.cfg.pitch + dy * 0.4))
            self.update()
        self.last_mouse_pos = pos

    def wheelEvent(self, event):
        delta = event.angleDelta().y() / 120.0
        self.cfg.zoom = max(-8.0, min(-1.0, self.cfg.zoom + delta * 0.2))
        self.update()

    def keyPressEvent(self, event):
        if not self.enable_edit_keys:
            return super().keyPressEvent(event)

        k = event.key()
        if k == Qt.Key.Key_Space:
            self.auto_rotate = not self.auto_rotate
        elif k == Qt.Key.Key_D:
            self.debug_seam = not self.debug_seam
        elif k == Qt.Key.Key_R and self._last_wav_path:
            self.play_wav(self._last_wav_path)
        elif k == Qt.Key.Key_S:
            self.save_calibration()
        elif k == Qt.Key.Key_Up:
            self.cfg.seam_y += 0.0025
        elif k == Qt.Key.Key_Down:
            self.cfg.seam_y -= 0.0025
        elif k == Qt.Key.Key_Left:
            self.cfg.mouth_width = max(0.05, self.cfg.mouth_width - 0.01)
        elif k == Qt.Key.Key_Right:
            self.cfg.mouth_width = min(0.45, self.cfg.mouth_width + 0.01)
        elif k == Qt.Key.Key_BracketLeft:
            self.cfg.jaw_drop = max(0.01, self.cfg.jaw_drop - 0.01)
        elif k == Qt.Key.Key_BracketRight:
            self.cfg.jaw_drop = min(0.30, self.cfg.jaw_drop + 0.01)
        elif k == Qt.Key.Key_C:
            self.cfg.cavity_scale = max(0.2, self.cfg.cavity_scale - 0.1)
        elif k == Qt.Key.Key_V:
            self.cfg.cavity_scale = min(3.0, self.cfg.cavity_scale + 0.1)
        else:
            return super().keyPressEvent(event)
        self.update()


# --- Standalone Test Harness ---
if __name__ == "__main__":
    from PyQt6.QtWidgets import QApplication, QMainWindow

    if len(sys.argv) < 2:
        print(f"Usage: {sys.argv[0]} /path/to/model.obj [/path/to/audio.wav] [/optional/config.json_or_.py]")
        sys.exit(1)

    obj_arg = sys.argv[1]
    wav_arg = None
    cfg_arg = None
    for a in sys.argv[2:]:
        if a.lower().endswith((".json", ".py")):
            cfg_arg = a
        else:
            wav_arg = a

    fmt = QSurfaceFormat()
    fmt.setRenderableType(QSurfaceFormat.RenderableType.OpenGL)
    fmt.setProfile(QSurfaceFormat.OpenGLContextProfile.CoreProfile)
    fmt.setVersion(3, 3)
    fmt.setDepthBufferSize(24)
    fmt.setSamples(4)
    fmt.setSwapInterval(1)
    QSurfaceFormat.setDefaultFormat(fmt)

    app = QApplication(sys.argv)
    win = QMainWindow()
    win.setWindowTitle(f"Plugin Test - {os.path.basename(obj_arg)}")
    avatar = WireframeAvatarWidget(obj_arg, config_path=cfg_arg)
    win.setCentralWidget(avatar)
    win.resize(1280, 800)
    win.show()

    if wav_arg:
        QTimer.singleShot(400, lambda: avatar.play_wav(wav_arg))

    sys.exit(app.exec())
