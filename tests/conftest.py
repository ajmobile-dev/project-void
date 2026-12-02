"""For every test: no real time servers (void_time uses this computer's clock). tests/void_time turns them back on
for its own fakes."""
import os

os.environ.setdefault("VOID_TIME_SERVERS", "off")
