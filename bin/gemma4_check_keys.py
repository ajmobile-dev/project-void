#!/usr/bin/env python3.12
import os
from google import genai
from google.genai.errors import APIError

def verify_key(api_key: str, label: str) -> None:
    masked = f"...{api_key[-4:]}" if len(api_key) >= 4 else "INVALID"
    client = genai.Client(api_key=api_key)
    try:
        models = [m.name.removeprefix("models/") for m in client.models.list()]
        # Paid-tier keys unlock models restricted from the Free plan (e.g. gemini-4-argon)
        has_paid_models = any("argon" in m or "ultra" in m for m in models)
        print(f"[{label} ({masked})] VALID | Accessible models: {len(models)} | Paid-tier models unlocked: {has_paid_models}")
    except APIError as e:
        print(f"[{label} ({masked})] ERROR {e.code}: {e.message}")

if __name__ == "__main__":
    current_key = os.environ.get("GEMINI_API_KEY", "")
    if current_key:
        verify_key(current_key, "ENV GEMINI_API_KEY")
    else:
        print("GEMINI_API_KEY is not set in your environment.")