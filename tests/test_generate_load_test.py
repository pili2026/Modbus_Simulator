import importlib.util
import sys
import unittest
from pathlib import Path

import yaml

from utils.comm_fault import parse_comm_fault

ROOT = Path(__file__).resolve().parents[1]
RES = ROOT / "res"


def load_generator():
    spec = importlib.util.spec_from_file_location("generate_load_test", ROOT / "bin" / "generate_load_test.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


generator = load_generator()


class GenerateLoadTestTest(unittest.TestCase):
    def test_mix_is_weighted_and_interleaved(self):
        devices = generator.assign_devices(6, {"ADTEK_CPM10": 2, "JY_DAM0816D": 1})

        self.assertEqual([d.slave_id for d in devices], [1, 2, 3, 4, 5, 6])
        self.assertEqual(
            [d.model_name for d in devices],
            ["ADTEK_CPM10", "JY_DAM0816D", "ADTEK_CPM10", "ADTEK_CPM10", "JY_DAM0816D", "ADTEK_CPM10"],
        )

    def test_unknown_model_is_rejected(self):
        with self.assertRaises(SystemExit):
            generator.parse_mix("NOT_A_MODEL:1")

    def test_site_and_talos_config_describe_the_same_bus(self):
        devices = generator.assign_devices(5, {"ADTEK_CPM10": 1, "TECO_VFD": 1})

        site = yaml.safe_load(generator.render_simulator_site(devices, "/tmp/ttyV1"))
        talos = yaml.safe_load(generator.render_talos_modbus_device(devices, "/tmp/ttyV0", 9600))

        self.assertEqual(
            [(d["slave_id"], d["id"]) for d in site["devices"]],
            [(d["slave_id"], d["model"]) for d in talos["devices"]],
        )
        self.assertTrue(all(d["serial_port"] == "/tmp/ttyV1" for d in site["devices"]))
        self.assertTrue(all(d["port"] == "/tmp/ttyV0" for d in talos["devices"]))

    def test_talos_bus_timeout_defaults_to_one_second_and_can_be_set(self):
        devices = generator.assign_devices(1, {"TECO_VFD": 1})

        default_talos = yaml.safe_load(generator.render_talos_modbus_device(devices, "/tmp/ttyV0", 9600))
        short_talos = yaml.safe_load(generator.render_talos_modbus_device(devices, "/tmp/ttyV0", 9600, 0.5))

        self.assertEqual(default_talos["buses"]["rtu0"]["timeout"], 1)
        self.assertEqual(short_talos["buses"]["rtu0"]["timeout"], 0.5)
        self.assertEqual(short_talos["devices"][0]["timeout"], 0.5)

    def test_offline_and_flapping_devices_are_the_last_of_their_model(self):
        devices = generator.assign_devices(8, {"TECO_VFD": 1, "ADTEK_CPM10": 1})
        plan = generator.CommFaultPlan(
            offline_count_by_model={"TECO_VFD": 1},
            flapping_count_by_model={"TECO_VFD": 1, "ADTEK_CPM10": 1},
            flapping_timing=generator.FlappingTiming(online_s=90, offline_s=60),
        )

        faulted = generator.assign_comm_faults(devices, plan)

        fault_by_device_id = {
            generator.talos_device_id(device): device.comm_fault for device in faulted if device.comm_fault
        }
        self.assertEqual(
            fault_by_device_id,
            {
                "TECO_VFD_7": {"mode": "offline"},
                "TECO_VFD_5": {"mode": "flapping", "online_s": 90, "offline_s": 60, "phase_s": 0.0},
                "ADTEK_CPM10_8": {"mode": "flapping", "online_s": 90, "offline_s": 60, "phase_s": 75.0},
            },
        )
        self.assertEqual(generator.render_faulty_device_ids(faulted), "TECO_VFD_5\nTECO_VFD_7\nADTEK_CPM10_8\n")

    def test_comm_fault_blocks_reach_the_site_and_parse(self):
        devices = generator.assign_devices(4, {"TECO_VFD": 1})
        plan = generator.CommFaultPlan(
            offline_count_by_model={"TECO_VFD": 1},
            flapping_count_by_model={"TECO_VFD": 1},
            flapping_timing=generator.FlappingTiming(online_s=30, offline_s=20),
        )

        site = yaml.safe_load(
            generator.render_simulator_site(generator.assign_comm_faults(devices, plan), "/tmp/ttyV1")
        )

        fault_by_slave_id = {d["slave_id"]: d.get("comm_fault") for d in site["devices"]}
        self.assertEqual(fault_by_slave_id[4], {"mode": "offline"})
        self.assertEqual(fault_by_slave_id[3], {"mode": "flapping", "online_s": 30.0, "offline_s": 20.0, "phase_s": 0.0})
        self.assertIsNone(fault_by_slave_id[1])
        for slave_id, raw_fault in fault_by_slave_id.items():
            if raw_fault is not None:
                parse_comm_fault(raw_fault, f"TECO_VFD_{slave_id}")

    def test_more_faults_than_devices_of_a_model_is_rejected(self):
        devices = generator.assign_devices(4, {"TECO_VFD": 1, "ADTEK_CPM10": 1})
        plan = generator.CommFaultPlan(
            offline_count_by_model={"TECO_VFD": 3},
            flapping_count_by_model={},
            flapping_timing=generator.FlappingTiming(online_s=90, offline_s=60),
        )

        with self.assertRaises(SystemExit):
            generator.assign_comm_faults(devices, plan)

    def test_fault_for_a_mix_model_that_got_no_devices_is_rejected(self):
        devices = generator.assign_devices(1, {"ADTEK_CPM10": 1, "TECO_VFD": 1})
        plan = generator.CommFaultPlan(
            offline_count_by_model={},
            flapping_count_by_model={"TECO_VFD": 1},
            flapping_timing=generator.FlappingTiming(online_s=90, offline_s=60),
        )

        with self.assertRaises(SystemExit):
            generator.assign_comm_faults(devices, plan)

    def test_fault_for_a_model_outside_the_mix_is_rejected(self):
        with self.assertRaises(SystemExit):
            generator.parse_fault_counts("TECO_VFD:1", {"ADTEK_CPM10": 1}, "--offline")

    def test_every_simulator_model_file_exists(self):
        for name, model in generator.MODEL_BY_NAME.items():
            with self.subTest(model=name):
                self.assertTrue((RES / model.simulator_model_file).is_file())


if __name__ == "__main__":
    unittest.main()
