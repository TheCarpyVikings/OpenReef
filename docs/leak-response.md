# When there's a leak

OpenReef can switch off equipment you choose when a leak sensor gets wet, at any
time. It is off until you turn it on, and nothing is ticked for you.

**This is not a flood alarm and doesn't replace one.** It works only while Home
Assistant, your network and the plugs do. A dead plug, a full router or a power cut
can stop it. Keep a leak alarm that makes its own noise, and a way to cut the power
by hand.

## Set it up

1. Give OpenReef a leak sensor. There are two places: **Leak** under Settings →
   Sensors, and the leak sensor in the water change settings. It listens to both.
2. Arm the equipment in Settings → Equipment. Only armed equipment can be ticked.
3. Open Settings → **When there's a leak**. Tick what should switch off, and read
   the line beside each one.
4. Turn on **Switch things off when there's a leak**, and save.
5. Press **Try it**. It says what a leak would switch off now, and what it
   wouldn't and why. It switches nothing.

Then test it for real once, while you are there: wet the sensor, and check each
plug with your own eyes.

## What to think about before you tick something

- **Heater.** A heater must never run in a sump that has drained. The tank cools
  while it is off.
- **Return pump.** The sump level changes when it stops, and a top-up can then
  overfill it. Tick the top-up as well.
- **Wavemakers and air pumps.** Your fish and corals need the flow and the oxygen.
  Leave them on unless they can be part of a leak.
- **The mixing station and dosing.** Each has one tick, which uses the stop it
  already has. A mix carries on after you clear the leak. Missed doses are not
  made up.

## What happens when a sensor gets wet

1. OpenReef waits, 10 seconds unless you change it (0 to 300). If the sensor is dry
   by then, nothing happens.
2. It switches off what you ticked and reads each plug back. One that didn't go off
   is tried again every 30 seconds.
3. It tells you what was wet, what is off and what is still on, in a notification,
   in the log and on a card at the top of every page.

A water change doesn't wait for its own leak sensor. It stops at once, and the
return pump with it, whether this setting is on or off. With the setting on, either
sensor stops a running water change, after the wait if it isn't the water change's own.

## Until you clear it

What switched off stays off, even if the floor dries or Home Assistant restarts. No
mode, schedule, timer, "Max off" limit, restart delay, water change or top-up
switches it back on. No water change starts, and no mix or dose either if you
ticked those.

You can still switch something on by hand. OpenReef notes it and leaves it on, until
a second leak or a restart while a sensor is wet. It can't tell you from an automation of your own in Home Assistant, so
an automation that switches a plug on counts as you. It switches the plug off again
for the first 10 seconds, and then leaves it.

**Clear the leak** is on the card. It waits until the sensors are dry. Clearing
switches nothing on. The card says what comes back by itself and when, and what is
left for you. If the leak also stopped a water change, this clears that fault too.

## How it decides

| What happens | What OpenReef does |
| --- | --- |
| A sensor is already wet when OpenReef starts, or when you turn this on | Counts it as a leak after the wait |
| You tick or arm something while there is a leak | Switches it off at once |
| You untick something, or turn the setting off, while there is a leak | Keeps it off until you clear the leak |
| You rename or remove equipment that is held off | Keeps its plug off until you clear the leak |
| A sensor is unavailable or unknown | Doesn't count it as a leak, and says it can't be relied on |
| The sensor that was wet stops answering | Keeps the leak, and can't clear it until the sensor answers or you take it off |
| A plug isn't answering | Keeps trying, and tells you to check it |
| A plug drops out and comes back switched on | Switches it off again. If Home Assistant never saw it drop out, it counts as switched on by hand |
| You tick the return pump, and your skimmer is set to stop with it | The skimmer goes off too |

## What it can't do

- See a leak where there is no sensor.
- Switch anything that isn't a switch in Home Assistant. Lights and pumps with
  another kind of control can't be ticked.
- Stop water that runs by gravity, or a pump on a plug OpenReef doesn't know.
- Know that a pump stopped. It reads the plug, not the pump.
