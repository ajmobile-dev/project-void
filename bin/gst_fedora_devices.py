#!/usr/bin/env python
import sys
import gi

# Initialize GStreamer repository
gi.require_version("Gst", "1.0")
from gi.repository import Gst


def main():
    # Initialize GStreamer context
    Gst.init(None)

    # 1. Instantiate GStreamer Device Monitor
    monitor = Gst.DeviceMonitor.new()

    # 2. Add filters matching standard Linux V4L2 capability caps
    caps = Gst.Caps.from_string("video/x-raw; video/x-h264; image/jpeg")
    monitor.add_filter("Video/Source", caps)

    # 3. Request a sync probe from the Udev/V4L2 hardware monitor layer
    devices = monitor.get_devices()

    if not devices:
        print(
            "[!] No video devices returned by GStreamer. Verify your user is in the 'video' group."
        )
        return

    print("--- Fedora 44 / GStreamer Hardware Device Node Map ---")

    camera_map = {}

    for device in devices:
        display_name = device.get_display_name()
        properties = device.get_properties()

        if not properties:
            continue

        # Extract native paths
        # Under newer GStreamer versions on Fedora, device.path or api.v4l2.path map the nodes
        dev_node = properties.get_string("api.v4l2.path") or properties.get_string(
            "device.path"
        )
        sys_path = properties.get_string("sysfs.path")

        # Fallback grouping mechanism if sysfs path isn't exposed
        group_key = sys_path if sys_path else display_name

        if group_key not in camera_map:
            camera_map[group_key] = {
                "name": display_name,
                "nodes": [],
                "media_device": None,
            }

        if dev_node and dev_node not in camera_map[group_key]["nodes"]:
            camera_map[group_key]["nodes"].append(dev_node)

        # Catch media controller mappings if exposed in plugins-bad structures
        if properties.has_field("device.media_device"):
            camera_map[group_key]["media_device"] = properties.get_string(
                "device.media_device"
            )

    # 4. Enforce strict structural print formatting to mirror v4l2-ctl output
    for key, info in camera_map.items():
        # Clean up the hardware bus suffix string for clean layout display
        bus_info = key.split("/")[-1] if "/" in key else "USB Stream"
        print(f"\n{info['name']} ({bus_info}):")

        # De-duplicate and sort paths sequentially (/dev/video3, /dev/video4)
        for node in sorted(list(set(info["nodes"]))):
            print(f"\t{node}")

        if info["media_device"]:
            print(f"\t{info['media_device']}")


if __name__ == "__main__":
    main()
