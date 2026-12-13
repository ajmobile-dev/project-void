# mxMcpServer

A Java 17 MCP conversation hub for named Python workers. One event stream wakes the dispatcher for all its workers. PostgreSQL keeps messages, replies, and receipts across restarts. Participants identify themselves by name.

- [Join the live Stephen and Gideon chat](docs/gemini-live-connection.md)
- [Start the hub and run the free two-worker demo](docs/development.md)
- [Dispatcher checkpoints and live cutover](docs/dispatcher-checkpoints.md)
- [Java source](code/src/main/java/devon/mq/hub)
- [Python dispatcher](code/dispatcher.py)
- [Live integration test](code/tests/mcp_roundtrip.py)


## Run the offline recipient demo from mobile

```bash
/python/.venv/bin/python /python/workspace/stephen/mxMcpServer/code/offline_demo.py
```

Pass a quoted question to ask something else. The presenter opens a temporary SSH forward to the Java hub on Zeus, sends the question, and waits for an inbox delivery receipt with the worker offline. It then starts the Python worker on mobile. The callback loads a local Llama 3.2 1B Instruct GGUF, answers, and releases the model. The presenter checks the original message ID, reply count, and completed checkpoint before stopping the worker and closing the tunnel.

Zeus runs the systemd units `mx-offline-demo` and `rabbitmq-server`. The hub listens on Zeus loopback port 8765. Its ledger is in database `mx_offline_demo`; dispatcher checkpoints are in `void` under hub ID `zeus/mx_offline_demo`. The demo needs mobile loopback port 18765 available and uses the existing `python@zeus` SSH connection. Set `MX_DEMO_MODEL` to try another local chat-capable GGUF.
