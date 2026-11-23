#!/usr/bin/env python
import os
import subprocess

uid = os.getuid()
subprocess.run(
    ["launchctl", "kickstart", "-k", f"gui/{uid}/com.user.screencapture"],
    check=True
)


