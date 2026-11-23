#!/usr/bin/env python3
import io
import os
from pathlib import Path
from PIL import Image
import cv2
import numpy as np
import insightface
from insightface.app import FaceAnalysis

from _shell import *


class FaceIDService:
    def __init__(self, ctx_id: int = 0, det_size: tuple[int, int] = (320, 320)):
        """
        InsightFace (SCRFD + ArcFace) drop-in replacement.
        Initializes ONNX Runtime with CUDA fallback for ultra-fast (30+ FPS) face identification.
        """
        # 1. Initialize InsightFace with buffalo_s (MobileFaceNet + SCRFD: ~5ms inference)
        # Providers prioritize NVIDIA CUDA, fallback to CPU automatically
        self.app = FaceAnalysis(
            name="buffalo_s",
            providers=["CUDAExecutionProvider", "CPUExecutionProvider"]
        )
        self.app.prepare(ctx_id=ctx_id, det_size=det_size)

        # 2. Maintain exact existing attributes for pipeline compatibility
        self.known_face_encodings: list[np.ndarray] = []
        self.known_face_names: list[str] = []
        self.known_people_dict: dict = {
            basename(f, True): f for f in listFiles("/python/face_ids/")
        }

        # 3. Load and register known faces
        print("[FaceIDService] Compiling reference face embeddings via ArcFace...")
        for name, img_path in self.known_people_dict.items():
            bgr_img = cv2.imread(img_path)
            if bgr_img is None:
                print(f"Warning: Could not read reference photo for {name} at {img_path}. Skipping.")
                continue

            # InsightFace expects BGR natively
            faces = self.app.get(bgr_img)
            if faces:
                # Normalize embedding vector for rapid cosine dot-product comparisons
                embedding = faces[0].embedding
                embedding = embedding / np.linalg.norm(embedding)
                self.known_face_encodings.append(embedding)
                self.known_face_names.append(name)
                print(f"  + Registered: {name}")
            else:
                print(f"Warning: No face found in reference photo for {name}.")

    def _match_face(self, target_embedding: np.ndarray, threshold: float = 0.45) -> tuple[str, tuple[int, int, int]]:
        """Internal ArcFace cosine similarity comparator."""
        if not self.known_face_encodings:
            return "Unknown", (0, 0, 255)

        # Normalize target embedding
        norm_emb = target_embedding / np.linalg.norm(target_embedding)

        # Calculate cosine similarities across all registered faces
        similarities = np.dot(self.known_face_encodings, norm_emb)
        best_match_idx = int(np.argmax(similarities))

        # ArcFace cosine similarity threshold (0.45 - 0.50 is standard match confidence)
        if similarities[best_match_idx] >= threshold:
            return self.known_face_names[best_match_idx], (0, 255, 0)  # Green for hit

        return "Unknown", (0, 0, 255)  # Red for unknown

    def label_img_bytes(self, img: bytes) -> bytes:
        """
        Accepts raw JPEG bytes from the webcam loop, executes SCRFD + ArcFace,
        renders clean HUD brackets and labels, and returns updated JPEG bytes.
        """
        np_arr = np.frombuffer(img, dtype=np.uint8)
        target_bgr = cv2.imdecode(np_arr, cv2.IMREAD_COLOR)

        if target_bgr is None:
            raise ValueError("Failed to decode image data from bytes.")

        h, w, _ = target_bgr.shape

        # 1. Ultra-fast SCRFD detection + ArcFace embedding extraction
        faces = self.app.get(target_bgr)

        for face in faces:
            # InsightFace bbox format: [x1, y1, x2, y2]
            box = face.bbox.astype(int)
            left = max(0, box[0])
            top = max(0, box[1])
            right = min(w - 1, box[2])
            bottom = min(h - 1, box[3])

            # Identity vector matching
            name, box_color = self._match_face(face.embedding)

            # =================================================================
            # HUD BRACKET RENDERING (Clean, lightweight 240p/288p geometry)
            # =================================================================
            bracket_length = 8
            thickness = 1

            # Top-Left Bracket
            cv2.line(target_bgr, (left, top), (left + bracket_length, top), box_color, thickness)
            cv2.line(target_bgr, (left, top), (left, top + bracket_length), box_color, thickness)
            # Top-Right Bracket
            cv2.line(target_bgr, (right, top), (right - bracket_length, top), box_color, thickness)
            cv2.line(target_bgr, (right, top), (right, top + bracket_length), box_color, thickness)
            # Bottom-Left Bracket
            cv2.line(target_bgr, (left, bottom), (left + bracket_length, bottom), box_color, thickness)
            cv2.line(target_bgr, (left, bottom), (left, bottom - bracket_length), box_color, thickness)
            # Bottom-Right Bracket
            cv2.line(target_bgr, (right, bottom), (right - bracket_length, bottom), box_color, thickness)
            cv2.line(target_bgr, (right, bottom), (right, bottom - bracket_length), box_color, thickness)

            # =================================================================
            # PROPORTIONAL FONT RENDERING (No giant text)
            # =================================================================
            font = cv2.FONT_HERSHEY_SIMPLEX
            font_scale = 0.42
            text_thick = 1

            (text_w, text_h), _ = cv2.getTextSize(name, font, font_scale, text_thick)
            text_y = top - 6 if top - 6 > text_h else bottom + text_h + 6

            # Drop shadow + primary label
            cv2.putText(target_bgr, name.upper(), (left, text_y), font, font_scale, (0, 0, 0), text_thick + 1,
                        cv2.LINE_AA)
            cv2.putText(target_bgr, name.upper(), (left, text_y), font, font_scale, (255, 255, 255), text_thick,
                        cv2.LINE_AA)

        # Encode back to JPEG byte stream in memory
        success, encoded_buffer = cv2.imencode(".jpg", target_bgr)
        if not success:
            raise RuntimeError("Failed to compress and encode processed image to bytes.")

        return encoded_buffer.tobytes()

    def label_multiple_faces_clean(self, target_image_path: str, output_path: str = "clear_output.png"):
        """Disk-based equivalent preserved for testing and static exports."""
        target_bgr = cv2.imread(target_image_path)
        if target_bgr is None:
            print(f"Error: Target image {target_image_path} not found.")
            return

        h, w, _ = target_bgr.shape
        faces = self.app.get(target_bgr)

        for face in faces:
            box = face.bbox.astype(int)
            left = max(0, box[0])
            top = max(0, box[1])
            right = min(w - 1, box[2])
            bottom = min(h - 1, box[3])

            name, box_color = self._match_face(face.embedding)

            bracket_length = 10
            thickness = 1

            cv2.line(target_bgr, (left, top), (left + bracket_length, top), box_color, thickness)
            cv2.line(target_bgr, (left, top), (left, top + bracket_length), box_color, thickness)
            cv2.line(target_bgr, (right, top), (right - bracket_length, top), box_color, thickness)
            cv2.line(target_bgr, (right, top), (right, top + bracket_length), box_color, thickness)
            cv2.line(target_bgr, (left, bottom), (left + bracket_length, bottom), box_color, thickness)
            cv2.line(target_bgr, (left, bottom), (left, bottom - bracket_length), box_color, thickness)
            cv2.line(target_bgr, (right, bottom), (right - bracket_length, bottom), box_color, thickness)
            cv2.line(target_bgr, (right, bottom), (right, bottom - bracket_length), box_color, thickness)

            font = cv2.FONT_HERSHEY_SIMPLEX
            font_scale = 0.45
            text_thick = 1

            (text_w, text_h), _ = cv2.getTextSize(name, font, font_scale, text_thick)
            text_y = top - 8 if top - 8 > text_h else bottom + text_h + 8

            cv2.putText(target_bgr, name.upper(), (left, text_y), font, font_scale, (0, 0, 0), text_thick + 1,
                        cv2.LINE_AA)
            cv2.putText(target_bgr, name.upper(), (left, text_y), font, font_scale, (255, 255, 255), text_thick,
                        cv2.LINE_AA)

        cv2.imwrite(output_path, target_bgr)
        print(f"Success! Exported to: {output_path}")

    def projector_downsize(self, img_bytes: bytes) -> bytes:
        """Preserved 224x224 Lanczos downsizing pipeline."""
        try:
            with io.BytesIO(img_bytes) as input_stream:
                with Image.open(input_stream) as img:
                    if img.mode != "RGB":
                        img = img.convert("RGB")
                    resized_img = img.resize((224, 224), Image.Resampling.LANCZOS)
                    with io.BytesIO() as output_stream:
                        resized_img.save(output_stream, format="JPEG", quality=85)
                        return output_stream.getvalue()
        except Exception as e:
            raise ValueError(f"Projector downsize pipeline execution fault: {e}")