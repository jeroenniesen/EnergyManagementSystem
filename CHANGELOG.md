# Changelog

All notable changes for users of the EMS. Versions follow [Semantic Versioning](https://semver.org);
see [docs/releasing.md](docs/releasing.md) for how releases are cut.

## [Unreleased]

- **My home** on the web is now the one place for all your devices. The list shows
  every meter, battery, charger, car, plug and appliance, and every device opens
  the same way: at the side, or on a phone over the list. **All devices** has become
  part of it; old links and bookmarks open the same device.
- Switch a plug with one tap, in My home and on Today. EMS asks for permission once
  per plug. A lamp switches at once and can be undone, a washing machine or iron asks
  first, and a freezer or router is locked in the list. You can change this per plug.
  Only an administrator at home can switch, and EMS never does it by itself.
- **Check layout** only appears when you changed a connection, when the layout was not
  confirmed yet or when the readings do not fit.

## [0.51.2] - 2027-01-02

- Mac mini migration preserves the relay push counter and skips Finder metadata.
  Rehearsals check a consistent database snapshot while recording continues.
  Source errors identify the failed check without printing file names or values.

- Every device has its own page on the web: tap it under **All devices** to see the
  reading, change its settings and manage its connection. Changes save at once.
  The old settings pages keep working.
- EMS can tell you when the washing machine, dryer or dishwasher on a plug is done,
  and when any device drops out. Both are off until you turn them on per device.
  The messages for the battery and smart meter stay on, and can now be turned off.
- Change the kind of appliance of a plug after adding it.
- Extra energy meters, such as one for a heat pump, now appear under All devices.
  The list uses the names and rooms of your home layout, and shows a charger and
  its meter as one device.
- Two car settings and the car picker are now in Dutch too.

## [0.51.1] - 2027-01-02

- Mac mini migration now reads the watchdog installed by v0.51.0. New installations
  generate valid XML. If either LaunchAgent cannot be parsed, the check identifies
  the affected service without printing a traceback.

## [0.51.0] - 2027-01-02

- Add several Home Assistant plugs at once. EMS finds Home Assistant, links it on
  one screen and fills in the name, room and kind of each plug.
- Adding a charger or an extra energy meter finishes your home layout by itself.
  Before, the layout often stayed unconfirmed. Your own layout edits stay yours.
- The list of found devices says up front what has to wait for the smart meter,
  and shows what each energy meter measures right now.
- Notices are one short line in your own language, with one sentence and one
  button after a tap. EMS no longer warns about a meter or battery you do not have.
- Unlinking Home Assistant asks for confirmation first.
- Mac mini owners can rehearse moving EMS to a supervised container, transfer
  their installation during a maintenance window and verify a return to the
  previous installation. The regular upgrade leaves the installation in place.
  A real transfer starts in Watch only mode and pauses home battery control.
- Settings now shows **Updates and recovery** on the web, iPhone and iPhone Duo.
  On a managed Mini with a trusted signed feed and local approval, review a
  specific Core version, install it now or schedule, change or cancel it.
  The Supervisor waits for Watch only mode. The relay provides status only.
- Check the last reading, measurement gaps, restart history and backup status.
  Opt into notifications about updates and recovery. Charging preferences stay intact.
- Plugs from Home Assistant also appear, and stay online, while the appliance is
  off. Before, EMS hid a plug once its value had not changed for 2.5 minutes.
- When you add a plug from Home Assistant, plugs come first with their room and
  model. Meters, batteries and price sensors are folded away below.

## [0.50.0] - 2027-01-02

- Administrators can enable **Full management in the app** per paired iPhone or Duo
  under Settings → Remote access → Phones. The app can then manage settings, pair
  devices and switch permitted plugs at home and away. Existing pairings keep
  their current rights until approved.
- Today shows where energy goes in your home, including the car and individual appliances.
- Add every device the same way: choose **Add device** under Settings → My
  home. EMS searches by itself. Pick the device, give access only if it asks
  for it, check a live reading and choose Add. All towers of one home battery
  appear as one device. Setup, All devices, My home and Insights now lead here.
- EMS waits for the button press on a HomeWizard plug by itself. A new energy
  meter or charger joins your layout right away when the readings fit.
- One restart at the end is enough after adding several devices.
- Linking Home Assistant is now available in Dutch.

## [0.49.0] - 2027-01-01

- Settings → My home → All devices shows everything EMS reads in one place:
  grid meter, solar, home battery, charger, car, appliances and smart plugs.
  Under More data you see what else a device reports, such as voltage per phase
  or Wi-Fi signal. Also in the iPhone app.
- Connect Shelly plugs (Gen2 and newer, such as the Plug S Gen3) directly, with
  or without a password.
- Switch a smart plug on and off and change its own settings, such as what it
  does after a power cut. Off until you allow it per plug, at home as an
  administrator. EMS never switches a plug by itself.
- Tell EMS what a plug measures: an appliance, charging the car or solar
  panels. A car or solar panels no longer count as an appliance.
- Give a plug a new password or replace it and keep its history. When you
  remove a plug you choose whether its history stays.
- EMS checks the new device model against the existing readings in the
  background. After seven days of matching readings with full coverage,
  an administrator can confirm a different source for a measurement.
  EMS shows which source is active and which is still waiting for approval.
  Before downgrading to 0.48.0 after a source change, choose **Back to
  the old calculation** and restart EMS to restore the original meters.
- EMS checks the identity of a plug when you reconnect it. Past readings
  keep their original purpose when you change what the plug measures.
  Missing readings no longer count towards the seven-day comparison.
- After restoring a backup, EMS keeps your preferred sources pending a
  fresh comparison and confirmation. Check each outlet before allowing
  manual switching again.
- On a Mac mini you can try EMS Core in an isolated container with a
  supervisor, staged updates, rollback and encrypted recovery. The
  [pilot guide](https://github.com/jeroenniesen/EnergyManagementSystem/blob/v0.49.0/docs/mac-mini-pilot.md) uses sample data. Upgrading EMS
  leaves the existing installation method and automatic update settings
  in place.

## [0.48.0] - 2027-01-01

- In Settings → My home → Add meter or device, connect a smart plug and
  choose the appliance it measures. Use a HomeWizard Energy Socket with
  local API v2, an existing local Matter Server or Home Assistant. Matter
  plugs such as Aqara need to expose power or energy through the controller.
  EMS reads the measurements and leaves switching to you.
- Today and Insights show how much each appliance uses. Select a period to
  see consumption and its value at import prices. Estimates and incomplete
  readings are marked. Plug readings are already part of your home total.
- Settings on the web and iPhone now group related tasks together. Review
  your grid connection and charger circuit in My home before saving.
- The car charging trial explains when prices are missing up to departure.
  EMS can retry before charging starts. Tibber Smart Charging stays in
  control and your Every night full setting is preserved.
- If your supplier refunds the energy tax on grid power your battery feeds back
  (Settings → `prices.battery_tax_refund`, off by default), the money overviews
  now count that refund too. Before, only trading did. It counts from the day
  you turn it on, never before 2027, and only for grid power that was really
  exported, not for solar or charging loss.
- Estimated export values for Tibber no longer include Tibber's purchase fee.
  This corrects days in January recorded before you updated to 0.47.0.
- Trading and car advice work again from 1 January 2027 with suppliers other
  than Tibber. Their market price was lost, so EMS refused to trade.
- On iPhone, saving your export fee and then changing the markup no longer
  adds the markup to the fee.
- A day's stored amounts are kept when part of its measurements has since been
  cleaned up.
- Saved since install no longer recalculates recent 2027 days on every visit.

## [0.47.0] - 2026-12-31

- In My day → Energy plan, both trial plans now reserve the same overnight
  battery charge when Every night full is on. Review the past 14 days for
  readings below your current reserve and gaps in the measurements.
- Car → History explains when only one plan was recorded before charging.
  The installation check uses your charger's own circuit and phases.
- From 1 January 2027, dynamic export credits use the market price less
  your export fee. Missing market prices are flagged as estimates. Contract
  changes preserve earlier rates by local delivery day.
- In Insights → Your bill, compare EMS and Tibber on the same completed days.
  Expand the comparison to see imports, exports and excluded days.
- Tibber Smart Charging stays in control of the car. Your overnight home
  battery setting is unchanged.

## [0.46.0] - 2026-12-31

- In My day → Energy plan, compare two EMS simulations for your home,
  battery and car. Check the measured current per phase where available
  and see how closely the personal home and solar forecasts matched the
  readings over the past 14 days.
- Under Car → History → How smart is our charging?, compare charging
  measured under Tibber with both EMS plans for the same departures.
  The ZIP includes the new trial data and available forecast comparisons.
- The new planner runs in parallel. Tibber Smart Charging and your existing
  home battery controls continue to work as before.
- Estimated car battery levels are labelled more clearly. Selecting a time
  in a combined block keeps that time, peak alerts use the local date and
  time, and the feed-in tariff question can be deferred on the web.

## [0.45.0] - 2026-12-31

- Today shows when your car needs attention before departure. Explore an
  earlier departure in Car without changing your schedule. Tibber still
  controls charging when you use Tibber Smart Charging.
- Follow a selected time from the chart into My day on the web and iPhone.
  Yesterday and Today select dates. Energy plan has its own entry.
- Compare the original trial plan with later forecasts and measured charging.
  The weekly review shows its dates, and the ZIP export includes estimated
  and measured charging costs where enough readings are available.
- Review charging advice and schedule edits before saving. Price notifications
  keep the original period so you can tell when advice has expired.
- Fixed missing push notifications for paired phones when the Mac mini also
  has a direct Apple push key. EMS now chooses a route per phone and respects
  notification preferences and quiet hours. Existing pairings stay valid.

## [0.44.0] - 2026-12-27

- Open Car → History on the web or iPhone to see how your actual charging
  compares with the EMS trial plan over 28 days. Check the estimated
  difference in grid costs for the same amount of charging and see which
  departures and profile readings count. Tibber stays in control.
- Download one ZIP on the local network with departures, charging sessions,
  available interval readings, validation data and a reading guide.
  This requires permission to operate EMS.
- The weekly review and trial now use the last automatic battery reading
  in the 15 minutes up to departure. Missing evidence stays visible and
  is excluded from cost comparisons.

## [0.43.0] - 2026-12-25

- Choose a home, car and colours for the household in Settings → My home.
  You can also reach the editor from Today → Customize. Review an existing
  local design before sharing it. If someone else saves first, compare both
  designs before deciding which one to keep.
- Guided setup in My home lets an administrator choose equipment, look for
  devices, check readings and review the layout. Resume later with the same
  account. Discovery needs a local admin session. Activating a layout is
  still a separate decision.
- A fresh live grid reading unlocks a seven-day guide after setup. See what
  the meters report, the busiest measured quarter hour and the days covered
  by the weekly overview. Your charging provider stays in control.

## [0.42.0] - 2026-12-25

- Check your home battery or departure goal from iPhone, Apple Watch, Siri
  and widgets. Follow a goal on the Lock Screen or Dynamic Island. Cable
  reminders can be postponed once and are checked again before delivery.
  EMS leaves charging with your current provider.

- Under Manage > System you can download a backup of all your data and restore
  an earlier one. After a restore EMS only watches until you switch control
  back on. Users and paired phones stay as they are.
- Add a second backup folder in Settings, for example on a USB drive. EMS warns
  you when a copy fails or when the disk is almost full.
- You get a notification when EMS still runs but has stopped controlling the
  battery. In Settings you can also let EMS restart itself in that case.
- An upgrade that does not start puts the previous version back. EMS copies the
  database first and checks downloaded packages. This works from the next
  upgrade on, because the current upgrade still runs the old script.
- Choose when you get new versions: `./scripts/upgrade.sh --channel quiet`
  waits until a release has been out for a week. Existing installs keep getting
  the newest release.
- The database grows much more slowly: a solar forecast is only stored when it
  changes.
- The dashboard refreshes with one request instead of about ten, and sends only
  what changed. A tab you are not looking at stops asking until you return.
- EMS can calculate your costs and savings with the readings of your grid meter
  instead of a power sample every few minutes. This is off by default. Under
  Manage > System you see both amounts side by side, so you can check them
  before you switch on Money from meter readings in Settings. Days that are
  already stored keep their amounts.
- Manage > System shows how many errors EMS caught per part, so a source that
  keeps failing is easier to find.

## [0.41.0] - 2026-12-24

- Today lets you adjust laundry advice for a day or remember weekday and weekend
  routines on this device. The personal estimate uses grid prices for one wash.
  The original solar-aware advice remains available.
- See how last hour's home use compares with similar days, excluding car charging.
  Extra battery costs include a breakdown of grid costs and wear when measured.
- Personalise the house, paint and car in My home on the web or iPhone. The
  original illustration stays the default. Appearance never changes a device.
- Car shows whether a comparison was recorded before charging and what to check
  when it was missed. Explore earlier departures without changing Tibber. The
  installation check separates usable readings from comparable departures.

- The dashboard and its pages open faster. EMS sends compressed files, and
  your browser keeps them until the next update.
- EMS keeps responding when your battery is offline, and a control round no
  longer runs out of time while waiting for it.
- EMS checks the whole database once a day instead of on every refresh. If it
  finds damage, you get a notification and your existing backups are kept.
- Selecting a time on the home timeline no longer moves the page.

## [0.40.0] - 2026-12-24

- Open Guide on Today to check your meters, see who controls charging and
  find out when a connection needs attention on web, iPhone and iPhone Duo.
- Open Your week in detail in Insights or Guide and select a day to see how
  purchases, exports and estimated battery wear affect savings. Missing
  readings and provisional amounts are marked separately.
- In Car history, review a departure and compare measured charging with the
  EMS plan saved before charging. New comparable sessions include quarter-hour
  details for users with control access. Simulated savings and estimated Joulo
  rewards stay separate from home battery savings. Tibber Smart Charging
  continues to control charging where enabled.

## [0.39.0] - 2026-12-24

- Today shows when your next departure needs attention. EMS distinguishes
  an unplugged car from a charger that has yet to confirm the connection.
- Select a time on the home timeline to see the corresponding battery level,
  energy flows and explanation. Opening battery controls returns you to now.
- In Car, switch between Next trip, History and Readings. The iPhone Duo
  shows the same departure on both sides. Charging settings are grouped together.
- See when a target was first confirmed and which cost differences are
  simulations. Tibber Smart Charging stays in control when you use it.

## [0.38.0] - 2026-12-23

- Under Car on web, iPhone and iPhone Duo, preview leaving one or two hours
  earlier alongside changes in solar production. Your schedule stays the same.
- Compare charging costs over 7, 14 or 28 days. Open a departure to see which
  assumptions EMS used. Older departures remain available in the archive.
- After five usable readings from the same car and installation, EMS can use
  your measured charging power and estimated efficiency in its simulation.
  Checks shows progress towards ten comparable departures for review.
  Tibber stays in control. See the [charging trial guide](docs/tibber-laadproef.md).

## [0.37.0] - 2026-12-23

- In Car on the web, iPhone and iPhone Duo, select a charge to see the
  expected battery level, cost and power flows at home. Try different solar
  forecasts or mark a day away from 08:00 to 18:00. These previews leave
  your schedule and the recorded trial unchanged. Tibber stays in control.
- Compare recent departures and check which measurements counted. When
  enough energy was delivered, EMS estimates charging efficiency from the
  meter and battery readings. See the [charging trial guide](docs/tibber-laadproef.md).
- Jump to charging periods in the home battery chart and compare the selected
  time with the current plan. Car settings explain when a change takes effect.

## [0.36.0] - 2026-12-22

- In Car on the web, iPhone and iPhone Duo, compare actual charging under
  Tibber with the plan EMS recorded before charging. Tibber stays in control.
- Review up to four departures, explore different solar forecasts and see
  when EMS first confirmed your target. The cost estimate compares equal
  amounts of energy. EMS explains when the readings cannot support a comparison.
- Check the age of your car battery reading and compare the charger and EV
  meter readings. Users with control access can see matched Joulo compensation
  separately. A short restart can now preserve a trial when readings still match.
  See the [charging trial guide](docs/tibber-laadproef.md).

## [0.35.2] - 2026-12-22

- Fix the missing Tibber Client Secret field when a local administrator
  opens EMS at the Mini's private IP address or .local name. HTTP sends
  the secret unencrypted. EMS warns you and asks for confirmation on each
  attempt. Prefer HTTPS or localhost on the Mini.
- On the web and iOS, EMS now distinguishes missing credentials from a
  rejected sign-in and explains where to enter both values. Clients that
  work without a secret still have a dedicated option.
- Tibber continues to manage smart charging. See the [setup guide](docs/vehicle-sources.md).

## [0.35.1] - 2026-12-22

- Fix Tibber car pairing for clients that require a Client Secret. Enter it
  with the matching Client ID in the EMS web interface over HTTPS or open
  [EMS on the Mini itself](http://localhost:8080/#manage/settings/ev).
  The Mini keeps the secret encrypted after pairing. It never goes to the relay.
- Return to the EMS tab after approval to see your cars automatically, even
  after refreshing the page or briefly losing the connection.
- Web and iOS now explain when Tibber rejects a client or a one-time code.
  The relay page clarifies where to check the result. Tibber still schedules
  charging. See the [setup guide](docs/vehicle-sources.md).

## [0.35.0] - 2026-12-22

- Connect your car in Settings → Car and charging on the web, iPhone and
  iPhone Duo. EMS now guides you through registering a Tibber client,
  approving access and choosing your car.
- With remote access enabled, compare the six digits on the EMS relay page
  before continuing to Tibber. Your Mini picks up the result automatically.
  Existing localhost registrations still work.
- Resume an interrupted setup in the same admin session for up to ten
  minutes. If the vehicle list fails to load, retry without signing in again.
- EMS checks the first battery reading before replacing a connection.
  Tibber continues to schedule charging. See the [setup guide](docs/vehicle-sources.md).

## [0.34.0] - 2026-12-21

- Connect a car in Settings → Car and charging on the web, iPhone and iPhone Duo.
  Choose Tibber, save, then select Connect Tibber and grant read access as a
  local administrator. The [setup guide](docs/vehicle-sources.md) explains
  the one-time Tibber Data client registration.
- See the last battery level and contact time when the car goes quiet.
  A separate Peblar estimate can appear during the same charging session.
  EMS excludes stale readings and estimates from planning.
- EMS renews and stores the connection on the server and alerts you if
  problems persist. Tibber continues to schedule charging.

## [0.33.0] - 2026-12-21

- Open Settings → My home → Add meter or device on the web, iPhone or
  iPhone Duo to connect a charger, check your home battery or add a meter.
  Local administrators can also search the network from the web interface.
- Read Peblar Business settings before connecting. Confirm whether an
  existing EV meter measures the same charger so energy is counted once.
  EMS leaves charging schedules and reimbursement arrangements alone.
- Review Indevolt settings per tower and confirm usable capacity before
  saving. Your EMS reserve and power limits stay unchanged.
- Connect a HomeWizard kWh submeter and choose where it sits in your home.

## [0.32.0] - 2026-12-21

- Open Installation check in Car on the web, iPhone or iPhone Duo to see
  what EMS can confirm about your charger, car battery, meters, load
  balancing, Joulo reimbursement and Tibber comparison.
- Open a check to see its readings and what to do next. Missing readings
  and pending reimbursements stay separate from measured zeroes.
- Tibber keeps scheduling your car. EMS only monitors charging and compares
  estimated household costs before ERE across up to three comparable trips.
  The check is available to users with operating permission.

## [0.31.0] - 2026-12-21

- Connect a Peblar Business under Settings → My home on the web or iPhone.
  A local administrator can test the connection, change it or disconnect.
  EMS starts monitoring after a successful check. Existing server settings
  take precedence. Use a trusted home network and prefer read-only access.
- Compare charging sessions, home meter readings and estimated electricity
  costs in Car. With the optional Joulo connection, see how ERE compensation
  affects your estimate and review payouts separately.
- Tibber keeps scheduling your car. EMS only reads the charger and leaves
  load balancing and the Joulo back office unchanged.

## [0.30.0] - 2026-12-21

- Compare charging under Tibber Smart Charging with an EMS trial plan on
  the web and iPhone. Tibber keeps scheduling your car. EMS estimates
  whole-home costs for the same amount of charging and explains which
  departures could not be compared.
- If you already use Smart Charging, confirm it in Car settings. Link an
  automatic battery source, a read-only charger and a separate car meter
  to collect comparisons. Selecting Tibber as a battery source alone
  does not start the trial.
- See charging current per phase where available and get guidance when
  the Peblar REST API needs to be switched to read-only access.

## [0.29.0] - 2026-12-20

- Compare battery modes in Settings → Battery on the web and iPhone. See expected
  charge by 07:00, overnight grid charging costs and the effect of a one-time goal.
  Review the change before saving or restore a previous choice.
- Own power first, Reduce export, Extra reserve, Vacation and Cheap power start
  as trials. Your existing plan keeps running. Night reserve and car advice
  remain separate preferences and apply when you confirm them.

## [0.28.0] - 2026-12-19

- Administrators can now save **Full every night**, night reserve and car
  charging advice on a paired iPhone at home and away. Existing phone control
  permissions also cover these persistent preferences for administrators.
  Review or revoke a phone’s control permission under Phones in the web interface.
  General installation settings and live-control switches stay local.

## [0.27.1] - 2026-12-19

- **Full every night** now shows the 100% goal for 07:00 in the web and
  iPhone charts before 23:00. Once overnight prices are known, you can see
  when EMS expects to charge and whether the available time and limits allow
  a full charge. Your daytime strategy and one-time targets keep priority.

## [0.27.0] - 2026-12-19

- Turn on **Full every night** in Battery strategy on the web or Battery
  settings on iPhone. The switch is off by default and keeps your daytime
  strategy in place.
- From 23:00 to 07:00 local time, EMS aims for 100% in the cheapest available
  charging window, even when the savings do not cover battery wear. It holds
  stored energy while waiting and after charging until 07:00.
- One-time targets and manual controls take priority. Price, power, energy and
  cycle limits still apply and may prevent a full charge. Missing overnight
  prices or a fallback tariff keep this mode from starting a grid charge.

## [0.26.1] - 2026-12-19

- Timed home battery goals now allow for a full control cycle before charging
  starts. EMS flags tight start times and checks for stalled charging even
  one percentage point below an explicit whole-percent target. Existing
  power, price, wear and switching limits still apply.
- Yesterday, Today and Energy plan stay in place on web and iPhone. The
  preview explains that it leaves live control unchanged. Repeated actions
  share a heading and each time remains selectable.
- Open Day path on iPhone for a larger interactive chart with solar, price
  periods and planned actions. Battery readings and charge results now
  use consistent precision. Controls fit narrow Duo panes.
- Today separates extra cost or savings against a home without a battery
  from the estimated benefit of buying at lower prices. The car shortcut
  opens at the suggested charging window again.

## [0.26.0] - 2026-12-19

- Open My day → Yesterday on the web or iPhone to compare your home use,
  solar output and first battery charge with the original forecasts. With
  complete readings and prices, see the estimated cost difference from
  automatic battery mode, including wear.
- See how a personal forecast based on your weekday and weekend routines
  compares with the standard forecast over the same intervals. The profile
  learns locally and leaves your existing controls unchanged.
- For a comparable car departure, see how the trial plan would have changed
  charging costs and solar use with the same home battery plan. These
  estimates stay separate from your household savings.

## [0.25.0] - 2026-12-19

- Open My day on the web or iPhone to explore a trial energy plan. Select a
  time to see how power could flow between your home, battery, car and grid.
- Compare smart, solar-first and earliest charging for the same departure.
  Estimates account for lost export revenue and show how less sunshine
  could affect the plan. Uncertain costs are left out.
- The trial runs alongside the existing plan every five minutes. It reserves
  the home battery plan and never commands the charger or battery. Your
  current controls and plug-in reminders keep working as before.

## [0.24.0] - 2026-12-18

- See a charging timeline for your next departure on web and iPhone. Tap a
  charging period to preview the car battery level, or compare starting now.
  You still start charging yourself.
- The estimate reserves power for your home and planned battery charging,
  considers remaining solar and current charger limits and marks missing
  prices. Plug-in reminders follow this advice.
- Compare verified one- and three-phase profiles in offline simulations.
  No live charger writes or changes to home battery control.

## [0.23.0] - 2026-12-18

- Choose a car model on iPhone. On web and iPhone, check the main fuse and
  charger circuit in My home. Car advice accounts for configured connection
  limits and confirmed meter branches. Saving the main fuse also changes the
  grid limit used by the home battery.
- Choose one source for the car battery level. Manual input remains the default.
  Home Assistant and Tibber require [server setup](docs/vehicle-sources.md).
  Plug-in reminders now check charger observations when available.
- Compare charging plans for one car and the home battery with an offline
  simulation. No charger commands or automatic phase changes are enabled.

## [0.22.0] - 2026-12-18

- Open My home in Settings on the web or iPhone to map meters, appliances,
  heating, solar, batteries and chargers. Save a draft locally on the Mini and
  continue on another device. Check readings for overlaps before confirming.
- Describe which part of the home your charger monitors for load balancing.
  Charger status distinguishes a reported limit from the homeowner's setting.
- Compare charging goals, costs and priorities in an offline simulation.
  EMS leaves live battery control and charger settings unchanged. Manual car
  advice and home planning continue to work without a connected charger.

## [0.21.0] - 2026-12-18

- Follow a Peblar Business charger in Car on the web, iPhone and iPhone Duo.
  This optional read-only connection is off by default. Existing homes keep
  their current battery and car planning, with no setup changes required.
- See measured charging power, session energy and an estimated power limit.
  Check recent sessions against HomeWizard. Missing readings and incomplete
  sessions are marked separately. The charger does not set the car battery percentage.
- See [the installation checklist](docs/peblar-commissioning.md) before enabling
  the integration. This release does not control the charger.

## [0.20.0] - 2026-12-18

- Home on the web and iPhone puts the house, battery controls and next
  planned action together. Open Why or More details for the explanation.
  Warnings stay visible.
- Select a time to see the house and compare it with now. The open iPhone
  Duo places the chart and time buttons beside the house when space allows.
- Your saved dashboard order and charging settings carry over.

## [0.19.0] - 2026-12-17

- Compare scheduled battery charging options before committing. Explore the
  house and forecast, check estimated grid charging costs and choose an
  achievable later deadline or a one-goal price limit when available.
- A higher limit needs confirmation. It can add up to €0.05/kWh for this
  goal only. The normal price limit and automatic charging settings stay intact.
- Review your target against the original forecast and final reading. The
  cost comparison appears only with sufficient readings and prices.
- Review seven local days in My day, inspect a day's savings in Assistant,
  and use the morning appliance tip and optional iPhone reminder.
- Update the EMS host and the TestFlight app together for all features.
  Existing targets, controls and notification preferences carry over.

## [0.18.0] - 2026-12-17

- **Compare a moment in your plan with now.** On the web and iPhone, select
  a time to see the house, battery level, grid use and electricity price
  together. Smaller screens show compact time buttons. On an open iPhone
  Duo, the house and plan share a card.
- **See when your battery should be ready.** Check how much time you have
  before your deadline and why the expected finish changed.
- **Explore a higher price limit.** If the price limit puts your charge
  target at risk and raising it by €0.05/kWh would make the target
  achievable, EMS can show the estimated finish, change in grid use and
  cost. Viewing this example leaves your settings and live plan unchanged.
- Update the EMS host and install the new TestFlight build to see the
  price comparison on iPhone. Existing settings and targets carry over.

## [0.17.0] - 2026-12-16

- **Follow energy flows more easily.** On the web and iPhone, the moving
  dashes in the house diagram keep their place when power readings change.
  On the web, the house stays in place as you switch between live readings
  and your forecast.
- **Move smoothly between views.** The web navigation highlights your
  selected tab as you switch screens. On iPhone, short transitions help you
  follow changes when you customize My day or expand a quick answer. The
  interface respects your device’s reduced motion preference.
- Update the EMS host for the web dashboard and install the new TestFlight
  build for iPhone. Your settings and battery schedule stay the same.

## [0.16.0] - 2026-12-16

- **Preview a battery plan in your house diagram.** On the web dashboard,
  select a step with a matching reading or forecast to see the power flows,
  battery level and graph for that time. Select **Back to now** to return to
  live readings. Exploring the plan never changes how the battery runs.
- **See more of Today at a glance.** The house and battery timeline now share
  a card. On wider screens, the remaining cards use both columns. Your saved
  dashboard preferences carry over.
- Update the EMS host to get the new dashboard. No iPhone update is needed.

## [0.15.0] - 2026-12-16

- **Start with Today.** Find your live energy flows, battery status and next
  planned action in one place. The house illustration follows daylight and
  current cloud cover when available.
- **Explore My day on the web and iPhone.** Select a time on the battery and
  price chart to see what EMS decided and why. Switch between today and
  yesterday, check how much time you have before your charge deadline and
  open Activity from My day or Insights. The five tabs are now Today, My day,
  Car, Insights and Assistant.
- **Compare before changing anything.** See what an hour of grid use would
  cost at a later time without changing your schedule. Compare midday and
  evening household use on the same weekday over the past four weeks,
  excluding car charging. EMS shows the pattern once it has enough readings.
- **Update the EMS host and iOS app** to see both comparisons on your iPhone.
  Your existing settings and charge targets carry over.

## [0.14.0] - 2026-12-16

- **Plan a battery charge on the web or iPhone.** Check when the battery is likely to
  reach your target before saving it. If time is short, EMS can suggest a lower percentage
  or a later deadline. Tap the target below the house to compare the original plan,
  measurements and latest forecast, and see why the plan changed.
- **Follow a charge through to its deadline.** When charging slows down, EMS can reserve
  more time within your price, daily energy and battery limits. You can receive one warning
  if the target is at risk and opt in to a confirmation at the deadline. Without a reliable
  final reading EMS reports the outcome as unknown. Update the EMS host and iOS app for
  the full experience.

- **Exact daily kWh from the meters' own counters.** EMS now stores the cumulative kWh
  registers your HomeWizard P1, solar and car meters already report, and builds each day's grid
  import/export, solar and car kWh from "counter at midnight minus counter at the previous
  midnight". Short loads between two 5-minute samples no longer go missing, and the P1's
  low/normal tariff split is kept. Days without usable counters (gaps over two hours, a meter
  reset) keep the old estimate; `energy_source` on each day says which was used. Starts from
  the day you update; older days are not rewritten. Money figures still use the power samples
  for now.
- **Setup finds HomeWizard meters with "Local API" switched off.** Find devices also asks the
  network (mDNS) for HomeWizard meters, and shows which meter needs "Local API" switched on in
  the HomeWizard app instead of saying nothing was found. The question is sent only when you
  press Find devices.

- **Behaviour change — roles.** Only an **admin** can change settings now. A **user** can
  still use everything day to day: the dashboard, insights, chat, overrides, and the car tab
  (charging mode, car and schedule), vacation, season choice and heating-advice ticks. Everything
  in **Manage** (settings, setup, go live, system), the Home Assistant wizard, switching on
  trading and applying a what-if or weekly tip to live settings is admin-only, on web, in the
  iPhone app and through the API (also for access tokens with `operate` scope). On the web a
  user's gear icon opens their own profile instead of Manage. If someone in your household
  configures EMS with a user account, make them an admin under Manage → Settings → Access &
  security. Installs without user accounts are unchanged.

## [0.13.1] - 2026-12-16

- Fix a bug where EMS accepted a battery charge target but left the Indevolt in automatic
  mode even during the planned charging window. The planner now uses the same battery
  capabilities as the dashboard. Update the EMS host. The existing iOS app works with this fix.

## [0.13.0] - 2026-12-16

- Open **Explore the day** from **My day** on the web or iPhone. Move through today's plan
  or yesterday's readings, prices and charge outcomes. The timeline distinguishes
  measurements from advice, decisions and forecasts. Update the EMS host and app together.

## [0.12.0] - 2026-12-16

- Follow battery decisions in chronological order on web and iPhone. The dashboard shows
  measured power, the reason for the current choice, and upcoming plans. Charge charts
  distinguish your requested deadline from the estimated time the target will be reached.
- Keep dashboard charge targets scheduled until the chosen time on iPhone and web.
  EMS checks again if the battery drops below the target, accounts for partial
  quarter-hours and shows planning warnings. Update the EMS host and the app together.
- Keep keyboard focus on the web strategy switch when saving a season change, so
  the next arrow key still works.
- Security: if someone points the AI endpoint at another server without entering a new API
  key, EMS now forgets the stored AI key, so it is never sent to that server. Enter the key
  again after changing the AI server on purpose. Changing only the path on the same server
  keeps it.
- With Tibber, Insights shows what Tibber itself billed for the period (usage, feed-in and the
  net amount, without fixed fees) under "Je rekening", in the app and on the web. Tibber's
  figures run about a day behind.

## [0.11.0] - 2026-12-16

- Customize My day on the web or iPhone. Choose which cards to show and in what order.
  Each device remembers its own layout. Savings so far and the estimate for today appear
  separately.
- Open Earlier, Now or Next to review recent battery decisions, see why EMS chose the
  current plan and check upcoming steps. Historical estimates describe the plan at the
  time of the decision.
- Compare measured solar production with the forecast for the same quarter-hours.
  Upgrade the EMS host to enable this comparison. Battery control is unchanged.
- Also included since v0.9.0 are installation diagnostics, per-tower battery status,
  contract examples, one-off charging advice and notification previews. Tibber can
  suggest your location and main fuse. Review these suggestions before saving.

## [0.10.0] - 2026-12-16

- Open Installation status on the web or iPhone to check when your battery and meters
  last reported. Expand a device or use Diagnostics to investigate missing or stale data.
  Upgrade the EMS host for individual battery tower status. Older hosts show limited detail.
- Review your battery strategy and see how much energy your reserve represents. Check
  example import and export prices against your energy contract. Choose your supplier
  in the web interface.
- Set a one-off departure time and charge target in Car and charging, check feasibility
  and return to the weekly schedule. This is charging advice only.
- Preview notifications and manage personal push preferences and quiet hours on your iPhone.
  A paired phone can still view settings at home. Editing requires a local login with the
  appropriate permissions.
- With Tibber, Setup now fills in your home's location from your Tibber address (check the pin
  and save). Settings shows the main fuse size Tibber knows for your home, so you only pick one
  or three phases. Nothing is changed until you save.

## [0.9.0] - 2026-12-15

- On the home network, a paired iPhone can now show your battery towers, energy meters,
  solar panels and home coordinates without a separate sign-in. If the app still thinks
  you are away, open Settings to check the local connection again.
- With a local EMS login and permission to edit, you can change battery capacity, minimum
  and night reserves, solar array size, tilt and orientation in the app. A phone paired
  only by QR code has read-only access and can open the same settings in a browser.
  Device addresses and coordinates remain in Setup.
- Settings on iPhone Duo can show the menu and the selected page side by side. Find
  your phone's push preferences under Settings → Personal → Notifications.
- The web interface groups related battery, solar and notification settings, fits narrow
  screens and supports searching by Dutch or English field names. It indicates which
  changes take effect immediately and which require a restart.

## [0.8.0] - 2026-12-15

- On iPhone and Duo, the dashboard and navigation adapt to portrait, landscape and open
  layouts. Playback controls fit smaller spaces, and forecast readings are easier to
  distinguish from live values.
- Charging, battery planning, insights, activity, notifications and help on iOS have clearer
  layouts, including when you use larger text.
- The web dashboard has updated navigation, energy planning, savings and activity views.
  Settings shows your HomeWizard meters, Indevolt towers, API port and home coordinates
  together with a shortcut to Setup. Viewing these details leaves your settings unchanged.
- At home, a paired iPhone with push enabled can send itself an encrypted test notification
  through the relay from Settings → Notifications. This requires both the updated EMS
  installation and the new iOS build. Each phone can request one test per minute.
- Fixed a macOS upgrade issue that could stop installation with error 141.
- On Linux, `install.sh` / `upgrade.sh` now **restart** the systemd user service after a rebuild.
  Previously `systemctl enable --now` left an already-running unit on the old process, so an
  upgrade that was already on tip looked like a no-op (health stayed alive, Python/SPA unchanged).

## [0.7.0] - 2026-12-14

- On the web and iPhone, the dashboard now shows how power moves between the solar panels,
  grid, battery, home and car. Select a reading for details. Arrows still show the direction
  when motion is off. The house illustration follows daylight, twilight and night.
- Play through recent readings and forecasts or pick a time on the timeline. The timeline
  combines home and car consumption. The status, battery ring and controls always stay live.
  Choose Now to return the illustration to current readings.
- The dashboard adapts to narrow screens and larger text. On iPhone with accessibility text
  sizes, expand Energy flows to see the house.

Update the EMS installation to load the new web dashboard. No settings or database changes
are required.

## [0.6.0] - 2026-12-14

- In Insights, select a day to see savings after battery wear. Energy flows show where power
  came from and went. Month and year estimates use the average of at least three or thirty
  qualifying days respectively. Missing measurements stay visible as gaps.
- The car plan shows the expected charge at departure, planned costs and the share of charging
  intervals that overlap forecast surplus solar. The plan is advisory and never starts the charger.
- On the web, preview and confirm a different departure time for tomorrow when that day is
  enabled in the weekly schedule and no other date has a one-time trip. The iPhone retains its
  seven-day editor and adjustable target. Both editors share the same trip and detect conflicting
  changes on updated clients. The weekly schedule stays intact.
- Activity separates upcoming plans from recorded actions and adds search, filters and details
  about decisions.

Upgrade the EMS server first to enable the new fields and shared trip checks. The database adds
a revision counter automatically. No manual configuration changes are required.

## [0.5.0] - 2026-12-14

The rest of the dashboard redesign. No setting, config or database changes.

- The status band on the web is now itself a strip of sky that follows the sun at home, like on
  the iPhone, with mist when data is old and an amber frame when the battery does not answer.
- One day chart ("Dagbaan") on the web and the iPhone: price bands, solar, the battery line and a
  solid plan ribbon that names itself in place, so the legend only lists what the chart does not
  already say. On the iPhone it replaces the two older charts and comes with a VoiceOver summary
  and an Audio Graph.
- One icon set (no more emoji or ✓ ✗ glyphs) and a battery-tower icon on the control button.
- Texts for residents talk about the home and "we" instead of "EMS"; the chat button reads
  "Stel een vraag".
- Daily moments: a card when the power price is negative right now, or in the morning "Je sliep
  op zon van gisteren" when last night ran on yesterday's sun. Hide it for the day or share it.
  New additive route `GET /api/moment`; older apps ignore it.
- TestFlight uploads no longer leave a new development certificate behind on every run.

## [0.4.0] - 2026-12-14

A calmer, clearer dashboard on the web and the iPhone. No setting, config or database changes.

- One status band on top: how the home is doing, a battery ring with "genoeg tot 07:00" (when the
  plan next refills the battery, or reaches the reserve) and one "Automatisch · Bedienen" button.
  On the iPhone the band's sky follows the sun at home.
- Battery control in one place: the button opens a sheet with Vasthouden (1–8 hours), Nu bijladen
  (to a level by a time) and Terug naar automatisch. It says honestly what happened: "Doorgegeven"
  when the system steers the battery, "Bewaard" when it only watches. The iPhone gives a tap for
  done or failed.
- The season strategy (Automatisch / Zomer / Winter) moved to Beheer → Instellingen; the score
  pills live on Inzichten only. Dashboard texts that were still English are Dutch.
- One chart language: cheap hours blue, dear hours coral, the battery one teal line (the plan
  ahead thinner), the reserve the only dashed line; grid charging in magenta. Money in plain ink.
- New additive API fields: `enough_until` on `/api/battery-plan` and `scheduled` on
  `/api/override/must-charge`. Older apps ignore them; the new app works with an older server.

## [0.3.1] - 2026-12-13

Security and toolchain updates. No setting, config or database changes.

- Security: `certifi` 2026.11.20 (drops the emSign roots whose intermediate CA keys were
  compromised) and `anyio` 4.14.2 (TLS host-name encoding fix). Both are used for every HTTPS
  connection EMS makes, such as Tibber, Apple push and the relay.
- iPhone Duo: the app now really ships its two-pane Duo layout. The TestFlight build is made with a
  pinned Xcode 27.2, and the status texts from the server follow the iPhone's language.
- The dashboard is built with Vite 8. Installing from git (`install.sh` / `upgrade.sh`) now needs
  Node 20.19+ or 22.12+; an older Node is replaced by a local Node 22.24 just for the build.
  Release packages have the dashboard prebuilt and need no Node.
- Fix: upgrading from git on a Mac failed to build the dashboard, because two frontend files
  differed only in letter case (`priceNow.ts` / `PriceNow.tsx`). The model file is renamed.
- Relay 0.2.1: the relay image runs on Debian 13 (trixie), which gets regular security updates.

## [0.3.0] - 2026-12-13

Ready for the end of saldering, plus battery control, vacation mode and more suppliers.

- Dutch everywhere a homeowner looks: the iOS Auto, Activiteit and Hulp screens (33 missing
  Dutch strings, incl. "Klaar", "Annuleren", the car and charging texts) and, on the web, the
  manual-control card ("Zelf bijsturen") and the change log filter. "Manual override" is now
  "Handmatig ingesteld" / "Set manually", and the manual-control wording on Home, Waarom? and the
  card is one term: "Zelf bijsturen".
- Other dynamic suppliers than Tibber: pick your supplier under Settings → Prices (Frank Energie,
  Zonneplan, ANWB Energie, easyEnergy, Energiek, Powerpeers, or "Andere leverancier" with your
  own markup). EMS then uses the public quarter-hour day-ahead price (EnergyZero, no account) +
  VAT + the supplier's markup + energy tax, with the same cache and fail-safe as Tibber. The
  preset list (markups, export cost, "laatst gecontroleerd" date) comes from the relay
  (`GET /v1/supplier-presets`), with the list shipped in EMS as fallback. New read-only
  endpoint `GET /api/suppliers`. Nothing changes for Tibber households.
- Inzichten shows how hard the battery works: full cycles since EMS started counting, the average
  per day, the last 30 days and the share of the 6000 cycles a home battery typically lasts. New
  read-only endpoint `GET /api/battery/cycles` (also reachable remotely). The battery reports no
  state of health, so EMS does not show one.
- Inzichten shows what EMS has saved since the battery was installed (or since EMS started
  counting). Enter the optional purchase price and install date under Settings → Battery to also
  see a payback range ("terugverdiend tussen 2031 en 2033"). Without a price only the saved total
  is shown. New read-only endpoint `GET /api/savings/since-install` (also reachable remotely).
- Vacation mode (Instellingen → Vakantie, and in the app's Settings): enter the days you are
  away. EMS then plans for the always-on load only, so it buys less from the grid, and by
  default gives no charging advice for the car. Home shows a banner from two weeks before.
- Battery control from the app: hold full (up to 8 hours), charge now and back to automatic.
  Away from home only for a phone the admin allowed (Settings → Remote access → Phones), and
  never exporting or discharging. Every command is audited with the phone's name.
- Notifications per phone: car charging advice and the weekly overview have their own switch
  (they follow the tips switch until set), and quiet hours hold tips until they end. Outages
  always come through. Older apps keep working with alerts and tips only.
- End of saldering on 1 January 2027: Home (web and app) explains what changes, counting down from
  three weeks before. Households still set to saldering get a notice two weeks before, and on
  1 January EMS switches them to the dynamic export value by itself (audited, with a notification).
  Saldering can no longer be chosen after that date; the way back is a fixed feed-in tariff.
- The energy tax that comes off the export value is now the 2027 rate, € 0,1065 per kWh incl. VAT
  (was € 0,13). A stored € 0,13 (the old default) is updated once at start-up; a value you type
  yourself stays. Days before 1 January keep their saldering figures in Insights.
- New setting `prices.battery_tax_refund` (off by default): turn it on when your supplier refunds
  the energy tax on grid power that only passed through the battery. Trading then values bought
  and exported kWh without the double tax.
- iPhone app on a foldable/large screen (iPhone Duo): Home and Insights use two columns on the
  inner screen, and in tabletop mode the battery plan shows the chart above the fold.
- Relay 0.2.0: serves the supplier presets (`GET /v1/supplier-presets`).

## [0.2.0] - 2026-12-13

Home and Insights now show the same information in the app and on the web, in Dutch.

- Home (Vandaag / Thuis): the power price now, with cheap and expensive hours in the day chart; one
  wash advice for the next 24 hours (web, app and the morning push); today's use split by battery,
  solar and grid; a day-at-a-glance chart in the app.
- Insights (Inzichten) is rebuilt around your bill: what you paid compared with the previous
  period, where the money went (car charging, always-on, rest of the house, gas), expensive
  moments with the cheaper alternative, and what you can do. Battery energy counts at the price it
  was charged at; solar is free.
- Kansen (opportunities) moved into Inzichten; old `#opportunities` links still open it.
- The scores are now called Eigen energie, Slim ingekocht and CO₂ vermeden.
- New push: "Je auto laadt in een duur uur" when charging later would save at least € 1. On by
  default; switch it off in Beheer (`notify.ev_expensive`). Advice only: EMS never stops the
  charger.
- Dutch amounts use Dutch notation (€ 1,20).

## [0.1.0] - 2026-12-11

First tagged release. Installs and upgrades now follow releases instead of `main`.

- Battery mode switching for an Indevolt SolidFlex 2000 (Gen-2) from a solar forecast and Tibber
  prices: summer overnight self-consumption and winter price arbitrage, behind dry-run by default.
- Web dashboard (Dutch and English) with plan, outcomes, scores, insights and settings.
- HomeWizard P1 and kWh meters; Solcast or Forecast.Solar forecasts.
- Remote access through the hosted relay, and an iPhone app you connect by scanning a QR code.
- Go live from the app: Settings → Overview shows a server-side checklist (live meters, battery and
  Tibber, safe data, at least 24 h watched) and only an admin can switch Watch only off. A go-live
  that did not pass the checklist is reverted to watch-only at boot. `config.yaml` is now only an
  optional host lock; installs with explicit `dev.mode: live` + `control.dry_run: false` keep
  running live.
- API tokens are encrypted at rest (AES-256-GCM), including in backups. The key lives in
  `ems/data/secrets/settings.key` (or `EMS_SECRET_KEY`): back it up separately from the database.
  If the key is lost, tokens read as unset and the web API stays locked.
- Guided setup finishes the whole first run (location on a map, forecast, devices, EV meter) and
  can find HomeWizard and Indevolt devices on the local network.
- The installer refuses to run as root and the Linux upgrade no longer fails without a systemd user
  bus.
- `scripts/bootstrap.sh` and `scripts/upgrade.sh` install the newest tagged release; pin one with
  `--ref vX.Y.Z` / `EMS_REF`, or follow development with `--branch main`.
- Web: remote access and connecting the iPhone app have their own Settings menu item, **Remote
  access** (`#manage/settings/remote`), visible to every signed-in user, with the steps and a link
  to the relay. It replaces the card at the bottom of Access & security and the pairing QR in
  Profile. The live-writing checklist moved to a new **Overview** item at the top of Settings, and
  the Settings menu is now in Dutch too.
- Relay portal: the admin pages are split into Overview, Requests, Accounts, Homes, Invites, Log
  and Your login, with a count of waiting sign-ups, search, a second click for destructive actions,
  a real "Reject" for sign-ups and tables that fit a phone. The household page shows the steps to a
  connected home, a code field that one tap selects, "never connected yet", and the password form
  on its own page.
- iOS: the first screen leads with **Scan QR code** and says where the code is in EMS; the address,
  username/password and access-token fields fold under "Other ways to connect" (open by itself for
  a saved server, an expired session or an error). The screen and its messages are in Dutch too.
  CI now also compiles the app target.
- Releases: one **Release** run in GitHub Actions now tags, tests and publishes the release, attaches
  a ready-to-install package for macOS and Linux (`ems-vX.Y.Z.zip` / `.tar.gz` with the dashboard
  prebuilt, so Node is not needed), rolls the hosted relay out and uploads a TestFlight build
  ([docs/release-automation.md](docs/release-automation.md)). `install.sh` skips the dashboard
  build when the prebuilt one matches its sources.
- Relay: production only changes with a release. A merge to main still builds and tests the relay
  image but no longer moves `:stable`; the release promotes the image of the tagged tree, and the
  weekly rebuild rebuilds the latest release.
- iOS: a one-click GitHub Actions workflow uploads the app to TestFlight
  ([docs/ios-testflight.md](docs/ios-testflight.md)).
