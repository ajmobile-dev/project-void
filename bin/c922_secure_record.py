#!/usr/bin/env python
import sys
import gi

# Initialize GStreamer repository
gi.require_version("Gst", "1.0")
from gi.repository import Gst, GLib

# --- Structured Hardware Device Map ---
AVAILABLE_CAMERAS = {
    "1": {
        "name": "C922 Pro Stream Webcam",
        "node": "/dev/video3",
        "format": "image/jpeg",  # Onboard hardware compression
    },
    "2": {
        "name": "BRIO 300",
        "node": "/dev/video5",
        "format": "image/jpeg",  # High resolution streaming capability
    },
    "3": {
        "name": "Logitech BRIO",
        "node": "/dev/video7",
        "format": "image/jpeg",  # 4K/1080p stream bandwidth tracking
    },
    "4": {
        "name": "Integrated Camera",
        "node": "/dev/video1",
        "format": "video/x-raw",  # Built-in internal sensor baseline
    },
}


def camera_selection_menu():
    print("\n--- System Camera Selection Menu ---")
    for key, cam in AVAILABLE_CAMERAS.items():
        print(f" [{key}] {cam['name']} -> ({cam['node']})")

    while True:
        choice = input("\nSelect camera target index to initialize (or 'q' to exit): ").strip()
        if choice.lower() == "q":
            sys.exit(0)
        if choice in AVAILABLE_CAMERAS:
            return AVAILABLE_CAMERAS[choice]
        print("[!] Invalid index selection. Please choose an option from the menu list.")


def main():
    # 1. Interactive Selection Pass
    selected_cam = camera_selection_menu()

    # 2. Extract specific path constraints for the target selection
    video_device = selected_cam["node"]
    pixel_format = selected_cam["format"]
    output_file = f"{selected_cam['name'].replace(' ', '_').lower()}_capture.mkv"

    # Initialize GStreamer context
    Gst.init(None)

    # 3. Handle processing blocks based on the sensor's pixel capability
    # Integrated cameras usually don't emit MJPEG natively; they use raw streams.
    if pixel_format == "image/jpeg":
        video_parse_bin = "jpegdec ! videoconvert"
    else:
        video_parse_bin = "videoconvert"

    # 4. Construct the parameterized dynamic hardware string pipeline description
    pipeline_str = (
        f"v4l2src device={video_device} io-mode=mmap ! "
        f"{pixel_format}, width=1920, height=1080, framerate=30/1 ! "
        f"{video_parse_bin} ! queue ! x264enc bitrate=4000 speed-preset=ultrafast tune=zerolatency ! "
        f"mux.video_0 "
        f"pulsesrc ! queue ! audioconvert ! audioresample ! lamemp3enc bitrate=192 ! "
        f"mux.audio_0 "
        f"matroskamux name=mux ! filesink location={output_file}"
    )

    print(f"\n[*] Instantiating execution pipeline for: {selected_cam['name']}")
    print(f"[*] Command Target String:\n    {pipeline_str}\n")

    try:
        pipeline = Gst.parse_launch(pipeline_str)
    except Exception as e:
        print(f"[X] GStreamer parsing failed: {e}")
        return

    loop = GLib.MainLoop()
    bus = pipeline.get_bus()
    bus.add_signal_watch()

    def on_bus_message(bus, message):
        msg_type = message.type
        if msg_type == Gst.MessageType.EOS:
            print("[✓] End-of-Stream received safely.")
            loop.quit()
        elif msg_type == Gst.MessageType.ERROR:
            err, debug = message.parse_error()
            print(f"[X] Kernel hardware pipeline error: {err} \n[Debug Info]: {debug}")
            loop.quit()

    bus.connect("message", on_bus_message)

    # Begin hardware tracking flow
    pipeline.set_state(Gst.State.PLAYING)
    print(f"[✓] Recording started! Syncing to file target: '{output_file}'...")

    def stop_recording():
        print("\n[*] Timeout elapsed. Writing file indexing blocks down to file...")
        pipeline.send_event(Gst.Event.new_eos())
        return False

    # Track operational duration window
    GLib.timeout_add_seconds(5, stop_recording)

    try:
        loop.run()
    except KeyboardInterrupt:
        print("\n[!] Recording interrupted by user. Cleaning up pipelines...")
        pipeline.send_event(Gst.Event.new_eos())
        loop.run()
    finally:
        pipeline.set_state(Gst.State.NULL)
        bus.remove_signal_watch()
        print(f"[✓] Hardware device handle for {video_device} detached smoothly.\n")


if __name__ == "__main__":
    main()
