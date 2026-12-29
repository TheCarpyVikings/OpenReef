"""The showroom's story: a made-up 250 L reef and the two months behind it.

Everything here is invented. ``seed_config`` is how the keeper set the tank up.
``play`` is what they did next, played through the real handlers in time order,
so the summaries, the reports and the logs are the backend's own.
"""

from __future__ import annotations

import math
import os
import random
from datetime import datetime, timedelta, timezone

from demo_tank import Clock, StoryRefused, Tank, integration

# It is always mid-morning in the showroom: the water change has run, a hatch
# is under way and the day's feeds are still to come. The browser holds the
# demo's clock at the same hour (site/src/demo/calendar.ts).
SHOWROOM_HOUR, SHOWROOM_MINUTE = 10, 30
HISTORY_DAYS = 62  # a whole calendar month, whatever day this runs on

# DEMO_DATE=2027-02-01 replays the refresh of another day.
TODAY = datetime.fromisoformat(os.environ.get("DEMO_DATE") or datetime.now(timezone.utc).date().isoformat())
NOW = TODAY.replace(tzinfo=timezone.utc, hour=SHOWROOM_HOUR, minute=SHOWROOM_MINUTE, second=0, microsecond=0)
rng = random.Random(52)


def iso(dt: datetime) -> str:
    return dt.isoformat().replace("+00:00", "Z")


def days_ago(days: float, hour: int | None = None) -> datetime:
    dt = NOW - timedelta(days=days)
    if hour is not None:
        dt = dt.replace(hour=hour, minute=rng.randrange(0, 55), second=0)
    return dt


def at(days: int, clock: str) -> datetime:
    hour, minute = clock.split(":")
    return (NOW - timedelta(days=days)).replace(hour=int(hour), minute=int(minute), second=0)


def _readings(param: str, days: int, start: float, end: float, jitter: float,
              unit: str, every_days: float = 1.0) -> list[dict]:
    rows = []
    n = int(days / every_days)
    for i in range(n):
        t = days - i * every_days
        frac = 1 - t / days
        value = start + (end - start) * frac + rng.uniform(-jitter, jitter)
        rows.append({
            "id": f"demo:{param}:{i}",
            "timestamp": iso(days_ago(t, hour=19)),
            "value": round(value, 2),
            "unit": unit,
            "source": "manual",
            "notes": "",
        })
    return rows


# What each plug draws, in watts. The heater's power is its own story (HeaterRig);
# this is its average over a day.
HEATER_WATTS = 38
WATTS = {"return": 38, "skimmer": 22, "ato": 1.2, "wave": 14, "wave2": 14, "frag": 0}
KWH_PER_DAY = 3.1
TODAY_SO_FAR = 10.5 / 24
# Short names: a longer one pushes the Energy cards off the side of an iPhone.
METERS = {
    "daily": ("sensor.day", TODAY_SO_FAR),
    "weekly": ("sensor.week", NOW.weekday() + TODAY_SO_FAR),
    "monthly": ("sensor.month", NOW.day - 1 + TODAY_SO_FAR),
}

# A plug-in pump has no motor steps, but the Dosing tab calls a head without
# them "Not calibrated", whatever its ml/s says.
STEPS = {"stepsPerMl": 1}


def seed_config() -> dict:
    sensors = {
        "temp": "sensor.showroom_tank_temp",
        "ph": "sensor.showroom_ph",
        "salinity": "sensor.showroom_salinity",
        "orp": "sensor.showroom_orp",
        "sump_temp": "sensor.showroom_sump_temp",
        "room_temp": "sensor.showroom_room_temp",
        "leak": "binary_sensor.showroom_leak",
    }
    config = {
        "tank": {
            "name": "The Showroom Reef",
            "owner": "OpenReef",
            "volumeLitres": 250,
        },
        "display": {"setupComplete": True},
        "watchdog": {"enabled": True, "lastHeartbeat": iso(NOW - timedelta(hours=2)),
                     "lastNotificationTest": iso(days_ago(20, hour=9))},
        "alerts": {"persistentNotifications": True},
        "trustCheck": {"lastBackupReview": iso(days_ago(6, hour=9))},
        "edgeFailsafes": {"enabled": True, "heater": True, "ato": True, "returnPump": True,
                          "lastReviewed": iso(days_ago(40, hour=9)), "notes": ""},
        "modePreviews": {
            "feed": {"skimmer": "off", "wavemaker": "off", "wavemaker2": "off"},
            "maintenance": {"return_pump": "off", "heater": "off", "skimmer": "off", "ato": "off"},
        },
        "energy": {"tariff": 0.28, "currency": "GBP",
                   **{f"{span}_energy_entity_id": meter for span, (meter, _) in METERS.items()}},
        "reports": {"scoreLog": _scores()},
        "sensors": {
            sid: {"entity_id": eid, "enabled": True} for sid, eid in sensors.items()
        },
        "equipment": {
            "return_pump": {"type": "return_pump", "label": "Return pump",
                            "armed": True, "switch_entity_id": "switch.showroom_return",
                            "power_entity_id": "sensor.showroom_return_power",
                            "energy_entity_id": "sensor.showroom_return_energy"},
            "heater": {"type": "heater", "label": "Heater",
                       "armed": True, "switch_entity_id": "switch.showroom_heater",
                       "power_entity_id": "sensor.showroom_heater_power",
                       "energy_entity_id": "sensor.showroom_heater_energy",
                       "heaterMonitor": {"mode": "heater"}},
            "skimmer": {"type": "skimmer", "label": "Skimmer",
                        "armed": True, "switch_entity_id": "switch.showroom_skimmer",
                        "power_entity_id": "sensor.showroom_skimmer_power",
                        "energy_entity_id": "sensor.showroom_skimmer_energy"},
            "ato": {"type": "ato", "label": "ATO",
                    "armed": True, "switch_entity_id": "switch.showroom_ato",
                    "power_entity_id": "sensor.showroom_ato_power",
                    "energy_entity_id": "sensor.showroom_ato_energy"},
            "wavemaker": {"type": "display_wavemaker", "label": "Wavemaker left",
                          "armed": True, "switch_entity_id": "switch.showroom_wave",
                          "power_entity_id": "sensor.showroom_wave_power",
                          "energy_entity_id": "sensor.showroom_wave_energy"},
            "wavemaker2": {"type": "display_wavemaker", "label": "Wavemaker right",
                           "armed": True, "switch_entity_id": "switch.showroom_wave2",
                           "power_entity_id": "sensor.showroom_wave2_power",
                           "energy_entity_id": "sensor.showroom_wave2_energy"},
            "frag_light": {"type": "light", "label": "Frag light",
                           "armed": False, "switch_entity_id": "switch.showroom_frag",
                           "power_entity_id": "sensor.showroom_frag_power",
                           "energy_entity_id": "sensor.showroom_frag_energy"},
        },
        # The living tank diagram + Reef Layer. Slot placement is deliberately
        # left to the panel's zone-honouring auto-layout (SPS on the crest,
        # LPS mid-rock, softies low, gorgonian at the back, colours spaced) —
        # the demo shows the product's own placement logic, not a hand-set one.
        "diagram": {
            "systemType": "sump",
            "scape": "twinpeaks",
            "allowControls": True,
            "showAlerts": True,
            "showReadings": True,
            "layout": {},
        },
        "livestock": {
            "corals": {
                "staghorn1": {"name": "Blue-tip staghorn", "species": "staghorn", "colour": "purple",
                              "addedAt": iso(days_ago(410)), "notes": "First SPS in the tank — from a 2 cm frag."},
                "birdsnest1": {"name": "Pink birdsnest", "species": "birdsnest", "colour": "pink",
                               "addedAt": iso(days_ago(300)), "notes": ""},
                "digitata1": {"name": "Forest fire digitata", "species": "digitata", "colour": "orange",
                              "addedAt": iso(days_ago(240)), "notes": ""},
                "table1": {"name": "Green table acro", "species": "table", "colour": "green",
                           "addedAt": iso(days_ago(180)), "notes": ""},
                "torch1": {"name": "Dragon soul torch", "species": "torch", "colour": "gold",
                           "addedAt": iso(days_ago(260)), "notes": "The expensive one.", "feedCadenceDays": 7},
                "hammer1": {"name": "Hammer garden", "species": "hammer", "colour": "green",
                            "addedAt": iso(days_ago(330)), "notes": ""},
                "duncan1": {"name": "Duncan colony", "species": "duncan", "colour": "teal",
                            "addedAt": iso(days_ago(150)), "notes": ""},
                "brain1": {"name": "Warpaint scoly", "species": "scoly", "colour": "red",
                           "addedAt": iso(days_ago(120)), "notes": ""},
                "zoa1": {"name": "Utter chaos zoas", "species": "zoa", "colour": "orange",
                         "addedAt": iso(days_ago(370)), "notes": "Started as five polyps."},
                "mushroom1": {"name": "Bounce mushroom", "species": "mushroom", "colour": "red",
                              "addedAt": iso(days_ago(90)), "notes": ""},
                "xenia1": {"name": "Pulsing xenia", "species": "xenia", "colour": "pink",
                           "addedAt": iso(days_ago(430)), "notes": "It was free. It is everywhere."},
                "gorgonian1": {"name": "Purple sea fan", "species": "gorgonian", "colour": "purple",
                               "addedAt": iso(days_ago(200)), "notes": ""},
                "sun1": {"name": "Sun coral", "species": "tubastraea", "npsId": "tubastraea", "colour": "orange",
                         "addedAt": iso(days_ago(75)), "notes": "No light needed. It eats, so it gets fed.",
                         "feedCadenceDays": 3},
            },
        },
        # The advisor needs a chosen product before it advises; All-For-Reef is
        # the classic single-solution choice for a demo tank.
        "dosing": {
            "enabled": True,
            "system": {
                "primaryProduct": "tropic_marin_all_for_reef",
                "safetyAcknowledged": True,
            },
            # The backend drops the shared daily dose on every save, and the
            # advisor falls back to this one.
            "parameters": {"alkalinity": {"doserMlPerDay": 45}},
            # Dosing Pumps v2: two HA-timed peristaltics on smart plugs (the
            # showroom has no OpenReef firmware node, so no kalk stepper —
            # honest). All-For-Reef carries the chemistry; the phyto pump is
            # the NPS bridge, debiting the shelf bottle it draws from.
            "channels": {
                "afr": {
                    "name": "All-For-Reef", "chemical": "alk", "enabled": True,
                    "driver": {"type": "ha_switch_timed",
                               "entities": {"powerSwitch": "switch.showroom_dose_afr"}},
                    "schedule": {"enabled": True, "mlPerDay": 45, "mode": "doses", "dosesPerDay": 12,
                                 "windowStart": "00:00", "windowEnd": "00:00",
                                 "night": {"enabled": False}},
                    "guards": {"maxPerDoseMl": 10, "suspendDuringAwc": True},
                    "calibration": {"mlPerS": 1.2, "spinUpMl": 0.1, "calibratedAt": iso(days_ago(12)), **STEPS},
                    "sync": {"state": "synced", "lastSyncedAt": iso(days_ago(12))},
                    "reservoir": {"volumeMl": 2000, "remainingMl": 1350, "lowThresholdMl": 200,
                                  "shelfLifeDays": 0},
                    "state": {}, "wear": {},
                },
                "phyto": {
                    "name": "Phyto pump", "chemical": "food", "enabled": True,
                    "productId": "phyto",
                    "driver": {"type": "ha_switch_timed",
                               "entities": {"powerSwitch": "switch.showroom_dose_phyto"}},
                    "schedule": {"enabled": True, "mlPerDay": 15, "mode": "doses", "dosesPerDay": 3,
                                 "windowStart": "09:00", "windowEnd": "21:00",
                                 # A plug-in pump also doses in its night hours, off or not.
                                 "night": {"enabled": False, "windowStart": "20:00", "windowEnd": "21:00"}},
                    "guards": {"maxPerDoseMl": 15},
                    "calibration": {"mlPerS": 1.0, "spinUpMl": 0.0, "calibratedAt": iso(days_ago(9)), **STEPS},
                    "sync": {"state": "synced", "lastSyncedAt": iso(days_ago(9))},
                    # The bottle is the reservoir, so its opened date is the pump's clock.
                    "reservoir": {"volumeMl": 1000, "remainingMl": 400, "lowThresholdMl": 100,
                                  "refrigerated": True, "productIsBottle": True, "productId": "phyto"},
                    "state": {}, "wear": {},
                },
            },
        },
        # The NPS system: the food shelf, the brine hatchery and the cultures.
        "consumables": {
            "products": {
                "phyto": {
                    "name": "Live phytoplankton", "brand": "Shop bottle", "category": "phyto",
                    "bottleMl": 1000.0, "remainingMl": 400.0, "lowThresholdMl": 150.0,
                    "openedAt": iso(days_ago(HISTORY_DAYS + 6)), "shelfLifeDaysOpened": 28.0,
                    "refrigerated": True, "stirDaily": True,
                    "particleUmMin": 2.0, "particleUmMax": 12.0,
                    "notes": "The phyto pump draws from this one.", "createdAt": iso(days_ago(200)),
                    "history": [],
                },
                "powder": {
                    "name": "Coral powder blend", "brand": "", "category": "blend",
                    "bottleMl": 120.0, "remainingMl": 118.0, "lowThresholdMl": 20.0,
                    "openedAt": iso(days_ago(HISTORY_DAYS)), "shelfLifeDaysOpened": 180.0,
                    "refrigerated": False, "stirDaily": False,
                    "particleUmMin": 50.0, "particleUmMax": 400.0,
                    "doseMl": 2.0, "doseEveryDays": 2, "doseFirstAt": "20:30",
                    "notes": "After lights out, when the sun coral opens.",
                    "createdAt": iso(days_ago(HISTORY_DAYS)), "history": [],
                },
                "amino": {
                    "name": "Amino acids", "brand": "", "category": "amino",
                    "bottleMl": 250.0, "remainingMl": 196.0, "lowThresholdMl": 50.0,
                    "openedAt": iso(days_ago(HISTORY_DAYS + 8)), "shelfLifeDaysOpened": 365.0,
                    "refrigerated": False, "stirDaily": False,
                    "particleUmMin": 0.0, "particleUmMax": 0.0,
                    "doseMl": 3.0, "doseEveryDays": 2, "doseFirstAt": "20:00",
                    "notes": "", "createdAt": iso(days_ago(HISTORY_DAYS + 8)), "history": [],
                },
                "rotifer_feed": {
                    "name": "Rotifer feed concentrate", "brand": "", "category": "phyto",
                    "bottleMl": 500.0, "remainingMl": 480.0, "lowThresholdMl": 60.0,
                    "openedAt": iso(days_ago(HISTORY_DAYS)), "shelfLifeDaysOpened": 120.0,
                    "refrigerated": True, "stirDaily": False,
                    "particleUmMin": 2.0, "particleUmMax": 8.0,
                    "notes": "For the culture jars, not the tank.", "createdAt": iso(days_ago(HISTORY_DAYS)),
                    "history": [],
                },
                # The Nanno's own fridge bottle. All of it goes to the rotifers.
                "home_phyto_n": {
                    "name": "Home phyto (Nanno)", "brand": "Home culture", "category": "phyto",
                    "bottleMl": 1000.0, "remainingMl": 0.0, "lowThresholdMl": 0.0,
                    "openedAt": "", "shelfLifeDaysOpened": 21.0,
                    "refrigerated": True, "stirDaily": True,
                    "particleUmMin": 2.0, "particleUmMax": 5.0,
                    "notes": "Filled by the split. Shake it every day or two.",
                    "createdAt": iso(days_ago(30)), "history": [],
                },
                "f2": {
                    "name": "Phyto nutrient (f/2)", "brand": "", "category": "other",
                    "bottleMl": 250.0, "remainingMl": 240.0, "lowThresholdMl": 25.0,
                    "openedAt": iso(days_ago(HISTORY_DAYS)), "shelfLifeDaysOpened": 365.0,
                    "refrigerated": False, "stirDaily": False,
                    "notes": "", "createdAt": iso(days_ago(HISTORY_DAYS)), "history": [],
                },
            },
        },
        "nps": {
            "enabled": True,
            "hatchery": {
                "enabled": True,
                "eggType": "premium",
                "hatchHours": 24,
                "tempEntity": "sensor.showroom_room_temp",
                "cysts": {"openedAt": iso(days_ago(10))},
                # The live-brine container the hatch drains into, and the
                # fridge bottle mixed this morning (brine keeps ~24 h in the
                # fridge, so "yesterday" would already read as spent).
                "reservoir": {"volumeMl": 500, "remainingMl": 0, "loadVolumeMl": 400},
                "handFeed": {"feedsPerDay": 2, "defaultDoseMl": 15, "windowStart": "11:30", "windowEnd": "21:00"},
            },
            "cultures": {
                "enabled": True,
                "tempEntity": "sensor.showroom_room_temp",
                "jars": {
                    "a": {"name": "Rotifers", "species": "rotifer_L", "volumeL": 4.0, "salinityPpt": 27,
                          "feed": {"productId": "rotifer_feed", "doseMl": 4},
                          "cadence": {"feedIntervalH": 24, "harvestIntervalDays": 2}},
                    "b": {"name": "Tigriopus tub", "species": "tigriopus", "volumeL": 5.0, "salinityPpt": 35,
                          "feed": {"productId": "rotifer_feed", "doseMl": 2}, "cadence": {"feedIntervalH": 48}},
                    "n": {"name": "Nanno", "species": "nanno", "volumeL": 3.0, "salinityPpt": 35,
                          "nutrient": {"productId": "f2"}, "bottleProductId": "home_phyto_n",
                          "light": {"mode": "lamp", "switchEntity": "switch.showroom_nanno_lamp", "onAt": "07:00"}},
                },
                "bottle": {"volumeMl": 500, "remainingMl": 0, "doseMl": 20, "feedsPerDay": 1,
                           "windowStart": "19:00", "windowEnd": "19:00"},
            },
        },
        # The saltwater mixing station: two 50 L vessels, NYOS at 35 ppt, a
        # tested batch sitting in storage (so the AWC sees a ready batch), and
        # a salt bucket that is getting low enough to mention.
        "mixingStation": {
            "enabled": True,
            "layout": "dual",
            "vessels": {
                "rodi": {"volumeLitres": 50, "estimatedLitres": 48, "levelSensorEntity": ""},
                "mix": {"volumeLitres": 50, "estimatedLitres": 46, "contents": "salt", "levelSensorEntity": ""},
            },
            "salt": {"brand": "nyos_pure", "targetPpt": 35.0, "mixHours": 0, "customGPerL": 0},
            "heat": {"enabled": True, "targetC": 25.0, "tempSensorEntity": ""},
            "storage": {"circulateEveryH": 12, "circulateForMin": 10, "retestAfterDays": 7},
            "switches": {
                "rodiBooster": {"switchEntity": "switch.showroom_mix_booster"},
                "mixPumpA": {"switchEntity": "switch.showroom_mix_pump_a"},
                "mixPumpB": {"switchEntity": "switch.showroom_mix_pump_b"},
                "heater": {"switchEntity": "switch.showroom_mix_heater"},
            },
            "rodi": {
                "rateLph": 6, "fillCapMin": 240,
                # Filter stages each earn their own litres clock; the DI is
                # the one getting close, as it always is.
                "filters": [
                    {"id": "sed", "label": "Sediment 5 µm", "type": "sediment", "ratedLitres": 6000,
                     "litresProcessed": 1700, "changedAt": iso(days_ago(95))},
                    {"id": "carbon", "label": "Carbon block", "type": "carbon", "ratedLitres": 6000,
                     "litresProcessed": 1700, "changedAt": iso(days_ago(95))},
                    {"id": "membrane", "label": "RO membrane 75 GPD", "type": "membrane", "ratedLitres": 30000,
                     "litresProcessed": 9000, "changedAt": iso(days_ago(400))},
                    {"id": "di", "label": "DI resin", "type": "di", "ratedLitres": 2000,
                     "litresProcessed": 1050, "changedAt": iso(days_ago(80))},
                ],
            },
            "saltStock": {"kg": 5.6, "bucketKg": 10, "updatedAt": iso(days_ago(HISTORY_DAYS)), "history": []},
            "batch": {"state": "storing", "type": "salt",
                      "startedAt": iso(days_ago(HISTORY_DAYS + 3, hour=10)),
                      "stageAt": iso(days_ago(HISTORY_DAYS + 2, hour=12)),
                      "litres": 46, "loggedPpt": 35.0, "testedAt": iso(days_ago(HISTORY_DAYS + 2, hour=12)),
                      "usedLitres": 0},
        },
        # Cooling headroom: room sensors, a weather entity with an hourly
        # forecast, the dehumidifier on a plug in auto, and the intake fan in
        # front of the window.
        "coolingHeadroom": {
            "enabled": True,
            "roomTempEntity": "sensor.showroom_room_temp",
            "humidityEntity": "sensor.showroom_room_rh",
            "waterTempEntity": "",
            "targetTempC": 25.5,
            "weatherEntity": "weather.showroom",
            "lookaheadHours": 24,
            "dehumidifier": {"mode": "auto", "armed": True, "switchEntity": "switch.showroom_dehum",
                             "leadHours": 3, "minOnMinutes": 20, "minOffMinutes": 10, "maxRunHours": 8},
            "vent": {"mode": "auto", "armed": True, "switchEntity": "switch.showroom_intake_fan",
                     "windowEntity": "binary_sensor.showroom_window"},
        },
        "manualReadings": {
            # Alk consumption creeping up — decline steepens over the month.
            "alkalinity": _readings("alk", 45, 8.6, 8.0, 0.06, "dKH"),
            "calcium": _readings("ca", 60, 428, 415, 3, "ppm", every_days=2),
            "magnesium": _readings("mg", 60, 1360, 1335, 8, "ppm", every_days=3),
            "nitrate": _readings("no3", 56, 4.0, 12.0, 0.8, "ppm", every_days=3.5),
            "phosphate": _readings("po4", 56, 0.03, 0.08, 0.008, "ppm", every_days=3.5),
        },
        "manualTests": {
            "enabled": True,
            "schedules": {test: {"enabled": True, "cadenceDays": every, "criticalAfterDays": every * 2,
                                 "preferredSource": ""}
                          for test, every in {"alkalinity": 3, "calcium": 7, "magnesium": 14,
                                              "nitrate": 7, "phosphate": 7}.items()},
        },
        "maintenance": {
            "seeded": True,
            "enabled": True,
            "tasks": {
                "water_change": {"label": "Water change", "cadenceDays": 7, "enabled": True},
                "filter_sock": {"label": "Swap filter socks", "cadenceDays": 5, "enabled": True},
                "skimmer_clean": {"label": "Clean skimmer cup", "cadenceDays": 14, "enabled": True},
                "glass_clean": {"label": "Clean glass", "cadenceDays": 3, "enabled": True},
            },
            # The water change ticks itself off: the automatic one logs each run.
            "completions": {
                "filter_sock": _done("fs", 3, 5, "19:10"),
                # A day overdue, so Mission Control has something to nag about.
                "skimmer_clean": _done("sk", 15, 14, "19:25"),
                "glass_clean": _done("gc", 2, 3, "18:20"),
            },
        },
        "automaticWaterChange": {
            "enabled": True,
            "pumps": {
                "drain": {"switchEntity": "switch.showroom_awc_drain", "mlPerS": 55.0},
                "fill": {"switchEntity": "switch.showroom_awc_fill", "mlPerS": 52.5},
            },
            "reservoirs": {
                "fresh": {"capacityLitres": 60, "remainingMl": 45000,
                          "emptyEntity": "binary_sensor.showroom_fresh_empty"},
                "waste": {"capacityLitres": 60, "filledMl": 15000,
                          "fullEntity": "binary_sensor.showroom_waste_full"},
            },
            "safety": {
                "highLevelEntity": "binary_sensor.showroom_high",
                "leakEntity": "binary_sensor.showroom_leak",
                "maxSingleChangePercent": 10,
            },
            # The backend's quiet hours are the hours a change MAY run in.
            "guards": {"quietHoursEnabled": True, "quietStart": "08:00", "quietEnd": "20:00",
                       "blockDuringFeed": True, "blockOnReturnPumpIssue": True},
            "ato": {"suspendDuringChange": True, "stabilizationHoldoffMinutes": 15},
            "schedule": {"method": "batch_sequential", "enabled": True,
                         "days": ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"], "times": ["09:00"],
                         "amount": 35, "amountUnit": "litres", "period": "week"},
        },
    }
    return config


def seed_states() -> dict:
    def st(state, attrs):
        return {"state": state, "attributes": attrs,
                "last_changed": iso(NOW - timedelta(minutes=2)),
                "last_updated": iso(NOW - timedelta(minutes=2))}

    return {
        "sensor.showroom_tank_temp": st("25.7", {"unit_of_measurement": "°C", "friendly_name": "Tank temp", "device_class": "temperature"}),
        "sensor.showroom_ph": st("8.16", {"unit_of_measurement": "", "friendly_name": "pH"}),
        "sensor.showroom_salinity": st("35.1", {"unit_of_measurement": "ppt", "friendly_name": "Salinity"}),
        "sensor.showroom_orp": st("382", {"unit_of_measurement": "mV", "friendly_name": "ORP"}),
        "sensor.showroom_sump_temp": st("25.5", {"unit_of_measurement": "°C", "friendly_name": "Sump temp", "device_class": "temperature"}),
        "binary_sensor.showroom_leak": st("off", {"friendly_name": "Leak sensor", "device_class": "moisture"}),
        "switch.showroom_return": st("on", {"friendly_name": "Return pump"}),
        "switch.showroom_heater": st("on", {"friendly_name": "Heater"}),
        "switch.showroom_skimmer": st("on", {"friendly_name": "Skimmer"}),
        "switch.showroom_ato": st("on", {"friendly_name": "ATO"}),
        "switch.showroom_wave": st("on", {"friendly_name": "Wavemaker left"}),
        "switch.showroom_wave2": st("on", {"friendly_name": "Wavemaker right"}),
        "switch.showroom_frag": st("off", {"friendly_name": "Frag light"}),
        "switch.showroom_awc_drain": st("off", {"friendly_name": "AWC drain pump"}),
        "switch.showroom_awc_fill": st("off", {"friendly_name": "AWC fill pump"}),
        "binary_sensor.showroom_fresh_empty": st("off", {"friendly_name": "Fresh reservoir empty", "device_class": "problem"}),
        "binary_sensor.showroom_waste_full": st("off", {"friendly_name": "Waste reservoir full", "device_class": "problem"}),
        "binary_sensor.showroom_high": st("off", {"friendly_name": "Display high level", "device_class": "problem"}),
        # Room + weather for cooling headroom, the hatchery and the cultures.
        "sensor.showroom_room_temp": st("23.8", {"unit_of_measurement": "°C", "friendly_name": "Tank room temp", "device_class": "temperature"}),
        "sensor.showroom_room_rh": st("61", {"unit_of_measurement": "%", "friendly_name": "Tank room humidity", "device_class": "humidity"}),
        **{f"sensor.showroom_{plug}_power": st(str(watts), {"unit_of_measurement": "W", "device_class": "power",
                                                            "friendly_name": f"{plug} power"})
           for plug, watts in WATTS.items()},
        **{f"sensor.showroom_{plug}_energy": st(f"{watts * 24 * TODAY_SO_FAR / 1000:.2f}",
                                                {"unit_of_measurement": "kWh", "device_class": "energy",
                                                 "friendly_name": f"{plug} energy today"})
           for plug, watts in {**WATTS, "heater": HEATER_WATTS}.items()},
        **{meter: st(f"{KWH_PER_DAY * days:.1f}",
                                                {"unit_of_measurement": "kWh", "device_class": "energy",
                                                 "friendly_name": f"Reef energy, {span}"})
           for span, (meter, days) in METERS.items()},
        "sensor.showroom_heater_power": st("0", {"unit_of_measurement": "W", "friendly_name": "Heater power", "device_class": "power"}),
        "switch.showroom_nanno_lamp": st("off", {"friendly_name": "Nanno lamp"}),
        "weather.showroom": {"state": "cloudy", "attributes": {"temperature": 22.0, "humidity": 70, "temperature_unit": "°C", "friendly_name": "Showroom weather"},
                             "last_changed": iso(NOW - timedelta(minutes=2)), "last_updated": iso(NOW - timedelta(minutes=2))},
        "switch.showroom_dehum": st("off", {"friendly_name": "Dehumidifier"}),
        "switch.showroom_intake_fan": st("off", {"friendly_name": "Intake fan"}),
        "binary_sensor.showroom_window": st("on", {"friendly_name": "Fish-room window", "device_class": "opening"}),
        # Dosing pumps and the mixing station's plugs.
        "switch.showroom_dose_afr": st("off", {"friendly_name": "AFR dosing pump"}),
        "switch.showroom_dose_phyto": st("off", {"friendly_name": "Phyto dosing pump"}),
        "switch.showroom_mix_booster": st("off", {"friendly_name": "RODI booster pump"}),
        "switch.showroom_mix_pump_a": st("off", {"friendly_name": "Mix pump A"}),
        "switch.showroom_mix_pump_b": st("off", {"friendly_name": "Mix pump B"}),
        "switch.showroom_mix_heater": st("off", {"friendly_name": "Mix vessel heater"}),
    }


def _triton_report(days: int, **values) -> dict:
    """A client-parsed Triton-style report, fed through the REAL import handler
    so normalisation, flags and core fan-out are authentic."""
    units = {"KH": "dKH", "Cu": "µg/L", "Zn": "µg/L", "Sal": "ppt"}
    return {
        "id": f"demo:icp:triton:{days}",
        "lab": "Triton",
        "adapter": "triton_csv",
        "method": "ICP-OES",
        "sampleType": "tank",
        "sampleDate": iso(days_ago(days, hour=10)),
        "testId": f"TR-SHOWROOM-{days}",
        "source": {"fileName": "showroom-triton.csv"},
        "elements": [{"symbol": symbol, "rawValue": value, "rawUnit": units.get(symbol, "mg/L")}
                     for symbol, value in values.items()],
    }


def _forecast(start: datetime) -> list[dict]:
    """24 hourly entries: a warm, humid afternoon, then a cool, drier night."""
    items = []
    for i in range(24):
        at = start + timedelta(hours=i)
        peak = math.exp(-(((at.hour - 16) if at.hour > 3 else at.hour + 8) / 4.5) ** 2)
        temp = round(17.5 + 10.5 * peak, 1)
        rh = round(70 - 22 * peak, 0)
        items.append({"datetime": at.isoformat(), "temperature": temp, "humidity": rh})
    return items


def _done(key: str, last: int, every: int, clock: str) -> list[dict]:
    return [{"id": f"demo:{key}:{days}", "timestamp": iso(at(days, clock)), "notes": ""}
            for days in range(last, HISTORY_DAYS + 20, every)]


def _scores() -> list[dict]:
    """The daily Reef Health the panel would have stamped: steady, dipping for
    the stuck heater three nights ago and as nitrate creeps up."""
    rows = []
    for days in range(HISTORY_DAYS + 14, -1, -1):
        parts = {"life": 100, "stability": 96, "chemistry": 90 if days > 20 else 84, "equipment": 98,
                 "maintenance": 88 if days % 14 < 2 else 95, "confidence": 97}
        if days == 3:
            parts.update(life=68, stability=70)
        parts = {key: min(100, value + rng.randint(-2, 2)) for key, value in parts.items()}
        weights = {"life": .32, "stability": .2, "chemistry": .18, "equipment": .15, "maintenance": .08, "confidence": .07}
        stamp = at(days, "08:05")
        rows.append({"date": stamp.date().isoformat(), "at": iso(stamp),
                     "total": round(sum(parts[key] * weight for key, weight in weights.items())), "parts": parts})
    return rows


def _daily(amp: float, peak_hour: float) -> list[float]:
    return [amp, 86400, math.pi / 2 - 2 * math.pi * peak_hour / 24]


def curves() -> dict:
    """Every numeric sensor as base + waves [amp, period s, phase] + bumps
    [amp, peak, width s]: one definition for the report and the live charts."""
    heater_stuck = [[2.2, at(3, "02:52").isoformat(), 1300], [0.5, at(3, "05:30").isoformat(), 9000]]
    return {
        "sensor.showroom_tank_temp": {"base": 25.7, "dp": 2, "bumps": heater_stuck,
                                      "waves": [_daily(0.16, 16), [0.05, 13320, 1.3], [0.02, 2520, 0.2]]},
        "sensor.showroom_sump_temp": {"base": 25.5, "dp": 2, "bumps": heater_stuck,
                                      "waves": [_daily(0.16, 16.5), [0.04, 13320, 1.0]]},
        "sensor.showroom_ph": {"base": 8.14, "dp": 2, "waves": [_daily(0.09, 17), [0.012, 7560, 0.8]]},
        "sensor.showroom_salinity": {"base": 35.1, "dp": 1, "waves": [[0.08, 604800, 0.4], [0.03, 19080, 2.6]]},
        "sensor.showroom_orp": {"base": 382, "dp": 0, "waves": [_daily(6, 6), [2.5, 6120, 0.3]]},
        "sensor.showroom_room_temp": {"base": 23.8, "dp": 1, "waves": [_daily(2.4, 16), [0.15, 14400, 0.5]]},
        "sensor.showroom_room_rh": {"base": 61, "dp": 0, "waves": [_daily(6, 4), [1, 18000, 0.9]]},
    }


CORAL_LOOKS = {
    # coral: (every n days, first look n days ago, colour, extension, note on the latest look)
    "staghorn1": (14, 2, 5, 2, "Blue tips holding."),
    "birdsnest1": (14, 4, 4, 2, ""),
    "digitata1": (14, 9, 5, 2, ""),
    "table1": (14, 11, 4, 2, "New growth rim all the way round."),
    "torch1": (7, 1, 5, 3, "Full extension at lights on."),
    "hammer1": (14, 6, 4, 3, ""),
    "duncan1": (14, 8, 4, 3, "Two new heads."),
    "brain1": (14, 5, 5, 2, ""),
    "zoa1": (14, 10, 5, 3, ""),
    "mushroom1": (14, 12, 4, 2, ""),
    "xenia1": (30, 13, 4, 3, "Still everywhere."),
    "gorgonian1": (14, 3, 4, 2, ""),
    "sun1": (7, 2, 5, 3, "Every polyp open at dusk."),
}


class Keeper:
    """What the showroom's keeper does, through the same commands the panel sends."""

    def __init__(self, tank: Tank):
        self.tank = tank
        self.do = tank.do
        self.diary: list[tuple[datetime, int, object]] = []

    def plan(self, days: int, clock: str, action, /, *args, **params) -> None:
        self.when(at(days, clock), action, *args, **params)

    def when(self, moment: datetime, action, /, *args, **params) -> None:
        if moment <= NOW:
            self.diary.append((moment, len(self.diary), lambda: action(*args, **params)))

    def live(self) -> None:
        for moment, _order, action in sorted(self.diary, key=lambda step: step[:2]):
            self.tank.advance(moment)
            action()
        self.tank.advance(NOW)

    # -- habits ----------------------------------------------------------- #

    def food_id(self, name: str) -> str:
        foods = self.tank.config["feeding"]["foods"]
        return "manual:" + next(key for key, food in foods.items() if food["name"] == name)

    def feed(self, name: str, amount: float) -> None:
        food = self.food_id(name)
        self.do("feeding_log", food_id=food, source_id=food, amount=amount)

    def feed_the_plan(self) -> None:
        """Whatever the Feeding tab lists as due by now, at the amounts it lists."""
        now = Clock.now.strftime("%H:%M")
        summary = self.do("feeding_summary", days=1)
        in_stock = {food["id"]: [source["id"] for source in food["sources"] if source["available"]]
                    for food in summary["foods"]}
        for feed in summary["planned"]:
            sources = in_stock[feed["foodId"]]
            if feed["at"] and feed["at"] <= now and sources:
                source = feed["source"] if feed["source"] in sources else sources[0]
                self.do("feeding_log", food_id=feed["foodId"], source_id=source, amount=feed["amount"], slot=feed["at"])

    def bottle_the_hatch(self) -> None:
        bottle = self.tank.config["nps"]["hatchery"]["fridgeBottle"]
        if bottle["remainingMl"] > 0:
            self.do("nps_fridge_bottle", action="empty")
        self.do("nps_hatch_cancel", harvested=True, vessel_id="v1")
        self.do("nps_fridge_bottle", action="fill")

    def look_at_coral(self, coral: str, latest: bool) -> None:
        _every, _first, colour, extension, note = CORAL_LOOKS[coral]
        look = {"colour": colour, "extension": extension, "tissue": "intact"}
        if coral == "birdsnest1" and latest:
            look.update(colour=3, extension=1, fluor="fading", note="Paler than last time. Nitrate is up too.")
        elif latest and note:
            look["note"] = note
        self.do("coral_checkin", coralId=coral, **look)

    def station(self, command: str, **params) -> None:
        answer = self.do(command, **params)
        if answer.get("success") is False:
            raise StoryRefused(f"openreef/{command} {params} at {Clock.now:%Y-%m-%d %H:%M} was refused: {answer['reasons']}")

    def top_up_vessel(self) -> None:
        vessel = self.tank.config["mixingStation"]["vessels"]["mix"]
        self.station("mixing_transfer", litres=round(vessel["volumeLitres"] - vessel["estimatedLitres"] - 1, 1), topUp=True)

    def tick(self, name: str, *args) -> None:
        self.tank.run(getattr(integration, name)(self.tank.hass, self.tank.entry, *args))

    def new_phyto_bottle(self) -> None:
        self.do("consumable_refill", product_id="phyto")
        self.do("dosing_reset_reservoir", channel_id="phyto")

    def prime_phyto(self) -> None:
        self.do("dosing_prime", channel_id="phyto", seconds=5)
        # The backend forgets a plug-in pump's prime when it saves, and then warns
        # about air in the line for as long as the bottle lasts.
        self.tank.config["dosing"]["channels"]["phyto"]["reservoir"]["primedAt"] = Clock.now.isoformat()

    def phyto_pump_dosed(self, ml: float) -> None:
        config = self.tank.config
        integration._consumable_debit(config["consumables"]["products"]["phyto"], ml, "pump")
        reservoir = config["dosing"]["channels"]["phyto"]["reservoir"]
        reservoir["remainingMl"] = max(0.0, reservoir["remainingMl"] - ml)

    def cooling_hour(self) -> None:
        forecast = _forecast(Clock.now)
        self.tank.hass.services.responses[("weather", "get_forecasts")] = {"weather.showroom": {"forecast": forecast}}
        self.tank.attributes["weather.showroom"].update(
            temperature=forecast[0]["temperature"], humidity=forecast[0]["humidity"])
        self.tank.set("weather.showroom", "cloudy")
        self.tick("_async_cooling_tick", Clock.now)

    def note(self, message: str, kind: str = "info") -> None:
        integration._append_activity(self.tank.config, message, kind)

    def alert(self, sensor: str, label: str, state: str, title: str, message: str) -> None:
        self.tank.config["alerts"]["history"].insert(0, {
            "timestamp": iso(Clock.now), "sensor_id": sensor, "label": label,
            "state": state, "title": title, "message": message})


class HeaterRig:
    """A 200 W heater on a power plug, holding the tank between two set points
    against the room, so the heater monitor learns from real-looking cycles."""

    def __init__(self, tank: Tank):
        self.tank, self.water, self.heating = tank, 25.6, False
        self.settings = self.config = None

    def read_config(self) -> dict:
        """The settings change with a save, not with every minute that passes."""
        if self.settings is not self.tank.entry.options:
            self.settings, self.config = self.tank.entry.options, integration._config_from_entry(self.tank.entry)
        return self.config

    def minute(self) -> None:
        room = float(self.tank.hass.states.get("sensor.showroom_room_temp").state)
        self.water += (0.011 if self.heating else 0.0) - 0.0011 * (self.water - room)
        if self.water <= 25.5:
            self.heating = True
        elif self.water >= 25.75:
            self.heating = False
        self.tank.set("sensor.showroom_heater_power", "201.5" if self.heating else "0.0")
        self.tank.set("sensor.showroom_tank_temp", f"{self.water:.2f}")
        monitor = self.tank.hass.data[integration.DOMAIN][integration.heater_monitor.KEY]
        monitor.config_getter = self.read_config
        self.tank.run(monitor.tick(at=Clock.now.timestamp()))


def play(tank: Tank) -> None:
    """Two months at the showroom."""
    keeper = Keeper(tank)
    plan, do = keeper.plan, keeper.do

    first = HISTORY_DAYS
    plan(first, "11:00", do, "feeding_food_save", name="Pellets", unit="pinch", portion=1)
    plan(first, "11:00", do, "feeding_food_save", name="Frozen mysis", unit="cube", portion=1)
    plan(first, "11:00", do, "feeding_food_save", food_id="product:phyto", name="Live phytoplankton", unit="ml",
         portion=5, live=True)
    plan(first, "11:05", do, "cultures_seed", jar_id="a")
    plan(first, "11:10", do, "cultures_seed", jar_id="b")
    plan(30, "11:15", do, "cultures_seed", jar_id="n", starter_ml=250, working_l=1.25, arrival_tint="green")
    plan(58, "10:00", do, "import_icp_report", report=_triton_report(
        58, Ca=428, Mg=1356, KH=8.5, NO3=4.6, PO4=0.03, K=396, Sr=8.1, B=4.5, I=0.058, Si=0.07, Cu="<0.5", Zn=1.8, Sal=35.1))
    plan(16, "10:00", do, "import_icp_report", report=_triton_report(
        16, Ca=419, Mg=1342, KH=8.1, NO3=9.8, PO4=0.06, K=402, Sr=7.9, B=4.6, I=0.041, Si=0.09, Cu="<0.5", Zn=2.1, Sal=35.0))

    for days in range(first - 1, -1, -1):
        plan(days, "07:45", keeper.feed, "Pellets", 1)
        plan(days, "18:30", keeper.feed, "Frozen mysis", 1)
        for clock in ("11:40", "19:05", "20:35"):
            plan(days, clock, keeper.feed_the_plan)
        plan(days, "09:00", keeper.tick, "_async_awc_schedule_tick", at(days, "09:00"))
        # A water change switches the ATO off and later says it resumed, and leaves the plug off.
        plan(days, "09:20", tank.set, "switch.showroom_ato", "on")

        # Live brine: one cone, a hatch every other evening.
        if days % 2:
            plan(days, "20:20", do, "nps_hatch_start", vessel_id="v1")
        elif days < first - 1:
            plan(days, "20:55", keeper.bottle_the_hatch)

        # Rotifers: fed daily, harvested every other morning once established and
        # topped up with home phyto. A harvest is exactly two evenings' feeds.
        if days % 14 == 2:
            plan(days, "08:20", do, "cultures_restart", jar_id="a", fed=True)
        elif days % 2 and days < first - 8:
            phyto = {"phyto_ml": 187.5, "phyto_from": "bottle:home_phyto_n"} if days < 22 else {}
            plan(days, "08:20", do, "cultures_log", jar_id="a", tint="clear", fed=True,
                 harvested=True, bottle_ml=40, **phyto)
        else:
            plan(days, "08:20", do, "cultures_log", jar_id="a", tint="clear", fed=True)
        if days % 2 == 0:
            plan(days, "08:30", do, "cultures_log", jar_id="b", tint="clear", fed=True,
                 **({"harvested": True} if days % 10 == 8 and days < 30 else {}))

        if days % 3 == 1:
            plan(days, "20:40", do, "coral_feed", coralIds=["sun1"], food="Frozen mysis", response="took")
        if days % 7 == 4:
            plan(days, "20:45", do, "coral_feed", coralIds=["torch1", "duncan1", "brain1"],
                 food="Frozen mysis", response="took")

    for coral, (every, latest, *_rest) in CORAL_LOOKS.items():
        for days in range(latest, 50, every):
            plan(days, "19:40", keeper.look_at_coral, coral, days == latest)

    plan(0, "10:00", keeper.tick, "_async_awc_schedule_tick", at(0, "10:00"))  # says when tomorrow's is

    # The green vessel: pale to dark in a week, then a split into the fridge bottle.
    for days in range(29, -1, -1):
        cycle = (29 - days) % 8
        if cycle == 7:
            plan(days, "09:40", do, "cultures_split", jar_id="n", tint="dark")
        else:
            plan(days, "09:40", do, "cultures_log", jar_id="n", tint=("pale", "green", "dark")[min(2, cycle // 3)])

    # Shop phyto: a fresh bottle before the old one turns.
    for days in (58, 32, 6):
        plan(days, "17:10", keeper.new_phyto_bottle)
        plan(days, "17:15", keeper.prime_phyto)

    # Saltwater, every sixth day: refill the change water, top the vessel up, mix, test.
    for days in range(60, 0, -6):
        plan(days, "09:35", do, "awc_reset_reservoir", reservoir="fresh")
        plan(days, "09:35", do, "awc_reset_reservoir", reservoir="waste")
        plan(days, "09:50", keeper.top_up_vessel)
        plan(days, "10:00", keeper.station, "mixing_rodi_draw", litres=0, destination="store", toFull=True)
        plan(days, "11:00", keeper.station, "mixing_start_mix")
        plan(days, "12:45", do, "mixing_advance")
        plan(days, "15:30", do, "mixing_log_salinity", ppt=35.1)
    for days in (46, 21):
        plan(days, "12:00", do, "mixing_salt_stock", action="bucket")

    # Hands in the tank for half an hour, pumps paused, then back to normal.
    plan(8, "14:00", do, "apply_mode", mode_id="maintenance")
    plan(8, "14:30", do, "apply_mode", mode_id="running")

    # The save the opener replays.
    plan(3, "02:52", keeper.alert, "temp", "Display Tank Temperature", "critical", "Temperature critical",
         "Tank temperature read 27.9 °C (max 27.5 °C) with the heater still ON. Critical alert pushed to phone.")
    plan(3, "02:52", keeper.note, "Temperature critical: 27.9 °C with the heater still ON", "warning")
    plan(3, "02:54", do, "toggle_equipment", equipment_id="heater")
    plan(3, "03:24", keeper.alert, "temp", "Display Tank Temperature", "ok", "Temperature back in range",
         "Tank temperature recovered to 26.4 °C after the heater outlet was switched off.")
    plan(3, "08:40", do, "toggle_equipment", equipment_id="heater")
    plan(1, "05:40", keeper.alert, "ph", "pH Level", "warning", "pH low warning",
         "pH read 7.94, inside the warning buffer above minimum 7.8.")
    plan(1, "08:20", keeper.alert, "ph", "pH Level", "ok", "pH back in range",
         "pH recovered to 8.08 after lights on.")

    # The slower engines only need their recent past. Before that the phyto pump's
    # doses go straight into the bottle's ledger, the way a finished dose does.
    for days in range(first - 1, 1, -1):
        for clock in ("09:00", "13:00", "17:00"):
            plan(days, clock, keeper.phyto_pump_dosed, 5)
    for step in range(36, -1, -1):
        moment = NOW - timedelta(hours=step)
        keeper.when(moment, keeper.tick, "_async_dosing_tick")
        # Whole days only: one joined halfway, or before the lamp's hours, reads as a day short of light.
        if moment.hour >= 7 and moment >= at(1, "07:00"):
            keeper.when(moment, keeper.tick, "_async_cultures_light_tick", moment)
    for step in range(8 * 24, -1, -1):
        keeper.when(NOW - timedelta(hours=step), keeper.cooling_hour)
    heater = HeaterRig(tank)
    for step in range(8 * 1440, -1, -1):
        keeper.when(NOW - timedelta(minutes=step), heater.minute)

    # Reports, on the mornings the schedule writes them.
    for days in range(48, -1, -1):
        day = at(days, "08:00")
        if day.weekday() == 0:
            plan(days, "08:00", do, "report_generate", period="week", which="previous")
        if day.day == 1:
            plan(days, "08:00", do, "report_generate", period="month", which="previous")

    keeper.live()
