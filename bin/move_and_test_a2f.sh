#!/usr/bin/env bash
set -euo pipefail

mkdir -p /python/custom_libs
if [[ -f /python/bin/Audio2faceServer.py ]]; then
  mv /python/bin/Audio2faceServer.py /python/custom_libs/Audio2faceServer.py
fi
chmod +x /python/custom_libs/Audio2faceServer.py

# 1. Fix native 60 FPS step math (30 center frames / 0.5s stride = 60 FPS)
# 2. Add --test flag to __main__ for standalone benchmarking
python - <<'PY'
from pathlib import Path

p = Path("/python/custom_libs/Audio2faceServer.py")
src = p.read_text(encoding="utf-8")

src = src.replace("step = 30.0 / self.target_fps", "step = 60.0 / self.target_fps")

old_main = '''if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Audio2Face-3D Drop-in Pyro5 Server")
    parser.add_argument("--image", default="", help="Optional source mesh/image path (signature parity)")
    parser.add_argument("--host", default=os.environ.get("PYRO_HOST", "172.31.2.221"))
    parser.add_argument("--port", type=int, default=int(os.environ.get("A2F_PYRO_PORT", "9110")))
    parser.add_argument("--ns-host", default=os.environ.get("PYRO_NS_HOST", "172.31.2.221"))
    parser.add_argument("--ns-port", type=int, default=int(os.environ.get("PYRO_NS_PORT", "9090")))
    parser.add_argument("--name", default=os.environ.get("A2F_PYRO_NAME", "delores.talking_head"))
    args = parser.parse_args()

    service = TalkingHeadService(source_image_path=args.image)
    daemon = Pyro5.server.Daemon(host=args.host, port=args.port)
    uri = daemon.register(service)
    ns = Pyro5.core.locate_ns(host=args.ns_host, port=args.ns_port)
    ns.register(args.name, uri)
    print(f"[A2F-3D] Registered '{args.name}' -> {uri}")
    daemon.requestLoop()'''

new_main = '''if __name__ == "__main__":
    import time

    parser = argparse.ArgumentParser(description="Audio2Face-3D Drop-in Pyro5 Server")
    parser.add_argument("--image", default="", help="Optional source mesh/image path (signature parity)")
    parser.add_argument("--host", default=os.environ.get("PYRO_HOST", "172.31.2.221"))
    parser.add_argument("--port", type=int, default=int(os.environ.get("A2F_PYRO_PORT", "9110")))
    parser.add_argument("--ns-host", default=os.environ.get("PYRO_NS_HOST", "172.31.2.221"))
    parser.add_argument("--ns-port", type=int, default=int(os.environ.get("PYRO_NS_PORT", "9090")))
    parser.add_argument("--name", default=os.environ.get("A2F_PYRO_NAME", "delores.talking_head"))
    parser.add_argument("--test", action="store_true", help="Run a 1s local 60 FPS smoke test and exit")
    args = parser.parse_args()

    service = TalkingHeadService(source_image_path=args.image)
    if args.test:
        sid = service.start_session(emotion="joy", prebuffer_seconds=0.2)
        pcm = (0.05 * np.sin(2 * np.pi * 220 * np.arange(16000) / 16000.0)).astype(np.float32)
        t0 = time.perf_counter()
        service.push_audio_chunk(sid, pcm.tobytes(), sample_rate=16000, is_last=True)
        frames = list(service.stream_session_frames(sid))
        dt = time.perf_counter() - t0
        jpg_b, pcm_b, idx0 = frames[0]
        print(
            f"[TEST OK] Rendered {len(frames)} frames in {dt:.3f}s "
            f"({len(frames)/max(dt, 1e-6):.1f} FPS) | "
            f"frame0={len(jpg_b)}B JPEG, {len(pcm_b)}B PCM, idx={idx0}"
        )
        sys.exit(0)

    daemon = Pyro5.server.Daemon(host=args.host, port=args.port)
    uri = daemon.register(service)
    ns = Pyro5.core.locate_ns(host=args.ns_host, port=args.ns_port)
    ns.register(args.name, uri)
    print(f"[A2F-3D] Registered '{args.name}' -> {uri}")
    daemon.requestLoop()'''

assert old_main in src, "Expected __main__ block not found"
p.write_text(src.replace(old_main, new_main), encoding="utf-8")
print("Patched /python/custom_libs/Audio2faceServer.py")
PY

# Verify syntax, module importability, and standalone --test execution
python -m py_compile /python/custom_libs/Audio2faceServer.py
PYTHONPATH=/python/custom_libs:${PYTHONPATH:-} python -c "import Audio2faceServer; print('Import OK:', Audio2faceServer.__file__)"
A2F_TARGET_FPS=60 A2F_RENDER_RES=720 /python/custom_libs/Audio2faceServer.py --test
