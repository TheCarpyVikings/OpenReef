# Dosing node — Node 1 of the multi-node topology (ESP32-S3 Zero)

**Start here:** [interactive NPS build guide](nps-build-guide.html) — short steps,
saved progress and separate wiring, flashing and bench-test checkpoints. This
document supplies its pin map and detailed commissioning reference.

**This document is the pin and contract authority for Node 1** — the 4-channel
dosing station: 3× Kamoer KPHM100 brushed heads (AWC drain, AWC fill, live food)
on D4184 MOSFET trigger modules, plus the KPHM100-STB10 stepper on a BTT
TMC2209 V1.3. The flashable firmware is `dosingnode-s3zero-reference.yaml`, in
this directory. If copper and this document ever disagree, fix one of them the
same day — never let them drift.

**NPS use:** the later phyto-drip decision repurposes the stepper for phyto;
choose **Food** in OpenReef while keeping the firmware's **Kalk** entity names.
The brushed food head uses **Live food**. Those are separate channels.

Topology context (`MULTINODE_PIVOT_BRIEF.md`, locked 2026-08-03): each equipment
group gets its own ESP32. **Node 1 is pumps only — no physical sensors of any
kind**, with one optional exception decided on 2026-12-30: the two floats in the
water-change containers (§7), so this node can stop its own pumps. Tank telemetry
and tank-side safety (pH probe, leak, display-high, tank floats) belong to future
nodes and reach this one's guards through Home Assistant. The previous single-node design (`reefnode-s3-design.md`) remains a
valid alternative topology; it is no longer the default build.

## 1. Node 1 pin budget — ESP32-S3 Zero

Header pins available on the Zero: GP1–GP13 and GP43/44. GP3 is a strapping pin
(skip it). GP14–GP18 exist only as bottom pads and are unused in this build;
GPIO33–37 are not broken out at all.

| Signal | GPIO | Dir | Notes |
|---|---|---|---|
| `drain_pump` gate | **1** | out | D4184 TRIG |
| `fresh_pump` (fill) gate | **2** | out | D4184 TRIG |
| `livefood_pump` gate | **4** | out | D4184 TRIG (GP3 skipped — strapping) |
| TMC2209 ENN | **5** | out | low = driver enabled |
| TMC2209 INDEX | **6** | in | |
| TMC2209 UART TX | **43** | out | 500 kBd — the Zero's "TX" silk = UART0 default |
| TMC2209 UART RX | **44** | in | the Zero's "RX" silk |
| I²C SDA — *optional* | **7** | in/out | UPS 3S battery monitor only; unused unless the package in §6 is on |
| I²C SCL — *optional* | **8** | out | same bus, same package |
| New saltwater "empty" float — *optional* | **9** | in, pull-up | open = empty; unused unless the package in §7 is on |
| Waste "full" float — *optional* | **10** | in, pull-up | open = full; same package |
| spares | 3 (avoid), 7–13 (7 and 8 only with the §6 package off, 9 and 10 only with the §7 package off) | — | GP21 (or GP48 on some clones): onboard WS2812 |

Power: one fused 12 V motor rail; 12 V→5 V buck feeds the Zero; the Zero's 3V3
pin feeds TMC2209 VIO. TMC2209 at UART address 0x00, R_SENSE 0.11 Ω.

**Hard consequence of GP43/44:** UART0's default pins drive the stepper, so the
logger must run on native USB — `logger: hardware_uart: USB_CDC` (arduino
framework; `USB_SERIAL_JTAG` under esp-idf). This keeps application logs off
the driver UART. ROM boot output is separate; see the physical check below.

## 2. Bench gates — pass these before wiring is called done

1. **D4184 floating-TRIG check (fail-OFF gate).** With 12 V applied and the TRIG
   wire disconnected, the pump must NOT run. Most D4184 modules carry their own
   gate pull-down; verify this one does — if the pump twitches or runs with TRIG
   floating, **add a 10 kΩ resistor from TRIG to GND** on that module and
   repeat the check. This supplies a floating-input pull-down; the actual
   crash, reset and power-interruption checks still need to pass.
2. **ROM boot output on GP43 is expected; prove no motion at boot.** The S3's
   boot ROM can transmit on GP43 before application firmware runs, independently
   of the logger setting. CRC checking is not a physical fail-OFF guarantee.
   Verify ENN keeps the driver disabled and that cold boot, reset and power
   interruption cause no uncommanded movement, with outlets in catch containers.
3. **Flyback diodes.** Fit suitable diodes directly across each brushed motor's
   tabs, banded end to motor positive. A 1N5819 is rated 1 A; an SS34 is rated
   3 A, so they are not interchangeable by assumption. Check the actual motor
   current, switching transients and diode thermal ratings before accepting
   the installed part.

## 3. Entity contracts — pointers, not copies

One authority per table; this document deliberately does not duplicate them:

- **Kalk channel (25 entities, contract rev 3):** `kalk-doser-esphome-design.md`
  §6, plus `Kalk Min Gap (min)` from Stage E. Auto-bind expects **25 of 25**.
- **Live-food channel (22 entities, brushed):** `reefnode-s3-design.md` §3 —
  frozen at Stage D and unchanged by the pivot. Auto-bind expects **22 of 22**.
- AWC drain/fill switches are **explicit-bind** but keep the reference names
  (`AWC Drain Pump`, `AWC Fill Pump`).

Both reference YAMLs are held to these tables by CI
(`tests/test_entity_contract.py`) — a rename fails the build.

**Stubbed floats (accepted trade, locked):** `Kalk Reservoir Low` and
`Live Food Reservoir Low` exist as template sensors reading permanently clear —
no floats are fitted on this node. Names are untouched, so the auto-bind counts
hold and the firmware guard chains keep their `reservoir_low` step. OpenReef estimates the
remaining stock and warns; this is not a physical empty interlock. The
water-change containers are separate and can have real floats: §7.

**Node identity / multi-node prefix convention:** each node sets
`friendly_name: OpenReef <Function>` ("OpenReef Dosing" here → entity prefix
`openreef_dosing_`). The suffix contract is prefix-agnostic, so any prefix
binds; distinct prefixes are what keep entity ids from colliding across nodes.
Auto-bind refuses ambiguous suffixes when multiple nodes match a role; choose
those entities explicitly in the per-role overrides. Existing bindings are kept
for ambiguous roles. The kalk pH guard
subscribes to the fixed HA-side id `sensor.openreef_kalk_ph_mirror`, published
by the integration — node-agnostic by design; the probe lives on the
[sensors node](sensornode-s3zero-design.md) and nothing here changes when it
does.

## 4. Safety model on this node — thinner than the reefnode's, stated plainly

1. Dosing enable switches boot OFF and need a verified OpenReef sync before
   schedules run. The enable lease expires after 180 seconds without renewal;
   losing the API connection stops food dosing. The D4184 floating-TRIG gate (§2.1) checks the
   hardware stays off while GPIOs are floating.
2. Per-pump max-runtime watchdogs (drain/fill 180 s, live food 60 s, stepper
   expected motion time × 1.5 + 5 s, capped at 2 h) FAIL-LOCK the node — a **software** latch (`Clear Lock` re-arms; displays as
   "OpenReef Dosing Clear Lock"). The trip latch survives reboot; an interrupted
   food dose also locks the node. There is no master relay on this node.
3. The reservoir ledger is an estimate, not an automatic physical empty cutoff
   (floats stubbed, §3). HA checks food expiry and renews the firmware enable
   lease only after verifying settings. Expired phyto also stops the standing drip.
4. With the optional floats package (§7), the fill pump will not start while the
   new saltwater container is empty, nor the drain pump while the waste container
   is full, and a pump already running is stopped here if OpenReef hasn't.
5. Flood-hazard sensing (leak, display-high) is not on this node. The
   [sensors node](sensornode-s3zero-design.md) carries the tank readings; leak
   and display-high sensing is still to come and will act through HA's AWC
   guards once bound.

**Residual risk:** a shorted MOSFET or shorted TMC2209 on this node runs until
12 V is pulled — no GPIO and no software latch can stop it. Mitigations: the
fused motor rail, dose outlets ending **in air above the tank waterline**, and
limited source and waste volumes. An outlet air gap prevents tank back-siphoning
but does not stop an elevated source siphoning forward. Test every line with
power off at its actual heights; do not rely on pump tubing as a guaranteed
siphon stop. Limit both possible addition and removal to what the tank can tolerate.
The single-node topology's master fail-OFF relay + hardware coil float remain
available by building the reefnode instead; Node 1 trades them for simplicity
knowingly.

<a id="5-checked-build-and-commissioning--2026-10-25"></a>

## 5. Checked build and commissioning — rechecked 2026-10-31

The **current workspace source**, including its API/OTA encryption changes,
was validated and compiled with **ESPHome 2026.10.0**, Arduino on ESP-IDF
5.5.6, for a 4 MB ESP32-S3: configuration hash `0x40a91e4a`, RAM 32.4%,
flash 49.6%. This is a source snapshot, not a claim that v0.7.228 contains
these later changes. No physical board was flashed. The build used dummy
credentials in a temporary copy; compile your own configuration. Confirm the
actual board/clone flash size and motor rating before using these defaults.

The slimcdk component is pinned at
`b5f0e44ae8732f68b9bbeaed9e962ca052d04cdb`. Driver setup belongs under
`esphome.on_boot`; the old driver-level `on_boot` did not validate. The direct
`enable(false)` method avoids that component's incompatible disable-action
code generation on ESPHome 2026.10.0. The local `esphome_components/openreef_tmc2209`
wrapper holds ENN off during setup and cuts it before UART stop calls. Copy
that directory alongside the YAML; the YAML alone is no longer sufficient.
Current external-component warnings do
not prevent compilation; retest before upgrading ESPHome or that dependency.

### 1. Finish the wiring, with power disconnected

Use the GPIO table in §1, not the older reefnode pin map.

- Feed the D4184 motor supplies and TMC **VM** from the fused 12 V rail.
  Adjust and measure the buck's output at **5 V before connecting the ESP32**.
  Buck output feeds ESP32 **5V**, not 3V3. Tie controller, buck and drivers to
  common ground. Never connect 12 V to an ESP32 pin.
- D4184 trigger inputs: **GP1 drain, GP2 saltwater fill, GP4 live food**.
  Connect supply/load terminals according to the actual module's markings.
  Check the flyback diode band points to motor positive (§2).
- TMC: **GP5 → ENN**, **GP6 ← INDEX**, **GP43 → 1 kΩ resistor → PDN_UART**,
  **GP44 → the same PDN_UART**, **3V3 → VIO**, common GND. Set UART address
  **0** (MS1/MS2 low). Identify the two motor coil pairs before connecting
  A1/A2 and B1/B2; don't rely on wire colour. Keep STEP/DIR unused in this
  UART + INDEX design. On the documented BTT V1.3 board, factory PDN_UART
  routing uses J1 pin 4; its solder option can reroute it to pin 5. Identify
  the actual PDN_UART connection and solder state on your board, using its
  manufacturer diagram; do not assume every clone has the same routing.
- The reference initially requests **0.6 A RMS**. Confirm the motor's current
  rating before energising it; this value and driver temperature need a bench
  check. Fit the driver heatsink without bridging pins. Never unplug its motor
  or driver while powered.

Manufacturer references: [Waveshare S3 Zero](https://docs.waveshare.com/ESP32-S3-Zero),
[BTT TMC2209](https://github.com/bigtreetech/docs/blob/master/docs/TMC2209.md),
[the pinned driver's UART wiring](https://github.com/slimcdk/esphome-custom-components/tree/b5f0e44ae8732f68b9bbeaed9e962ca052d04cdb/esphome/components/tmc2209#configuration-of-uart-bus).
Clone markings, flash size and motor rating still need checking on the actual
parts. When USB flashing, disconnect the external buck/12 V supply first.

### 2. Flash the controller

1. Use ESPHome Device Builder **2026.10.0** and copy
   `dosingnode-s3zero-reference.yaml` into a new device configuration. Also copy
   this directory's `esphome_components` folder next to the YAML. Preserve
   the entity names, GPIOs and pinned external-component ref. In your local
   ESPHome secrets, provide `wifi_ssid`, `wifi_password` and a unique
   `openreef_dosing_encryption_key` (32 random bytes, base64 encoded). The
   current YAML requires that API key and its OTA encryption inherits it.
   Keep these values local; do not paste them into the guide, logs or repository.
2. Validate, then compile. From an ESPHome shell the equivalent commands are:
   `esphome config dosingnode-s3zero-reference.yaml` and
   `esphome compile dosingnode-s3zero-reference.yaml`.
3. With the motor rail and external buck disconnected, hold **BOOT**, plug in
   a USB data cable, release BOOT and use **Install → Plug into this computer**
   in Device Builder (or download the factory image and use ESPHome Web).
   If connection fails, hold BOOT while reconnecting. Do not flash the review's
   dummy-network build; compile your own Wi-Fi configuration.
4. Reboot after flashing. Confirm Wi-Fi and USB logs. A TMC communication error
   is expected while its motor supply is disconnected; after powering the
   wired driver, reboot, verify communication and clear the latched fault.
   Do not calibrate a driver reporting failure.

### 3. Add it to Home Assistant and bind it in OpenReef

1. In **Settings → Devices & services**, add the discovered **ESPHome** device
   `OpenReef Dosing`. If discovery misses it, add ESPHome with the device's IP.
2. Keep individual channel enables and schedules **off** during setup and
   calibration. In OpenReef, **Settings → Dosing → Show the Dosing tab** is
   also the dosing master control; it must be on for the later dose tests.
3. In **Settings → Dosing channels**, use **+ Live food doser** for the
   brushed food head. This preset selects **Live food** and the brushed
   driver; rename the channel for rotifers if needed. Auto-bind **22/22**,
   then **Save**. **+ Live brine pump** in NPS settings is the same preset.
4. In **Settings → Automated NPS system**, use **+ Phyto pump**. This selects
   **Food** and the stepper driver. Configure it in **Settings → Dosing
   channels**, auto-bind **25/25**, then Save. Its device entities still say
   **Kalk**; do not rename them. There is no separate driver-type selector.
   If multiple devices match, select the correct entity overrides. Counts
   alone do not prove readiness: check availability, successful sync and
   actual pump identity during the cup tests.
5. Pick **AWC Drain Pump** and **AWC Fill Pump** explicitly in Water Change
   setup. Calibrate those from that page later; they do not use the food
   channel's calibration button.
6. **Automatic rinse is disabled** in both the integration and this firmware.
   It shares the AWC saltwater fill pump and cannot safely run independently.
   Flush the food line manually. Old saved chaser values are not actuated.

### 4. Prove one food pump at a time with water into a jug

1. Place both ends away from the aquarium. Leave the real food-shelf bottle
   unlinked while testing with water, so test doses do not debit actual food
   stock. Power the assembled node and pass the floating-trigger/boot checks
   in §2. All motor outputs must be stopped.
2. Use **Prime once (~5 s)** until the outlet is bubble-free. Confirm flow
   direction and the actual delivered water; the UI alone cannot confirm flow.
3. **Brushed:** run the **30 s burst**, measure its output, enter that volume
   and **Save calibration**. **Stepper:** run **100 revolutions**, collect all
   output, enter it and save. The reference requests **320,000 microsteps**:
   100 revolutions assumes a 200-full-step motor at 16 microsteps. At the
   default 400 steps/s this takes **800 s (13 min 20 s)**. Confirm the motor
   specification and wait for it to stop before measuring.
4. Reboot with schedules off; confirm calibration survives and neither pump
   starts. Check sync is successful and all bound entities are available.
5. With water still going to the jug, give the channel a small test schedule,
   sufficient daily cap and fresh reservoir record. Turn on **Channel enabled**
   and **Scheduled dosing**, set a positive daily amount, Save and verify
   **synced**. Manual **Dose now** still needs the firmware enable, calibration,
   freshness and guards; it is not a bypass. Deliver a measured test dose and compare with the command, then disable/save. Tiny
   phyto pulses belong on the stepper; verify many pulses together because a
   household jug cannot resolve 0.1 ml. Brushed runs must be under 60 s.
6. Check disable/suspend and daily-cap refusal. For a **lost INDEX** test,
   power off, disconnect INDEX, power up and use the ESPHome device's **Kalk Prime / Test (run 5s)** button in HA,
   with the outlet in the jug. It should trip after roughly 2–3 s without INDEX progress and refuse
   another motion.
   Power off, restore INDEX, reboot and clear the lock before retesting.
7. Disconnect Wi-Fi/API during a food test; verify motion stops. Stop Home
   Assistant while keeping the device online; verify the firmware dosing-enable switches turn OFF within 180 s and
   no subsequent scheduled motion occurs. A tiny dose that has already
   finished cannot prove this; keep a separate ESPHome network log viewer
   connected to observe the device while HA is stopped. Check it stays stopped after a tripped-node reboot.
8. In Water Change → **Pumps & calibration**, run drain and fill separately
   into containers using **Run 30 s**, **Run 60 s** and **Save fit**. Prove
   their 180 s watchdog with a bounded water supply/catch container before
   relying on water exchange. OpenReef refuses any normal leg longer than 170 s before starting the drain; choose
   smaller, more frequent changes if the calibrated pumps need longer. Restart HA
   during a water change: both pumps must stop and a fault must require you to
   reconcile levels. It must never automatically fill based on downtime.

### 5. Connect food and start a small schedule

- Select the correct shelf bottle. If pumping directly from that bottle,
  check **The bottle IS the reservoir**. If you decant into a separate jar,
  leave it unchecked and log each refill instead. Set the actual container
  volume and choose **Refrigerated** only when physically chilled.
- For a decanted jar, **Refilled — reset ledger** records its volume and
  transfer; **Refreshed today** records its food age. Standing **Loaded today**
  can combine freshness and the linked transfer. Only record food actually
  added. A refrigerated bottle keeps the shelf's opened date and shelf life;
  a Refreshed tap does not make an old bottle fresh.
- Check freshness explicitly: ordinary **Food** channels default to shelf life
  0 (tracking off). A refrigerated linked bottle uses its shelf clock. For
  the intended room-temperature phyto drip, **Standing density (phyto drip)**
  exposes freshness controls and starts with a day clock. Inspect its preview:
  if measured bottle density is supplied, standing mode can derive ml/day.
  Do not treat an unmeasured density as a dose prescription.
- Prime into a cup and check the outlet above the tank's waterline, then prove
  power-off behaviour with the actual source heights. Set the daily amount
  deliberately; this review does not prescribe a new feeding dose. Use the current measured daily amount as the
  starting point, spread over the day, then verify the preview and daily cap.
- Enable the channel and schedule, save, and check **synced**. Watch the first
  doses and compare measured output with the bottle ledger after its update.
  The ESPHome counters estimate commanded volume; no flow sensor proves food
  reached the tank. Observed counter changes and their matched-drain debt are
  saved together; an interrupted dose must not report its full target as delivered.
- Leave **Matched drain on** off until the AWC bucket checks pass. Link only
  live-food suspension whose **measured salinity matches the tank**: a rinsed
  crop resuspended in tank-strength saltwater, not 27 ppt culture water or
  unmatched phyto. Check total added liquid and salinity during supervised runs.
- Follow the [interactive build checkpoints](nps-build-guide.html) and the
  [current audit's hardware acceptance](../AWC_NPS_SAFETY_AUDIT.md#hardware-acceptance-still-required).
  The older dosing smoke test §11b/§12 is superseded for this Node 1 build;
  its chaser and outage instructions do not match the current firmware.

**Limits of this review:** direction, actual flow, clone GPIO/power details,
thermal behaviour and physical fail-OFF remain bench checks. Automatic rinse
is disabled. This node has no independent relay, leak sensor, measured flow
or real reservoir float. A persisted software lock cannot stop failed power
electronics. No claim of hardware acceptance follows from a successful build.
See [the safety audit](../AWC_NPS_SAFETY_AUDIT.md) for the fault cases and the
remaining commissioning gates before unattended use.

<a id="6-optional-battery-backup-level"></a>

## 6. Optional: battery-backup level from a Waveshare UPS Module 3S

If you power the node's cup wall from a Waveshare UPS Module 3S, the node can
read the UPS's own power monitor (an INA219 at I²C address **0x41**) and report
the battery level and whether the wall supply has failed. **It is off by
default.** Without it the reference config is unchanged and GPIO7/GPIO8 stay
spare.

What you get in Home Assistant, once the package is on:

| Entity | Meaning |
|---|---|
| Battery Pack Voltage / Current / Power | Read every 2 s; sent every 30 s (current also at once on a 50 mA step) |
| Battery Level | Straight line from 9.0 V (0 %) to 12.6 V (100 %) on the averaged pack voltage, clamped. A rough guide: on mains the pack floats at 12.6 V and reads 100 %, so it means most while "On Battery" is on |
| On Battery | On when the pack is discharging by more than 50 mA: on after 6 s, off after 20 s, so a brief dip or the charger's switch-over does not flicker it |

This is a power-supply monitor, not a tank sensor, so it does not break the
pumps-only rule. Nothing in the pump, stepper, guard or lock logic reads these
entities, and a missing or unpowered INA219 just leaves them unavailable. Using
"On Battery" in the panel or the guardian is a separate, later change. "On
Battery" only reaches Home Assistant during a power cut if this node, the
Wi-Fi and Home Assistant's host are also on backup power; the 12 V pumps are
not.

### Wiring, with power off

Use a 4-core lead of two twisted pairs (SDA with a GND, SCL with a GND), 0.5 m
or shorter. 100 kHz is the speed the package uses and suits that length.

| UPS 3S 2×4 header (2.54 mm) | Zero |
|---|---|
| pin 8 EXT_SDA | **GPIO7** |
| pin 7 EXT_SCL | **GPIO8** |
| pin 3 or 4 GND | the node's ground |
| pins 1–2 (5V), 5–6 (3V3) | **leave empty** |

**No 3V3 or 5V wire.** Each board keeps its own 3.3 V rail; joining two
regulators makes them fight. The ESP32 only pulls the lines low, and the UPS's
own 4.7 kΩ pull-ups to its 3.3 V pull them high, so the Zero's internal
pull-ups are only a backstop.

### Two checks before plugging in

1. **The UPS's I²C level pad (J1) must be on 3V3.** J1 is a three-way solder
   pad that picks 3V3 or 5V for the header's I²C lines; 3V3 is the shipped
   default. With the UPS on and the lead unplugged, header **pin 8 must read
   about 3.3 V to GND**. If it reads 5 V, move J1 to 3V3 first: the ESP32-S3's
   pins are not 5 V tolerant.
2. **Mark pin 1 on the 2×4 plug**, matching the UPS board's pin 1. A plug turned
   round puts the GND wires on 3V3 and SDA/SCL on 5V.

### Turn the package on

1. Copy `dosingnode-ups3s-package.yaml` into the same folder as
   `dosingnode-s3zero-reference.yaml` (next to the `esphome_components` folder).
2. In the reference config, uncomment `packages:` and the `ups3s` line, so it reads:

   ```yaml
   packages:
     ups3s: !include dosingnode-ups3s-package.yaml
   ```

3. Compile and flash as in §5. Check the log on first boot: the I²C scan should
   find **0x41**. If it finds nothing, recheck the lead, pin 1 and that the UPS's
   switch is on (its 3.3 V rail, and so the INA219, is off when the switch is off).

To turn it off again, comment the `ups3s` line out, and `packages:` too if nothing
else is under it.

### Bench check: the current's sign

The INA219 reads **negative** while the pack is discharging. Check this once,
before trusting "On Battery": with the UPS charging normally, "Battery Pack
Current" reads zero or slightly positive. Unplug the UPS's charger and watch it
go **below zero** (and "On Battery" turn on about 6 s later); plug the charger
back in and "On Battery" turns off after about 20 s. If the current never goes
negative, or goes negative with the charger plugged in, do not trust "On
Battery": recheck the wiring and pin 1 first.

**Checked build:** validated and compiled with ESPHome 2026.10.0, package off and
on, for a 4 MB ESP32-S3. Package off: RAM 32.4 %, flash 49.6 %. Package on: RAM
32.9 %, flash 50.8 %. No physical board was flashed; the bench check above is
what proves the readings on yours.

## 7. Optional: water-change floats

Two float switches stop the water-change pumps running dry or overfilling: one low
in the **new saltwater** container ("empty") and one high in the **waste** container
("full"). They come from an optional package,
[`dosingnode-awc-floats-package.yaml`](dosingnode-awc-floats-package.yaml), which is
**off by default**. Fit both floats before turning it on: an input with nothing on it
reads as tripped, and that pump will not start.

| Entity | What it does |
|---|---|
| AWC Fresh Reservoir Empty | On when the new saltwater float trips: on after 0.5 s, off after 5 s |
| AWC Waste Reservoir Full | On when the waste float trips: same timing |

**Who stops the pump.** A pump whose container has tripped is refused at once. If the
pump is already running, OpenReef reads the floats every 2 s and pauses the change,
then carries on by itself when the float clears. The node waits 10 s for that and then
stops the pump itself, which covers Home Assistant or the Wi-Fi being down. It waits
because OpenReef treats a pump that stops on its own as an unknown volume and latches a
fault instead of pausing.

### What you need

Two float switches that are plain contacts with two wires (reed type), in plastic
suitable for saltwater. Side-mounted ones with a hinged arm work well, because turning
the body round swaps which way they switch. The input draws well under 1 mA, so any
contact rating is enough. **Never run 12 V or a pump's supply through a float.**

### Mount them

- **New saltwater, low down.** Set it so it trips while at least 2 cm of water still
  covers the pump's intake. The pump can run for up to about 10 s after the trip.
- **Waste, high up.** Leave room above it for what the drain pump moves in 10 s, plus
  what is left in the tubing.
- Hang them on a bracket from the rim if you can. A hole drilled below the waterline is
  one more place to leak.
- Keep the arm clear of the wall and of the tubing, so it can swing its full travel.

### Wiring, with power off

| Float | Zero |
|---|---|
| New saltwater, either wire | **GPIO9** |
| New saltwater, other wire | the node's ground |
| Waste, either wire | **GPIO10** |
| Waste, other wire | the node's ground |

The Zero's internal pull-ups are on. If a long lead beside the pump wires makes a reading
flicker, add a 10 kΩ resistor from that pin to **3V3**. Never to 5 V.

### Check each float with a meter first

Both contacts must be **closed while all is well**, so a cut wire or a pulled plug stops
the pump too. Before connecting anything, hold each float the way it will be mounted and
use the meter's continuity range:

| Float | Arm position | Must read |
|---|---|---|
| New saltwater | lifted, as if floating | closed (beeps) |
| New saltwater | at its lowest | open |
| Waste | at its lowest | closed (beeps) |
| Waste | lifted, as if floating | open |

If one is the wrong way round, turn its body half a turn (180°) and check again.

### Turn the package on

1. Copy `dosingnode-awc-floats-package.yaml` into the same folder as
   `dosingnode-s3zero-reference.yaml`.
2. In the reference config, uncomment `packages:` and the `awc_floats` line. Leave the
   `ups3s` line as it is.

   ```yaml
   packages:
     awc_floats: !include dosingnode-awc-floats-package.yaml
   ```

3. Compile and flash as in §5.
4. In OpenReef, **Water Change → Setup & calibration**, pick **AWC Fresh Reservoir Empty**
   as the fresh-empty sensor and **AWC Waste Reservoir Full** as the waste-full sensor.
   Without this step the node still stops the pumps, but OpenReef faults instead of pausing.

### Bench test, with both lines in a jug

1. Both entities read **off** with the floats in their normal position. Lift or drop each
   arm by hand: its entity turns **on** within a second, and **off** about 5 s after you
   put it back.
2. Hold the new saltwater float down and switch **AWC Fill Pump** on in Home Assistant. It
   must not run. Do the same with the waste float held up and **AWC Drain Pump**.
3. Start **AWC Fill Pump** by hand, then hold its float down. The pump must stop after
   about 10 s. Repeat for the drain.
4. Start a small water change and trip a float part-way. OpenReef must say it is
   **paused**, not faulted, and carry on within about a minute of the float clearing.
5. Pull one float's plug out. Its entity must turn **on**.

A float is a moving part and can stick, so OpenReef's litre count still matters: it blocks
a change that will not fit. Lift each arm by hand once a month and look for salt creep.

**Checked build:** validated and compiled with ESPHome 2026.10.0 for a 4 MB ESP32-S3.
Package off: RAM 32.4 %, flash 49.6 %. Package on: RAM 32.6 %, flash 49.7 %. With the
battery package as well: RAM 33.0 %, flash 50.9 %. No physical board was flashed and no
real float was connected; the bench test above is what proves yours.
