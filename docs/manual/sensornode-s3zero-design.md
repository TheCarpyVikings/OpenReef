# Sensors node — tank telemetry on an ESP32-S3 Zero

**This document is the pin and contract authority for the sensors node.** The flashable
firmware is `sensornode-s3zero-reference.yaml`, in this directory. If copper and this
document ever disagree, fix one of them the same day.

Topology context (`MULTINODE_PIVOT_BRIEF.md`): each equipment group gets its own ESP32.
The [dosing node](dosingnode-s3zero-design.md) is pumps only and carries no sensors; tank
telemetry and the readings its guards depend on belong here. This node is the "other node,
later" that brief describes.

**What it reads:** pH (live), ORP and salinity (built in, off until you switch them on),
tank temperature, and room CO₂, temperature and humidity.

**What it cannot do:** nothing on this node moves, heats, doses or switches. It has no
outputs. A fault here can't hurt livestock directly; the risk is a *wrong number* reaching
something that acts on it (the dosing node's kalk pH guard, heater health, alerts). The whole
design is shaped by one rule:

> A reading is either fresh or it is `unknown`. Never stale, never zero.

## 1. Pin table

| Signal | GPIO | Notes |
|---|---|---|
| I²C SDA | **1** | Tentacle T1 SDA + SCD30 SDA, one shared bus |
| I²C SCL | **2** | Tentacle T1 SCL + SCD30 SCL |
| 1-Wire (DS18B20) | **4** | 4.7 kΩ pull-up to 3V3 (GP3 skipped — strapping pin) |
| Status LED (WS2812) | **21** | Onboard. Some clones use GPIO48. Commented out; see the YAML |
| spares | 5–13, 43, 44 | UART0 (43/44) is free on this node |

Header pins available on the Zero: GP1–GP13 and GP43/44. GP14–18 exist only as bottom pads;
GPIO33–37 are not broken out.

Change a pin by editing the `sda_pin` / `scl_pin` / `one_wire_pin` / `status_led_pin`
substitutions, and update this table in the same commit.

## 2. Wiring

### 2.1 Whitebox Labs Tentacle T1 MkII

Only four wires run from the Zero to the T1:

| T1 | Zero |
|---|---|
| GND | GND |
| IOREF | 3V3 |
| SDA | GPIO1 |
| SCL | GPIO2 |

With the T1's **power jumper on ARDUINO**, the board takes its reference from IOREF, so
IOREF is the Zero's 3.3 V and the I²C lines are 3.3 V logic. Ports 2–5 are galvanically
isolated from one another and from the host. The T1 is I²C only.

> **Not verified here.** These T1 MkII details come from the build notes. Whitebox's MkII
> user guide could not be retrieved while this was written (the shop page returned 404), so
> check the jumper position, whether IOREF alone powers the isolated circuits, and whether
> the board carries I²C pull-ups against the guide that shipped with your board.

**Power budget — check before you trust it.** Atlas lists these maximum currents at 3.3 V:
pH 14.5 mA, ORP 14.5 mA, EC 35 mA (about 64 mA for the three), and each isolated port adds
its own isolator overhead. The SCD30 draws more again, with short peaks, and the ESP32's
Wi-Fi bursts share the same 3.3 V rail. Look up the Zero's regulator rating and the SCD30's
peak current on your parts before enabling all three circuits. If the node resets when a
probe is added or Wi-Fi connects, suspect the 3.3 V rail first.

### 2.2 Which probe goes in which port

| Tentacle port | Circuit | I²C address | State |
|---|---|---|---|
| 2 | EZO-pH | 0x63 (99) | **live** |
| 3 | EZO-ORP | 0x62 (98) | built in, off (`orp_enabled`) |
| 4 | EZO-EC (conductivity → salinity) | 0x64 (100) | built in, off (`ec_enabled`) |
| 5 | spare | — | — |

Port 1 isn't used. Each circuit keeps its own I²C address wherever it sits; the port only
decides which probe socket it reads and keeps it isolated. The addresses are Atlas's factory
defaults, checked against the EZO-pH, ORP and EC datasheets.

### 2.3 SCD30 (CO₂, temperature, humidity)

On the same SDA/SCL as the T1, powered from 3V3 and GND. I²C address 0x61 (fixed).

- Mount it in free air, **away from the Zero, the T1 and any heat source**. Its own warmth and
  that of the printed cup make it read high on temperature and low on relative humidity (§6.3).
- Don't put it in the cup's sealed section next to the circuits.

### 2.4 DS18B20 tank probe

| DS18B20 | Zero |
|---|---|
| power (VDD) | 3V3 |
| ground | GND |
| data | GPIO4, **with a 4.7 kΩ resistor from data to 3V3** |

Check your probe's wire colours against its own datasheet; they vary by supplier.

**Check the probe's metal sheath with a multimeter before submerging it.** In most waterproof
DS18B20 probes the sheath is insulated from the wires. If yours has continuity to ground or
3V3, it ties the tank water to this node's ground and defeats the isolation the T1 provides
for the pH, ORP and EC probes. Use a different probe, or insulate it from the water.

## 3. Entities

The friendly name is `OpenReef Sensors`, so every entity id starts `openreef_sensors_`.

| Entity | ID | Unit | OpenReef role | Fails to |
|---|---|---|---|---|
| Tank Temperature | `sensor.openreef_sensors_tank_temperature` | °C | `temp` | unknown after 90 s |
| Tank pH | `sensor.openreef_sensors_tank_ph` | pH | `ph`, and the kalk channel's pH guard | unknown after 2 min |
| Tank ORP | `sensor.openreef_sensors_tank_orp` | mV | `orp` | unknown after 2 min |
| Tank Salinity | `sensor.openreef_sensors_tank_salinity` | ppt | `salinity` | unknown after 2 min |
| Room CO2 | `sensor.openreef_sensors_room_co2` | ppm | `co2` | unknown after 3 min |
| Room Temperature | `sensor.openreef_sensors_room_temperature` | °C | `room_temp` | unknown after 3 min |
| Room Humidity | `sensor.openreef_sensors_room_humidity` | % | `humidity` | unknown after 3 min |
| WiFi Signal, Uptime, Status | `sensor.openreef_sensors_wifi_signal`, `…_uptime`, `binary_sensor.openreef_sensors_status` | | diagnostics | — |

ORP and salinity are `internal` while their switch is off: they aren't sent to Home Assistant
at all, so there are no empty entities.

### 3.1 How OpenReef finds them

OpenReef doesn't auto-bind sensors the way it auto-binds dosing channels. In **Settings →
Sensors**, enable each sensor you own and press its **Find matches** button. That scores every
Home Assistant sensor on its entity id, name, device class and unit, and lists the best
candidates; you pick one (or type the entity id). The names above are chosen so that the right
entity scores highest for its role:

| Role | Score of its entity | Next best |
|---|---|---|
| `temp` | 168 | Room Temperature, 124 |
| `ph` | 73 | any other Tank entity, 55 |
| `orp` | 97 | 55 |
| `salinity` | 107 | 55 |
| `room_temp` | 142 | Tank Temperature, 98 |
| `co2` | 124 | — |
| `humidity` | 124 | — |

So **Find matches** offers each one first, and you only need to pick it. Nothing binds without that step.
`tests/test_sensornode_entities.py` runs the integration's own scoring function against the
YAML and fails if a rename breaks this. Keep the words *Tank*, *Room*, *Temperature*, *pH*,
*ORP*, *Salinity*, *CO2* and *Humidity* in the names.

**The kalk pH guard takes a typed entity id**, not a search. Enter
`sensor.openreef_sensors_tank_ph` as the channel's pH entity. OpenReef republishes it as the
fixed `sensor.openreef_kalk_ph_mirror` that the dosing node's firmware subscribes to; nothing in
this node's firmware refers to the mirror. While Tank pH is `unknown` the mirror goes
`unavailable` and the dosing node's guard fails closed.

## 4. Failure behaviour

The three ESPHome components fail in three different ways, which is why the YAML handles each
one explicitly:

| Component | What it does when the sensor fails | What this firmware adds |
|---|---|---|
| `dallas_temp` (DS18B20) | publishes `NaN` on a bad read | drops `NaN`, the **85.0 °C** power-on-reset value and anything outside −10…60 °C, so a glitch never blips the graph; timeout → unknown |
| `ezo` (pH, ORP, EC) | logs `read error` and **keeps the last value** forever; never marks itself failed | drops values outside the circuit's range; timeout → unknown |
| `scd30` | logs a warning and **keeps the last value** | drops CO₂ < 250 or > 10 000 ppm (including the zero it can send before its first measurement), RH outside 0–100 %, and so on; timeout → unknown |

Every reading ends in `timeout:` with the default value `NaN`. ESPHome sends `NaN` to Home
Assistant as `unknown`; OpenReef treats `unknown` and `unavailable` the same. `unavailable`
itself is what you get when the whole node is offline. The timeouts are six or more missed
polls, so a single dropped read doesn't change what you see.

Real extremes are never hidden: the temperature range only rejects the physically impossible,
so a heater stuck on at 50 °C still shows 50 °C.

**What no firmware can detect:** an EZO pH or ORP circuit with its probe unplugged or broken
still returns numbers, and they can look plausible. Atlas's own advice is to read `Slope,?`
(§7.3) at calibration and to recalibrate on a schedule. A reading that sits unnaturally still
for days is the usual sign; OpenReef's trend learning is the better watcher than this node.

## 5. Temperature compensation

The EZO pH and EC circuits correct for the water temperature they are *told*; they have no
thermometer of their own. Atlas's default is 25 °C, and the value **is not retained when
power is cut**.

So the firmware pushes the DS18B20's reading to the pH circuit (and to EC once enabled) every
30 s, with the `T,n` command. ESPHome's `ezo` platform has no YAML action for this, but it
exposes a C++ method (`set_t`), which a short `interval:` lambda calls. That is clean enough
and it is covered by a test (`test_temperature_push_only_sends_a_good_reading`).

- Only a **good** reading is sent (5–45 °C, finite). If the DS18B20 has gone unknown, the push
  stops and the circuits keep the last value until their next power loss, when they revert
  to 25 °C. For pH the error from a few degrees of stale compensation is small, and the
  Tank Temperature entity is what tells you the probe has failed.
- Pushing every 30 s also restores the value within 30 s after a brown-out.
- **ORP has no temperature compensation** (Atlas lists none), so nothing is sent to it.
- For EC, the compensation temperature also matters to the calibration: calibrate with the
  solution at a known temperature.

## 6. Settings and why

### 6.1 Update intervals

| What | Poll | Why |
|---|---|---|
| DS18B20 | 10 s | cheap, and the heater-health logic benefits from a fresh value |
| pH, ORP, EC | 15 s | the EZO read takes about a second; the median below adds about a minute of lag. Fast enough for a tank, slow enough not to flood the queue |
| SCD30 | 30 s | room CO₂ moves slowly, and a longer measurement interval lowers the sensor's noise |
| Temperature push | 30 s | see §5 |

pH, ORP and EC readings go through a five-sample median, which removes single-sample spikes
(a pump switching on, a hand in the tank) without hiding a trend.

### 6.2 I²C frequency: 100 kHz

| Device | Spec |
|---|---|
| Atlas EZO circuits | 100–400 kHz |
| SCD30 | 100 kHz maximum; Sensirion recommends 50 kHz or less; clock stretching required |

100 kHz is the only speed inside both. ESPHome's default on the ESP32 is 50 kHz, which the
EZO datasheets exclude, so the YAML sets 100 kHz explicitly. If the SCD30 misbehaves, 50 kHz
is the speed it was specified for.

**Clock stretching.** The SCD30 holds SCL low for up to 30 ms per frame, and about once a day
for up to 150 ms during internal calibration (Sensirion interface description). The S3's I²C
peripheral waits at most 13 ms, and ESPHome clamps `timeout:` to that. A read that hits a long
stretch can fail once; the next read succeeds and the timeout filter hides the gap. The
`timeout: 13ms` line is there to state the limit, not to raise it.

### 6.3 SCD30

- **Automatic self-calibration is off.** ASC assumes the sensor sees fresh air (about
  400 ppm) for a while each day. A closed fish room rarely does, so ASC drifts the baseline
  low and the sensor under-reads from then on. Do a one-off fresh-air calibration instead (§7.4).
- **Temperature offset (`scd30_temp_offset`) defaults to 0.** The board and its enclosure
  warm the sensor, so it reads high on temperature and low on humidity. Compare against a
  trusted thermometer after an hour of running, then enter the difference as a positive number.
  The chip applies it to humidity as well, which matters if you use the room humidity for
  dew-point and cooling decisions.
- **Pressure and altitude compensation are left out on purpose.** The SCD30 then assumes about
  1013 mbar. CO₂ readings scale with pressure, roughly 1 % of reading per 10 mbar, so near sea
  level it is fine and several hundred metres up it reads noticeably off. If that is you, add
  *one* of `altitude_compensation: 150m` or `ambient_pressure_compensation: 1000mBar` to the
  `scd30` block (pressure wins if both are set).

## 7. Bring-up

Nothing here has been run on hardware. Build and validate first, then work through this in
order.

### 7.1 Build and flash

1. Use ESPHome **2026.10.0** (the YAML sets `min_version`). Copy
   `sensornode-s3zero-reference.yaml` into a new device configuration.
2. In your **local** ESPHome secrets, add `wifi_ssid`, `wifi_password` and a unique
   `openreef_sensors_encryption_key` (32 random bytes, base64). Keep them out of the
   repository, logs and screenshots. API and OTA share that key; see `firmware-encryption.md`.
3. `esphome config sensornode-s3zero-reference.yaml`, then `esphome compile …`.
4. First flash over USB: hold **BOOT**, plug in USB-C, release BOOT. Logs appear only after USB
   enumerates. Disconnect external power before USB flashing if the node is powered from the cup.
5. Add the discovered `OpenReef Sensors` device under **Settings → Devices & services → ESPHome**.

Check the boot log's I²C scan: expect **0x61** (SCD30) and **0x63** (pH), plus **0x62** and
**0x64** once those circuits are fitted. A missing address means a wiring or mode problem; an
extra one means another device is on the bus.

### 7.2 EZO circuits must be in I²C mode

Atlas ships EZO circuits in UART mode. A circuit that doesn't appear in the scan is most
likely still in UART mode. The Atlas datasheets describe a hardware switch (a link between
TX and the probe-ground pad at power-up) that changes the mode **and resets the address to the
factory default**; follow the datasheet for your circuit, not this summary. Your existing pH
circuit already works in I²C, so this matters for the ORP and EC circuits you add.

### 7.3 Calibrate through the bench tools

Calibration commands change what the kalk guard reads, so they are deliberately **not**
one-click buttons. Set `bench_tools: true`, flash, and use the **Bench EZO Command** box in
Home Assistant. Type `<circuit> <command>` (`ph`, `orp` or `ec`). Replies show in **Bench EZO
Response** and the log; commands that only answer `*OK` show a `sent …` line, so confirm with
the `?` queries. Commands that would change an address, baud rate, protocol lock, sleep state
or factory-reset a circuit are refused. **Set `bench_tools` back to `false` and re-flash when
you are done.** Do this with the probe in the calibration solution, never in the tank.

From the Atlas datasheets (read the calibration section of yours before you start):

| Circuit | Order | Commands |
|---|---|---|
| pH | mid first, then low, then high. `Cal,mid` clears any other points | `ph Cal,mid,7.00` → `ph Cal,low,4.00` → `ph Cal,high,10.00`; check with `ph Cal,?` and `ph Slope,?` |
| ORP | one point | `orp Cal,225` in a 225 mV solution; check with `orp Cal,?` |
| EC | **dry calibration first**, then one point (or low/high) | `ec Cal,dry`, then `ec Cal,<value>` in your standard; check with `ec Cal,?` |

Let the reading settle in each solution before issuing its command. Calibration commands
take about a second. Record the date; a drifting slope (`ph Slope,?`) is the signal to
replace the probe.

### 7.4 SCD30 fresh-air calibration (once)

With `bench_tools: true`, take the powered, running node outdoors into open air, away from
people and exhaust, and let it measure for several minutes. Set the `value:` in the
**Bench SCD30 Fresh-Air Calibrate** button to the current outdoor CO₂ figure before flashing
(about 425 ppm is a typical global outdoor value), then press it. Return it indoors,
switch `bench_tools` back to `false`, and re-flash.

### 7.5 Bind it in OpenReef

1. In **Settings → Sensors**, enable each role you own, press **Find matches**, and pick the entity in §3.
2. Set the kalk channel's pH entity to `sensor.openreef_sensors_tank_ph` (§3.1). Confirm the
   mirror follows it, and that unplugging the pH probe's circuit leads to `unknown` within about
   two minutes and the dosing node's guard failing closed. **Test this with the dosing node's
   pumps off and the outlets in a jug.**
3. **If you are moving sensors over from another board:** the entity ids change. Re-pick every
   role, and especially the kalk pH guard's typed id. Don't run both boards under the same
   names at once.

## 8. Enabling ORP and salinity (one line each)

Edit the substitutions at the top of the YAML and re-flash.

| Switch | Does |
|---|---|
| `orp_enabled: true` | starts polling the ORP circuit at 0x62 and exposes **Tank ORP** |
| `ec_enabled: true` | starts polling the EC circuit at 0x64, exposes **Tank Salinity**, and adds it to the temperature push |
| `bench_tools: true` | exposes the bench command box and the SCD30 button (§7.3, §7.4) |

**Salinity needs one-time setup of the EC circuit**, because ESPHome's `ezo` platform publishes
only the *first* value of the circuit's reply. The EZO-EC replies with conductivity
(µS/cm) by default (firmware 2.10 and later: EC only), and the values always come in the order
EC, TDS, S, SG. For salinity to be first, with bench tools on:

1. `ec K,10` — probe type. **10 is for a K 10 marine probe; use your probe's actual K**
   (0.1, 1.0 or 10). The default is 1.0.
2. `ec O,S,1`, then `ec O,EC,0`, `ec O,TDS,0`, `ec O,SG,0` — salinity only. Enable salinity
   *before* disabling EC; with every output off the circuit returns nothing.
3. Calibrate as in §7.3, then set `bench_tools` back to `false`.

K, the output selection and calibration all survive power loss. Salinity is Atlas's practical
salinity in PSU (0–42), which the firmware publishes as ppt; for reef water the two are
numerically the same.

If you forget step 2, the circuit keeps replying in µS/cm. The firmware drops anything above
45 as "not a salinity", so you see `unknown`, never a 50-thousand-ppt reading.

## 9. Checked build

The reference was validated and compiled with **ESPHome 2026.10.0** (Arduino framework on
ESP-IDF, `esp32-s3-devkitc-1`, 4 MB flash). The build environment was a throwaway virtual
environment with dummy credentials outside the repository.

| Build | RAM | Flash |
|---|---|---|
| as shipped (ORP, EC and bench tools off) | 30.5 % (104 355 of 341 760 bytes) | 47.9 % (879 623 of 1 835 008 bytes) |
| all switches on, status LED enabled | 31.9 % (109 079 of 341 760 bytes) | 49.7 % (911 595 of 1 835 008 bytes) |

`esphome config` also passes in both states. **No board was flashed and no hardware was
touched.** That a build succeeds proves nothing about wiring, the T1's jumper and pull-ups,
the probes, the power budget or the readings. Everything in §7 is still to do.

Not covered by any check: whether the status LED sits on GPIO21 or GPIO48 on your clone, and
whether the T1 MkII behaves as §2.1 describes.

## 10. Open questions for the builder

- T1 MkII jumper, IOREF and pull-up facts (§2.1) — check against Whitebox's MkII guide.
- Power budget on the Zero's 3.3 V rail with all three circuits and the SCD30 (§2.1).
- The right `scd30_temp_offset` for your cup (§6.3).
- Whether to add pressure or altitude compensation (§6.3).
