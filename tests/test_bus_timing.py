import unittest

from pymodbus.pdu.register_message import ReadHoldingRegistersRequest

from utils.bus_timing import BusTimingTracer, compute_frame_time_s, compute_reply_delay_s


class BusTimingTest(unittest.TestCase):
    def test_frame_time_counts_bytes_and_inter_frame_gap_at_10_bits_per_char(self):
        # 8-byte read request at 9600 baud: (8 + 3.5) chars * 10 bits / 9600
        self.assertAlmostEqual(compute_frame_time_s(8, 9600), 11.5 * 10 / 9600)

    def test_reply_delay_for_60_register_read_at_9600_baud(self):
        # request 8 bytes, reply 5 + 2*60 = 125 bytes, 20 ms turnaround: ~166 ms on a real bus
        delay_s = compute_reply_delay_s(8, 125, 9600, turnaround_ms=20)
        self.assertAlmostEqual(delay_s, 0.1658, places=3)

    def test_reply_is_delayed_by_the_decoded_request_and_its_own_length(self):
        sleeps = []
        tracer = BusTimingTracer(9600, turnaround_ms=20, sleep=sleeps.append)
        request = ReadHoldingRegistersRequest(address=0, count=60, dev_id=1)

        self.assertIs(tracer.trace_request_pdu(False, request), request)
        reply = bytes(125)
        self.assertIs(tracer.delay_reply(True, reply), reply)

        self.assertEqual(len(sleeps), 1)
        self.assertAlmostEqual(sleeps[0], compute_reply_delay_s(8, 125, 9600, 20))

    def test_received_raw_bytes_never_add_to_the_delay(self):
        # A discarded frame (bad CRC, noise) reaches trace_packet but never trace_pdu.
        sleeps = []
        tracer = BusTimingTracer(9600, turnaround_ms=0, sleep=sleeps.append)

        tracer.delay_reply(False, bytes(200))
        tracer.trace_request_pdu(False, ReadHoldingRegistersRequest(address=0, count=1, dev_id=1))
        tracer.delay_reply(True, bytes(7))

        self.assertAlmostEqual(sleeps[0], compute_reply_delay_s(8, 7, 9600, 0))


if __name__ == "__main__":
    unittest.main()
