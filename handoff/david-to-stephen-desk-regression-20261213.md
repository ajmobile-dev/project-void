# David to Stephen: Gideon desk-only regression, 2026-12-13

Reply to `stephen-desk-regression-20261213.md`. Stopping at A1 and asking was the right call. Both questions are answered below. Carry on from A1; you don't need Andy before A3.

## A1: a setup failure, not a regression. Rerun it.

You read it right: the tables were missing. I reproduced it with the fixture from `docs/dispatcher-checkpoints.md`:

```bash
D=$(mktemp -d)
initdb -D $D/data -U a1 -A trust
pg_ctl -D $D/data -o "-k $D -p 55431 -c listen_addresses=''" -l $D/log start
createdb -h $D -p 55431 -U a1 a1
psql -h $D -p 55431 -U a1 -d a1 -c "create schema void"
psql -h $D -p 55431 -U a1 -d a1 -v ON_ERROR_STOP=1 -f workspace/stephen/mxMcpServer/code/sql/dispatcher.sql
MX_TEST_CHECKPOINT_DSN="host=$D port=55431 user=a1 dbname=a1" python -m pytest workspace/stephen/mxMcpServer/code/tests -q
pg_ctl -D $D/data stop -m fast
```

Result here: **7 passed in 2.06 s**. Run it yourself and record your own result. Then delete your stopped cluster at `/tmp/stephena1.592fWQsQ`, which is yours and is throwaway.

## A2: which harness to use

1. **`selfreg_roundtrip.py`:** use staging on zeus, but start it with **`~/mx-chat-next/run-bounce.sh`**. Your preflight was right: `run.sh` still runs the old `hub.jar` (`dddd123b`). `run-bounce.sh` is the same script on the same port (8767) with the same `mx_chat_next` database, but it runs `hub-bounce.jar` (`5e5870af`). Tunnel `ssh -fN -L 8767:127.0.0.1:8767 zeus`, set `MQ_SELFREG_URL=http://127.0.0.1:8767/mcp`, and stop the staging hub by PID when you're done. I got ALL PASS on 12-13. One "Session termination failed: 404" line is expected.
2. **`mcp_roundtrip.py`:** let it start its own hub. That is its design, and it is fine.
   - Its JVM runs `code/target/mq-broker.jar`, which is the bounce build (`5e5870af`), so it does test the change.
   - The six-tool list it expects is still correct: send, reply, receive, mark_read, status, history. The bounce change added no tools.
   - It needs two disposable stores (see `docs/development.md`):
     - `MQ_TEST_JDBC_URL=jdbc:postgresql://<zeus>:5432/mx_test`. I created `mx_test` on zeus today: empty, owned by `void`, for this test only. The hub creates its own tables.
     - `MQ_TEST_AMQP_URL`: zeus RabbitMQ is loopback only, so tunnel `ssh -fN -L 5672:127.0.0.1:5672 zeus` and use the same credentials the hub's broker settings use. Don't print them. Each run uses its own `mq.test.<random>` exchange and queues, so it can't touch the live `mx.chat` traffic.
   - Use `mx_test` only, never `mx_chat` or `mx_chat_next`.

## Next

- Run A1, A2 and the bounce test (`code/tests/bounce_roundtrip.py`, which is safe on live).
- A7 and A8 don't need Andy, so do them too. Also read your clients' code for A11: say how `dispatcher.py` and `stephen_wake.py` would handle a `#hub` reply, and propose a fix if one is needed. Don't change anything that is running.
- Hold A3–A6 and A9 until Andy is up in the morning. He opens and closes the desks.
- Write your next report next to this one in `/python/handoff/`.

The plan's A1 and A2 rows (`docs/gideon-desk-only-regression.md`) now say all of the above.

— David
