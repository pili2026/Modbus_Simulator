import unittest

from utils.bus_timing import build_bus_timing_tracer, compute_frame_time_s, compute_reply_delay_s


class BusTimingTest(unittest.TestCase):
    def test_frame_time_counts_bytes_and_inter_frame_gap_at_10_bits_per_char(self):
        # 8-byte read request at 9600 baud: (8 + 3.5) chars * 10 bits / 9600
        self.assertAlmostEqual(compute_frame_time_s(8, 9600), 11.5 * 10 / 9600)

    def test_reply_delay_for_60_register_read_at_9600_baud(self):
        # request 8 bytes, reply 5 + 2*60 = 125 bytes, 20 ms turnaround: ~166 ms on a real bus
        delay_s = compute_reply_delay_s(8, 125, 9600, turnaround_ms=20)
        self.assertAlmostEqual(delay_s, 0.1658, places=3)

    def test_tracer_sums_request_chunks_and_delays_only_replies(self):
        sleeps = []
        tracer = build_bus_timing_tracer(9600, turnaround_ms=20, sleep=sleeps.append)

        self.assertEqual(tracer(False, b"\x01\x03\x00\x00"), b"\x01\x03\x00\x00")
        self.assertEqual(tracer(False, b"\x00\x3c\x45\xdb"), b"\x00\x3c\x45\xdb")
        self.assertEqual(sleeps, [])

        reply = bytes(125)
        self.assertIs(tracer(True, reply), reply)
        self.assertEqual(len(sleeps), 1)
        self.assertAlmostEqual(sleeps[0], compute_reply_delay_s(8, 125, 9600, 20))

    def test_tracer_starts_counting_afresh_after_each_reply(self):
        sleeps = []
        tracer = build_bus_timing_tracer(19200, turnaround_ms=0, sleep=sleeps.append)

        tracer(False, bytes(8))
        tracer(True, bytes(7))
        tracer(False, bytes(8))
        tracer(True, bytes(7))

        self.assertAlmostEqual(sleeps[0], sleeps[1])


if __name__ == "__main__":
    unittest.main()
