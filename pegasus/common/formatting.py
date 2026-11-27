"""Number and size formatting (from _functions.py / os_functions.py)."""

from __future__ import annotations


def format_large_number(num: float) -> str:
    """12_345_678 -> '12.3M'. Same output as the original helper."""
    if abs(num) >= 1_000_000_000:
        return f"{num / 1_000_000_000:.1f}B"
    if abs(num) >= 1_000_000:
        return f"{num / 1_000_000:.1f}M"
    if abs(num) >= 1_000:
        return f"{num / 1_000:.1f}K"
    return str(num)


def format_size(size_in_bytes: float) -> str:
    """Bytes -> '1.50 GB'."""
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if abs(size_in_bytes) < 1024.0:
            return f"{size_in_bytes:.2f} {unit}"
        size_in_bytes /= 1024.0
    return f"{size_in_bytes:.2f} PB"


def format_duration(seconds: float) -> str:
    """Replacement for printTotalRuntime's message: '3 minutes, 4 seconds'."""
    minutes, secs = divmod(int(seconds), 60)
    return f"{minutes} minutes, {secs} seconds"
