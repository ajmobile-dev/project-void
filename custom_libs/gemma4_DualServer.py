#!/python/.venv/bin/python
"""
Gemma-4 Dual Server: two llama-servers behind the one Gemma4Server interface.

    brain   the text model (26B, no projector)          chat, streaming, emote, tools, documents
    senses  the media model (12B with its mmproj)        images, video, audio

The two models only exchange text: the senses model describes what it sees or writes down what it
hears, and the brain answers. Nothing else is shared (their embeddings have different sizes, 2816 and
3840, so a projector belongs to one model).

Gemma4DualServer subclasses Gemma4Server, so every Pyro5 method keeps its name, signature and return
shape; custom_libs/gemma4_server.py is unchanged. What differs:
  - image_inference, video_inference(_v2), audio_inference      answered by the senses model
  - video_inference_payload, audio_input_inference              senses model first, then the brain answers
                                                                (spoken_input "direct": the senses model answers)
  - any image or sound inside chat messages                     turned into text before the brain sees it
Media is budgeted against the senses model's context, text against the brain's. If the senses server is
down, text keeps working: media calls raise a clear error, and it is reconnected on the next one.

Like bin/gemma-server.start, importing this module imports gemma4_server, which parses the command line.
Start it with bin/gemma-dual-server.start.

Config JSON (beside gemma4_server.py's keys):
    "llama_server_url":     "http://127.0.0.1:8080"    the brain (or -url / $LLAMA_SERVER_URL)
    "media_server_url":     "http://127.0.0.1:8081"    the senses (or $LLAMA_MEDIA_SERVER_URL)
    "media_server_api_key": null                       (or $LLAMA_MEDIA_SERVER_API_KEY)
    "spoken_input":         "transcribe" | "direct"
    "media_startup_timeout": 120

Author: Luther (Claude, Claude Code), 2026-11-29, at Andy's request.
"""

import hashlib
import json
import os
import threading
import time
from collections import OrderedDict
from typing import Any, Optional

import Pyro5.api

import gemma4_server as _base
from gemma4_server import *  # noqa: F401,F403  (the launcher uses args, InitConfig's helpers, ...)
from gemma4_server import Gemma4Server, InitConfig, _pyro_safe_methods, unwrap_pyro_bytes

from conversation.dual_gateway import EYES

DEFAULT_MEDIA_SERVER_URL = "http://127.0.0.1:8081"
SPOKEN_INPUT_MODES = ("transcribe", "direct")
RECONNECT_EVERY_S = 10.0

EARS = (
    "You are the ears of an assistant. Write down exactly the words that are spoken, and nothing else. "
    "Only if it clearly matters, add the tone of voice or a background sound in square brackets at the "
    "end. If nobody speaks, write [no speech] and name the sound. Never answer or comment on what is said."
)


def _part_kind(part: Any) -> str:
    """'text', 'image', 'audio' or '' for one chat content part."""
    if not isinstance(part, dict):
        return ""
    kind = part.get("type")
    if kind == "text":
        return "text"
    if kind == "input_audio":
        return "audio"
    if kind == "image_url":
        img = part.get("image_url")
        url = img.get("url", "") if isinstance(img, dict) else str(img or "")
        return "audio" if url.startswith("data:audio/") else "image"
    return ""


def has_media(messages: Any) -> bool:
    return any(_part_kind(p) in ("image", "audio")
               for m in messages if isinstance(m, dict) and isinstance(m.get("content"), list) for p in m["content"])


@Pyro5.api.expose
@_pyro_safe_methods
class Gemma4DualServer(Gemma4Server):
    def __init__(self, *args_, media_url: Optional[str] = None, media_api_key: Optional[str] = None,
                 spoken_input: str = "transcribe", media_startup_timeout: float = 120.0, **kwargs):
        if spoken_input not in SPOKEN_INPUT_MODES:
            raise ValueError(f"spoken_input must be one of {SPOKEN_INPUT_MODES}, not {spoken_input!r}")
        super().__init__(*args_, **kwargs)                       # the brain
        self.spoken_input = spoken_input
        self.media_url = (media_url or os.environ.get("LLAMA_MEDIA_SERVER_URL") or DEFAULT_MEDIA_SERVER_URL).rstrip("/")
        if self.media_url.removesuffix("/v1") == self.client.base_url:
            raise ValueError(f"the media server must be a different llama-server than the text one ({self.media_url})")
        self._media_api_key = media_api_key or os.environ.get("LLAMA_MEDIA_SERVER_API_KEY")
        self._media_kwargs = {"developer_role": self.developer_role, "chat_template_kwargs": self.chat_template_kwargs,
                              "request_timeout": self.client.timeout, "verbose": self.verbose}
        self._senses: Optional[Gemma4Server] = None
        self._senses_lock = threading.Lock()
        self._senses_tried = 0.0
        self._media_text: "OrderedDict[str, str]" = OrderedDict()
        self._media_text_lock = threading.Lock()
        self.supports_vision = self.supports_audio = False        # the senses model decides
        if self._connect_senses(media_startup_timeout) is None:
            print(f"[WARN] media server {self.media_url} is not ready: starting with text only", flush=True)

    # =========================================================================
    # The senses model: an ordinary Gemma4Server on the second URL
    # =========================================================================
    def _connect_senses(self, timeout_s: float) -> Optional[Gemma4Server]:
        with self._senses_lock:
            if self._senses is not None:
                return self._senses
            self._senses_tried = time.time()
            cli_url, active = _base.args.server_url, _base._ACTIVE_SERVER_INSTANCE
            _base.args.server_url = ""                            # -url names the brain; don't let it win here
            try:
                senses = Gemma4Server(server_url=self.media_url, api_key=self._media_api_key, override_ctx=0,
                                      startup_timeout=timeout_s, **self._media_kwargs)
            except Exception as e:
                print(f"[WARN] media server {self.media_url}: {type(e).__name__}: {e}", flush=True)
                return None
            finally:
                _base.args.server_url, _base._ACTIVE_SERVER_INSTANCE = cli_url, active
            self._senses = senses
            self.supports_vision, self.supports_audio = senses.supports_vision, senses.supports_audio
            return senses

    def _senses_ready(self) -> Optional[Gemma4Server]:
        """The senses server, reconnecting at most every RECONNECT_EVERY_S while it is down."""
        if self._senses is None and time.time() - self._senses_tried >= RECONNECT_EVERY_S:
            self._connect_senses(2.0)
        return self._senses

    def _require_senses(self, what: str, modality: str) -> Gemma4Server:
        senses = self._senses_ready()
        if senses is None:
            raise RuntimeError(f"Cannot call {what}: the media server {self.media_url} is not reachable.")
        if not getattr(senses, f"supports_{modality}"):
            raise RuntimeError(f"Cannot call {what}: the media server's model has no {modality} input.")
        return senses

    # =========================================================================
    # Media -> text
    # =========================================================================
    def _ask_senses(self, what: str, modality: str, system: str, question: str, parts: list[dict],
                    max_tokens: int, temperature: float = 0.1) -> str:
        """One question about media, cached. The text goes before the media: the 12B answers nonsense to
        sound followed by "Transcribe this audio exactly." (2026-11-30)."""
        key = hashlib.sha256(json.dumps([system, question, parts, max_tokens], sort_keys=True).encode()).hexdigest()
        with self._media_text_lock:
            if key in self._media_text:
                self._media_text.move_to_end(key)
                return self._media_text[key]
        senses = self._require_senses(what, modality)
        payload = senses._chat_payload(
            [{"role": "developer", "content": system},
             {"role": "user", "content": [{"type": "text", "text": question}, *parts]}],
            max_tokens, slot_key="vision" if modality == "vision" else "audio", temperature=temperature,
            **self._MEDIA_PENALTIES)
        text = self.get_text_content(senses._complete(payload))
        with self._media_text_lock:
            self._media_text[key] = text
            while len(self._media_text) > 256:
                self._media_text.popitem(last=False)
        return text

    def _fit_images(self, images: list[dict]) -> list[dict]:
        """At most half the senses model's context in images, sampled evenly and in order."""
        senses = self._senses_ready()
        if senses is None:
            return images
        room = max(1, int(senses.get_effective_n_ctx() * 0.5) // max(1, senses.budget.estimated_tokens_per_image))
        if len(images) <= room:
            return images
        step = len(images) / room
        return [images[int(i * step)] for i in range(room)]

    def _describe_images(self, images: list[dict], question: str = "", max_tokens: int = 200) -> str:
        images = self._fit_images(images)
        order = f"These are {len(images)} images, in order, oldest first. " if len(images) > 1 else ""
        return self._ask_senses("vision", "vision", EYES, order + (question or "Describe what you see."), images, max_tokens)

    def _transcribe_part(self, part: dict, max_tokens: int = 512) -> str:
        return self._ask_senses("audio", "audio", EARS, "Write down what is said in this recording:", [part], max_tokens)

    def _media_to_text(self, messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Every image and sound in the messages becomes text the brain can read. A chat turn never fails
        because of old media: if the senses are unavailable, the message says so."""
        out = []
        for m in messages:
            content = m.get("content")
            if not isinstance(content, list) or not has_media([m]):
                out.append(m)
                continue
            text = "\n".join(p.get("text", "") for p in content if _part_kind(p) == "text").strip()
            images = [p for p in content if _part_kind(p) == "image"]
            sounds = [p for p in content if _part_kind(p) == "audio"]
            lines = [text] if text else []
            try:
                if images:
                    about = f"Report what matters for this message: {text}" if text else ""
                    lines.append(f"[seen: {self._describe_images(images, about)}]")
            except Exception as e:
                lines.append(f"[an image was attached but could not be viewed: {type(e).__name__}]")
            for s in sounds:
                try:
                    lines.append(f"[heard: {self._transcribe_part(s)}]")
                except Exception as e:
                    lines.append(f"[a sound was attached but could not be heard: {type(e).__name__}]")
            copy = {k: v for k, v in m.items() if k != "_cached_tokens"}
            copy["content"] = "\n".join(lines)
            out.append(copy)
        return out

    # =========================================================================
    # Text paths: the brain, after media became text
    # =========================================================================
    def prepare_budgeted_payload(
        self,
        messages: Any,
        requested_max_new_tokens: int,
        apply_vision_pruning: bool = True,
    ) -> tuple[list[dict[str, Any]], int, dict[str, int]]:
        normalized = self._normalize_messages_list(messages)
        if has_media(normalized):
            if apply_vision_pruning:
                normalized = self.prune_ephemeral_vision_frames(normalized)
            normalized = self._media_to_text(normalized)
        return super().prepare_budgeted_payload(normalized, requested_max_new_tokens, apply_vision_pruning)

    def get_token_telemetry(self, messages: Any, requested_max_new_tokens: int = 512) -> dict[str, int]:
        """Counts only; never runs the senses model (images are counted at their estimate)."""
        return Gemma4Server.prepare_budgeted_payload(self, messages, requested_max_new_tokens)[2]

    # =========================================================================
    # Media endpoints (same names, signatures and return shapes)
    # =========================================================================
    def image_inference(self, prompt: str, image_bytes: bytes):
        return self._require_senses("image_inference", "vision").image_inference(prompt, image_bytes)

    def video_inference(self, prompt: str, motion_jpeg: bytes = None, max_frames: int = 8) -> dict:
        senses = self._require_senses("video_inference", "vision")
        return senses.video_inference(prompt, motion_jpeg, max_frames)

    video_inference_v2 = video_inference

    def video_inference_payload(self, payload: list, motion_jpeg: bytes = None, max_frames: int = 8) -> dict:
        """The senses model describes the clip on its own, then the brain answers with the conversation."""
        self._require_senses("video_inference_payload", "vision")
        motion_jpeg = unwrap_pyro_bytes(motion_jpeg)
        if not motion_jpeg:
            raise ValueError("motion_jpeg payload is empty.")
        messages = self._normalize_messages_list(payload) if payload else []
        asked = next((m["content"] for m in reversed(messages)
                      if m.get("role") == "user" and isinstance(m.get("content"), str)), "")
        seen = self._describe_images(self._jpeg_parts(self._jpeg_frames_from_mjpeg(motion_jpeg, max_frames)),
                                     f"Report what matters for this: {asked}" if asked else "")
        messages.append({"role": "user", "content": f"[camera: {seen}]"})
        return self.inference_and_get_response_object(messages, getattr(self, "max_output_tokens", 150), temperature=0.2)

    def audio_inference(
        self,
        prompt: str,
        source_numpy_ndarray_to_bytes,
        sample_rate: int,
        source_numpy_ndarray_dtype: str,
        source_numpy_ndarray_shape: tuple,
        temperature: float = 0.085,
        max_new_tokens: int = 512,
    ):
        senses = self._require_senses("audio_inference", "audio")
        uri = self._audio_data_uri(source_numpy_ndarray_to_bytes, sample_rate, source_numpy_ndarray_dtype,
                                   source_numpy_ndarray_shape)
        payload = senses._chat_payload(
            [{"role": "user", "content": [{"type": "text", "text": prompt}, {"type": "image_url", "image_url": {"url": uri}}]}],
            max_new_tokens, slot_key="audio", temperature=temperature, **self._MEDIA_PENALTIES)
        return senses._complete(payload)

    def audio_input_inference(
        self,
        messages: list,
        source_numpy_ndarray_to_bytes,
        sample_rate: int,
        source_numpy_ndarray_dtype: str,
        source_numpy_ndarray_shape: tuple,
        return_full_response: bool = False,
        max_new_tokens: int = 512,
    ):
        senses = self._require_senses("audio_input_inference", "audio")
        uri = self._audio_data_uri(source_numpy_ndarray_to_bytes, sample_rate, source_numpy_ndarray_dtype,
                                   source_numpy_ndarray_shape)
        part = self._audio_part_from_data_uri(uri)
        history = self._normalize_messages_list(messages) if messages else []
        if self.spoken_input == "direct":
            history.append({"role": "user", "content": [{"type": "text", "text": "Listen to this and respond to it:"}, part]})
            clean, safe_max, _ = senses.prepare_budgeted_payload(history, max_new_tokens, True)
            response = senses._complete(senses._chat_payload(clean, safe_max, slot_key="audio", temperature=0.1,
                                                             **self._CHAT_PENALTIES))
        else:
            history.append({"role": "user", "content": self._transcribe_part(part)})
            response = self.inference_and_get_response_object(history, max_new_tokens, temperature=0.1)
        return response if return_full_response else self.get_text_content(response)

    def close(self):
        """Closes both HTTP sessions. The llama-server processes are left running."""
        if getattr(self, "_senses", None) is not None:
            self._senses.close()
        super().close()


class DualInitConfig(InitConfig):
    @staticmethod
    def build(json_config_path: str) -> "DualInitConfig":
        with open(json_config_path, "r") as conf:
            return DualInitConfig(**json.loads(conf.read()))

    def make_server(self, verbose: bool = False) -> Gemma4DualServer:
        return Gemma4DualServer(
            self.gguf_file,
            self.mmproj_file,
            verbose=verbose,
            threads=self.threads,
            server_url=self.llama_server_url,
            api_key=self.llama_server_api_key,
            slot_map=self.slot_map,
            developer_role=self.developer_role,
            chat_template_kwargs=self.chat_template_kwargs,
            request_timeout=self.request_timeout,
            startup_timeout=self.startup_timeout,
            media_url=self.extra.get("media_server_url"),
            media_api_key=self.extra.get("media_server_api_key"),
            spoken_input=self.extra.get("spoken_input", "transcribe"),
            media_startup_timeout=float(self.extra.get("media_startup_timeout", 120)),
        )
