import importlib.util
import sys
import unittest
from pathlib import Path

import yaml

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

    def test_every_simulator_model_file_exists(self):
        for name, model in generator.MODEL_BY_NAME.items():
            with self.subTest(model=name):
                self.assertTrue((RES / model.simulator_model_file).is_file())


if __name__ == "__main__":
    unittest.main()
