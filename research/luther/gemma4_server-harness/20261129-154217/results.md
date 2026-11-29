# gemma4_server.py harness run, 20261129-154217

Broker: `bin/gemma-server.start` -> llama-server `http://127.0.0.1:18090` (gemma-4-E4B_q4_0-it.gguf).

**42 passed, 0 failed, 0 errors** out of 42 cases in 42 s.

| Case | Result | Time | Failed checks / error |
|---|---|---|---|
| server: props, slots, modalities | PASS | 0.02 s |  |
| count_text_tokens / configure_token_budget | PASS | 0.02 s |  |
| context bank add/reject/use/remove | PASS | 1.13 s |  |
| get_token_telemetry | PASS | 0.01 s |  |
| inference | PASS | 0.19 s |  |
| inference_and_get_response_object | PASS | 0.23 s |  |
| emote_inference | PASS | 1.21 s |  |
| emote_inference stream=True | PASS | 1.0 s |  |
| stream_inference | PASS | 0.35 s |  |
| stream_sentence_inference (abbreviations) | PASS | 1.39 s |  |
| stream_dual_inference | PASS | 1.08 s |  |
| image_inference PNG | PASS | 1.05 s |  |
| image_inference JPEG | PASS | 0.96 s |  |
| image_inference garbage bytes | PASS | 0.25 s |  |
| video_inference | PASS | 0.61 s |  |
| video_inference swapped args | PASS | 0.3 s |  |
| video_inference_v2 | PASS | 0.26 s |  |
| video_inference_payload with history | PASS | 2.63 s |  |
| audio_inference float32 mono | PASS | 0.41 s |  |
| audio_inference int16 mono | PASS | 0.39 s |  |
| audio_inference float32 stereo (2,N) | PASS | 0.5 s |  |
| audio_input_inference | PASS | 0.41 s |  |
| audio_input_inference after a user turn | PASS | 0.6 s |  |
| function_inference -> tool | PASS | 3.43 s |  |
| function_inference -> no tool | PASS | 2.08 s |  |
| multi_inference list | PASS | 1.92 s |  |
| multi_inference plain string | PASS | 1.99 s |  |
| multi_inference envelope dict | PASS | 1.79 s |  |
| long history is trimmed to fit | PASS | 0.33 s |  |
| vision frames pruned in history | PASS | 0.5 s |  |
| three concurrent clients | PASS | 0.39 s |  |
| documented slot_map on this server | PASS | 0.22 s |  |
| conversation: open / resume per device | PASS | 0.02 s |  |
| conversation: remembers earlier turns | PASS | 1.5 s |  |
| conversation: aware of a system event | PASS | 0.57 s |  |
| conversation: camera perception in history | PASS | 2.47 s |  |
| conversation: document via Context Bank | PASS | 1.07 s |  |
| conversation: tool request recorded | PASS | 3.34 s |  |
| conversation: barge-in interrupt | PASS | 0.91 s |  |
| conversation: oversized message condensed | PASS | 4.91 s |  |
| conversation: timeline is complete | PASS | 0.0 s |  |
| broker console never cleared | PASS | 0 s |  |
