# gemma4_server.py harness run, 20261128-045423

Broker: `bin/gemma-server.start` -> llama-server `http://127.0.0.1:18080` (gemma-4-E2B_q4_0-it.gguf).

**31 passed, 2 failed, 0 errors** out of 33 cases in 18 s.

| Case | Result | Time | Failed checks / error |
|---|---|---|---|
| server: props, slots, modalities | PASS | 0.02 s |  |
| count_text_tokens / configure_token_budget | PASS | 0.02 s |  |
| context bank add/reject/use/remove | PASS | 0.62 s |  |
| get_token_telemetry | PASS | 0.01 s |  |
| inference | PASS | 0.13 s |  |
| inference_and_get_response_object | PASS | 0.18 s |  |
| emote_inference | PASS | 0.55 s |  |
| emote_inference stream=True | PASS | 0.48 s |  |
| stream_inference | PASS | 0.22 s |  |
| stream_sentence_inference (abbreviations) | PASS | 0.84 s |  |
| stream_dual_inference | PASS | 0.6 s |  |
| image_inference PNG | PASS | 1.01 s |  |
| image_inference JPEG | PASS | 1.28 s |  |
| image_inference garbage bytes | PASS | 0.13 s |  |
| video_inference | FAIL | 0.93 s | direction: left to right: Based on the sequence of frames provided, the following movement is observed:

The **red c |
| video_inference swapped args | PASS | 0.27 s |  |
| video_inference_v2 | PASS | 0.18 s |  |
| video_inference_payload with history | PASS | 1.54 s |  |
| audio_inference float32 mono | PASS | 0.26 s |  |
| audio_inference int16 mono | PASS | 0.24 s |  |
| audio_inference float32 stereo (2,N) | PASS | 0.31 s |  |
| audio_input_inference | FAIL | 0.31 s | hears 'banana': The secret word is by arna, the number is 42. |
| audio_input_inference after a user turn | PASS | 0.45 s |  |
| function_inference -> tool | PASS | 1.78 s |  |
| function_inference -> no tool | PASS | 0.94 s |  |
| multi_inference list | PASS | 1.19 s |  |
| multi_inference plain string | PASS | 0.85 s |  |
| multi_inference envelope dict | PASS | 1.08 s |  |
| long history is trimmed to fit | PASS | 0.48 s |  |
| vision frames pruned in history | PASS | 1.05 s |  |
| three concurrent clients | PASS | 0.2 s |  |
| documented slot_map on this server | PASS | 0.14 s |  |
| broker console never cleared | PASS | 0 s |  |
