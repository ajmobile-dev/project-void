#!/usr/bin/env python
import os
import re
from typing import Dict, Optional

from traits.observation.expression import dict_items

from _webcam_utils import stream
import time
from typing import Generator


def get_camera_index_by_name(name_keyword: str) -> Optional[int]:
    """
    Scans the Linux sysfs tree to locate the base /dev/videoX node for a camera.

    Filters out metadata/depth endpoints by selecting the lowest integer node
    associated with the requested physical USB device signature.
    """
    base_path = "/sys/class/video4linux"
    if not os.path.exists(base_path):
        return None

    matched_nodes = []
    keyword_lower = name_keyword.lower()

    # Iterate through all populated video4linux device classes
    for node in os.listdir(base_path):
        name_file_path = os.path.join(base_path, node, "name")
        if os.path.exists(name_file_path):
            try:
                with open(name_file_path, "r", encoding="utf-8") as f:
                    device_friendly_name = f.read().strip().lower()

                # Check if this node matches the targeted hardware signature
                if keyword_lower in device_friendly_name:
                    # Parse out the integer index from string paths like 'video3'
                    match = re.search(r"video(\d+)", node)
                    if match:
                        matched_nodes.append(int(match.group(1)))
            except IOError:
                continue

    # Production V4L2 systems allocate multiple endpoints per camera.
    # The lowest node index invariably maps to the standard RGB payload stream.
    return min(matched_nodes) if matched_nodes else None


def discover_logitech_ecosystem() -> Dict[str, int]:
    """Dynamically resolves your current active hardware mapping context."""
    targets = {
        "C922_Webcam": "C922",
        "BRIO_300": "BRIO 300",
        "BRIO_4K": "Logitech BRIO"  # Distinguishes it from the BRIO 300
    }

    resolved_topology = {}
    for label, keyword in targets.items():
        index = get_camera_index_by_name(keyword)
        if index is not None:
            resolved_topology[label] = index

    return resolved_topology





def run_camera_consumer(name: str, index: int) -> None:
    """Consumes the frame generator for a dynamically mapped device index."""
    try:
        print(f"Targeting active payload stream for [{name}] bound to /dev/video{index}")

        # Generator initialization using safe extracted hardware node index
        frame_generator: Generator[bytes, None, None] = stream(device_index=index)

        frame_count = 0
        start_time = time.time()

        for frame_bytes in frame_generator:
            frame_count += 1

            # --- ATTACH MACHINE LEARNING PIPELINE / SAVING ACTIONS HERE ---
            pass
            # --------------------------------------------------------------

            if frame_count % 90 == 0:
                elapsed = time.time() - start_time
                fps = frame_count / elapsed
                print(f"[{name}] Stream Alive | Consumed {frame_count} frames (~{fps:.1f} FPS)")

    except Exception as e:
        print(f"Critical execution fault on stream [{name}]: {e}", exc_info=True)


logitech_cameras = discover_logitech_ecosystem()


def get_webcams()->list[tuple[str,int]]:
    _all:list[tuple[str,int]] = []
    for k,v in logitech_cameras.items(): _all.append((k,v))
    return _all

