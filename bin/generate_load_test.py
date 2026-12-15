#!/usr/bin/env python3
"""Generate a polling load-test site for this simulator and the matching Talos config.

Writes two files that describe the same N devices on one RS-485 bus:

- a simulator site file (devices on the simulator side of the socat pair)
- a Talos modbus_device.yml (the same slave ids on the Talos side of the pair)

Devices are drawn from a mix of models in proportion to their weights and
interleaved, so a bus of 30 devices with mix ADTEK_CPM10:2,JY_DAM0816D:1 holds
20 meters and 10 IO modules spread along the bus.

Usage:
    python bin/generate_load_test.py --device-count 30 \\
        --mix ADTEK_CPM10:2,JY_DAM0816D:1 \\
        --site-output res/sites/load_test_30.yml \\
        --talos-output /tmp/load_test_30.talos_modbus_device.yml

Then run the simulator with wire timing, so the pty behaves like a real line:
    python src/main.py --config res/sites/load_test_30.yml --bus-timing-baud 9600

Communication faults: `--offline TECO_VFD:2` makes the last two TECO_VFD on the
bus never answer, and `--flapping ADTEK_CPM10:1` makes one meter alternate
between answering (--flap-online-s) and silence (--flap-offline-s). Talos still
polls every device, so these show what unreachable devices cost the rest of the
bus. `--faulty-devices-output` lists their Talos device ids (MODEL_SLAVEID), one
per line, for the metrics collector to report separately.
"""

import argparse
from dataclasses import dataclass
from pathlib import Path

MAX_SLAVE_ID = 247


@dataclass(frozen=True)
class LoadTestModel:
    simulator_model_file: str
    talos_model: str
    talos_model_file: str
    talos_device_type: str


# Simulator configs paired with the Talos drivers that read them.
MODEL_BY_NAME = {
    "ADTEK_CPM10": LoadTestModel("power_meter/adtek_cpm_10.yml", "ADTEK_CPM10", "driver/adtek_cpm_10.yml", "power_meter"),
    "DAE_PM210": LoadTestModel("power_meter/dae_pm210.yml", "DAE_PM210", "driver/dae_pm210.yml", "power_meter"),
    "JY_DAM0816D": LoadTestModel("dio_config/jy_dam0816d.yml", "JY_DAM0816D", "driver/jy_dam0816d.yml", "io_module"),
    "SD400": LoadTestModel("ai_config/ai_16_pin_module_fc03.yml", "SD400", "driver/sd_400.yml", "ai_module"),
    "TECO_VFD": LoadTestModel("vfd_config/teco.yml", "TECO_VFD", "driver/teco_inverter.yml", "inverter"),
}


@dataclass(frozen=True)
class FlappingTiming:
    online_s: float
    offline_s: float


@dataclass(frozen=True)
class CommFaultPlan:
    """Which models get faulted devices, and how many: offline never answer, flapping come and go."""

    offline_count_by_model: dict
    flapping_count_by_model: dict
    flapping_timing: FlappingTiming


@dataclass(frozen=True)
class LoadTestDevice:
    model_name: str
    slave_id: int
    # Rendered as the site entry's comm_fault block; None for a device that always answers.
    comm_fault: dict | None = None


def main():
    args = parse_args()
    weight_by_model = parse_mix(args.mix)
    fault_plan = CommFaultPlan(
        offline_count_by_model=parse_fault_counts(args.offline, weight_by_model, "--offline"),
        flapping_count_by_model=parse_fault_counts(args.flapping, weight_by_model, "--flapping"),
        flapping_timing=FlappingTiming(online_s=args.flap_online_s, offline_s=args.flap_offline_s),
    )
    devices = assign_comm_faults(assign_devices(args.device_count, weight_by_model), fault_plan)
    write_text(args.site_output, render_simulator_site(devices, args.simulator_port))
    write_text(args.talos_output, render_talos_modbus_device(devices, args.talos_port, args.baudrate, args.talos_timeout_s))
    if args.faulty_devices_output is not None:
        write_text(args.faulty_devices_output, render_faulty_device_ids(devices))
    print(f"Wrote {len(devices)} devices: {summarize_mix(devices)}")
    print(f"  communication faults: {summarize_comm_faults(devices)}")
    print(f"  simulator site: {args.site_output}")
    print(f"  Talos config:   {args.talos_output}")


def parse_args():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--device-count", type=int, required=True)
    parser.add_argument(
        "--mix",
        default="ADTEK_CPM10:1",
        help=f"MODEL:WEIGHT,... from {', '.join(MODEL_BY_NAME)} (default: ADTEK_CPM10:1)",
    )
    parser.add_argument("--offline", default="", help="MODEL:COUNT,... devices that never answer")
    parser.add_argument("--flapping", default="", help="MODEL:COUNT,... devices that keep dropping off and back")
    parser.add_argument("--flap-online-s", type=float, default=90.0, help="How long a flapping device answers")
    parser.add_argument("--flap-offline-s", type=float, default=60.0, help="How long a flapping device is silent")
    parser.add_argument("--faulty-devices-output", type=Path, default=None, help="Write faulted Talos device ids here")
    parser.add_argument("--simulator-port", default="/tmp/ttyV1")
    parser.add_argument("--talos-port", default="/tmp/ttyV0")
    parser.add_argument("--baudrate", type=int, default=9600, help="Baud rate written to the Talos bus")
    parser.add_argument(
        "--talos-timeout-s", type=float, default=1.0, help="Per-request Modbus timeout written to the Talos bus"
    )
    parser.add_argument("--site-output", type=Path, required=True)
    parser.add_argument("--talos-output", type=Path, required=True)
    args = parser.parse_args()
    if not 1 <= args.device_count <= MAX_SLAVE_ID:
        parser.error(f"--device-count must be within 1..{MAX_SLAVE_ID} (one RS-485 bus)")
    if args.flap_online_s <= 0 or args.flap_offline_s <= 0:
        parser.error("--flap-online-s and --flap-offline-s must be above 0")
    return args


def parse_mix(mix_text):
    weight_by_model = {}
    for entry in mix_text.split(","):
        model_name, _, weight_text = entry.strip().partition(":")
        if model_name not in MODEL_BY_NAME:
            raise SystemExit(f"Unknown model {model_name!r}; choose from {', '.join(MODEL_BY_NAME)}")
        weight = int(weight_text or 1)
        if weight < 1:
            raise SystemExit(f"Weight for {model_name} must be at least 1")
        weight_by_model[model_name] = weight
    return weight_by_model


def parse_fault_counts(fault_text, weight_by_model, option_name):
    count_by_model = {}
    for entry in filter(None, (part.strip() for part in fault_text.split(","))):
        model_name, _, count_text = entry.partition(":")
        if model_name not in weight_by_model:
            raise SystemExit(f"{option_name}: {model_name!r} is not in --mix ({', '.join(weight_by_model)})")
        count = int(count_text or 1)
        if count < 1:
            raise SystemExit(f"{option_name}: count for {model_name} must be at least 1")
        count_by_model[model_name] = count
    return count_by_model


def assign_devices(device_count, weight_by_model):
    """Give each model its weighted share of slave ids 1..N, interleaved along the bus.

    Each next slave id goes to the model furthest below its target share, which
    spreads models evenly instead of grouping them.
    """
    total_weight = sum(weight_by_model.values())
    assigned_count_by_model = dict.fromkeys(weight_by_model, 0)
    devices = []
    for slave_id in range(1, device_count + 1):
        model_name = max(
            weight_by_model,
            key=lambda name: slave_id * weight_by_model[name] / total_weight - assigned_count_by_model[name],
        )
        assigned_count_by_model[model_name] += 1
        devices.append(LoadTestDevice(model_name=model_name, slave_id=slave_id))
    return devices


def assign_comm_faults(devices, fault_plan):
    """Fault the last devices of each model on the bus: offline ones last, flapping ones before them.

    Flapping devices are spread over one on/off cycle (phase_s), so they do not
    all drop off at the same moment.
    """
    slave_ids_by_model = {}
    for device in devices:
        slave_ids_by_model.setdefault(device.model_name, []).append(device.slave_id)

    # A model in the mix can get no devices at a small count; its faults must still be checked.
    faulted_model_names = set(fault_plan.offline_count_by_model) | set(fault_plan.flapping_count_by_model)
    fault_by_slave_id = {}
    for model_name in faulted_model_names:
        slave_ids = slave_ids_by_model.get(model_name, [])
        offline_count = fault_plan.offline_count_by_model.get(model_name, 0)
        flapping_count = fault_plan.flapping_count_by_model.get(model_name, 0)
        if offline_count + flapping_count > len(slave_ids):
            raise SystemExit(
                f"{model_name}: {offline_count} offline + {flapping_count} flapping, "
                f"but the bus has only {len(slave_ids)} of this model"
            )
        remaining_slave_ids = list(slave_ids)
        for _ in range(offline_count):
            fault_by_slave_id[remaining_slave_ids.pop()] = {"mode": "offline"}
        for _ in range(flapping_count):
            fault_by_slave_id[remaining_slave_ids.pop()] = {"mode": "flapping"}

    flapping_slave_ids = sorted(slave_id for slave_id, fault in fault_by_slave_id.items() if fault["mode"] == "flapping")
    timing = fault_plan.flapping_timing
    cycle_s = timing.online_s + timing.offline_s
    for position, slave_id in enumerate(flapping_slave_ids):
        fault_by_slave_id[slave_id] = {
            "mode": "flapping",
            "online_s": timing.online_s,
            "offline_s": timing.offline_s,
            "phase_s": round(position * cycle_s / len(flapping_slave_ids), 1),
        }

    return [
        LoadTestDevice(model_name=device.model_name, slave_id=device.slave_id, comm_fault=fault_by_slave_id.get(device.slave_id))
        for device in devices
    ]


def render_simulator_site(devices, simulator_port):
    lines = ["# Polling load test, generated by bin/generate_load_test.py", "devices:"]
    for device in devices:
        lines += [
            f"  - id: {device.model_name}",
            f"    serial_port: {simulator_port}",
            f"    slave_id: {device.slave_id}",
            f"    model_file: {MODEL_BY_NAME[device.model_name].simulator_model_file}",
        ]
        if device.comm_fault is not None:
            lines.append("    comm_fault:")
            lines += [f"      {key}: {value}" for key, value in device.comm_fault.items()]
    return "\n".join(lines) + "\n"


def render_talos_modbus_device(devices, talos_port, baudrate, timeout_s=1.0):
    lines = [
        "# Polling load test, generated by Modbus_Simulator bin/generate_load_test.py",
        "buses:",
        "  rtu0: &rtu0",
        f"    port: {talos_port}",
        f"    baudrate: {baudrate}",
        f"    timeout: {timeout_s:g}",
        "",
        "devices:",
    ]
    for device in devices:
        model = MODEL_BY_NAME[device.model_name]
        lines += [
            f"  - model: {model.talos_model}",
            f"    type: {model.talos_device_type}",
            f"    model_file: {model.talos_model_file}",
            "    <<: *rtu0",
            f"    slave_id: {device.slave_id}",
        ]
    return "\n".join(lines) + "\n"


def talos_device_id(device):
    """The id Talos gives the device in its logs: MODEL_SLAVEID."""
    return f"{MODEL_BY_NAME[device.model_name].talos_model}_{device.slave_id}"


def render_faulty_device_ids(devices):
    return "".join(f"{talos_device_id(device)}\n" for device in devices if device.comm_fault is not None)


def summarize_comm_faults(devices):
    faulty_descriptions = [
        f"{talos_device_id(device)} {device.comm_fault['mode']}" for device in devices if device.comm_fault is not None
    ]
    return ", ".join(faulty_descriptions) or "none"


def summarize_mix(devices):
    count_by_model = {}
    for device in devices:
        count_by_model[device.model_name] = count_by_model.get(device.model_name, 0) + 1
    return ", ".join(f"{count} × {name}" for name, count in count_by_model.items())


def write_text(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


if __name__ == "__main__":
    main()
