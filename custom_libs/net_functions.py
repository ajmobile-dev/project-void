#!/usr/bin/env python
import socket

def resolve_host(ip:str)->str:
    return socket.gethostbyname(ip)


def getip()->str:
    import requests
    response = requests.get("https://ipinfo.io/json")
    if response.status_code == 200: return response.json().get("ip")
    else: return "0.0.0.0"


import socket


def grab_remote_protocol_banner(host, port:int):
    try:
        # Create a TCP socket
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.settimeout(2.0)  # Stop blocking if the port is non-responsive
            # Connect to the remote port
            s.connect((host, port))
            # Some protocols expect a payload before responding (like HTTP)
            # Send an empty line or generic payload just in case
            s.sendall(b"\r\n")
            # Read the incoming banner
            banner = s.recv(1024).decode('utf-8', errors='ignore').strip()
            return banner if banner else "Connection open, but no banner returned."
    except socket.timeout: return "Connection timed out (Port might be stealth/filtered)."
    except ConnectionRefusedError: return "Connection refused (Port is closed)."
    except Exception as e: return f"Error: {e}"


def grab_named_remote_protocol_banner(host, port:int):
    return grab_remote_protocol_banner( resolve_host(host), port)
