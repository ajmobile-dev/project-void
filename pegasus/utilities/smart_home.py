"""SmartHomeService: Logitech Harmony hub and Apple TV control.

Pegasus service 8 (Smart home and media devices). Consolidates
custom_libs/harmony_hub.py, bin/_harmony_hub and bin/apple-tv.

Changes:
* Command results are returned (the old code printed "Failed to send
  command" and carried on as if it had worked).
* Apple TV commands are a fixed allowlist of remote-control actions, and the
  device is chosen by name or address instead of "first one found".
* Philips Hue: the repo has only the bridge's credentials file, no control
  code, so there is no Hue method yet (see the Pegasus report).

Author: Beck (Claude, Claude Code), 2026-11-27.
"""

from __future__ import annotations

import asyncio
import json
import socket

from pegasus.common import BeckService, expose, service_method

APPLE_TV_COMMANDS = ("play", "pause", "play_pause", "stop", "next", "previous", "volume_up", "volume_down",
                     "up", "down", "left", "right", "select", "menu", "home", "turn_on", "turn_off")


def _run(coro):
    return asyncio.run(coro)


@expose
class SmartHomeService(BeckService):
    object_id = "pegasus.smart_home"

    def __init__(self, harmony_host: str = "harmony") -> None:
        super().__init__()
        self._harmony_host = harmony_host

    # ---- Harmony ------------------------------------------------------------
    async def _harmony(self, host: str):
        from aioharmony.harmonyapi import HarmonyAPI

        client = HarmonyAPI(ip_address=socket.gethostbyname(host or self._harmony_host))
        if not await client.connect():
            raise ConnectionError(f"[unreachable] Harmony hub {host or self._harmony_host}")
        return client

    @service_method
    def harmony_devices(self, host: str = "") -> dict:
        """Devices, their commands and activities configured on the hub."""
        async def go():
            client = await self._harmony(host)
            try:
                config = client.config or {}
            finally:
                await client.close()
            devices = {d.get("label"): [c.get("command") for g in d.get("controlGroup", [])
                                        for c in g.get("function", [])]
                       for d in config.get("device", [])}
            activities = [a.get("label") for a in config.get("activity", [])]
            return {"devices": devices, "activities": activities}
        return _run(go())

    @service_method
    def harmony_config(self, host: str = "") -> dict:
        """Raw hub configuration (large)."""
        async def go():
            client = await self._harmony(host)
            try:
                return json.loads(json.dumps(client.config or {}))
            finally:
                await client.close()
        return _run(go())

    @service_method
    def harmony_command(self, device: str, command: str, host: str = "", repeat: int = 1) -> dict:
        """Send a device command, e.g. device='nu7100', command='VolumeDown'."""
        from aioharmony.harmonyapi import SendCommandDevice

        async def go():
            client = await self._harmony(host)
            try:
                device_id = client.get_device_id(device)
                if device_id is None:
                    raise ValueError(f"[not_found] device {device!r}")
                cmds = [SendCommandDevice(device=device_id, command=command, delay=0.2)] * max(1, min(repeat, 20))
                errors = await client.send_commands(cmds)
            finally:
                await client.close()
            return {"device": device, "command": command, "sent": not errors, "errors": [str(e) for e in errors or []]}
        return _run(go())

    @service_method
    def harmony_activity(self, activity: str, host: str = "") -> dict:
        """Start a Harmony activity by name ('PowerOff' turns everything off)."""
        async def go():
            client = await self._harmony(host)
            try:
                activity_id = client.get_activity_id(activity)
                if activity_id is None:
                    raise ValueError(f"[not_found] activity {activity!r}")
                ok, msg = await client.start_activity(activity_id)
            finally:
                await client.close()
            return {"activity": activity, "started": bool(ok), "message": str(msg)}
        return _run(go())

    # ---- Apple TV -------------------------------------------------------------
    @service_method
    def apple_tv_devices(self, timeout: int = 5) -> list[dict]:
        """Apple TVs found on the local network."""
        from pyatv import scan

        async def go():
            found = await scan(asyncio.get_running_loop(), timeout=timeout)
            return [{"name": d.name, "address": str(d.address), "identifier": d.identifier} for d in found]
        return _run(go())

    @service_method
    def apple_tv(self, command: str, device: str = "", timeout: int = 5) -> dict:
        """Send a remote-control command to an Apple TV (by name or address; default: the only one found)."""
        if command not in APPLE_TV_COMMANDS:
            raise ValueError(f"[bad_argument] command must be one of {APPLE_TV_COMMANDS}")
        from pyatv import connect, scan

        async def go():
            loop = asyncio.get_running_loop()
            found = await scan(loop, timeout=timeout)
            matches = [d for d in found if not device or device in (d.name, str(d.address))]
            if len(matches) != 1:
                raise ValueError(f"[ambiguous_device] {len(matches)} Apple TVs match {device!r}")
            atv = await connect(matches[0], loop)
            try:
                if command in ("turn_on", "turn_off"):
                    await getattr(atv.power, command)()
                else:
                    await getattr(atv.remote_control, command)()
            finally:
                atv.close()
            return {"device": matches[0].name, "command": command, "sent": True}
        return _run(go())
