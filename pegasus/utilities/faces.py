"""FaceService: detect and identify faces in an image (ArcFace / InsightFace).

Pegasus service 10 (Cameras and vision: "who is at the camera"). Consolidates
bin/bounding_boxes_v2 and bin/webcam_recognizer, using the same InsightFace
"buffalo_l" models and 0.45 cosine threshold as custom_libs/_face_utils_v2.py,
which stays in place because the Delores UI imports it.

Reference faces live in a directory of photos named after each person
(``PEGASUS_FACE_DIR``, default ``face_ids`` under the data root; the old
code read /python/face_ids/). Images go in and out as bytes.

Author: Beck (Claude, Claude Code), 2026-11-27.
"""

from __future__ import annotations

import os
import threading

from pegasus.common import BeckService, expose, paths, service_method, unwrap_pyro_bytes, wrap_bytes

IMAGE_EXT = (".jpg", ".jpeg", ".png", ".webp", ".bmp")


def best_match(embedding, known: dict, threshold: float) -> tuple[str, float]:
    """Cosine match of a normalised embedding against {name: normalised embedding}."""
    import numpy as np

    if not known:
        return "unknown", 0.0
    names = list(known)
    sims = np.stack([known[n] for n in names]) @ (embedding / np.linalg.norm(embedding))
    i = int(np.argmax(sims))
    score = float(sims[i])
    return (names[i] if score >= threshold else "unknown"), round(score, 4)


@expose
class FaceService(BeckService):
    object_id = "pegasus.faces"
    tier = "media"

    def __init__(self, threshold: float = 0.45, det_size: int = 320) -> None:
        super().__init__()
        self._threshold = threshold
        self._det = det_size
        self._app = None
        self._known: dict = {}
        self._lock = threading.Lock()

    def _engine(self):
        with self._lock:
            if self._app is None:
                from insightface.app import FaceAnalysis

                app = FaceAnalysis(name="buffalo_l", providers=["CUDAExecutionProvider", "CPUExecutionProvider"])
                app.prepare(ctx_id=0, det_size=(self._det, self._det))
                self._app = app
                self._load_known()
            return self._app

    def _face_dir(self):
        return paths.ensure_dir(os.environ.get("PEGASUS_FACE_DIR", "face_ids"))

    def _load_known(self) -> None:
        import cv2
        import numpy as np

        self._known = {}
        for f in sorted(self._face_dir().iterdir()):
            if f.suffix.lower() not in IMAGE_EXT:
                continue
            img = cv2.imread(str(f))
            faces = self._app.get(img) if img is not None else []
            if faces:
                emb = max(faces, key=lambda x: (x.bbox[2] - x.bbox[0]) * (x.bbox[3] - x.bbox[1])).embedding
                self._known[f.stem] = emb / np.linalg.norm(emb)

    @staticmethod
    def _decode(image):
        import cv2
        import numpy as np

        img = cv2.imdecode(np.frombuffer(unwrap_pyro_bytes(image), dtype=np.uint8), cv2.IMREAD_COLOR)
        if img is None:
            raise ValueError("[bad_image] could not decode image bytes")
        return img

    @service_method
    def known_people(self) -> list[str]:
        self._engine()
        return sorted(self._known)

    @service_method
    def identify(self, image, annotate: bool = False) -> dict:
        """Faces in an image: box, identity (or 'unknown'), similarity; optionally a labelled JPEG."""
        import cv2

        app = self._engine()
        img = self._decode(image)
        faces = []
        for face in app.get(img):
            name, score = best_match(face.embedding, self._known, self._threshold)
            x1, y1, x2, y2 = (int(v) for v in face.bbox)
            faces.append({"name": name, "similarity": score, "box": [x1, y1, x2, y2],
                          "detection_score": round(float(face.det_score), 4)})
            if annotate:
                color = (0, 200, 0) if name != "unknown" else (0, 0, 255)
                cv2.rectangle(img, (x1, y1), (x2, y2), color, 2)
                cv2.putText(img, name, (x1, max(15, y1 - 8)), cv2.FONT_HERSHEY_SIMPLEX, 0.6, color, 2)
        out = {"count": len(faces), "faces": faces}
        if annotate:
            out["jpeg"] = wrap_bytes(cv2.imencode(".jpg", img)[1].tobytes())
        return out

    @service_method
    def enroll(self, name: str, image) -> dict:
        """Save a reference photo for a person (the largest face in the image) and reload."""
        import cv2

        if not name.replace("_", "").replace("-", "").isalnum():
            raise ValueError("[bad_argument] name may contain letters, digits, '-' and '_'")
        app = self._engine()
        img = self._decode(image)
        if not app.get(img):
            raise ValueError("[no_face] no face found in the image")
        target = self._face_dir() / f"{name}.jpg"
        cv2.imwrite(str(target), img)
        with self._lock:
            self._load_known()
        return {"name": name, "saved": str(target), "known_people": len(self._known)}
