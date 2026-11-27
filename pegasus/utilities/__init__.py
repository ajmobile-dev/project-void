"""Pegasus utility services, one module per service in the Pegasus inventory.

Heavy libraries are imported inside methods, so importing this package needs
only the standard library (plus Pyro5 when serving).
"""

from .aws_ops import AwsService
from .cameras import CameraService
from .faces import FaceService
from .file_utils import FileUtils
from .image_gen import ImageGenService
from .inference_service import InferenceService
from .media import MediaService
from .model_ops import ModelOpsService
from .network import NetworkService
from .news import NewsService
from .routes import RoutesService
from .shell import ShellService
from .smart_home import SmartHomeService
from .speaker_id import SpeakerIdService
from .speech_in import SpeechInService
from .speech_out import SpeechOutService
from .system_utils import SystemUtils
from .time_calendar import TimeService
from .video_utils import VideoUtils
from .weather import WeatherService
from .web_utils import WebUtils

__all__ = ["AwsService", "CameraService", "FaceService", "FileUtils", "ImageGenService", "InferenceService",
           "MediaService", "ModelOpsService", "NetworkService", "NewsService", "RoutesService", "ShellService",
           "SmartHomeService", "SpeakerIdService", "SpeechInService", "SpeechOutService", "SystemUtils",
           "TimeService", "VideoUtils", "WeatherService", "WebUtils"]
