# Polling load test

Measures how many devices Talos can poll per interval, using this simulator on
the far side of the socat pair instead of real devices. Talos' side of the
procedure (metrics collector, summary, pass/fail thresholds) is in the Talos
repo under `docs/loadtest/polling-capacity-test.md`.

## Why bus timing

A socat pty pair moves bytes instantly. On a real 9600 baud RS-485 line a
60-register read takes about 166 ms (request + 20 ms turnaround + reply), but
over a pty it takes about 1 ms, so an un-timed test reports a capacity many
times higher than any site could reach.

`--bus-timing-baud <baud>` holds every reply for the time the request and reply
would occupy a real line at that baud rate (8N1, including the 3.5-character
gap after each frame), plus `--turnaround-ms` (default 20 ms) for the device's
own response time. It is off by default, so existing scenarios run unchanged.

## Generate a scenario

```bash
python bin/generate_load_test.py --device-count 30 \
    --mix ADTEK_CPM10:2,JY_DAM0816D:1 \
    --site-output res/sites/load_test_30.yml \
    --talos-output /tmp/load_test_30.talos_modbus_device.yml
```

The two files describe the same bus: slave ids 1..N, models weighted by the mix
and interleaved. The simulator file uses `/tmp/ttyV1` and the Talos file
`/tmp/ttyV0` by default (`--simulator-port`, `--talos-port`).

| Mix name | Simulator config | Talos driver |
|---|---|---|
| `ADTEK_CPM10` | `power_meter/adtek_cpm_10.yml` | `driver/adtek_cpm_10.yml` |
| `DAE_PM210` | `power_meter/dae_pm210.yml` | `driver/dae_pm210.yml` |
| `JY_DAM0816D` | `dio_config/jy_dam0816d.yml` | `driver/jy_dam0816d.yml` |
| `SD400` | `ai_config/ai_16_pin_module_fc03.yml` | `driver/sd_400.yml` |
| `TECO_VFD` | `vfd_config/teco.yml` | `driver/teco_inverter.yml` |

`TECO_VFD` is an inverter: Talos treats it as a critical device and writes its
startup frequency on boot, which the simulator accepts.

## Communication faults

To see what unreachable devices cost the rest of the bus, give some devices a
communication fault. They stop answering entirely, as a device with a cut
RS-485 cable or no power does, so Talos waits out its timeout on each request.

```bash
python bin/generate_load_test.py --device-count 8 \
    --mix TECO_VFD:2,ADTEK_CPM10:1,JY_DAM0816D:1 \
    --offline TECO_VFD:2 --flapping ADTEK_CPM10:1 \
    --flap-online-s 90 --flap-offline-s 60 \
    --site-output res/sites/load_test_8_faults.yml \
    --talos-output /tmp/load_test_8_faults.talos_modbus_device.yml \
    --faulty-devices-output /tmp/load_test_8_faults.faulty.txt
```

- `--offline MODEL:N,...`: the last N devices of that model never answer.
- `--flapping MODEL:N,...`: the N devices before those answer for
  `--flap-online-s`, then stay silent for `--flap-offline-s`, repeating. Several
  flapping devices are spread over one cycle so they do not drop off together.
- `--faulty-devices-output`: the faulted devices' Talos ids (`MODEL_SLAVEID`),
  one per line, for Talos' `collect_metrics.py --faulty-devices-file`.

Talos' config still lists every device, so Talos keeps trying to reach them.
In the site file each faulted device gets a `comm_fault` block, which can also
be written by hand:

```yaml
  - id: TECO_VFD
    serial_port: /tmp/ttyV1
    slave_id: 8
    model_file: vfd_config/teco.yml
    comm_fault:
      mode: flapping   # or: offline (no other keys)
      online_s: 90
      offline_s: 60
      phase_s: 0       # optional shift into the cycle
```

The cycle is timed from simulator start, beginning online. When a port has any
`comm_fault`, its server runs with `ignore_missing_slaves`, so requests to a
slave id the site does not define are also left unanswered instead of getting
an exception reply.

## Run

1. Stop the scenario currently using the socat pair, and keep a copy of
   Talos' `res/modbus_device.yml`.
2. Copy the generated Talos file over Talos' `res/modbus_device.yml` and
   restart Talos.
3. Start the simulator with bus timing:

   ```bash
   python src/main.py --config res/sites/load_test_30.yml --bus-timing-baud 9600
   ```

4. Collect metrics on the Talos side for each device count, then restore the
   original Talos config and scenario.

A real bus has one master and one line, so one simulator process per socat
pair matches one RS-485 port on a gateway.
