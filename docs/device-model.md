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

`Roles.route` runs behind every `LiveSource.read_sample`. `GET /api/roles` shows the progress. A difference is logged by name (`soc`, `counters`), never with values, and restarts the seven days. Another set of configured devices or another address also starts over, and the choice is refused (`restart_first`) while a changed address waits for a restart. Count an hour only when all installed signals have answered together. A drop in coverage counts as an outage once full coverage returns. Upgrading from the earlier proof format starts the comparison over. Restoring a native or container backup keeps the chosen inputs as inactive preferences, returns to shadow until a new trial and confirmation, clears the proof and turns off manual switching permissions. Verify each physical outlet before granting permission again.

A role needs a power measurement. Energy counters alone remain useful for appliance reports. The role options expose an issue when the source needs power or a new link. A pending choice and the current sources remain separate until restart. The device overview includes the active and saved names for changed sources, without hardware identifiers.

## Going back to an older version

With roles in shadow, or leading with the original meters, 0.48.0 reads the same settings and keeps working. It ignores the new tables. After another device has been chosen for solar or car charging, 0.48.0 would read the original meters again. First choose **Back to the old calculation** and restart.

## Design review

Inspected by the designer on the built web version at 320, 390 and 1440 pixels, light and dark, with a full home and with every state of a plug and of the calculation. The iPhone screens were read in code and compile, but were not seen on a device. No residents took part.

| Perspective and task | Observation and risk | Change | Retest and remaining doubt |
|---|---|---|---|
| Visual: what is happening now? | A minus sign means something else per device | Direction in words: importing, charging | Browser test |
| Visual: the list on a phone | A long value squeezed the name to one letter per line. Today's use stood next to the power without a name | The name keeps its space. The list shows only what happens now, in two groups with icons | Browser test at 320 pixels |
| Visual: a silent meter | Could be read as 0 W, and its warning looked like the brand name | A dash, and the reason in the warning colour | Browser and unit test |
| Visual: the main button | Turned grey after a tap on a phone. "Check layout" competed with it in every step | Stays green. "Check layout" is hidden while adding | Screenshots of every step |
| Resident: turn off the dryer plug | On and off were both offered and the position was hidden under More data | "Is on" with only the action that changes something. Off by default per plug, confirmation names the device | Browser test: cancel sends nothing |
| Resident: the plug lost access | The text named another screen and the list had no way to get there | Link again, Manage plug and Add smart plug start from the list | Browser test on the web, iPhone not seen |
| Resident: no plug found | A dead end | What to check, for each brand | Advice not tried with real plugs |
| Resident: wrong password on the iPhone | "Check the connection" pointed the wrong way | Names the password | Not seen on a device |
| Resident: panels on a plug | Had to pick a kitchen appliance first | Solar panels and Car come first | Screenshots |
| Resident: what is this comparison? | Looked like a task, and asked for an outage. After a choice it still invited to choose | Folded away with "happens by itself". One message per state. Hidden for who cannot choose | Unit test. Wording not tested with residents |
