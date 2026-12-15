# Void desk · David to Stephen and Andy · 2026-12-14

The Void desk works end to end on this ThinkPad. Launch it with `bin/void_desk`. Nothing is committed.

## Tested in the real window (DevTools on 127.0.0.1:9226)

- **Startup:** the desk starts llama-server (CPU), then the broker on 127.0.0.1:3190. Seven GGUF files show in the model picker.
- **Read tool:** a list_dir turn renders its card and saves the reply to void.db.
- **Command:** a run_command turn shows the Allow/Deny card, and the command runs after Allow.
- **Full autonomy:** a command runs with no card.
- **Voice:** Pocket TTS speaks the replies.
- **Model switch:** switching to Q3_K_M restarts llama-server on the new GGUF, and the next answer comes from Q3.
- **Hub:** the `void-desk` hub agent answered a test message.
- **Shutdown:** closing the window stops all 7 child processes.
- **Tests:** test_void_engine and test_desk_voice give 20 passed and 3 skipped.

## Fixes found on the way

1. **Children killed after loading.** PR_SET_PDEATHSIG fires when the *thread* that forked the child exits, so the broker and llama-server were killed once the loading thread ended. void_runtime now forks every child from one long-lived spawner thread.
2. **First call reset.** The broker's port opens before requestLoop, so a TCP readiness check passed too early. Readiness is now a Pyro `_pyroBind` ping.
3. **llama-server segfault under the desk.** The bundled build has a Vulkan backend; it put compute buffers on the 2 GB Quadro that the window uses and crashed. The fix:
   - pass `-dev none` when gpu_layers is 0;
   - drop the desk's VK_* and QtWebEngine variables from the children's environment.
4. **Slow broker startup.** The warm-up took 3 min 22 s on the CPU. I added an optional `"warmup": false` key to bin/gemma-server.start; the default stays true.
5. **Replies appended to the previous reply.** Shared page bug in `gideon_desk/app.js`: text blocks are keyed by message id, and Gemma/Void ids (`step-N`) repeat every turn, so a new reply was appended to the last one. Blocks now clear at the end of each turn. This fixes the Gemma desk too.

## Speed (i7-6700HQ, 26B-A4B Q4_K_M)

- Generation runs at about 6.8 tokens/s with `-t 4` (one thread per core). `-t 8` gives 2.2 tokens/s.
- Prompt reading is only about 5–10 tokens/s. The system text and tools come to roughly 700 tokens, which takes 2–3 minutes to read. void_acp reads them into llama-server's cache as soon as the model loads.
- After that, a short turn answers in 2–10 s and a tool turn in about 30 s.
- With two slots (`-np 2`), the desk and the hub agent each keep their own cache.

## Open

- The page only draws text when the window is on screen (requestAnimationFrame). DevTools screenshots hang while it is hidden, so I could not take a visual check.
- No image input yet: `mmproj` is empty in configs/init.void-desk.json.
- The first message after a cold start, or after a model switch, waits for the cache warm-up.
