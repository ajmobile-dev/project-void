#!/usr/bin/env python3.12
"""
Voice ID through llama-server: one WAV in, {"name": ..., "speech": ...} out, like bin/steve_voice_id.py
but using the GGUF model, its mmproj (audio encoder) and the GGUF LoRA adapter.

Start llama-server with the adapter loaded but not applied globally (each request sets its own scale):

    llama-server -m gemma-4-e2b-it-f16.gguf --mmproj mmproj-gemma-4-e2b-it-f16.gguf \\
        --lora e2b-andy-lora-f16.gguf --lora-init-without-apply --port 8080

Then:
    python bin/steve_voice_id_llamacpp.py --scores clip.wav [more.wav ...]
    python bin/steve_voice_id_llamacpp.py --csv results.csv voice_training/datasets/andy/audio/test/*.wav

How it maps to the transformers version:
  - name:   adapter ON (per-request "lora" scale 1). The model is asked the training prompt and generates
            one token; score = logp(first token of the speaker's name) - logp(first token of "unknown"),
            from the server's top-N log-probabilities. This is a first-token approximation of the
            full-answer score bin/eval_voice_model.py uses, so the threshold must be re-tuned on server
            scores (start at 0 and compare against the transformers results).
  - speech: adapter OFF (scale 0), transcription prompt, normal generation.

Only the standard library is needed (no torch, no transformers).
"""

import argparse
import base64
import csv
import json
import sys
import urllib.request
from pathlib import Path

NAME_PROMPT = "Who is speaking in this audio? Answer with the speaker's name, or \"unknown\" if you don't recognize them."
SPEECH_PROMPT = "Transcribe this audio exactly as spoken. Output only the transcript."
UNKNOWN = "unknown"


def _post(server: str, path: str, payload: dict, timeout: float = 600) -> dict:
    req = urllib.request.Request(server.rstrip("/") + path, data=json.dumps(payload).encode(),
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read())


def _get(server: str, path: str) -> dict | list:
    with urllib.request.urlopen(server.rstrip("/") + path, timeout=30) as r:
        return json.loads(r.read())


class LlamaVoiceID:
    def __init__(self, server="http://127.0.0.1:8080", speaker="andy", threshold=0.0, adapter_id=None,
                 top_n=20, max_new_tokens=256):
        self.server, self.speaker, self.threshold = server, speaker, threshold
        self.top_n, self.max_new_tokens = top_n, max_new_tokens
        adapters = _get(server, "/lora-adapters")
        if not adapters:
            raise SystemExit("llama-server has no LoRA adapter loaded; start it with --lora <adapter.gguf>")
        self.adapter_id = adapter_id if adapter_id is not None else adapters[0]["id"]
        self.first_piece = {w: self._first_piece(w) for w in (speaker, UNKNOWN)}

    def _first_piece(self, word: str) -> str:
        r = _post(self.server, "/tokenize", {"content": word, "with_pieces": True})
        tok = r["tokens"][0]
        return tok["piece"] if isinstance(tok, dict) else str(tok)

    def _chat(self, wav: Path, prompt: str, lora_scale: float, **extra) -> dict:
        audio_b64 = base64.b64encode(Path(wav).read_bytes()).decode()
        payload = {
            "messages": [{"role": "user", "content": [
                {"type": "input_audio", "input_audio": {"data": audio_b64, "format": "wav"}},
                {"type": "text", "text": prompt},
            ]}],
            "temperature": 0,
            "lora": [{"id": self.adapter_id, "scale": lora_scale}],
            **extra,
        }
        return _post(self.server, "/v1/chat/completions", payload)

    def name_score(self, wav) -> tuple[float, str]:
        r = self._chat(wav, NAME_PROMPT, 1.0, max_tokens=1, logprobs=True, top_logprobs=self.top_n)
        choice = r["choices"][0]
        top = choice["logprobs"]["content"][0]["top_logprobs"]
        lp = {t["token"].strip().lower(): t["logprob"] for t in top}
        floor = min(lp.values()) - 1.0 if lp else -100.0  # not in the top N: below everything listed
        def logp(word):
            return lp.get(self.first_piece[word].strip().lower(), floor)
        return logp(self.speaker) - logp(UNKNOWN), choice["message"]["content"]

    def transcribe(self, wav) -> str:
        r = self._chat(wav, SPEECH_PROMPT, 0.0, max_tokens=self.max_new_tokens)
        return (r["choices"][0]["message"]["content"] or "").strip()

    def __call__(self, wav, with_score=False) -> dict:
        score, first = self.name_score(wav)
        out = {"name": self.speaker if score > self.threshold else UNKNOWN, "speech": self.transcribe(wav)}
        if with_score:
            out.update(score=round(score, 3), threshold=self.threshold, first_token=first)
        return out


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("wav", nargs="+")
    ap.add_argument("--server", default="http://127.0.0.1:8080")
    ap.add_argument("--speaker", default="andy")
    ap.add_argument("--threshold", type=float, default=0.0, help="Re-tune on server scores; not the transformers one")
    ap.add_argument("--adapter-id", type=int, default=None, help="Default: the first adapter in /lora-adapters")
    ap.add_argument("--scores", action="store_true")
    ap.add_argument("--no-speech", action="store_true", help="Name only (much faster for batch checks)")
    ap.add_argument("--csv", default=None, help="Also write file, name, score, speech to this CSV")
    args = ap.parse_args()
    vid = LlamaVoiceID(args.server, args.speaker, args.threshold, args.adapter_id)
    print(f"[voice-id-llamacpp] {args.server}, adapter id {vid.adapter_id}, first tokens {vid.first_piece}",
          file=sys.stderr)
    rows = []
    for w in args.wav:
        if args.no_speech:
            score, first = vid.name_score(w)
            res = {"name": args.speaker if score > args.threshold else UNKNOWN, "speech": None,
                   "score": round(score, 3), "first_token": first}
        else:
            res = vid(w, with_score=args.scores or bool(args.csv))
        rows.append({"file": w, **res})
        print(json.dumps(rows[-1], ensure_ascii=False), flush=True)
    if args.csv:
        with open(args.csv, "w", newline="") as f:
            wr = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
            wr.writeheader()
            wr.writerows(rows)


if __name__ == "__main__":
    main()
