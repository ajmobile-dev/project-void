#!/usr/bin/env python

from file_utils import *
from net_functions import *
import json
import asyncio
from aioharmony.harmonyclient import HarmonyClient
from aioharmony.harmonyapi import HarmonyAPI, SendCommandDevice

async def async_get_config_json(ip_address, _return:dict):
    # Create the client instance using the Hub's IP address
    client:HarmonyClient = HarmonyClient(ip_address=ip_address)

    try:
        if await client.connect():
            _return["config"] = json.dumps(client.hub_config.config, indent=4)
    except Exception as e: raise e

    finally: await client.close()

def get_harmony_config(host):
    response:dict = {}
    asyncio.run(async_get_config_json(resolve_host(host),response))
    return response.get("config")

async def execute(client: HarmonyAPI, device_name:str, command:str) -> None:
    device_id = client.get_device_id(device_name)
    if device_id is None: raise ValueError(f"Device {device_name!r} not found")
    command = SendCommandDevice(device=device_id, command=command, delay=0.2)
    errors = await client.send_commands([command])
    if errors:
        print(f"Failed to send command: {errors}")
    else:
        print("Command sent successfully!")

async def hub_command(host:str,device_name:str, command:str):
    client = HarmonyAPI(ip_address=resolve_host(host))
    if await client.connect():
        await execute(client, device_name=device_name, command=command)
        await client.close()

def send_command(host:str, device_name:str, command:str):
    asyncio.run(hub_command(host,device_name,command))


if __name__ == "__main__":
    # Run the asynchronous main function
    try: host = sys.argv[1]
    except: host = "harmony"
    send_command(host,"nu7100","VolumeDown")


