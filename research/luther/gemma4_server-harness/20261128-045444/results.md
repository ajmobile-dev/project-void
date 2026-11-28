# gemma4_server.py harness run, 20261128-045444

Broker: `bin/gemma-server.start` -> llama-server `http://127.0.0.1:18081` (gemma-4-E4B_q4_0-it.gguf).

**33 passed, 0 failed, 0 errors** out of 33 cases in 30 s.

| Case | Result | Time | Failed checks / error |
|---|---|---|---|
| server: props, slots, modalities | PASS | 0.02 s |  |
| count_text_tokens / configure_token_budget | PASS | 0.01 s |  |
| context bank add/reject/use/remove | PASS | 1.4 s |  |
| get_token_telemetry | PASS | 0.01 s |  |
| inference | PASS | 0.22 s |  |
| inference_and_get_response_object | PASS | 0.24 s |  |
| emote_inference | PASS | 1.13 s |  |
| emote_inference stream=True | PASS | 1.02 s |  |
| stream_inference | PASS | 0.36 s |  |
| stream_sentence_inference (abbreviations) | PASS | 1.23 s |  |
| stream_dual_inference | PASS | 1.05 s |  |
| image_inference PNG | PASS | 1.2 s |  |
| image_inference JPEG | PASS | 1.1 s |  |
| image_inference garbage bytes | PASS | 0.2 s |  |
| video_inference | PASS | 0.55 s |  |
| video_inference swapped args | PASS | 0.42 s |  |
| video_inference_v2 | PASS | 0.26 s |  |
| video_inference_payload with history | PASS | 2.58 s |  |
| audio_inference float32 mono | PASS | 0.45 s |  |
| audio_inference int16 mono | PASS | 0.39 s |  |
| audio_inference float32 stereo (2,N) | PASS | 0.46 s |  |
| audio_input_inference | PASS | 0.45 s |  |
| audio_input_inference after a user turn | PASS | 0.59 s |  |
| function_inference -> tool | PASS | 3.66 s |  |
| function_inference -> no tool | PASS | 2.09 s |  |
| multi_inference list | PASS | 2.32 s |  |
| multi_inference plain string | PASS | 2.05 s |  |
| multi_inference envelope dict | PASS | 1.87 s |  |
| long history is trimmed to fit | PASS | 0.87 s |  |
| vision frames pruned in history | PASS | 0.68 s |  |
| three concurrent clients | PASS | 0.43 s |  |
| documented slot_map on this server | PASS | 0.32 s |  |
| broker console never cleared | PASS | 0 s |  |
