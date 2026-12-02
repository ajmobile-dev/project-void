"""Google AI, News RSS, and Weather integration bridge for argon4-mcp."""

from __future__ import annotations

import dataclasses
import importlib.util
import json
import os
import re
import urllib.error
import urllib.request
from pathlib import Path
from types import ModuleType
from typing import Any

from .config import WorkspaceConfig

ENV_PROFILE_PATH = "/etc/profile.d/ajmobile_env.sh"

_AI_KEY_ENV_NAMES = (
    "AI_STUDIO_API_KEY",
    "GEMINI_API_KEY",
    "GEMINI_PRO_API_KEY",
    "GOOGLE_API_KEY",
    "GOOGLE_SERVICES_API_KEY",
    "GOOGLE_SERVICES_SPI_KEY",
)

_SERVICES_KEY_ENV_NAMES = (
    "GOOGLE_SERVICES_API_KEY",
    "GOOGLE_SERVICES_SPI_KEY",
    "GOOGLE_MAPS_API_KEY",
    "GOOGLE_API_KEY",
)


def load_host_env_profile(profile_path: str = ENV_PROFILE_PATH) -> None:
    """Load key=value exports from /etc/profile.d/ajmobile_env.sh without overriding existing env."""
    p = Path(profile_path)
    if not p.is_file():
        return
    export_re = re.compile(r"^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*)\s*$")
    try:
        for line in p.read_text(encoding="utf-8", errors="ignore").splitlines():
            stripped = line.strip()
            if not stripped or stripped.startswith("#"):
                continue
            match = export_re.match(stripped)
            if not match:
                continue
            key, val = match.group(1), match.group(2).strip()
            if (val.startswith('"') and val.endswith('"')) or (
                val.startswith("'") and val.endswith("'")
            ):
                val = val[1:-1]
            os.environ.setdefault(key, val)
    except OSError:
        return


def _resolve_key(env_names: tuple[str, ...]) -> tuple[str | None, str | None]:
    for name in env_names:
        val = os.environ.get(name, "").strip()
        if val:
            return name, val
    return None, None


def _load_custom_module(custom_libs_dir: str, filename: str, module_name: str) -> ModuleType:
    target = Path(custom_libs_dir) / filename
    if not target.is_file():
        raise FileNotFoundError(f"Helper module not found: {target}")
    spec = importlib.util.spec_from_file_location(module_name, target)
    if spec is None or spec.loader is None:
        raise ImportError(f"Could not create module spec for {target}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class GoogleServicesBridge:
    """Connects argon4-mcp to Google GenAI, local LLM fallback, and project-void custom_libs."""

    def __init__(self, config: WorkspaceConfig) -> None:
        self.config = config
        load_host_env_profile()

    def status(self) -> dict[str, Any]:
        """Return non-secret diagnostics for doctor output."""
        ai_key_name, _ = _resolve_key(_AI_KEY_ENV_NAMES)
        svc_key_name, _ = _resolve_key(_SERVICES_KEY_ENV_NAMES)

        has_genai = False
        try:
            from google import genai  # noqa: F401

            has_genai = True
        except Exception:
            has_genai = False

        custom_dir = Path(self.config.custom_libs_dir)
        rss_path = custom_dir / "google_rss_call.py"
        weather_path = custom_dir / "google_weather_call.py"

        return {
            "llm_backend": self.config.llm_backend,
            "google_model": self.config.google_model,
            "local_llm_endpoint": self.config.local_llm_endpoint,
            "google_genai_sdk": has_genai,
            "ai_key_source": ai_key_name,
            "services_key_source": svc_key_name,
            "custom_libs_dir": str(custom_dir),
            "google_rss_available": rss_path.is_file(),
            "google_weather_available": weather_path.is_file(),
        }

    def diagnose_failure(
        self,
        *,
        command: str,
        exit_code: int = 1,
        stderr: str = "",
        stdout: str = "",
    ) -> dict[str, Any]:
        """Generate an LLM-backed diagnosis using Google GenAI with local OpenAI-compatible fallback."""
        prompt = (
            "Diagnose and repair the following failed bash command. "
            "Be concise: state the root cause and provide the corrected command.\n\n"
            f"Command: {command}\n"
            f"Exit Code: {exit_code}\n"
            f"STDERR:\n{stderr.strip() or '(empty)'}\n"
            f"STDOUT:\n{stdout.strip() or '(empty)'}"
        )

        backend = self.config.llm_backend.lower()
        errors: list[str] = []

        if backend in {"auto", "google"}:
            key_name, api_key = _resolve_key(_AI_KEY_ENV_NAMES)
            if api_key:
                try:
                    from google import genai

                    client = genai.Client(api_key=api_key)
                    resp = client.models.generate_content(
                        model=self.config.google_model,
                        contents=prompt,
                    )
                    text = (getattr(resp, "text", None) or "").strip()
                    return {
                        "backend_used": "google_genai",
                        "key_source": key_name,
                        "model": self.config.google_model,
                        "diagnosis": text,
                        "diagnostic_prompt": prompt,
                    }
                except Exception as exc:  # noqa: BLE001
                    errors.append(f"google_genai: {exc}")
            else:
                errors.append("google_genai: no API key found in environment")

        if backend in {"auto", "local"} and self.config.local_llm_endpoint:
            try:
                body = json.dumps(
                    {
                        "model": self.config.local_llm_model,
                        "messages": [
                            {"role": "system", "content": "You are a concise Linux shell debugger."},
                            {"role": "user", "content": prompt},
                        ],
                        "temperature": 0.2,
                    }
                ).encode("utf-8")
                req = urllib.request.Request(
                    self.config.local_llm_endpoint,
                    data=body,
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with urllib.request.urlopen(req, timeout=20) as resp:
                    data = json.loads(resp.read().decode("utf-8"))
                choices = data.get("choices") or []
                text = ""
                if choices:
                    text = (choices[0].get("message") or {}).get("content", "").strip()
                return {
                    "backend_used": "local_llm",
                    "model": self.config.local_llm_model,
                    "diagnosis": text,
                    "diagnostic_prompt": prompt,
                }
            except Exception as exc:  # noqa: BLE001
                errors.append(f"local_llm: {exc}")

        return {
            "backend_used": "fallback_prompt_only",
            "model": None,
            "diagnosis": None,
            "diagnostic_prompt": prompt,
            "errors": errors,
        }

    def fetch_news(
        self,
        *,
        query: str | None = None,
        topic: str | None = None,
        max_items: int = 5,
    ) -> dict[str, Any]:
        """Fetch Google News RSS entries using project-void's custom_libs/google_rss_call.py."""
        mod = _load_custom_module(
            self.config.custom_libs_dir,
            "google_rss_call.py",
            "argon4_google_rss_call",
        )
        limit = max(1, min(int(max_items), 25))
        if query and query.strip():
            raw_entries = mod.fetch_google_news(query.strip(), max_items=limit)
            mode = "search"
            target = query.strip()
        else:
            chosen_topic = (topic or "TECHNOLOGY").strip().upper()
            raw_entries = mod.feed(chosen_topic, max_items=limit)
            mode = "topic"
            target = chosen_topic

        items: list[dict[str, str]] = []
        for entry in raw_entries:
            source_obj = entry.get("source") if isinstance(entry, dict) else getattr(entry, "source", None)
            source_title = ""
            if isinstance(source_obj, dict):
                source_title = str(source_obj.get("title", ""))
            elif source_obj is not None:
                source_title = str(getattr(source_obj, "title", ""))
            items.append(
                {
                    "title": str(entry.get("title", "") if isinstance(entry, dict) else getattr(entry, "title", "")),
                    "link": str(entry.get("link", "") if isinstance(entry, dict) else getattr(entry, "link", "")),
                    "published": str(
                        entry.get("published", "") if isinstance(entry, dict) else getattr(entry, "published", "")
                    ),
                    "source": source_title,
                }
            )
        return {"mode": mode, "target": target, "count": len(items), "items": items}

    def fetch_weather(self, *, city: str, units: str = "IMPERIAL") -> dict[str, Any]:
        """Fetch live weather via project-void's custom_libs/google_weather_call.py."""
        if not city or not city.strip():
            raise ValueError("city is required")
        key_name, api_key = _resolve_key(_SERVICES_KEY_ENV_NAMES)
        if not api_key:
            raise RuntimeError(
                "No Google Services/Maps API key found "
                "(expected GOOGLE_SERVICES_API_KEY, GOOGLE_SERVICES_SPI_KEY, or GOOGLE_MAPS_API_KEY)."
            )
        mod = _load_custom_module(
            self.config.custom_libs_dir,
            "google_weather_call.py",
            "argon4_google_weather_call",
        )
        unit_norm = "METRIC" if str(units).strip().upper() == "METRIC" else "IMPERIAL"
        report = mod.get_city_weather(city.strip(), api_key, units=unit_norm)
        result = dataclasses.asdict(report)
        result["key_source"] = key_name
        return result
