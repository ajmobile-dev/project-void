"""
DualGateway: the conversation's IInferenceGateway over a Gemma4DualServer (two llama-servers).

Chat, tools and documents go to the brain, as in GemmaGateway. Camera and image descriptions go straight to
the senses model, without the persona and the conversation: an old description or a chat line must not be
reported as something seen. Face ID's names stay in the request ([scene] present: ..., and drawn on the frames). Spoken audio is written down first (transcribe), so the timeline
holds the words and the brain answers them. Duck typing on the server, like GemmaGateway.
"""

from __future__ import annotations

from .gateway import GemmaGateway, _served_model

EYES = (
    "You are the eyes of an assistant. In one or two short sentences for all the images together, say what is "
    "visible: the main objects with their colours and shapes, any people and what they do, any text. Do not "
    "guess names; a name may be used only if [scene] lists it or it is written in the image."
)


def _media(message: dict) -> list[dict]:
    content = message.get("content")
    return [p for p in content if isinstance(p, dict) and p.get("type") in ("image_url", "input_audio")] \
        if isinstance(content, list) else []


def has_media(messages: list[dict]) -> bool:
    return any(_media(m) for m in messages)


def has_audio(messages: list[dict]) -> bool:
    return any(p.get("type") == "input_audio" for m in messages for p in _media(m))


def for_the_eyes(messages: list[dict]) -> list[dict]:
    """Only the request itself: who face ID recognised ([scene]), then everything from its [camera] /
    [... shared an image] line on, with its media."""
    last = messages[-1]
    text = "\n".join(p.get("text", "") for p in last["content"] if p.get("type") == "text")
    lines = text.split("\n")
    start = next((i for i, line in enumerate(lines) if line.startswith("[camera]") or "shared an image]" in line), None)
    if start is None:
        start = next((i for i, line in enumerate(lines) if line.startswith("[now ")), 0)
    scene = [line for line in lines[:start] if line.startswith("[scene] ")]
    return [{"role": "developer", "content": EYES},
            {"role": "user", "content": [{"type": "text", "text": "\n".join(scene + lines[start:])}, *_media(last)]}]


class DualGateway(GemmaGateway):
    def _senses(self):
        return self.server._senses_ready()

    def supports(self, modality: str) -> bool:
        senses = self._senses()
        return bool(senses is not None and getattr(senses, f"supports_{modality}", False))

    def media_context_tokens(self) -> int:
        senses = self._senses()
        return int(senses.get_effective_n_ctx()) if senses is not None else self.context_tokens()

    def image_tokens(self) -> int:
        senses = self._senses()
        return int((senses or self.server).budget.estimated_tokens_per_image)

    def model_name(self, media: bool = False) -> str:
        senses = self._senses() if media else None
        return _served_model(senses if senses is not None else self.server)

    def transcribe(self, part: dict) -> str:
        return self.server._transcribe_part(part)

    def budget(self, messages, max_new_tokens):
        if has_media(messages) and not has_audio(messages) and self._senses() is not None:
            return self._senses().prepare_budgeted_payload(for_the_eyes(messages), int(max_new_tokens), apply_vision_pruning=False)
        return super().budget(messages, max_new_tokens)          # media in a text turn becomes text in there

    def complete(self, messages, max_new_tokens, slot_key, sampling, timeout=120.0) -> str:
        if not has_media(messages):
            return super().complete(messages, max_new_tokens, slot_key, sampling, timeout)
        senses = self._senses()
        if senses is None:
            raise RuntimeError("[InferenceFailed] the media server is not reachable")
        return GemmaGateway(senses).complete(messages, max_new_tokens, slot_key, sampling, timeout)
