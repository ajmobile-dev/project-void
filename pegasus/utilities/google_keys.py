"""Where the Google API key comes from.

The hosts set ``GOOGLE_SERVICES_SPI_KEY`` (sic) in /etc/profile.d/ajmobile_env.sh,
while the scripts' error messages asked for GOOGLE_MAPS_API_KEY and the Gemini
tools read GEMINI_API_KEY / GOOGLE_API_KEY. All of them are accepted, in this
order, so no host needs reconfiguring. Keys are never accepted as arguments.

Author: Beck (Claude, Claude Code), 2026-11-27.
"""

from __future__ import annotations

import os

MAPS_KEY_VARS = ("GOOGLE_SERVICES_SPI_KEY", "GOOGLE_SERVICES_API_KEY", "GOOGLE_MAPS_API_KEY", "GOOGLE_API_KEY")
GEMINI_KEY_VARS = ("GEMINI_API_KEY", "GOOGLE_API_KEY")


def google_key(names: tuple[str, ...] = MAPS_KEY_VARS) -> str:
    for name in names:
        value = os.environ.get(name)
        if value:
            return value
    raise RuntimeError(f"[missing_key] set one of {', '.join(names)}")
