"""Prompt and message templates collected from the inference experiments.

* ``context_qa``: inference_clients/inference-pipeline.py (bloomz QA prompt)
  and inference_client.py (system + context + question messages).
* ``rag_messages``: rag_llama-3.2/_test2, pipeline_simple and
  inference_clients/inference_client2.py.
* ``tool_call_messages``: inference_clients/_llama_message_templates.py.

All functions are pure and return JSON-serializable lists/strings.

Author: Beck (Claude, Claude Code), 2026-11-26.
"""

from __future__ import annotations

import json

IDK = "If you don't know the answer, say \"I don't know.\""


def context_qa_prompt(question: str, context: str) -> str:
    """Plain-text prompt for base (non-chat) models."""
    return (
        "Instructions: Answer the question based on the given context.\n"
        f"Context: {context}\n"
        f"Question: {question}\n"
        "Answer:"
    )


def context_qa_messages(question: str, context: str = "") -> list[dict]:
    messages = [{"role": "system", "content": f"Follow the instructions. {IDK}"}]
    if context:
        messages.append({"role": "system", "content": f"Context: {context}"})
    messages.append({"role": "user", "content": question})
    return messages


def rag_messages(question: str, passages: list[str]) -> list[dict]:
    context = "\n".join(p.strip() for p in passages if p and p.strip())
    return [
        {"role": "system", "content": "You are a helpful assistant. Answer the question using only "
                                      f"the context below. {IDK}\n\nContext:\n{context}"},
        {"role": "user", "content": question},
    ]


def tool_call_messages(question: str, tools: list[dict]) -> list[dict]:
    """Prompt-based tool calling for models without native tool support."""
    return [
        {"role": "system", "content": "You are a helpful assistant with access to the following tools. "
                                      "Respond with a JSON tool call request if you need to use them: "
                                      f"{json.dumps(tools)}"},
        {"role": "user", "content": question},
    ]


WEATHER_TOOL_EXAMPLE = {
    "type": "function",
    "function": {
        "name": "get_weather",
        "description": "Get the current weather for a given location",
        "parameters": {
            "type": "object",
            "properties": {"location": {"type": "string", "description": "The city and state, e.g. New York, NY"}},
            "required": ["location"],
        },
    },
}
