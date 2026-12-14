import argparse
import os
import sys
import threading
from collections import defaultdict
from typing import Any

import yaml
from pymodbus.datastore import ModbusServerContext
from pymodbus.server import StartSerialServer

from handler.load_schedule_handler import LoadScheduleConfigError
from simulator.generic_simulator import GenericModbusSimulator
from simulator.simulation_world import SimulationWorld
from utils.bus_timing import BusTimingTracer
from utils.comm_fault import CommFaultConfigError, CommFaultServerContext, parse_comm_fault


def load_yaml(file_path):
    with open(file_path, "r", encoding="utf-8") as handle:
        return yaml.safe_load(handle)


def load_simulation(
    device_config_path: str,
    model_base_dir: str,
    scenario_path: str | None = None,
) -> tuple[dict, SimulationWorld | None]:
    device_data = load_yaml(device_config_path)
    devices = device_data.get("devices", [])
    port_slave_map = defaultdict(dict)
    device_registry: dict[tuple[str, int], dict[str, Any]] = {}

    for device in devices:
        model_path = os.path.join(model_base_dir, device["model_file"])
        model_config = load_yaml(model_path)

        slave_id = int(device["slave_id"])
        device_id = device["id"]
        model_config["device_id"] = f"{device_id}_{slave_id}"
        if "interval_sec" in device:
            model_config["interval_sec"] = device["interval_sec"]
        # Per-instance opt-in: the site entry's block applies to this device only.
        if "load_schedule" in device:
            model_config["load_schedule"] = device["load_schedule"]

        simulator = GenericModbusSimulator(model_config)
        slave_context = simulator.build_context()

        port = device["serial_port"]
        port_slave_map[port][slave_id] = slave_context
        device_registry[(port, slave_id)] = {
            "context": slave_context,
            "device": device,
            "model_config": model_config,
            "simulator": simulator,
        }

    simulation_config = device_data.get("simulation") or {}
    scenario = load_yaml(scenario_path) if scenario_path else None
    world = None
    if simulation_config.get("behaviors"):
        world = SimulationWorld(device_registry, simulation_config, scenario)
        world.start()

    return port_slave_map, world


def load_comm_faults(device_config_path: str) -> dict:
    """Read the `comm_fault` blocks of a site file, by port and then slave id."""
    device_data = load_yaml(device_config_path)
    fault_by_slave_by_port = defaultdict(dict)
    for device in device_data.get("devices", []):
        if "comm_fault" not in device:
            continue
        slave_id = int(device["slave_id"])
        device_label = f"{device['id']}_{slave_id}"
        fault_by_slave_by_port[device["serial_port"]][slave_id] = parse_comm_fault(
            device["comm_fault"], device_label
        )
    return fault_by_slave_by_port


def load_all_devices(device_config_path: str, model_base_dir: str) -> dict:
    port_slave_map, _ = load_simulation(device_config_path, model_base_dir)
    return port_slave_map


def start_server_for_port(
    port, slave_context_map, bus_timing_baudrate=None, turnaround_ms=0.0, fault_by_slave=None
):
    print(
        f"[INFO] Starting RTU server on port: {port} "
        f"for slaves: {list(slave_context_map.keys())}"
    )
    has_comm_faults = bool(fault_by_slave)
    if has_comm_faults:
        context = CommFaultServerContext(slave_context_map, fault_by_slave)
        for slave_id, fault in sorted(fault_by_slave.items()):
            print(f"[INFO] Communication fault on {port} slave {slave_id}: {fault.describe()}")
    else:
        context = ModbusServerContext(slaves=slave_context_map, single=False)
    trace_packet = None
    trace_pdu = None
    if bus_timing_baudrate:
        bus_timing = BusTimingTracer(bus_timing_baudrate, turnaround_ms)
        trace_packet = bus_timing.delay_reply
        trace_pdu = bus_timing.trace_request_pdu
        print(
            f"[INFO] Bus timing on {port}: {bus_timing_baudrate} baud 8N1, "
            f"turnaround {turnaround_ms:g} ms"
        )
    StartSerialServer(
        context=context,
        port=port,
        baudrate=9600,
        bytesize=8,
        parity="N",
        stopbits=1,
        timeout=1,
        trace_packet=trace_packet,
        trace_pdu=trace_pdu,
        # A silent slave must not answer at all, not even with an exception reply.
        ignore_missing_slaves=has_comm_faults,
    )


def main():
    parser = argparse.ArgumentParser(description="Run Modbus RTU Simulator")
    parser.add_argument(
        "--config",
        "-c",
        default="./res/modbus_device.yml",
        help="Path to device config YAML file (default: ./res/modbus_device.yml)",
    )
    parser.add_argument(
        "--model-dir",
        "-m",
        default="./res",
        help="Base directory for model files (default: ./res)",
    )
    parser.add_argument(
        "--scenario",
        default=None,
        help="Optional simulation scenario YAML (faults/delay overrides)",
    )
    parser.add_argument(
        "--bus-timing-baud",
        type=int,
        default=None,
        help=(
            "Hold each reply for the time the request and reply would take on a real "
            "RS-485 line at this baud rate (8N1). Off by default; use it on socat ptys, "
            "which have no wire timing, when measuring polling capacity."
        ),
    )
    parser.add_argument(
        "--turnaround-ms",
        type=float,
        default=20.0,
        help="Device turnaround added to each reply when --bus-timing-baud is set (default: 20)",
    )

    args = parser.parse_args()
    try:
        port_slave_map, _world = load_simulation(
            args.config, args.model_dir, args.scenario
        )
    except LoadScheduleConfigError as exc:
        print(f"[ERROR] invalid load_schedule: {exc}", file=sys.stderr, flush=True)
        sys.exit(2)
    try:
        fault_by_slave_by_port = load_comm_faults(args.config)
    except CommFaultConfigError as exc:
        print(f"[ERROR] invalid comm_fault: {exc}", file=sys.stderr, flush=True)
        sys.exit(2)

    threads = []
    for port, slave_map in port_slave_map.items():
        thread = threading.Thread(
            target=start_server_for_port,
            args=(
                port,
                slave_map,
                args.bus_timing_baud,
                args.turnaround_ms,
                fault_by_slave_by_port.get(port),
            ),
            daemon=True,
        )
        thread.start()
        threads.append(thread)

    for thread in threads:
        thread.join()


if __name__ == "__main__":
    main()
