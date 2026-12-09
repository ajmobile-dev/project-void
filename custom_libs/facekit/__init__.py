"""facekit: one face component for any head GLB (raw or rigged), standalone or inside the dashboard.

    from facekit import Face, FaceView, CHANNELS
See face.py for the API and channels.py for the channel list. The GLB is never changed.
"""
from .channels import CHANNELS, GROUPS, VISEMES
from .face import Face

__all__ = ["Face", "FaceView", "CHANNELS", "GROUPS", "VISEMES"]


def __getattr__(name):            # FaceView pulls in QtWidgets; import it only when asked for
    if name == "FaceView":
        from .view import FaceView
        return FaceView
    raise AttributeError(name)
