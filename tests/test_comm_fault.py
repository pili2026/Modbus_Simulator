import unittest

from pymodbus.exceptions import NoSuchSlaveException

from utils.comm_fault import (
    CommFault,
    CommFaultConfigError,
    CommFaultMode,
    CommFaultServerContext,
    parse_comm_fault,
)


class FakeClock:
    def __init__(self):
        self.now_s = 1000.0

    def __call__(self):
        return self.now_s


class CommFaultTest(unittest.TestCase):
    def test_offline_device_is_always_silent(self):
        fault = CommFault(mode=CommFaultMode.OFFLINE)

        self.assertTrue(all(fault.is_silent(elapsed_s) for elapsed_s in (0, 1, 59.9, 3600)))

    def test_flapping_device_answers_first_then_goes_silent_and_repeats(self):
        fault = CommFault(mode=CommFaultMode.FLAPPING, online_s=90, offline_s=60)

        self.assertFalse(fault.is_silent(0))
        self.assertFalse(fault.is_silent(89.9))
        self.assertTrue(fault.is_silent(90))
        self.assertTrue(fault.is_silent(149.9))
        self.assertFalse(fault.is_silent(150))
        self.assertTrue(fault.is_silent(240))

    def test_phase_shifts_the_flapping_cycle(self):
        fault = CommFault(mode=CommFaultMode.FLAPPING, online_s=90, offline_s=60, phase_s=100)

        self.assertTrue(fault.is_silent(0))
        self.assertFalse(fault.is_silent(50))

    def test_parse_accepts_offline_and_flapping(self):
        self.assertEqual(parse_comm_fault({"mode": "offline"}, "dev"), CommFault(mode=CommFaultMode.OFFLINE))
        self.assertEqual(
            parse_comm_fault({"mode": "flapping", "online_s": 90, "offline_s": 60, "phase_s": 75}, "dev"),
            CommFault(mode=CommFaultMode.FLAPPING, online_s=90, offline_s=60, phase_s=75),
        )

    def test_parse_rejects_bad_blocks(self):
        bad_blocks = [
            "offline",
            {"mode": "broken"},
            {"mode": "offline", "online_s": 5},
            {"mode": "flapping", "online_s": 90},
            {"mode": "flapping", "online_s": 90, "offline_s": 60, "period": 3},
        ]
        for bad_block in bad_blocks:
            with self.subTest(block=bad_block), self.assertRaises(CommFaultConfigError):
                parse_comm_fault(bad_block, "dev")


class CommFaultServerContextTest(unittest.TestCase):
    def test_silent_slave_is_missing_and_others_answer(self):
        clock = FakeClock()
        context = CommFaultServerContext(
            {1: "meter", 2: "vfd", 3: "io"},
            {
                2: CommFault(mode=CommFaultMode.OFFLINE),
                3: CommFault(mode=CommFaultMode.FLAPPING, online_s=10, offline_s=5),
            },
            clock=clock,
        )

        self.assertEqual(context[1], "meter")
        with self.assertRaises(NoSuchSlaveException):
            context[2]
        self.assertEqual(context[3], "io")

        clock.now_s += 12
        with self.assertRaises(NoSuchSlaveException):
            context[3]
        clock.now_s += 5
        self.assertEqual(context[3], "io")

    def test_unknown_slave_is_still_missing(self):
        context = CommFaultServerContext({1: "meter"}, {}, clock=FakeClock())

        with self.assertRaises(NoSuchSlaveException):
            context[9]


if __name__ == "__main__":
    unittest.main()
