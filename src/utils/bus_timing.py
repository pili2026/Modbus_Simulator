"""Emulate RS-485 wire timing on a link that has none (socat pty pair).

A pty delivers every byte at once, so a poll that takes ~180 ms on a real
9600 baud bus finishes in a few milliseconds and Talos looks far faster than it
is on site. With bus timing on, the server holds every reply for as long as the
request and the reply would have occupied a real line, plus the device's
turnaround time.
"""

import time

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


# Modbus RTU frame = slave address + function code + PDU data + 2-byte CRC
RTU_FRAME_OVERHEAD_BYTES = 4


class BusTimingTracer:
    """pymodbus trace hooks that hold every reply for its real-line duration.

    The request size is taken from the request pymodbus actually decoded
    (`trace_request_pdu`), not from raw received bytes, so a frame the server
    discards (bad CRC, partial frame, noise) never inflates the next reply's
    delay. The sleep blocks the server thread on purpose: an RS-485 slave
    answers one request at a time, so nothing else on this port could proceed
    during that time anyway.
    """

    def __init__(self, baudrate, turnaround_ms, sleep=time.sleep):
        self.baudrate = baudrate
        self.turnaround_ms = turnaround_ms
        self._sleep = sleep
        self._request_bytes = 0

    def trace_request_pdu(self, is_sending, pdu):
        """pymodbus `trace_pdu` hook: remember the size of each accepted request."""
        if not is_sending:
            self._request_bytes = len(pdu.encode()) + RTU_FRAME_OVERHEAD_BYTES
        return pdu

    def delay_reply(self, is_sending, packet):
        """pymodbus `trace_packet` hook: sleep before each outgoing reply."""
        if is_sending:
            self._sleep(
                compute_reply_delay_s(self._request_bytes, len(packet), self.baudrate, self.turnaround_ms)
            )
        return packet
