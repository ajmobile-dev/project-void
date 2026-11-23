#!/usr/bin/env python3
"""
DeloresOS Quad Wireframe Studio — JSON-Driven OpenGL 3.3 Core Renderer (Wayland Safe)
- Accepts OBJ + JSON rendering instructions (e.g. eve.json) + optional WAV file
- Supports smart positional arguments (any order by extension) or --obj / --config / --wav
- Implements two-pass hidden-line quad wireframe, independent L/R eyelid blink (cubic 70/20/110ms),
  anatomical jaw pivot rotation, EE/OO phoneme visemes (manual + audio spectral heuristic),
  dynamic dark oral cavity, and live JSON hot-reload / export.
"""

import argparse
import copy
import ctypes
import json
import math
import os
import shutil
import struct
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field

import numpy as np
from OpenGL.GL import (
    GL_ALIASED_LINE_WIDTH_RANGE,
    GL_ARRAY_BUFFER,
    GL_BLEND,
    GL_COLOR_BUFFER_BIT,
    GL_COMPILE_STATUS,
    GL_DEPTH_BUFFER_BIT,
    GL_DEPTH_TEST,
    GL_ELEMENT_ARRAY_BUFFER,
    GL_FALSE,
    GL_FLOAT,
    GL_FRAGMENT_SHADER,
    GL_LEQUAL,
    GL_LESS,
    GL_LINES,
    GL_LINK_STATUS,
    GL_ONE,
    GL_POLYGON_OFFSET_FILL,
    GL_SRC_ALPHA,
    GL_STATIC_DRAW,
    GL_TRIANGLES,
    GL_TRUE,
    GL_UNSIGNED_INT,
    GL_VERTEX_SHADER,
    glAttachShader,
    glBindBuffer,
    glBindVertexArray,
    glBlendFunc,
    glBufferData,
    glClear,
    glClearColor,
    glCompileShader,
    glCreateProgram,
    glCreateShader,
    glDeleteShader,
    glDepthFunc,
    glDepthMask,
    glDisable,
    glDrawElements,
    glEnable,
    glEnableVertexAttribArray,
    glGenBuffers,
    glGenVertexArrays,
    glGetFloatv,
    glGetProgramInfoLog,
    glGetProgramiv,
    glGetShaderInfoLog,
    glGetShaderiv,
    glGetUniformLocation,
    glLineWidth,
    glLinkProgram,
    glPolygonOffset,
    glShaderSource,
    glUniform1f,
    glUniform3f,
    glUniform4f,
    glUniformMatrix4fv,
    glUseProgram,
    glVertexAttribPointer,
    glViewport,
)
from PyQt6.QtCore import Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QSurfaceFormat
from PyQt6.QtOpenGLWidgets import QOpenGLWidget
from PyQt6.QtWidgets import (
    QApplication,
    QCheckBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSlider,
    QVBoxLayout,
    QWidget,
)


def _range_max(val, default: float) -> float:
    if isinstance(val, (list, tuple)) and len(val) >= 2:
        return float(val[1])
    if isinstance(val, (int, float)):
        return float(val)
    return float(default)


@dataclass
class AvatarRenderConfig:
    # OpenGL pipeline look
    core_color: list[float] = field(default_factory=lambda: [0.02, 0.03, 0.05, 1.0])
    wire_color: list[float] = field(default_factory=lambda: [0.0, 0.85, 1.0, 1.0])
    polygon_offset_factor: float = 1.0
    polygon_offset_units: float = 1.0
    wire_depth_func: str = "GL_LEQUAL"
    line_width: float = 1.5
    bloom_intensity: float = 0.35
    fresnel_power: float = 2.40
    glow_boost: float = 1.35

    # Spatial bounding regions (normalized [-1.0, +1.0] Y)
    left_eye_x: float = -0.225
    left_eye_y: float = 0.220
    left_eye_rx: float = 0.125
    left_eye_ry: float = 0.100
    right_eye_x: float = 0.225
    right_eye_y: float = 0.220
    right_eye_rx: float = 0.125
    right_eye_ry: float = 0.100
    eye_z_min: float = 0.280

    mouth_seam_y: float = -0.215
    mouth_width: float = 0.250
    mouth_z_min: float = 0.320
    jaw_y_min: float = -0.600
    jaw_y_max: float = -0.180
    jaw_width: float = 0.350
    jaw_z_min: float = 0.100

    # Blinking deformation + timing curve
    upper_lid_dy: float = -0.045
    upper_lid_dz: float = 0.012
    lower_lid_dy: float = 0.012
    lower_lid_dz: float = 0.003
    blink_close_ms: float = 70.0
    blink_hold_ms: float = 20.0
    blink_open_ms: float = 110.0

    # Mouth & jaw deformation
    upper_lip_dy: float = 0.025
    upper_lip_dz: float = -0.005
    lower_lip_dy: float = -0.055
    lower_lip_dz: float = -0.015
    jaw_drop_dy: float = -0.080
    jaw_drop_dz: float = -0.030
    jaw_pitch_deg: float = -6.5
    jaw_pivot: list[float] = field(default_factory=lambda: [0.0, -0.05, -0.25])

    # Phoneme visemes
    spread_corner_dx: float = 0.035
    spread_corner_dy: float = 0.015
    funnel_corner_dx: float = -0.030
    funnel_center_dz: float = 0.035

    # Cavity & audio envelope shaping
    cavity_darkness: float = 0.94
    noise_gate: float = 0.020
    env_exponent: float = 0.85

    # Preserve raw source JSON structure for clean round-trip export
    _raw_source: dict | None = field(default=None, repr=False)

    @classmethod
    def from_json_dict(cls, raw: dict) -> "AvatarRenderConfig":
        cfg = cls()
        cfg._raw_source = copy.deepcopy(raw)

        # Support flat saved configs as well as structured eve.json specs
        is_structured = any(
            k in raw
            for k in ("opengl_pipeline", "vertex_spatial_bounding_boxes", "deformation_rules")
        )
        if not is_structured:
            for k, v in raw.items():
                if hasattr(cfg, k) and not k.startswith("_"):
                    setattr(cfg, k, v)
            return cfg

        pipe = raw.get("opengl_pipeline", {})
        p1 = pipe.get("pass_1_core", {})
        if "color_output" in p1 and len(p1["color_output"]) >= 4:
            cfg.core_color = [float(x) for x in p1["color_output"][:4]]
        if "polygon_offset" in p1 and len(p1["polygon_offset"]) >= 2:
            cfg.polygon_offset_factor = float(p1["polygon_offset"][0])
            cfg.polygon_offset_units = float(p1["polygon_offset"][1])

        p2 = pipe.get("pass_2_wireframe", {})
        if "color_output" in p2 and len(p2["color_output"]) >= 4:
            cfg.wire_color = [float(x) for x in p2["color_output"][:4]]
        if "gl_depth_func" in p2:
            cfg.wire_depth_func = str(p2["gl_depth_func"])
        if "line_width" in p2:
            cfg.line_width = float(p2["line_width"])
        if "bloom_intensity" in p2:
            cfg.bloom_intensity = float(p2["bloom_intensity"])
            cfg.glow_boost = 1.0 + cfg.bloom_intensity

        boxes = raw.get("vertex_spatial_bounding_boxes", {})
        le = boxes.get("left_eye_region", {})
        if "x_range" in le and "y_range" in le:
            cfg.left_eye_x = 0.5 * (float(le["x_range"][0]) + float(le["x_range"][1]))
            cfg.left_eye_rx = max(0.02, 0.5 * abs(float(le["x_range"][1]) - float(le["x_range"][0])))
            cfg.left_eye_y = 0.5 * (float(le["y_range"][0]) + float(le["y_range"][1]))
            cfg.left_eye_ry = max(0.015, 0.5 * abs(float(le["y_range"][1]) - float(le["y_range"][0])))
            if "z_range" in le:
                cfg.eye_z_min = float(le["z_range"][0])

        re_box = boxes.get("right_eye_region", {})
        if "x_range" in re_box and "y_range" in re_box:
            cfg.right_eye_x = 0.5 * (float(re_box["x_range"][0]) + float(re_box["x_range"][1]))
            cfg.right_eye_rx = max(0.02, 0.5 * abs(float(re_box["x_range"][1]) - float(re_box["x_range"][0])))
            cfg.right_eye_y = 0.5 * (float(re_box["y_range"][0]) + float(re_box["y_range"][1]))
            cfg.right_eye_ry = max(0.015, 0.5 * abs(float(re_box["y_range"][1]) - float(re_box["y_range"][0])))

        mb = boxes.get("mouth_region", {})
        if "x_range" in mb and "y_range" in mb:
            cfg.mouth_width = max(0.04, 0.5 * abs(float(mb["x_range"][1]) - float(mb["x_range"][0])))
            cfg.mouth_seam_y = 0.5 * (float(mb["y_range"][0]) + float(mb["y_range"][1]))
            if "z_range" in mb:
                cfg.mouth_z_min = float(mb["z_range"][0])

        jb = boxes.get("jaw_region", {})
        if "x_range" in jb and "y_range" in jb:
            cfg.jaw_width = max(0.08, 0.5 * abs(float(jb["x_range"][1]) - float(jb["x_range"][0])))
            cfg.jaw_y_min = float(jb["y_range"][0])
            cfg.jaw_y_max = float(jb["y_range"][1])
            if "z_range" in jb:
                cfg.jaw_z_min = float(jb["z_range"][0])

        deform = raw.get("deformation_rules", {})
        blk = deform.get("blinking", {})
        ul = blk.get("upper_eyelid", {}).get("range_of_movement", {})
        ll = blk.get("lower_eyelid", {}).get("range_of_movement", {})
        cfg.upper_lid_dy = _range_max(ul.get("delta_y"), cfg.upper_lid_dy)
        cfg.upper_lid_dz = _range_max(ul.get("delta_z"), cfg.upper_lid_dz)
        cfg.lower_lid_dy = _range_max(ll.get("delta_y"), cfg.lower_lid_dy)
        cfg.lower_lid_dz = _range_max(ll.get("delta_z"), cfg.lower_lid_dz)

        tc = blk.get("blink_timing_curve", {})
        cfg.blink_close_ms = float(tc.get("close_duration_ms", cfg.blink_close_ms))
        cfg.blink_hold_ms = float(tc.get("hold_closed_ms", cfg.blink_hold_ms))
        cfg.blink_open_ms = float(tc.get("open_duration_ms", cfg.blink_open_ms))

        adm = deform.get("audio_driven_mouth_motion", {})
        up_lip = adm.get("upper_lip", {}).get("range_of_movement", {})
        lo_lip = adm.get("lower_lip", {}).get("range_of_movement", {})
        cfg.upper_lip_dy = _range_max(up_lip.get("delta_y"), cfg.upper_lip_dy)
        cfg.upper_lip_dz = _range_max(up_lip.get("delta_z"), cfg.upper_lip_dz)
        cfg.lower_lip_dy = _range_max(lo_lip.get("delta_y"), cfg.lower_lip_dy)
        cfg.lower_lip_dz = _range_max(lo_lip.get("delta_z"), cfg.lower_lip_dz)

        jd = adm.get("jaw_drop", {})
        jd_rom = jd.get("range_of_movement", {})
        cfg.jaw_drop_dy = _range_max(jd_rom.get("delta_y"), cfg.jaw_drop_dy)
        cfg.jaw_drop_dz = _range_max(jd_rom.get("delta_z"), cfg.jaw_drop_dz)
        cfg.jaw_pitch_deg = _range_max(jd_rom.get("pitch_rotation_deg"), cfg.jaw_pitch_deg)
        if "rotation_pivot" in jd and len(jd["rotation_pivot"]) >= 3:
            cfg.jaw_pivot = [float(x) for x in jd["rotation_pivot"][:3]]

        lwp = adm.get("lip_width_phonemes", {})
        sp = lwp.get("u_mouth_spread", {})
        fn = lwp.get("u_mouth_funnel", {})
        cfg.spread_corner_dx = _range_max(sp.get("corner_delta_x"), cfg.spread_corner_dx)
        cfg.spread_corner_dy = _range_max(sp.get("corner_delta_y"), cfg.spread_corner_dy)
        cfg.funnel_corner_dx = _range_max(fn.get("corner_delta_x"), cfg.funnel_corner_dx)
        cfg.funnel_center_dz = _range_max(fn.get("lip_center_delta_z"), cfg.funnel_center_dz)

        return cfg

    def to_structured_dict(self) -> dict:
        out = copy.deepcopy(self._raw_source) if isinstance(self._raw_source, dict) else {}
        out.setdefault("project", "deloresOS")
        out.setdefault("module", "view_obj.py / wireframe_avatar_plugin.py")

        pipe = out.setdefault("opengl_pipeline", {})
        pipe["shader_profile"] = "#version 330 core"
        p1 = pipe.setdefault("pass_1_core", {})
        p1["polygon_offset"] = [round(self.polygon_offset_factor, 3), round(self.polygon_offset_units, 3)]
        p1["color_output"] = [round(x, 4) for x in self.core_color]

        p2 = pipe.setdefault("pass_2_wireframe", {})
        p2["gl_depth_func"] = self.wire_depth_func
        p2["color_output"] = [round(x, 4) for x in self.wire_color]
        p2["line_width"] = round(self.line_width, 2)
        p2["bloom_intensity"] = round(max(0.0, self.glow_boost - 1.0), 3)

        boxes = out.setdefault("vertex_spatial_bounding_boxes", {})
        boxes["left_eye_region"] = {
            "x_range": [round(self.left_eye_x - self.left_eye_rx, 4), round(self.left_eye_x + self.left_eye_rx, 4)],
            "y_range": [round(self.left_eye_y - self.left_eye_ry, 4), round(self.left_eye_y + self.left_eye_ry, 4)],
            "z_range": [round(self.eye_z_min, 4), 0.62],
        }
        boxes["right_eye_region"] = {
            "x_range": [round(self.right_eye_x - self.right_eye_rx, 4), round(self.right_eye_x + self.right_eye_rx, 4)],
            "y_range": [round(self.right_eye_y - self.right_eye_ry, 4), round(self.right_eye_y + self.right_eye_ry, 4)],
            "z_range": [round(self.eye_z_min, 4), 0.62],
        }
        boxes["mouth_region"] = {
            "x_range": [round(-self.mouth_width, 4), round(self.mouth_width, 4)],
            "y_range": [round(self.mouth_seam_y - 0.135, 4), round(self.mouth_seam_y + 0.135, 4)],
            "z_range": [round(self.mouth_z_min, 4), 0.68],
        }
        boxes["jaw_region"] = {
            "x_range": [round(-self.jaw_width, 4), round(self.jaw_width, 4)],
            "y_range": [round(self.jaw_y_min, 4), round(self.jaw_y_max, 4)],
            "z_range": [round(self.jaw_z_min, 4), 0.65],
        }

        deform = out.setdefault("deformation_rules", {})
        blk = deform.setdefault("blinking", {})
        blk.setdefault("upper_eyelid", {})["range_of_movement"] = {
            "delta_y": round(self.upper_lid_dy, 4),
            "delta_z": round(self.upper_lid_dz, 4),
        }
        blk.setdefault("lower_eyelid", {})["range_of_movement"] = {
            "delta_y": round(self.lower_lid_dy, 4),
            "delta_z": round(self.lower_lid_dz, 4),
        }
        blk["blink_timing_curve"] = {
            "close_duration_ms": int(round(self.blink_close_ms)),
            "hold_closed_ms": int(round(self.blink_hold_ms)),
            "open_duration_ms": int(round(self.blink_open_ms)),
            "interpolation": "cubic_ease_in_out",
        }

        adm = deform.setdefault("audio_driven_mouth_motion", {})
        adm.setdefault("upper_lip", {})["range_of_movement"] = {
            "delta_y": [0.0, round(self.upper_lip_dy, 4)],
            "delta_z": [0.0, round(self.upper_lip_dz, 4)],
        }
        adm.setdefault("lower_lip", {})["range_of_movement"] = {
            "delta_y": [0.0, round(self.lower_lip_dy, 4)],
            "delta_z": [0.0, round(self.lower_lip_dz, 4)],
        }
        jd = adm.setdefault("jaw_drop", {})
        jd["range_of_movement"] = {
            "delta_y": [0.0, round(self.jaw_drop_dy, 4)],
            "delta_z": [0.0, round(self.jaw_drop_dz, 4)],
            "pitch_rotation_deg": [0.0, round(self.jaw_pitch_deg, 3)],
        }
        jd["rotation_pivot"] = [round(x, 4) for x in self.jaw_pivot]

        lwp = adm.setdefault("lip_width_phonemes", {})
        lwp.setdefault("u_mouth_spread", {})["corner_delta_x"] = [0.0, round(self.spread_corner_dx, 4)]
        lwp.setdefault("u_mouth_spread", {})["corner_delta_y"] = [0.0, round(self.spread_corner_dy, 4)]
        lwp.setdefault("u_mouth_funnel", {})["corner_delta_x"] = [0.0, round(self.funnel_corner_dx, 4)]
        lwp.setdefault("u_mouth_funnel", {})["lip_center_delta_z"] = [0.0, round(self.funnel_center_dz, 4)]

        return out


VERTEX_SHADER_SRC = """
#version 330 core
layout(location = 0) in vec3 a_pos;
layout(location = 1) in vec3 a_norm;

uniform mat4 u_model;
uniform mat4 u_view;
uniform mat4 u_projection;
uniform float u_time;
uniform float u_idle_breath;

// Eye / blink regions & deltas (independent L/R)
uniform float u_blink_left;
uniform float u_blink_right;
uniform vec4 u_left_eye_box;    // (cx, cy, rx, ry)
uniform vec4 u_right_eye_box;   // (cx, cy, rx, ry)
uniform float u_eye_z_min;
uniform vec4 u_lid_deltas;      // (upper_dy, upper_dz, lower_dy, lower_dz)

// Mouth, jaw & phoneme regions & deltas
uniform float u_mouth_open;
uniform float u_mouth_spread;
uniform float u_mouth_funnel;
uniform float u_smile;
uniform float u_brow_raise;

uniform float u_mouth_seam_y;
uniform float u_mouth_width;
uniform float u_mouth_z_min;
uniform vec4 u_jaw_bounds;      // (y_min, y_max, jaw_width, z_min)
uniform vec4 u_lip_deltas;      // (upper_dy, upper_dz, lower_dy, lower_dz)
uniform vec4 u_jaw_deltas;      // (drop_dy, drop_dz, pitch_deg, unused)
uniform vec3 u_jaw_pivot;
uniform vec4 u_phoneme_deltas;  // (spread_dx, spread_dy, funnel_dx, funnel_dz)

out vec3 v_world_pos;
out vec3 v_world_norm;
out vec3 v_orig_pos;
out vec3 v_def_pos;
out float v_mouth_mask;
out float v_eye_mask;
out float v_cavity_mask;
out float v_seam_dist;

void main() {
    vec3 p = a_pos;
    v_orig_pos = a_pos;

    // --- 0. SUBTLE IDLE RESPIRATORY MICRO-MOTION ---
    if (u_idle_breath > 0.5) {
        float breath = sin(u_time * 1.45);
        p.y += breath * 0.0045;
        p.z += cos(u_time * 0.85) * 0.0020;
    }

    // --- 1. INDEPENDENT LEFT / RIGHT EYELID BLINK ---
    float eye_z_gate = smoothstep(u_eye_z_min - 0.04, u_eye_z_min + 0.08, a_pos.z);

    // Left eye (x < 0 in object space per eve.json)
    vec2 le_d = (a_pos.xy - u_left_eye_box.xy) / max(u_left_eye_box.zw, vec2(0.015));
    float le_r = length(le_d);
    float le_rad = smoothstep(1.25, 0.15, le_r) * smoothstep(0.04, -0.02, a_pos.x);
    float le_up = smoothstep(-0.18, 0.22, le_d.y) * smoothstep(1.25, 0.25, le_d.y);
    float le_lo = smoothstep(-0.18, 0.22, -le_d.y) * smoothstep(1.15, 0.20, -le_d.y);
    float w_le_up = eye_z_gate * le_rad * le_up;
    float w_le_lo = eye_z_gate * le_rad * le_lo;

    // Right eye (x > 0 in object space per eve.json)
    vec2 re_d = (a_pos.xy - u_right_eye_box.xy) / max(u_right_eye_box.zw, vec2(0.015));
    float re_r = length(re_d);
    float re_rad = smoothstep(1.25, 0.15, re_r) * smoothstep(-0.04, 0.02, a_pos.x);
    float re_up = smoothstep(-0.18, 0.22, re_d.y) * smoothstep(1.25, 0.25, re_d.y);
    float re_lo = smoothstep(-0.18, 0.22, -re_d.y) * smoothstep(1.15, 0.20, -re_d.y);
    float w_re_up = eye_z_gate * re_rad * re_up;
    float w_re_lo = eye_z_gate * re_rad * re_lo;

    float w_up_lid = w_le_up * u_blink_left + w_re_up * u_blink_right;
    float w_lo_lid = w_le_lo * u_blink_left + w_re_lo * u_blink_right;

    p.y += w_up_lid * u_lid_deltas.x + w_lo_lid * u_lid_deltas.z;
    p.z += w_up_lid * u_lid_deltas.y + w_lo_lid * u_lid_deltas.w;

    // --- 2. BROW RAISE (above eye regions) ---
    float brow_y = 0.5 * (u_left_eye_box.y + u_right_eye_box.y) + max(u_left_eye_box.w, u_right_eye_box.w) * 1.15;
    float by_d = (a_pos.y - brow_y) / 0.09;
    float bx_d = abs(a_pos.x) / (abs(u_right_eye_box.x) + u_right_eye_box.z * 1.1);
    float brow_w = eye_z_gate * exp(-by_d * by_d * 1.8) * exp(-bx_d * bx_d * 1.1);
    p.y += u_brow_raise * brow_w * 0.036;

    // --- 3. ANATOMICAL JAW HINGE + UNSEALED LIP MOTION ---
    float mouth_z_gate = smoothstep(u_mouth_z_min - 0.08, u_mouth_z_min + 0.08, a_pos.z);
    float jaw_z_gate = smoothstep(u_jaw_bounds.w, u_jaw_bounds.w + 0.14, a_pos.z);

    float dx_m = abs(a_pos.x) / max(u_mouth_width, 0.02);
    float mouth_x_w = exp(-dx_m * dx_m * 1.75);

    // Jaw region mask (below jaw_y_max down to jaw_y_min)
    float dx_j = abs(a_pos.x) / max(u_jaw_bounds.z, 0.05);
    float jaw_x_w = exp(-dx_j * dx_j * 1.45);
    float jaw_top_gate = smoothstep(u_mouth_seam_y + 0.012, u_mouth_seam_y - 0.035, a_pos.y);
    float jaw_bot_gate = smoothstep(u_jaw_bounds.x - 0.06, u_jaw_bounds.x + 0.14, a_pos.y);
    float jaw_w = jaw_z_gate * jaw_x_w * jaw_top_gate * jaw_bot_gate;

    // Pitch rotation around anatomical jaw pivot (negative pitch_deg -> chin swings DOWN & BACK)
    float theta = radians(-u_jaw_deltas.z * u_mouth_open * jaw_w);
    vec3 rel = p - u_jaw_pivot;
    float cs = cos(theta);
    float sn = sin(theta);
    vec3 rot_rel = vec3(rel.x, rel.y * cs - rel.z * sn, rel.y * sn + rel.z * cs);
    p = u_jaw_pivot + rot_rel;

    // Additional soft jaw translation blend (scaled cleanly with pivot rotation)
    p.y += u_mouth_open * jaw_w * (u_jaw_deltas.x * 0.45);
    p.z += u_mouth_open * jaw_w * (u_jaw_deltas.y * 0.45);

    // Lower lip core separation (below u_mouth_seam_y)
    float below_seam = max(0.0, u_mouth_seam_y - a_pos.y);
    float lo_lip_gate = smoothstep(-0.005, 0.015, u_mouth_seam_y - a_pos.y);
    float lo_lip_w = mouth_z_gate * mouth_x_w * lo_lip_gate * exp(-pow(below_seam / 0.10, 2.0) * 1.8);
    p.y += u_mouth_open * lo_lip_w * u_lip_deltas.z;
    p.z += u_mouth_open * lo_lip_w * u_lip_deltas.w;

    // Upper lip lift (anchored firmly below philtrum / nose base)
    float above_seam = max(0.0, a_pos.y - u_mouth_seam_y);
    float up_lip_gate = smoothstep(-0.004, 0.012, a_pos.y - u_mouth_seam_y);
    float up_lip_w = mouth_z_gate * mouth_x_w * up_lip_gate * exp(-pow(above_seam / 0.042, 2.0) * 2.8);
    p.y += u_mouth_open * up_lip_w * u_lip_deltas.x;
    p.z += u_mouth_open * up_lip_w * u_lip_deltas.y;

    // --- 4. PHONEME VISEMES: SPREAD ("EE") / FUNNEL ("OO") / SMILE ---
    float corner_dx = (abs(a_pos.x) - u_mouth_width * 0.68) / max(u_mouth_width * 0.48, 0.02);
    float corner_dy = (a_pos.y - u_mouth_seam_y) / 0.085;
    float corner_w = mouth_z_gate * exp(-(corner_dx * corner_dx * 1.5 + corner_dy * corner_dy * 1.9));

    float lip_center_dy = (a_pos.y - u_mouth_seam_y) / 0.075;
    float lip_center_w = mouth_z_gate * exp(-dx_m * dx_m * 2.4) * exp(-lip_center_dy * lip_center_dy * 2.0);

    float total_spread = clamp(u_mouth_spread + u_smile * 0.85, 0.0, 1.3);
    p.x += sign(a_pos.x) * total_spread * corner_w * u_phoneme_deltas.x;
    p.y += (u_mouth_spread * u_phoneme_deltas.y + u_smile * 0.032) * corner_w;
    p.z -= u_smile * corner_w * 0.014;

    // Funnel ("OO"): pull corners inward + project lip center forward
    p.x += sign(a_pos.x) * u_mouth_funnel * corner_w * u_phoneme_deltas.z;
    p.z += u_mouth_funnel * lip_center_w * u_phoneme_deltas.w;

    // --- 5. INNER MOUTH CAVITY MASK ---
    float open_center_y = u_mouth_seam_y + 0.5 * u_mouth_open * (u_lip_deltas.x + u_lip_deltas.z);
    float cav_half_h = max(0.012, 0.014 + u_mouth_open * (abs(u_lip_deltas.z) + abs(u_jaw_deltas.x) * 0.45) * 0.62);
    float cav_dy = abs(p.y - open_center_y) / cav_half_h;
    float cav_dx = abs(a_pos.x) / max(u_mouth_width * 0.72, 0.02);
    float cav_x = 1.0 - smoothstep(0.55, 1.05, cav_dx);
    float cav_y = 1.0 - smoothstep(0.45, 1.05, cav_dy);
    float cav_z = smoothstep(u_mouth_z_min, u_mouth_z_min + 0.12, a_pos.z);
    v_cavity_mask = cav_x * cav_y * cav_z;

    // Push inner cavity pocket slightly back along -Z as mouth opens
    p.z -= v_cavity_mask * u_mouth_open * 0.045;

    v_mouth_mask = clamp(lo_lip_w + up_lip_w * 0.7 + jaw_w * 0.45, 0.0, 1.0);
    v_eye_mask = clamp(w_le_up + w_re_up + (w_le_lo + w_re_lo) * 0.5, 0.0, 1.0);
    v_seam_dist = abs(a_pos.y - u_mouth_seam_y);
    v_def_pos = p;

    vec4 world = u_model * vec4(p, 1.0);
    v_world_pos = world.xyz;
    v_world_norm = normalize(mat3(u_model) * a_norm);

    gl_Position = u_projection * u_view * world;
}
"""

FRAGMENT_SHADER_SRC = """
#version 330 core
in vec3 v_world_pos;
in vec3 v_world_norm;
in vec3 v_orig_pos;
in vec3 v_def_pos;
in float v_mouth_mask;
in float v_eye_mask;
in float v_cavity_mask;
in float v_seam_dist;

uniform vec3 u_cam_pos;
uniform float u_pass_wire;
uniform vec4 u_core_color;
uniform vec4 u_glow_color;
uniform float u_mouth_open;
uniform float u_cavity_darkness;
uniform float u_fresnel_power;
uniform float u_glow_boost;
uniform float u_debug_masks;

out vec4 fragColor;

void main() {
    vec3 N = normalize(v_world_norm);
    vec3 V = normalize(u_cam_pos - v_world_pos);
    float ndotv = abs(dot(N, V));
    float fresnel = pow(1.0 - clamp(ndotv, 0.0, 1.0), u_fresnel_power);

    // Yellow laser line along exact lip parting seam when Mask Heatmap (D) is active
    if (u_debug_masks > 0.5 && v_seam_dist < 0.0045 && v_orig_pos.z > 0.30 && abs(v_orig_pos.x) < 0.28) {
        fragColor = vec4(1.0, 0.95, 0.1, 1.0);
        return;
    }

    // Oral cavity darkens dynamically as mouth opens to keep interior shadow-occluded
    float cavity_atten = 1.0 - v_cavity_mask * u_cavity_darkness * clamp(u_mouth_open * 1.85, 0.0, 1.0);

    if (u_pass_wire < 0.5) {
        vec3 core = u_core_color.rgb * cavity_atten;
        if (u_debug_masks > 0.5) {
            core += vec3(0.45 * v_mouth_mask, 0.45 * v_eye_mask, 0.0);
        }
        fragColor = vec4(core, u_core_color.a);
        return;
    }

    vec3 base_col = u_glow_color.rgb;
    vec3 hot_white = mix(base_col, vec3(0.92, 0.98, 1.0), 0.78);

    float eff_fresnel = fresnel * cavity_atten;
    vec3 wire_col = mix(base_col, hot_white, eff_fresnel * 0.72);
    float alpha = clamp((0.36 + eff_fresnel * 0.64) * u_glow_color.a * cavity_atten, 0.03, 1.0);

    if (u_debug_masks > 0.5) {
        wire_col = mix(wire_col, vec3(1.0, 0.15, 0.35), v_mouth_mask * 0.85);
        wire_col = mix(wire_col, vec3(0.20, 1.0, 0.35), v_eye_mask * 0.90);
        alpha = max(alpha, max(v_mouth_mask, v_eye_mask) * 0.9);
    }

    fragColor = vec4(wire_col * (u_glow_boost + eff_fresnel * 1.15), alpha);
}
"""


def load_obj_quad_mesh(path: str):
    """Loads Wavefront OBJ, normalizes to [-1.0, +1.0], computes smooth normals & pure quad edges."""
    verts = []
    tris = []
    edge_set = set()
    quad_count = 0
    tri_count = 0
    ngon_count = 0

    with open(path, "r", errors="ignore") as f:
        for line in f:
            if line.startswith("v "):
                parts = line.split()
                if len(parts) >= 4:
                    verts.append((float(parts[1]), float(parts[2]), float(parts[3])))
            elif line.startswith("f "):
                tokens = line.split()[1:]
                n = len(tokens)
                if n < 3:
                    continue
                if n == 4:
                    quad_count += 1
                elif n == 3:
                    tri_count += 1
                else:
                    ngon_count += 1

                v_count = len(verts)
                idxs = []
                for tok in tokens:
                    raw = int(tok.split("/")[0])
                    idxs.append(v_count + raw if raw < 0 else raw - 1)

                for k in range(n):
                    a, b = idxs[k], idxs[(k + 1) % n]
                    edge_set.add((a, b) if a < b else (b, a))

                for k in range(1, n - 1):
                    tris.append((idxs[0], idxs[k], idxs[k + 1]))

    v = np.asarray(verts, dtype=np.float32)
    t = np.asarray(tris, dtype=np.uint32)
    e = np.asarray(sorted(edge_set), dtype=np.uint32).reshape(-1)

    vmin, vmax = v.min(axis=0), v.max(axis=0)
    center = (vmin + vmax) * 0.5
    span = float(np.max(vmax - vmin)) or 1.0
    # Normalize to [-1.0, +1.0] to match eve.json vertex_spatial_bounding_boxes
    v_norm = (v - center) * (2.0 / span)

    normals = np.zeros_like(v_norm, dtype=np.float32)
    v0 = v_norm[t[:, 0]]
    v1 = v_norm[t[:, 1]]
    v2 = v_norm[t[:, 2]]
    fn = np.cross(v1 - v0, v2 - v0)
    np.add.at(normals, t[:, 0], fn)
    np.add.at(normals, t[:, 1], fn)
    np.add.at(normals, t[:, 2], fn)
    nlen = np.linalg.norm(normals, axis=1, keepdims=True)
    normals = np.divide(normals, np.maximum(nlen, 1e-8))

    interleaved = np.hstack([v_norm, normals]).astype(np.float32)

    print(
        f"[MESH] Loaded {os.path.basename(path)} | "
        f"Verts={len(v):,} | Quads={quad_count:,} | Tris={tri_count:,} | Ngons={ngon_count:,} | "
        f"BoundaryEdges={len(e)//2:,}"
    )
    print(f"[MESH] Raw bounds : min={vmin.round(3)} max={vmax.round(3)}")
    print(f"[MESH] Norm bounds: min={v_norm.min(0).round(3)} max={v_norm.max(0).round(3)}")
    return interleaved, t.reshape(-1), e


def mat4_perspective(fov_deg: float, aspect: float, near: float, far: float) -> np.ndarray:
    f = 1.0 / math.tan(math.radians(fov_deg) * 0.5)
    m = np.zeros((4, 4), dtype=np.float32)
    m[0, 0] = f / max(aspect, 1e-4)
    m[1, 1] = f
    m[2, 2] = (far + near) / (near - far)
    m[2, 3] = (2.0 * far * near) / (near - far)
    m[3, 2] = -1.0
    return m


def mat4_translate(x: float, y: float, z: float) -> np.ndarray:
    m = np.eye(4, dtype=np.float32)
    m[0, 3], m[1, 3], m[2, 3] = x, y, z
    return m


def mat4_rot_y(deg: float) -> np.ndarray:
    c, s = math.cos(math.radians(deg)), math.sin(math.radians(deg))
    return np.array(
        [[c, 0, s, 0], [0, 1, 0, 0], [-s, 0, c, 0], [0, 0, 0, 1]], dtype=np.float32
    )


def mat4_rot_x(deg: float) -> np.ndarray:
    c, s = math.cos(math.radians(deg)), math.sin(math.radians(deg))
    return np.array(
        [[1, 0, 0, 0], [0, c, -s, 0], [0, s, c, 0], [0, 0, 0, 1]], dtype=np.float32
    )


def cubic_ease_in_out(t: float) -> float:
    t = max(0.0, min(1.0, t))
    return 4.0 * t * t * t if t < 0.5 else 1.0 - pow(-2.0 * t + 2.0, 3.0) / 2.0


class WireframeAvatarWidget(QOpenGLWidget):
    audioStatusChanged = pyqtSignal(str)
    configStatusChanged = pyqtSignal(str)

    def __init__(self, obj_path: str, config: AvatarRenderConfig | None = None, parent=None):
        super().__init__(parent)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.obj_path = obj_path
        self.cfg = config or AvatarRenderConfig()
        self.interleaved, self.tri_indices, self.edge_indices = load_obj_quad_mesh(obj_path)

        # Camera state
        self.yaw = 0.0
        self.pitch = 0.0
        self.zoom = 2.95
        self.auto_rotate = False
        self._last_pos = None

        # Live expression drivers
        self.mouth_open = 0.0
        self.mouth_spread = 0.0
        self.mouth_funnel = 0.0
        self.blink_left = 0.0
        self.blink_right = 0.0

        self.manual_mouth = 0.0
        self.manual_spread = 0.0
        self.manual_funnel = 0.0
        self.manual_blink_left = 0.0
        self.manual_blink_right = 0.0
        self.smile = 0.0
        self.brow_raise = 0.0

        self.test_speech = False
        self.auto_blink = True
        self.auto_phonemes = True
        self.idle_breath = True
        self.debug_masks = False

        self._t0 = time.monotonic()
        self._next_blink_t = self._t0 + 2.6
        self._blink_l_start = -1.0
        self._blink_r_start = -1.0

        # Audio playback & 60 Hz RMS + spectral phoneme envelopes
        self._env_fps = 60.0
        self._active_open_env = np.zeros(0, dtype=np.float32)
        self._active_spread_env = np.zeros(0, dtype=np.float32)
        self._active_funnel_env = np.zeros(0, dtype=np.float32)
        self._speech_start_time = 0.0
        self._audio_lock = threading.Lock()
        self._audio_proc = None

        # GL handles
        self.prog = 0
        self.vao = 0
        self.vbo = 0
        self.ebo_tris = 0
        self.ebo_edges = 0
        self._max_line_width = 1.0

        self.timer = QTimer(self)
        self.timer.timeout.connect(self._tick)
        self.timer.start(16)

    # --- Audio Playback & Spectral Lip-Sync ---
    def _get_audio_env(self) -> dict:
        env = os.environ.copy()
        if os.getuid() == 0 and not env.get("PULSE_SERVER"):
            if os.path.isdir("/run/user"):
                for uid_dir in sorted(os.listdir("/run/user")):
                    if uid_dir == "0":
                        continue
                    runtime_dir = f"/run/user/{uid_dir}"
                    pulse_sock = f"{runtime_dir}/pulse/native"
                    if os.path.exists(pulse_sock):
                        env["XDG_RUNTIME_DIR"] = runtime_dir
                        env["PULSE_SERVER"] = f"unix:{pulse_sock}"
                        break
        return env

    def stop_audio(self):
        with self._audio_lock:
            if self._audio_proc and self._audio_proc.poll() is None:
                try:
                    self._audio_proc.terminate()
                    self._audio_proc.wait(timeout=0.25)
                except Exception:
                    pass
            self._audio_proc = None
        self._active_open_env = np.zeros(0, dtype=np.float32)
        self._active_spread_env = np.zeros(0, dtype=np.float32)
        self._active_funnel_env = np.zeros(0, dtype=np.float32)
        self.audioStatusChanged.emit("Stopped")

    def _parse_pcm_and_envelopes(self, data: bytes, sample_rate: int):
        channels = 1
        sampwidth = 2
        audio_fmt = 1
        raw_pcm = data

        if len(data) >= 44 and data[:4] == b"RIFF" and data[8:12] == b"WAVE":
            pos = 12
            while pos + 8 <= len(data):
                chunk_id = data[pos : pos + 4]
                chunk_sz = struct.unpack("<I", data[pos + 4 : pos + 8])[0]
                chunk_data = data[pos + 8 : pos + 8 + chunk_sz]
                if chunk_id == b"fmt " and len(chunk_data) >= 16:
                    audio_fmt, channels, sample_rate, _, _, bits_per_sample = struct.unpack(
                        "<HHIIHH", chunk_data[:16]
                    )
                    if audio_fmt == 0xFFFE and len(chunk_data) >= 26:
                        audio_fmt = struct.unpack("<H", chunk_data[24:26])[0]
                    sampwidth = max(1, bits_per_sample // 8)
                elif chunk_id == b"data":
                    raw_pcm = chunk_data
                    break
                pos += 8 + chunk_sz + (chunk_sz & 1)

        frame_bytes = sampwidth * channels
        if frame_bytes > 1 and (len(raw_pcm) % frame_bytes) != 0:
            raw_pcm = raw_pcm[: -(len(raw_pcm) % frame_bytes)]

        if audio_fmt == 3 and sampwidth == 4:
            samples = np.nan_to_num(np.frombuffer(raw_pcm, dtype=np.float32), nan=0.0)
        elif sampwidth == 2:
            samples = np.frombuffer(raw_pcm, dtype=np.int16).astype(np.float32) / 32768.0
        elif sampwidth == 4:
            s_f32 = np.frombuffer(raw_pcm, dtype=np.float32)
            if len(s_f32) > 0 and np.nanmax(np.abs(s_f32)) <= 2.0:
                samples = np.nan_to_num(s_f32, nan=0.0)
            else:
                samples = np.frombuffer(raw_pcm, dtype=np.int32).astype(np.float32) / 2147483648.0
        elif sampwidth == 3:
            b = np.frombuffer(raw_pcm, dtype=np.uint8).reshape(-1, 3)
            i32 = (
                b[:, 0].astype(np.int32)
                | (b[:, 1].astype(np.int32) << 8)
                | (b[:, 2].astype(np.int32) << 16)
            )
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
        frames = padded.reshape(n_frames, step)

        rms = np.sqrt(np.mean(frames ** 2, axis=1))
        peak = max(float(np.percentile(rms, 96)) if len(rms) > 0 else 1.0, 0.02)
        raw_open = np.clip((rms - self.cfg.noise_gate) / peak, 0.0, 1.0) ** self.cfg.env_exponent

        # Lightweight spectral formant heuristic for EE (spread) vs OO (funnel)
        win = np.hanning(step).astype(np.float32)
        spec = np.abs(np.fft.rfft(frames * win, axis=1))
        freqs = np.fft.rfftfreq(step, d=1.0 / sample_rate)
        low_mask = (freqs >= 180.0) & (freqs < 750.0)
        high_mask = (freqs >= 1600.0) & (freqs <= 4200.0)
        low_e = spec[:, low_mask].mean(axis=1) if np.any(low_mask) else np.zeros(n_frames)
        high_e = spec[:, high_mask].mean(axis=1) if np.any(high_mask) else np.zeros(n_frames)
        denom = low_e + high_e + 1e-6

        raw_spread = np.clip((high_e / denom - 0.25) * 2.2, 0.0, 1.0) * raw_open
        raw_funnel = np.clip((low_e / denom - 0.55) * 2.2, 0.0, 1.0) * raw_open

        def _smooth(arr, atk=0.68, rel=0.40):
            out = np.zeros_like(arr, dtype=np.float32)
            v = 0.0
            for i, tgt in enumerate(arr):
                a = atk if tgt > v else rel
                v += a * (float(tgt) - v)
                out[i] = v
            return out

        return pcm_s16le, sample_rate, _smooth(raw_open), _smooth(raw_spread, 0.5, 0.3), _smooth(raw_funnel, 0.5, 0.3)

    def play_audio_bytes(self, data: bytes, sample_rate: int = 24000):
        if not data:
            self.audioStatusChanged.emit("Empty audio buffer")
            return
        try:
            pcm_s16le, sr, open_env, spread_env, funnel_env = self._parse_pcm_and_envelopes(data, sample_rate)
        except Exception as e:
            msg = f"Parse error: {e}"
            print(f"[AUDIO] {msg}", file=sys.stderr)
            self.audioStatusChanged.emit(msg)
            return

        dur_s = len(open_env) / self._env_fps
        self.audioStatusChanged.emit(f"Playing ({sr} Hz, {dur_s:.1f}s)")

        def _worker():
            audio_env = self._get_audio_env()
            with self._audio_lock:
                if self._audio_proc and self._audio_proc.poll() is None:
                    try:
                        self._audio_proc.terminate()
                        self._audio_proc.wait(timeout=0.2)
                    except Exception:
                        pass

                if shutil.which("paplay"):
                    cmd = [
                        "paplay", "--raw", f"--rate={sr}",
                        "--format=s16le", "--channels=1", "--latency-msec=25",
                    ]
                elif shutil.which("pw-play"):
                    cmd = ["pw-play", "-", f"--rate={sr}", "--format=s16", "--channels=1"]
                else:
                    cmd = ["aplay", "-q", "-t", "raw", "-f", "S16_LE", "-c", "1", "-r", str(sr)]

                try:
                    proc = subprocess.Popen(
                        cmd,
                        stdin=subprocess.PIPE,
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.PIPE,
                        env=audio_env,
                    )
                    self._audio_proc = proc
                    self._speech_start_time = time.monotonic()
                    self._active_open_env = open_env
                    self._active_spread_env = spread_env
                    self._active_funnel_env = funnel_env
                except Exception as e:
                    print(f"[AUDIO SPAWN ERROR] {e}", file=sys.stderr)
                    self.audioStatusChanged.emit(f"Spawn error: {e}")
                    return

            try:
                if proc.stdin:
                    mv = memoryview(pcm_s16le)
                    for offset in range(0, len(mv), 8192):
                        if proc.poll() is not None:
                            break
                        proc.stdin.write(mv[offset : offset + 8192])
                        proc.stdin.flush()
                    proc.stdin.close()
                _, err_bytes = proc.communicate()
                if proc.returncode not in (0, None, -15) and err_bytes:
                    err_txt = err_bytes.decode(errors="ignore").strip()
                    print(f"[AUDIO ERR] ({cmd[0]}): {err_txt}", file=sys.stderr)
                    self.audioStatusChanged.emit(f"Player error: {err_txt[:48]}")
                else:
                    self.audioStatusChanged.emit("Idle")
            except (BrokenPipeError, ValueError):
                pass
            except Exception as e:
                print(f"[AUDIO STREAM ERROR] {e}", file=sys.stderr)

        threading.Thread(target=_worker, daemon=True).start()

    def play_wav(self, wav_path: str):
        if not wav_path or not os.path.isfile(wav_path):
            msg = f"WAV not found: {wav_path}"
            print(f"[AUDIO] {msg}", file=sys.stderr)
            self.audioStatusChanged.emit(msg)
            return
        with open(wav_path, "rb") as f:
            wav_bytes = f.read()
        print(f"[AUDIO] Playing {os.path.basename(wav_path)} ({len(wav_bytes):,} bytes)", flush=True)
        self.play_audio_bytes(wav_bytes)

    # --- Blink Timing Curve (from JSON: close / hold / open ms) ---
    def _eval_blink_curve(self, start_t: float, now: float) -> tuple[float, bool]:
        if start_t < 0.0:
            return 0.0, False
        dt_ms = (now - start_t) * 1000.0
        c_ms = max(10.0, self.cfg.blink_close_ms)
        h_ms = max(0.0, self.cfg.blink_hold_ms)
        o_ms = max(10.0, self.cfg.blink_open_ms)
        if dt_ms < c_ms:
            return cubic_ease_in_out(dt_ms / c_ms), True
        if dt_ms < c_ms + h_ms:
            return 1.0, True
        if dt_ms < c_ms + h_ms + o_ms:
            return 1.0 - cubic_ease_in_out((dt_ms - c_ms - h_ms) / o_ms), True
        return 0.0, False

    def trigger_blink(self, left: bool = True, right: bool = True):
        now = time.monotonic()
        if left:
            self._blink_l_start = now
        if right:
            self._blink_r_start = now

    # --- OpenGL Lifecycle ---
    def _compile_program(self) -> int:
        def _mk(stype, src):
            s = glCreateShader(stype)
            glShaderSource(s, src)
            glCompileShader(s)
            if not glGetShaderiv(s, GL_COMPILE_STATUS):
                raise RuntimeError(glGetShaderInfoLog(s).decode())
            return s

        vs = _mk(GL_VERTEX_SHADER, VERTEX_SHADER_SRC)
        fs = _mk(GL_FRAGMENT_SHADER, FRAGMENT_SHADER_SRC)
        prog = glCreateProgram()
        glAttachShader(prog, vs)
        glAttachShader(prog, fs)
        glLinkProgram(prog)
        if not glGetProgramiv(prog, GL_LINK_STATUS):
            raise RuntimeError(glGetProgramInfoLog(prog).decode())
        glDeleteShader(vs)
        glDeleteShader(fs)
        return prog

    def initializeGL(self):
        glClearColor(0.010, 0.015, 0.032, 1.0)
        glEnable(GL_DEPTH_TEST)

        try:
            lw_range = glGetFloatv(GL_ALIASED_LINE_WIDTH_RANGE)
            self._max_line_width = float(lw_range[1]) if len(lw_range) >= 2 else 1.0
        except Exception:
            self._max_line_width = 1.0
        print(f"[GL] Core Profile 3.3 ready | max_aliased_line_width={self._max_line_width:.2f}")

        self.prog = self._compile_program()
        self.vao = glGenVertexArrays(1)
        glBindVertexArray(self.vao)

        self.vbo = glGenBuffers(1)
        glBindBuffer(GL_ARRAY_BUFFER, self.vbo)
        glBufferData(GL_ARRAY_BUFFER, self.interleaved.nbytes, self.interleaved, GL_STATIC_DRAW)

        stride = 6 * 4
        glEnableVertexAttribArray(0)
        glVertexAttribPointer(0, 3, GL_FLOAT, GL_FALSE, stride, ctypes.c_void_p(0))
        glEnableVertexAttribArray(1)
        glVertexAttribPointer(1, 3, GL_FLOAT, GL_FALSE, stride, ctypes.c_void_p(12))

        self.ebo_tris = glGenBuffers(1)
        glBindBuffer(GL_ELEMENT_ARRAY_BUFFER, self.ebo_tris)
        glBufferData(GL_ELEMENT_ARRAY_BUFFER, self.tri_indices.nbytes, self.tri_indices, GL_STATIC_DRAW)

        self.ebo_edges = glGenBuffers(1)
        glBindBuffer(GL_ELEMENT_ARRAY_BUFFER, self.ebo_edges)
        glBufferData(GL_ELEMENT_ARRAY_BUFFER, self.edge_indices.nbytes, self.edge_indices, GL_STATIC_DRAW)

        glBindVertexArray(0)

    def resizeGL(self, w: int, h: int):
        glViewport(0, 0, max(1, w), max(1, h))

    def _tick(self):
        now = time.monotonic()

        if self.auto_rotate and self._last_pos is None:
            self.yaw = (self.yaw + 0.35) % 360.0

        # 1. Mouth & Phoneme targets
        tgt_open = self.manual_mouth
        tgt_spread = self.manual_spread
        tgt_funnel = self.manual_funnel

        env = self._active_open_env
        if len(env) > 0:
            idx = int((now - self._speech_start_time) * self._env_fps)
            if 0 <= idx < len(env):
                tgt_open = max(tgt_open, float(env[idx]))
                if self.auto_phonemes:
                    tgt_spread = max(tgt_spread, float(self._active_spread_env[idx]))
                    tgt_funnel = max(tgt_funnel, float(self._active_funnel_env[idx]))
            else:
                self._active_open_env = np.zeros(0, dtype=np.float32)
        elif self.test_speech:
            t = now - self._t0
            osc = 0.50 + 0.35 * math.sin(t * 7.5) + 0.15 * math.sin(t * 17.3)
            tgt_open = max(tgt_open, max(0.0, min(1.0, osc)))
            if self.auto_phonemes:
                tgt_spread = max(tgt_spread, max(0.0, math.sin(t * 3.1)) * 0.65)
                tgt_funnel = max(tgt_funnel, max(0.0, -math.sin(t * 3.1)) * 0.65)

        a_m = 0.48 if tgt_open > self.mouth_open else 0.28
        self.mouth_open += (tgt_open - self.mouth_open) * a_m
        self.mouth_spread += (tgt_spread - self.mouth_spread) * 0.32
        self.mouth_funnel += (tgt_funnel - self.mouth_funnel) * 0.32

        # 2. Procedural + manual independent L/R blinks
        if self.auto_blink and self._blink_l_start < 0.0 and self._blink_r_start < 0.0 and now >= self._next_blink_t:
            self._blink_l_start = now
            self._blink_r_start = now

        bl_val, bl_active = self._eval_blink_curve(self._blink_l_start, now)
        br_val, br_active = self._eval_blink_curve(self._blink_r_start, now)

        if self._blink_l_start >= 0.0 and not bl_active:
            self._blink_l_start = -1.0
            self._next_blink_t = now + float(np.random.uniform(2.6, 5.4))
        if self._blink_r_start >= 0.0 and not br_active:
            self._blink_r_start = -1.0
            self._next_blink_t = now + float(np.random.uniform(2.6, 5.4))

        self.blink_left = max(self.manual_blink_left, bl_val)
        self.blink_right = max(self.manual_blink_right, br_val)

        self.update()

    def paintGL(self):
        glDepthMask(GL_TRUE)
        glClear(GL_COLOR_BUFFER_BIT | GL_DEPTH_BUFFER_BIT)
        glUseProgram(self.prog)

        w, h = max(1, self.width()), max(1, self.height())
        model = np.ascontiguousarray(mat4_rot_x(self.pitch) @ mat4_rot_y(self.yaw), dtype=np.float32)
        view = np.ascontiguousarray(mat4_translate(0.0, 0.0, -self.zoom), dtype=np.float32)
        proj = np.ascontiguousarray(mat4_perspective(38.0, w / h, 0.1, 50.0), dtype=np.float32)

        def u1f(name, val):
            loc = glGetUniformLocation(self.prog, name)
            if loc >= 0:
                glUniform1f(loc, float(val))

        def u3f(name, x, y, z):
            loc = glGetUniformLocation(self.prog, name)
            if loc >= 0:
                glUniform3f(loc, float(x), float(y), float(z))

        def u4f(name, x, y, z, wv):
            loc = glGetUniformLocation(self.prog, name)
            if loc >= 0:
                glUniform4f(loc, float(x), float(y), float(z), float(wv))

        glUniformMatrix4fv(glGetUniformLocation(self.prog, "u_model"), 1, GL_TRUE, model)
        glUniformMatrix4fv(glGetUniformLocation(self.prog, "u_view"), 1, GL_TRUE, view)
        glUniformMatrix4fv(glGetUniformLocation(self.prog, "u_projection"), 1, GL_TRUE, proj)
        u3f("u_cam_pos", 0.0, 0.0, self.zoom)
        u1f("u_time", time.monotonic() - self._t0)
        u1f("u_idle_breath", 1.0 if self.idle_breath else 0.0)

        c = self.cfg
        u1f("u_blink_left", self.blink_left)
        u1f("u_blink_right", self.blink_right)
        u4f("u_left_eye_box", c.left_eye_x, c.left_eye_y, c.left_eye_rx, c.left_eye_ry)
        u4f("u_right_eye_box", c.right_eye_x, c.right_eye_y, c.right_eye_rx, c.right_eye_ry)
        u1f("u_eye_z_min", c.eye_z_min)
        u4f("u_lid_deltas", c.upper_lid_dy, c.upper_lid_dz, c.lower_lid_dy, c.lower_lid_dz)

        u1f("u_mouth_open", self.mouth_open)
        u1f("u_mouth_spread", self.mouth_spread)
        u1f("u_mouth_funnel", self.mouth_funnel)
        u1f("u_smile", self.smile)
        u1f("u_brow_raise", self.brow_raise)

        u1f("u_mouth_seam_y", c.mouth_seam_y)
        u1f("u_mouth_width", c.mouth_width)
        u1f("u_mouth_z_min", c.mouth_z_min)
        u4f("u_jaw_bounds", c.jaw_y_min, c.jaw_y_max, c.jaw_width, c.jaw_z_min)
        u4f("u_lip_deltas", c.upper_lip_dy, c.upper_lip_dz, c.lower_lip_dy, c.lower_lip_dz)
        u4f("u_jaw_deltas", c.jaw_drop_dy, c.jaw_drop_dz, c.jaw_pitch_deg, 0.0)
        u3f("u_jaw_pivot", c.jaw_pivot[0], c.jaw_pivot[1], c.jaw_pivot[2])
        u4f("u_phoneme_deltas", c.spread_corner_dx, c.spread_corner_dy, c.funnel_corner_dx, c.funnel_center_dz)

        u4f("u_core_color", *c.core_color)
        u4f("u_glow_color", *c.wire_color)
        u1f("u_cavity_darkness", c.cavity_darkness)
        u1f("u_fresnel_power", c.fresnel_power)
        u1f("u_glow_boost", c.glow_boost)
        u1f("u_debug_masks", 1.0 if self.debug_masks else 0.0)

        glBindVertexArray(self.vao)

        # PASS 1: Solid dark occlusion core
        u1f("u_pass_wire", 0.0)
        glDisable(GL_BLEND)
        glDepthFunc(GL_LESS)
        glDepthMask(GL_TRUE)
        glEnable(GL_POLYGON_OFFSET_FILL)
        glPolygonOffset(c.polygon_offset_factor, c.polygon_offset_units)
        glBindBuffer(GL_ELEMENT_ARRAY_BUFFER, self.ebo_tris)
        glDrawElements(GL_TRIANGLES, len(self.tri_indices), GL_UNSIGNED_INT, ctypes.c_void_p(0))

        # PASS 2: Pure quad boundary glowing wireframe
        u1f("u_pass_wire", 1.0)
        glDisable(GL_POLYGON_OFFSET_FILL)
        glDepthFunc(GL_LEQUAL if c.wire_depth_func.upper() == "GL_LEQUAL" else GL_LESS)
        glLineWidth(1.0)
        glEnable(GL_BLEND)
        glBlendFunc(GL_SRC_ALPHA, GL_ONE)
        glDepthMask(GL_FALSE)
        glBindBuffer(GL_ELEMENT_ARRAY_BUFFER, self.ebo_edges)
        glDrawElements(GL_LINES, len(self.edge_indices), GL_UNSIGNED_INT, ctypes.c_void_p(0))

        glDepthMask(GL_TRUE)
        glDepthFunc(GL_LESS)
        glDisable(GL_BLEND)
        glBindVertexArray(0)

    # --- Mouse Controls ---
    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.RightButton:
            self.auto_rotate = not self.auto_rotate
            return
        self._last_pos = event.position()

    def mouseMoveEvent(self, event):
        if self._last_pos is not None:
            dx = event.position().x() - self._last_pos.x()
            dy = event.position().y() - self._last_pos.y()
            self.yaw += dx * 0.45
            self.pitch = max(-60.0, min(60.0, self.pitch + dy * 0.45))
            self._last_pos = event.position()

    def mouseReleaseEvent(self, event):
        self._last_pos = None

    def wheelEvent(self, event):
        delta = event.angleDelta().y() / 120.0
        self.zoom = max(1.0, min(6.5, self.zoom - delta * 0.18))

    def reset_camera(self):
        self.yaw, self.pitch, self.zoom = 0.0, 0.0, 2.95


class FloatSliderRow(QWidget):
    def __init__(
        self,
        label: str,
        min_v: float,
        max_v: float,
        init_v: float,
        decimals: int = 3,
        on_change=None,
        parent=None,
    ):
        super().__init__(parent)
        self.min_v = min_v
        self.max_v = max_v
        self.decimals = decimals
        self.steps = 400
        self._on_change = on_change

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 2, 0, 2)
        lay.setSpacing(2)

        top = QHBoxLayout()
        top.setContentsMargins(0, 0, 0, 0)
        self.lbl_name = QLabel(label)
        self.lbl_val = QLabel(f"{init_v:.{decimals}f}")
        self.lbl_val.setAlignment(Qt.AlignmentFlag.AlignRight)
        top.addWidget(self.lbl_name)
        top.addWidget(self.lbl_val)

        self.slider = QSlider(Qt.Orientation.Horizontal)
        self.slider.setRange(0, self.steps)
        self.set_float_value(init_v, silent=True)
        self.slider.valueChanged.connect(self._handle_change)

        lay.addLayout(top)
        lay.addWidget(self.slider)

    def _to_float(self, raw: int) -> float:
        return self.min_v + (raw / self.steps) * (self.max_v - self.min_v)

    def set_float_value(self, val: float, silent: bool = False):
        clamped = max(self.min_v, min(self.max_v, val))
        raw = int(round((clamped - self.min_v) / max(self.max_v - self.min_v, 1e-6) * self.steps))
        if silent:
            self.slider.blockSignals(True)
        self.slider.setValue(raw)
        self.lbl_val.setText(f"{clamped:.{self.decimals}f}")
        if silent:
            self.slider.blockSignals(False)

    def _handle_change(self, raw: int):
        v = self._to_float(raw)
        self.lbl_val.setText(f"{v:.{self.decimals}f}")
        if self._on_change:
            self._on_change(v)


class AvatarStudioWindow(QMainWindow):
    def __init__(
        self,
        obj_path: str,
        json_path: str = "",
        wav_path: str = "",
        config: AvatarRenderConfig | None = None,
    ):
        super().__init__()
        self.json_path = json_path
        self.setWindowTitle(f"DeloresOS Avatar Studio — {os.path.basename(obj_path)}")
        self.resize(1420, 940)
        self._cfg_sliders: dict[str, tuple[FloatSliderRow, callable]] = {}
        self._expr_sliders: dict[str, FloatSliderRow] = {}

        self.setStyleSheet("""
            QMainWindow, QWidget {
                background-color: #060d1c;
                color: #cceeff;
                font-family: Monospace;
                font-size: 12px;
            }
            QFrame#ControlPanel {
                background-color: #091428;
                border-left: 1px solid #17466e;
            }
            QLabel#SectionHeader {
                color: #00e5ff;
                font-weight: bold;
                font-size: 12px;
                padding-top: 8px;
                padding-bottom: 3px;
                border-bottom: 1px solid #163b5c;
            }
            QLineEdit {
                background-color: #040a16;
                color: #bfefff;
                border: 1px solid #1b507a;
                border-radius: 4px;
                padding: 4px 6px;
            }
            QPushButton {
                background-color: #0d2b47;
                color: #e0f7ff;
                border: 1px solid #2274a5;
                border-radius: 4px;
                padding: 5px 8px;
                font-weight: bold;
            }
            QPushButton:hover {
                background-color: #14436b;
                border-color: #00e5ff;
            }
            QPushButton#AccentBtn {
                background-color: #006d87;
                border-color: #00e5ff;
                color: #ffffff;
            }
            QPushButton#AccentBtn:hover {
                background-color: #008eb0;
            }
            QCheckBox {
                spacing: 6px;
                padding: 2px 0;
            }
            QSlider::groove:horizontal {
                height: 4px;
                background: #0e2a45;
                border-radius: 2px;
            }
            QSlider::sub-page:horizontal {
                background: #00d0ff;
                border-radius: 2px;
            }
            QSlider::handle:horizontal {
                background: #a8f0ff;
                border: 1px solid #ffffff;
                width: 12px;
                margin: -4px 0;
                border-radius: 6px;
            }
            QProgressBar {
                background-color: #040a16;
                border: 1px solid #1a4b73;
                border-radius: 3px;
                height: 10px;
            }
            QProgressBar::chunk {
                background-color: #00ffaa;
            }
        """)

        root = QWidget(self)
        self.setCentralWidget(root)
        main_lay = QHBoxLayout(root)
        main_lay.setContentsMargins(0, 0, 0, 0)
        main_lay.setSpacing(0)

        self.viewport = WireframeAvatarWidget(obj_path, config=config, parent=self)
        main_lay.addWidget(self.viewport, stretch=1)

        panel_frame = QFrame(self)
        panel_frame.setObjectName("ControlPanel")
        panel_frame.setFixedWidth(380)
        panel_outer = QVBoxLayout(panel_frame)
        panel_outer.setContentsMargins(0, 0, 0, 0)

        scroll = QScrollArea(panel_frame)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)

        content = QWidget()
        self.ctrl_lay = QVBoxLayout(content)
        self.ctrl_lay.setContentsMargins(12, 10, 12, 14)
        self.ctrl_lay.setSpacing(6)

        # --- SECTION 1: RENDER INSTRUCTIONS JSON ---
        self._add_section("RENDER INSTRUCTIONS (JSON)")
        json_row = QHBoxLayout()
        self.json_input = QLineEdit(json_path)
        self.json_input.setPlaceholderText("/path/to/eve.json")
        btn_json_browse = QPushButton("Load")
        btn_json_browse.clicked.connect(self._browse_json)
        json_row.addWidget(self.json_input, stretch=1)
        json_row.addWidget(btn_json_browse)
        self.ctrl_lay.addLayout(json_row)

        json_act = QHBoxLayout()
        btn_reload = QPushButton("Reload JSON")
        btn_reload.clicked.connect(self._reload_json)
        btn_save = QPushButton("Save JSON (S)")
        btn_save.setObjectName("AccentBtn")
        btn_save.clicked.connect(self._save_json)
        json_act.addWidget(btn_reload)
        json_act.addWidget(btn_save)
        self.ctrl_lay.addLayout(json_act)

        self.lbl_cfg_status = QLabel(
            f"Config: {os.path.basename(json_path)}" if json_path else "Config: Built-in Eve Defaults"
        )
        self.lbl_cfg_status.setStyleSheet("color: #79d2e6; font-size: 11px;")
        self.ctrl_lay.addWidget(self.lbl_cfg_status)

        # --- SECTION 2: WAV AUDIO & LIP-SYNC ---
        self._add_section("AUDIO & LIP-SYNC")
        wav_row = QHBoxLayout()
        self.wav_input = QLineEdit(wav_path)
        self.wav_input.setPlaceholderText("/path/to/voice.wav")
        btn_wav_browse = QPushButton("Browse")
        btn_wav_browse.clicked.connect(self._browse_wav)
        wav_row.addWidget(self.wav_input, stretch=1)
        wav_row.addWidget(btn_wav_browse)
        self.ctrl_lay.addLayout(wav_row)

        play_row = QHBoxLayout()
        btn_play = QPushButton("Play / Replay (R)")
        btn_play.setObjectName("AccentBtn")
        btn_play.clicked.connect(self._play_current_wav)
        btn_stop = QPushButton("Stop")
        btn_stop.clicked.connect(self.viewport.stop_audio)
        play_row.addWidget(btn_play, stretch=2)
        play_row.addWidget(btn_stop, stretch=1)
        self.ctrl_lay.addLayout(play_row)

        self.lbl_audio_status = QLabel("Audio: Idle")
        self.lbl_audio_status.setStyleSheet("color: #79d2e6;")
        self.ctrl_lay.addWidget(self.lbl_audio_status)

        self.rms_meter = QProgressBar()
        self.rms_meter.setRange(0, 100)
        self.rms_meter.setTextVisible(False)
        self.ctrl_lay.addWidget(self.rms_meter)

        self.chk_osc = QCheckBox("Synthetic Speech Oscillator (T)")
        self.chk_osc.toggled.connect(lambda c: setattr(self.viewport, "test_speech", c))
        self.ctrl_lay.addWidget(self.chk_osc)

        self.chk_auto_phon = QCheckBox("Auto Spectral Phonemes (EE / OO)")
        self.chk_auto_phon.setChecked(True)
        self.chk_auto_phon.toggled.connect(lambda c: setattr(self.viewport, "auto_phonemes", c))
        self.ctrl_lay.addWidget(self.chk_auto_phon)

        self._add_cfg_slider("Noise Gate", "noise_gate", 0.0, 0.15, 3)
        self._add_cfg_slider("Envelope Curve", "env_exponent", 0.3, 2.0, 2)

        # --- SECTION 3: LIVE EXPRESSIONS & VISEMES ---
        self._add_section("EXPRESSIONS & VISEMES")
        self._add_expr_slider("Mouth Open (u_mouth_open)", "manual_mouth", 0.0, 1.0)
        self._add_expr_slider("Mouth Spread EE (u_mouth_spread)", "manual_spread", 0.0, 1.0)
        self._add_expr_slider("Mouth Funnel OO (u_mouth_funnel)", "manual_funnel", 0.0, 1.0)
        self._add_expr_slider("Blink Left (u_blink_left)", "manual_blink_left", 0.0, 1.0)
        self._add_expr_slider("Blink Right (u_blink_right)", "manual_blink_right", 0.0, 1.0)
        self._add_expr_slider("Smile", "smile", 0.0, 1.0)
        self._add_expr_slider("Brow Raise", "brow_raise", 0.0, 1.0)

        blink_btns = QHBoxLayout()
        btn_blink = QPushButton("Blink")
        btn_blink.clicked.connect(lambda: self.viewport.trigger_blink(True, True))
        btn_wink_l = QPushButton("Wink L")
        btn_wink_l.clicked.connect(lambda: self.viewport.trigger_blink(True, False))
        btn_wink_r = QPushButton("Wink R")
        btn_wink_r.clicked.connect(lambda: self.viewport.trigger_blink(False, True))
        btn_neutral = QPushButton("Neutral")
        btn_neutral.clicked.connect(self._reset_expressions)
        blink_btns.addWidget(btn_blink)
        blink_btns.addWidget(btn_wink_l)
        blink_btns.addWidget(btn_wink_r)
        blink_btns.addWidget(btn_neutral)
        self.ctrl_lay.addLayout(blink_btns)

        toggles = QHBoxLayout()
        self.chk_auto_blink = QCheckBox("Auto Blink")
        self.chk_auto_blink.setChecked(True)
        self.chk_auto_blink.toggled.connect(lambda c: setattr(self.viewport, "auto_blink", c))
        self.chk_breath = QCheckBox("Idle Breath")
        self.chk_breath.setChecked(True)
        self.chk_breath.toggled.connect(lambda c: setattr(self.viewport, "idle_breath", c))
        self.chk_spin = QCheckBox("Spin")
        self.chk_spin.toggled.connect(lambda c: setattr(self.viewport, "auto_rotate", c))
        toggles.addWidget(self.chk_auto_blink)
        toggles.addWidget(self.chk_breath)
        toggles.addWidget(self.chk_spin)
        self.ctrl_lay.addLayout(toggles)

        # --- SECTION 4: SPATIAL REGION & DEFORMATION TUNING ---
        self._add_section("REGION & DEFORMATION TUNING")
        self.chk_debug = QCheckBox("Mask Heatmap (D: Red=Mouth, Green=Eyes)")
        self.chk_debug.toggled.connect(lambda c: setattr(self.viewport, "debug_masks", c))
        self.ctrl_lay.addWidget(self.chk_debug)

        self._add_cfg_slider("Mouth Seam Y", "mouth_seam_y", -0.50, 0.05, 3)
        self._add_cfg_slider("Mouth Half-Width", "mouth_width", 0.08, 0.42, 3)
        self._add_cfg_slider("Jaw Pitch Deg", "jaw_pitch_deg", -15.0, 0.0, 2)
        self._add_cfg_slider("Lower Lip Delta Y", "lower_lip_dy", -0.14, 0.0, 3)
        self._add_cfg_slider("Upper Lip Delta Y", "upper_lip_dy", 0.0, 0.08, 3)
        self._add_cfg_slider("Cavity Darkness", "cavity_darkness", 0.0, 1.0, 2)

        self._add_paired_eye_slider("Eyes Y Center", "left_eye_y", "right_eye_y", -0.05, 0.45, 3)
        self._add_eye_spacing_slider("Eyes X Spacing", 0.08, 0.40, 3)
        self._add_paired_eye_slider("Eyes Radius X", "left_eye_rx", "right_eye_rx", 0.04, 0.25, 3)
        self._add_paired_eye_slider("Eyes Radius Y", "left_eye_ry", "right_eye_ry", 0.03, 0.20, 3)
        self._add_cfg_slider("Upper Lid Travel Y", "upper_lid_dy", -0.12, 0.0, 3)
        self._add_cfg_slider("Lower Lid Travel Y", "lower_lid_dy", 0.0, 0.05, 3)

        # --- SECTION 5: HOLOGRAM SHADER ---
        self._add_section("HOLOGRAM SHADER")
        self._add_cfg_slider("Fresnel Power", "fresnel_power", 0.50, 6.00, 2)
        self._add_cfg_slider("Glow / Bloom Boost", "glow_boost", 0.40, 3.00, 2)

        btn_cam = QPushButton("Reset Camera")
        btn_cam.clicked.connect(self.viewport.reset_camera)
        self.ctrl_lay.addWidget(btn_cam)

        hint = QLabel("Drag=Orbit | Wheel=Zoom | D=Mask | R=Replay | S=Save")
        hint.setStyleSheet("color: #6aa4c4; font-size: 10px;")
        self.ctrl_lay.addWidget(hint)

        self.ctrl_lay.addStretch(1)
        scroll.setWidget(content)
        panel_outer.addWidget(scroll)
        main_lay.addWidget(panel_frame)

        self.viewport.audioStatusChanged.connect(lambda s: self.lbl_audio_status.setText(f"Audio: {s}"))
        self._meter_timer = QTimer(self)
        self._meter_timer.timeout.connect(
            lambda: self.rms_meter.setValue(int(round(self.viewport.mouth_open * 100)))
        )
        self._meter_timer.start(40)

        if wav_path and os.path.isfile(wav_path):
            QTimer.singleShot(450, self._play_current_wav)

    def _add_section(self, title: str):
        lbl = QLabel(title)
        lbl.setObjectName("SectionHeader")
        self.ctrl_lay.addWidget(lbl)

    def _add_cfg_slider(self, label: str, attr: str, lo: float, hi: float, dec: int):
        init_v = float(getattr(self.viewport.cfg, attr))
        row = FloatSliderRow(
            label, lo, hi, init_v, decimals=dec,
            on_change=lambda v, a=attr: setattr(self.viewport.cfg, a, v),
        )
        self._cfg_sliders[attr] = (row, lambda a=attr: float(getattr(self.viewport.cfg, a)))
        self.ctrl_lay.addWidget(row)

    def _add_paired_eye_slider(self, label: str, attr_l: str, attr_r: str, lo: float, hi: float, dec: int):
        init_v = 0.5 * (float(getattr(self.viewport.cfg, attr_l)) + float(getattr(self.viewport.cfg, attr_r)))

        def _apply(v):
            setattr(self.viewport.cfg, attr_l, v)
            setattr(self.viewport.cfg, attr_r, v)

        row = FloatSliderRow(label, lo, hi, init_v, decimals=dec, on_change=_apply)
        self._cfg_sliders[f"pair_{attr_l}"] = (
            row,
            lambda: 0.5 * (float(getattr(self.viewport.cfg, attr_l)) + float(getattr(self.viewport.cfg, attr_r))),
        )
        self.ctrl_lay.addWidget(row)

    def _add_eye_spacing_slider(self, label: str, lo: float, hi: float, dec: int):
        init_v = 0.5 * (abs(self.viewport.cfg.left_eye_x) + abs(self.viewport.cfg.right_eye_x))

        def _apply(v):
            self.viewport.cfg.left_eye_x = -abs(v)
            self.viewport.cfg.right_eye_x = abs(v)

        row = FloatSliderRow(label, lo, hi, init_v, decimals=dec, on_change=_apply)
        self._cfg_sliders["eye_spacing"] = (
            row,
            lambda: 0.5 * (abs(self.viewport.cfg.left_eye_x) + abs(self.viewport.cfg.right_eye_x)),
        )
        self.ctrl_lay.addWidget(row)

    def _add_expr_slider(self, label: str, attr: str, lo: float, hi: float):
        init_v = float(getattr(self.viewport, attr))
        row = FloatSliderRow(
            label, lo, hi, init_v, decimals=2,
            on_change=lambda v, a=attr: setattr(self.viewport, a, v),
        )
        self._expr_sliders[attr] = row
        self.ctrl_lay.addWidget(row)

    def _sync_sliders_from_cfg(self):
        for row, getter in self._cfg_sliders.values():
            row.set_float_value(getter(), silent=True)

    def _browse_json(self):
        start_dir = os.path.dirname(self.json_input.text()) if self.json_input.text() else os.getcwd()
        path, _ = QFileDialog.getOpenFileName(
            self, "Select Render Instructions JSON", start_dir, "JSON Config (*.json);;All Files (*)"
        )
        if path:
            self.json_input.setText(path)
            self._reload_json()

    def _reload_json(self):
        path = self.json_input.text().strip()
        if not path or not os.path.isfile(path):
            self.lbl_cfg_status.setText("Config: File not found")
            return
        try:
            self.viewport.cfg = load_render_config(path)
            self.json_path = path
            self._sync_sliders_from_cfg()
            self.lbl_cfg_status.setText(f"Loaded: {os.path.basename(path)}")
        except Exception as e:
            self.lbl_cfg_status.setText(f"JSON Error: {str(e)[:44]}")

    def _save_json(self):
        out_path = self.json_input.text().strip() or "avatar_render_config.json"
        try:
            payload = self.viewport.cfg.to_structured_dict()
            with open(out_path, "w", encoding="utf-8") as f:
                json.dump(payload, f, indent=2)
            self.json_input.setText(out_path)
            print(f"[SAVED] Render config -> {os.path.abspath(out_path)}", flush=True)
            self.lbl_cfg_status.setText(f"Saved -> {os.path.basename(out_path)}")
        except Exception as e:
            self.lbl_cfg_status.setText(f"Save Error: {str(e)[:44]}")

    def _browse_wav(self):
        start_dir = os.path.dirname(self.wav_input.text()) if self.wav_input.text() else "/python/voice_samples"
        if not os.path.isdir(start_dir):
            start_dir = os.getcwd()
        path, _ = QFileDialog.getOpenFileName(
            self, "Select WAV Audio", start_dir, "WAV Audio (*.wav);;All Files (*)"
        )
        if path:
            self.wav_input.setText(path)
            self.viewport.play_wav(path)

    def _play_current_wav(self):
        path = self.wav_input.text().strip()
        if path:
            self.viewport.play_wav(path)

    def _reset_expressions(self):
        self.chk_osc.setChecked(False)
        for attr, row in self._expr_sliders.items():
            setattr(self.viewport, attr, 0.0)
            row.set_float_value(0.0, silent=True)

    def keyPressEvent(self, event):
        k = event.key()
        if k == Qt.Key.Key_D:
            self.chk_debug.toggle()
        elif k == Qt.Key.Key_T:
            self.chk_osc.toggle()
        elif k == Qt.Key.Key_R:
            self._play_current_wav()
        elif k == Qt.Key.Key_S:
            self._save_json()
        elif k == Qt.Key.Key_B:
            self.viewport.trigger_blink(True, True)
        elif k == Qt.Key.Key_Space:
            self.chk_spin.toggle()
        elif k == Qt.Key.Key_Escape:
            self.close()
        else:
            super().keyPressEvent(event)

    def closeEvent(self, event):
        self.viewport.stop_audio()
        super().closeEvent(event)


def load_render_config(path: str) -> AvatarRenderConfig:
    if not path or not os.path.isfile(path):
        return AvatarRenderConfig()
    with open(path, "r", encoding="utf-8") as f:
        raw = json.load(f)
    cfg = AvatarRenderConfig.from_json_dict(raw)
    print(
        f"[CONFIG] Loaded {os.path.basename(path)} | "
        f"Eyes=({cfg.left_eye_x:+.3f}/{cfg.right_eye_x:+.3f}, y={cfg.left_eye_y:+.3f}) | "
        f"Mouth=(y={cfg.mouth_seam_y:+.3f}, w={cfg.mouth_width:.3f}) | "
        f"JawPitch={cfg.jaw_pitch_deg:+.1f}deg | "
        f"Blink={int(cfg.blink_close_ms)}/{int(cfg.blink_hold_ms)}/{int(cfg.blink_open_ms)}ms"
    )
    return cfg


def parse_cli_args(argv):
    parser = argparse.ArgumentParser(
        description="DeloresOS Quad Wireframe Studio (OBJ + Render Instructions JSON + WAV)"
    )
    parser.add_argument("files", nargs="*", help="Positional .obj, .json, and/or .wav files (any order)")
    parser.add_argument("--obj", dest="obj_path", default="", help="Path to Wavefront .obj mesh")
    parser.add_argument("--config", "--json", dest="json_path", default="", help="Path to rendering instructions .json (e.g. eve.json)")
    parser.add_argument("--wav", dest="wav_path", default="", help="Optional path to .wav voice sample")
    args = parser.parse_args(argv)

    obj_path = args.obj_path
    json_path = args.json_path
    wav_path = args.wav_path

    for item in args.files:
        low = item.lower()
        if low.endswith(".obj") and not obj_path:
            obj_path = item
        elif low.endswith(".json") and not json_path:
            json_path = item
        elif low.endswith(".wav") and not wav_path:
            wav_path = item
        elif not obj_path:
            obj_path = item

    if not obj_path or not os.path.isfile(obj_path):
        parser.print_help()
        print("\nError: Please supply a valid .obj file path.", file=sys.stderr)
        sys.exit(1)

    return obj_path, json_path, wav_path


def main():
    obj_path, json_path, wav_path = parse_cli_args(sys.argv[1:])

    os.environ.setdefault("QT_OPENGL", "desktop")
    fmt = QSurfaceFormat()
    fmt.setRenderableType(QSurfaceFormat.RenderableType.OpenGL)
    fmt.setVersion(3, 3)
    fmt.setProfile(QSurfaceFormat.OpenGLContextProfile.CoreProfile)
    fmt.setDepthBufferSize(24)
    fmt.setSamples(4)
    fmt.setSwapInterval(1)
    QSurfaceFormat.setDefaultFormat(fmt)

    app = QApplication(sys.argv)
    cfg = load_render_config(json_path) if json_path else AvatarRenderConfig()
    win = AvatarStudioWindow(obj_path, json_path=json_path, wav_path=wav_path, config=cfg)
    win.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
