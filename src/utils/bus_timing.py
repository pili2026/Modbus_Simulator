"""Emulate RS-485 wire timing on a link that has none (socat pty pair).

A pty delivers every byte at once, so a poll that takes ~180 ms on a real
9600 baud bus finishes in a few milliseconds and Talos looks far faster than it
is on site. With bus timing on, the server holds every reply for as long as the
request and the reply would have occupied a real line, plus the device's
turnaround time.
"""

import time
from collections.abc import Callable

# 8 data bits + 1 start + 1 stop (8N1); 8E1 / 8N2 are 11 bits
BITS_PER_CHAR_8N1 = 10
# Modbus RTU frames are separated by at least 3.5 character times of silence
INTER_FRAME_GAP_CHARS = 3.5


def compute_frame_time_s(frame_bytes: int, baudrate: int, bits_per_char: int = BITS_PER_CHAR_8N1) -> float:
    """Time one RTU frame, plus the silent gap that ends it, occupies the line."""
    return (frame_bytes + INTER_FRAME_GAP_CHARS) * bits_per_char / baudrate


def compute_reply_delay_s(
    request_bytes: int, reply_bytes: int, baudrate: int, turnaround_ms: float
) -> float:
    """Delay before a reply leaves, so request-to-reply time matches a real bus."""
    return (
        compute_frame_time_s(request_bytes, baudrate)
        + turnaround_ms / 1000.0
        + compute_frame_time_s(reply_bytes, baudrate)
    )


def build_bus_timing_tracer(
    baudrate: int, turnaround_ms: float, sleep: Callable[[float], None] = time.sleep
) -> Callable[[bool, bytes], bytes]:
    """Return a pymodbus `trace_packet` hook that delays every outgoing reply.

    Incoming bytes are counted until the next reply, because pymodbus may hand a
    request over in more than one chunk. The sleep blocks the server thread on
    purpose: an RS-485 slave answers one request at a time, so nothing else on
    this port could proceed during that time anyway.
    """
    received_bytes = 0

    def delay_reply(is_sending: bool, packet: bytes) -> bytes:
        nonlocal received_bytes
        if not is_sending:
            received_bytes += len(packet)
            return packet
        sleep(compute_reply_delay_s(received_bytes, len(packet), baudrate, turnaround_ms))
        received_bytes = 0
        return packet

    return delay_reply
