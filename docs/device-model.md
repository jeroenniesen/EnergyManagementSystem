# Device model and roles

For anyone adding a device or brand. The rules are in [SPEC.md](../SPEC.md), "Device model and device roles". The structure follows Home Assistant (device, entity, service), with one layer of our own: the role.

| Layer | Where | Rule |
|---|---|---|
| Entity keys, names, units | `ems/devices.py` `ENTITIES` | One meaning and unit per key. `extra` means: shown, not calculated with. |
| Overview | `ems/devices.py`, `GET /api/devices` | Arranges readings EMS holds. No device request, no address or serial number. |
| Plug brands | `ems/consumers/plug_model.py` `PlugAdapter` | `discover`, `check`, `sample`, `run`, `configure`. |
| Settings and actions | `plug_model.py` `SETTINGS`, `ACTIONS` | Fixed options, translated. An adapter only reports the ones its device has. |
| Roles | `ems/roles.py` | The only way from a device to a calculation. Shadow first. |

## Where each device comes from

| Device | Source | Extra data |
|---|---|---|
| Grid meter, solar meter, car meter | The payloads `LiveSource` already fetched | Power, voltage and current per phase, sags, failures, Wi-Fi strength |
| Home battery | The cached cluster reading, and the last capability check | Role, capacity and mode per tower, meter link, power limits |
| Charger | `ChargerMonitor`, read-only | Phase currents, limit and its reason, session, firmware, fault codes |
| Car | `VehicleMonitor` (Tibber or Home Assistant) or the level the resident entered | Range and charge limit when Tibber reports them |
| Appliances | The last `/api/consumers` answer | Status, power and energy |
| Smart plugs | The one-minute plug poll | Everything in the table of [smart-plugs.md](smart-plugs.md) |

## Adding a plug brand

1. Implement `PlugAdapter`. Use `known()` for optional values, `flow()` for signed power and `number()` for anything numeric. Return the MAC address in `Details.hardware`, so EMS recognises the same plug through another platform.
2. Register it in `Plugs.adapters` and add the platform to `Change.platform`, `PLATFORMS` and the names in both apps.
3. Test it against an imitated device, with and without access, in `ems/tests/test_plug_adapters.py`.

A new extra reading needs one line in `ENTITIES`. The web and iPhone app show it without an update.

## The proof

`Roles.route` runs behind every `LiveSource.read_sample`. `GET /api/roles` shows the progress. A difference is logged by name (`soc`, `counters`), never with values, and restarts the seven days. Another set of configured devices or another address also starts over, and the choice is refused (`restart_first`) while a changed address waits for a restart. Restoring a backup clears the proof.

## Going back to an older version

With roles in shadow, or leading with the original meters, 0.48.0 reads the same settings and keeps working. It ignores the new tables. After another device has been chosen for solar or car charging, 0.48.0 would read the original meters again. First choose **Back to the old calculation** and restart.

## Design review

Inspected by the designer on the built web version at 390 and 1440 pixels, light and dark. No residents took part and the iPhone screens were not seen on a device.

| Perspective and task | Observation and risk | Change | Retest and remaining doubt |
|---|---|---|---|
| Visual: what is happening now? | A minus sign means something else per device | Direction in words: importing, charging | Browser test. Long names wrap |
| Visual: a silent meter | Could be read as 0 W | A dash and "No reading" | Browser and unit test |
| Resident: turn off the dryer plug | One wrong tap cuts a freezer | Off by default per plug, confirmation names the device | Browser test: cancel sends nothing |
| Resident: what is this comparison? | "Route" was jargon and looked like a task | "You do not need to do anything" and what is still needed | Wording not tested with residents |
