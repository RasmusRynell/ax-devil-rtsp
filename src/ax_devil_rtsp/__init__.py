"""Receive RTSP video and Axis scene metadata from Axis cameras."""

from ._errors import StreamError
from .clock import CaptureTimeSource
from .session import SceneMetadata, StartCancelledError, StreamConfig, StreamSession, VideoOutput, VideoSample
from .url import build_axis_rtsp_url

__version__ = "0.6.0"

__all__ = [
    "CaptureTimeSource",
    "SceneMetadata",
    "StartCancelledError",
    "StreamConfig",
    "StreamError",
    "StreamSession",
    "VideoOutput",
    "VideoSample",
    "build_axis_rtsp_url",
]
