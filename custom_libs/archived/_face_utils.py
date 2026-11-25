#!/usr/bin/env python
import io

from PIL import Image

from _shell import *



import cv2
import face_recognition
import numpy as np


class FaceIDService:
    def __init__(self):
        self.known_face_encodings = []
        self.known_face_names = []
        self.known_people_dict :dict = {basename(f,True):f for f in listFiles("/python/face_ids/")}
        for name, img_path in self.known_people_dict.items():
            bgr_img = cv2.imread(img_path)
            if bgr_img is None:
                print(f"Warning: Could not read reference image for {name} at {img_path}. Skipping.")
                continue
            rgb_img = cv2.cvtColor(bgr_img, cv2.COLOR_BGR2RGB)
            encodings = face_recognition.face_encodings(rgb_img)
            if encodings:
                # Append the first detected face embedding array
                self.known_face_encodings.append(encodings[0])
                self.known_face_names.append(name)
            else:
                print(f"Warning: No face found in the reference photo for {name}.")


    def label_multiple_faces_clean(self,target_image_path, output_path="clear_output.png"):
        """
        Detects and labels multiple faces in a PNG or JPG image using non-obstructive
        HUD-style corner brackets and top-aligned text.

        :param known_people_dict: Dict of {"Person Name": "path/to/reference_face.png"}
        :param target_image_path: Path to the main image containing groups/individuals
        :param output_path: Destination path for the processed output image
        """


        # 2. Load and process the target group image
        target_bgr = cv2.imread(target_image_path)
        if target_bgr is None:
            print(f"Error: Target image {target_image_path} not found.")
            return

        target_rgb = cv2.cvtColor(target_bgr, cv2.COLOR_BGR2RGB)

        # 3. Detect ALL faces across the canvas matrix
        print("Scanning image canvas for faces...")
        face_locations = face_recognition.face_locations(target_rgb, model="hog")
        face_encodings = face_recognition.face_encodings(target_rgb, face_locations)

        print(f"Found {len(face_locations)} faces. Initializing non-obstructive rendering...")

        # 4. Process each discovered face location sequentially
        for (top, right, bottom, left), face_encoding in zip(face_locations, face_encodings):
            name = "Unknown"
            box_color = (0, 0, 255)  # Red brackets for unidentified faces (BGR format)

            if self.known_face_encodings:
                # Perform direct vector comparison thresholding
                matches = face_recognition.compare_faces(self.known_face_encodings, face_encoding, tolerance=0.55)
                # Find the absolute mathematical match using distance metrics
                face_distances = face_recognition.face_distance(self.known_face_encodings, face_encoding)

                if len(face_distances) > 0:
                    best_match_index = np.argmin(face_distances)
                    if matches[best_match_index]:
                        name = self.known_face_names[best_match_index]
                        box_color = (0, 255, 0)  # Green brackets for known profile hits

            # =================================================================
            # 5. DRAWING CODES: Unobstructive Framing Layout
            # =================================================================
            bracket_length = 10  # length of each corner segment in pixels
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

            # Dynamic Text Boundary Adjusting: Flip below chin if touching the canvas ceiling
            text_y = top - 12 if top - 12 > 25 else bottom + 22

            # =================================================================
            # ADJUST FONT SIZE AND THICKNESS HERE
            # =================================================================
            font = cv2.FONT_HERSHEY_SIMPLEX
            font_scale = 0.02  # <--- Increase this (e.g., from 0.6 to 1.0 or 1.2)
            text_thick = 1  # <--- Increase this to keep the text bold at larger sizes

            # Dynamic Text Position: Push the text higher up (e.g., -18) so larger text doesn't overlap the brackets
            text_y = top - 18 if top - 18 > 30 else bottom + 32

            # Render background drop shadow string (Thicker black outline layer)
            cv2.putText(target_bgr, name, (left, text_y), font, font_scale, (0, 0, 0), text_thick + 2, cv2.LINE_AA)
            # Render high-visibility white foreground text
            cv2.putText(target_bgr, name, (left, text_y), font, font_scale, (255, 255, 255), text_thick, cv2.LINE_AA)

        # 6. Save the finalized uncompressed canvas image array to a file
        cv2.imwrite(output_path, target_bgr)
        print(f"Success! Unobstructed labeled image exported cleanly to: {output_path}")


    def label_img_bytes(self,img: bytes) -> bytes:
        """
        In-memory equivalent of the face detection pipeline.
        Accepts raw image data as bytes, processes annotations, and returns the modified image as JPEG bytes.
        """
        # Convert raw image bytes into a numpy array for OpenCV decoding
        np_arr = np.frombuffer(img, dtype=np.uint8)
        target_bgr = cv2.imdecode(np_arr, cv2.IMREAD_COLOR)

        if target_bgr is None:
            raise ValueError("Failed to decode image data from bytes.")

        # Replicate the core processing pipeline exactly
        target_rgb = cv2.cvtColor(target_bgr, cv2.COLOR_BGR2RGB)
        face_locations = face_recognition.face_locations(target_rgb, model="hog")
        face_encodings = face_recognition.face_encodings(target_rgb, face_locations)

        for (top, right, bottom, left), face_encoding in zip(face_locations, face_encodings):
            name = "Unknown"
            box_color = (0, 0, 255)

            if self.known_face_encodings:
                matches = face_recognition.compare_faces(self.known_face_encodings, face_encoding, tolerance=0.55)
                face_distances = face_recognition.face_distance(self.known_face_encodings, face_encoding)

                if len(face_distances) > 0:
                    best_match_index = np.argmin(face_distances)
                    if matches[best_match_index]:
                        name = self.known_face_names[best_match_index]
                        box_color = (0, 255, 0)

            bracket_length = 16
            thickness = 4

            # Render corner brackets
            cv2.line(target_bgr, (left, top), (left + bracket_length, top), box_color, thickness)
            cv2.line(target_bgr, (left, top), (left, top + bracket_length), box_color, thickness)
            cv2.line(target_bgr, (right, top), (right - bracket_length, top), box_color, thickness)
            cv2.line(target_bgr, (right, top), (right, top + bracket_length), box_color, thickness)
            cv2.line(target_bgr, (left, bottom), (left + bracket_length, bottom), box_color, thickness)
            cv2.line(target_bgr, (left, bottom), (left, bottom - bracket_length), box_color, thickness)
            cv2.line(target_bgr, (right, bottom), (right - bracket_length, bottom), box_color, thickness)
            cv2.line(target_bgr, (right, bottom), (right, bottom - bracket_length), box_color, thickness)

            font = cv2.FONT_HERSHEY_COMPLEX_SMALL
            font_scale = 4
            text_thick = 1
            text_y = top - 18 if top - 18 > 30 else bottom + 32

            # Render text labels with shadow layers
            cv2.putText(target_bgr, name, (left, text_y), font, font_scale, (0, 0, 0), text_thick + 2, cv2.LINE_AA)
            cv2.putText(target_bgr, name, (left, text_y), font, font_scale, (255, 255, 255), text_thick, cv2.LINE_AA)

        # Encode back to an in-memory JPEG byte stream buffer
        success, encoded_buffer = cv2.imencode(".jpg", target_bgr)
        if not success:
            raise RuntimeError("Failed to compress and encode processed image to bytes.")

        return encoded_buffer.tobytes()

    def projector_downsize(self,img_bytes: bytes) -> bytes:
        """
        In-memory image downsizing pipeline for AI model projectors.

        Decodes raw frame byte streams, handles aspect ratio compression down to
        exactly 224x224 pixels using high-fidelity Lanczos filtering, and returns
        the uncompressed output as raw JPEG bytes.
        """
        try:
            # Load the raw binary data stream straight into memory
            with io.BytesIO(img_bytes) as input_stream:
                with Image.open(input_stream) as img:
                    # Force standard RGB color profiles to clear alpha channels
                    if img.mode != "RGB":
                        img = img.convert("RGB")

                    # Apply high-precision downsampling matrix interpolation
                    resized_img = img.resize((224, 224), Image.Resampling.LANCZOS)

                    # Compress the downsized matrix back into an in-memory JPEG byte array
                    with io.BytesIO() as output_stream:
                        # Optimized at 85% quality for excellent vision encoder performance
                        resized_img.save(output_stream, format="JPEG", quality=85)
                        return output_stream.getvalue()

        except Exception as e:
            raise ValueError(f"Projector downsize pipeline execution fault: {e}")

