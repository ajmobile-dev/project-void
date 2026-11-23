#!/usr/bin/env python

import concurrent.futures
import json
import os
import sys
from typing import Any
from google import genai
from google.genai import types
from google.genai.errors import APIError

__all__ = ["google_service", "get_services", "list_usable_services"]


class google_service:
    def __init__(self, **kwargs: Any):
        self.model_id: str = str(kwargs.get("model_id", ""))
        self.input_limit: int = int(kwargs.get("input_limit", 0))
        self.output_limit: int = int(kwargs.get("output_limit", 0))
        self.total_tokens: int = int(
            kwargs.get("total_tokens", self.input_limit + self.output_limit)
        )
        self.supported_api_actions: list[str] = list(
            kwargs.get("supported_api_actions", [])
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "model_id": self.model_id,
            "input_limit": self.input_limit,
            "output_limit": self.output_limit,
            "total_tokens": self.total_tokens,
            "supported_api_actions": self.supported_api_actions,
        }

    def to_json(self) -> str:
        return json.dumps(self.to_dict())

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "google_service":
        return cls(**data)

    def __getstate__(self) -> dict[str, Any]:
        return self.to_dict()

    def __setstate__(self, state: dict[str, Any]) -> None:
        self.__init__(**state)

    def __repr__(self) -> str:
        return f"google_service({self.to_dict()!r})"

    @staticmethod
    def list_usable_services(
        api_key: str | None = None,
        verify_live: bool = False,
        timeout_sec: float = 5.0,
    ) -> list["google_service"]:
        return list_usable_services(
            api_key=api_key,
            verify_live=verify_live,
            timeout_sec=timeout_sec,
        )


def get_services(api_key: str) -> list[google_service]:

    client = genai.Client(api_key=api_key)

    services: list[google_service] = []
    for model in client.models.list():
        name = (model.name or "").removeprefix("models/")
        in_limit = model.input_token_limit or 0
        out_limit = model.output_token_limit or 0
        total_limit = in_limit + out_limit

        actions = (
            getattr(model, "supported_actions", None)
            or getattr(model, "supported_generation_methods", None)
            or []
        )

        services.append(
            google_service(
                model_id=name,
                input_limit=in_limit,
                output_limit=out_limit,
                total_tokens=total_limit,
                supported_api_actions=list(actions),
            )
        )

    return services


def _probe_single_service(
    key: str | None, svc: google_service, timeout_ms: int
) -> bool:
    """Thread-isolated, strict-timeout probe."""
    try:
        # Isolated client per worker with hard timeout (in ms) so it never hangs
        client = genai.Client(
            api_key=key,
            http_options=types.HttpOptions(timeout=timeout_ms),
        )

        # Skip deep-research / image-only endpoints on generate_content probes,
        # or use count_tokens which returns in <150ms without starting inference
        if "countTokens" in svc.supported_api_actions and any(
            tag in svc.model_id for tag in ("deep-research", "image", "banana")
        ):
            client.models.count_tokens(model=svc.model_id, contents="ok")
            return True
        elif "generateContent" in svc.supported_api_actions:
            client.models.generate_content(
                model=svc.model_id,
                contents="ok",
                config=types.GenerateContentConfig(max_output_tokens=1),
            )
            return True
        elif "embedContent" in svc.supported_api_actions:
            client.models.embed_content(model=svc.model_id, contents="ok")
            return True
        return False
    except APIError as e:
        msg = str(e.message or "").lower()
        if e.code in (400, 403, 404):
            return False
        if e.code == 429 and ("limit: 0" in msg or "free_tier" in msg):
            return False
        return e.code == 429
    except Exception:
        return False


def list_usable_services(
    api_key,
    verify_live: bool = True,
    timeout_sec: float = 5.0,
    max_workers: int = 8,
) -> list[google_service]:
    """
    Returns accessible services as a list of google_service objects.
    - verify_live=False (default): Instant return using models.list() (like your first script).
    - verify_live=True: Concurrently probes models with a hard per-request timeout so it never hangs.
    """
    candidates = get_services(api_key=api_key)
    if not verify_live:
        return candidates

    key = (
        api_key
        or os.environ.get("GEMINI_API_KEY")
        or os.environ.get("GOOGLE_API_KEY")
    )
    timeout_ms = int(timeout_sec * 1000)

    usable: list[google_service] = []
    executor = concurrent.futures.ThreadPoolExecutor(max_workers=max_workers)
    try:
        future_to_svc = {
            executor.submit(_probe_single_service, key, svc, timeout_ms): idx
            for idx, svc in enumerate(candidates)
        }
        passed_indices: set[int] = set()
        for future in concurrent.futures.as_completed(future_to_svc):
            idx = future_to_svc[future]
            try:
                if future.result(timeout=timeout_sec + 1.0):
                    passed_indices.add(idx)
            except Exception:
                pass
    finally:
        # wait=False ensures any stalled socket thread never blocks the caller
        executor.shutdown(wait=False, cancel_futures=True)

    return [svc for idx, svc in enumerate(candidates) if idx in passed_indices]


if __name__ == "__main__":
    # Quick CLI sanity check when executed directly

    for s in list_usable_services([os.environ.get("GEMINI_API_KEY"),os.environ.get("GEMINI_PRO_API_KEY")][int(sys.argv[1])]):
        print(f"{s.model_id:<38} | Total Tokens: {s.total_tokens:>10,} | Actions: {', '.join(s.supported_api_actions)}")