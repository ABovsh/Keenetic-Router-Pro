# Changelog

All notable changes to this integration are documented here.

The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).
Entries are written for end users (HACS installs); each release is grouped by
what you actually notice on your dashboard. For per-commit detail, see the
git log.

## Unreleased

### 🐛 Fixed

- **One malformed router answer no longer stops all updates.** Entities used to stay unavailable until Home Assistant restarted.
- **A changed password on older firmware no longer shows everyone as away.** On routers with Basic sign-in only, Home Assistant now asks for the new password.
- **People no longer leave home when the router's device table goes missing.** They turn unavailable until it returns; before, they could stay away until the router restarted. Connected Clients also stops showing an old number.
- **Router observation no longer stays on delayed when the router is gone.** It now reads unreachable.
- **Old values no longer stay up for a quarter of an hour when a router goes silent.** Entities now turn unavailable after about seven minutes. The start time is also right after the router restarts during such an outage.
- **An internet connection that lost its address no longer turns unavailable.** It reads disconnected, its Downtime counts, and Public IP no longer shows 0.0.0.0.
- **One missed ping check answer no longer looks like restored internet.** This happened when the router answered with nothing at all.
- **An IPsec tunnel no longer reads disconnected when the router leaves out its status.** The last state stays for a few updates, then the tunnel turns unavailable.
- **Connection Policy no longer falls back to Default while the router starts.** It stays unknown until the settings are read, and a blocked device stays blocked.
- **Home Assistant no longer misreads a router that is still starting.** A mesh extender could appear twice, everyone at home was announced as arriving, and Mesh System State read no nodes.
- **The installed firmware version no longer goes blank after one missed reading.** The last known version stays.
- **Last Seen shows the latest departure of a device, not the first one.** Bandwidth Limit also stops showing an old limit for a device that is away.

## 2.2.0 - 2026-12-22

### ✨ Added

- **Sign in with an access token on KeeneticOS 5.2 or later.** Setup asks for a token over HTTPS; a Repairs item switches an existing router from its saved password. Older routers still use a password.
- **Dashboard: a Keenetic Internet card.** It shows what your internet runs on and what went wrong, with traffic bars, a 7-day view and lines that open in place.
- **Monthly traffic for each internet connection.** An uplink's RX Bytes and TX Bytes now keep long-term statistics. VPN tunnels are not counted twice.

### ⚠️ Breaking

- **An SSTP tunnel's Downtime no longer keeps long-term statistics.** New ones start disabled. Existing statistics stay, but Home Assistant may show a notice about them.

### 🔧 Changed

- **Throughput, Wi-Fi, VPN and WAN status update every minute.** They used to update every two minutes.

### 🐛 Fixed

- **Reloading one router no longer breaks the others.** Other entries no longer stop with "Session is closed".
- **A refused or incomplete router answer no longer looks like a change.** It used to look like an outage, a failover, a lost tunnel, "no update", or a device leaving home.
- **Connection status no longer reads connected when it is not.** This covers an unplugged cable on a line without a ping check, and a line still waiting for an address.
- **Throughput, client counts and mesh sensors no longer show made-up values.** A missed reading no longer shows zero, and old mesh data is no longer reported as healthy.
- **A blocked client stays blocked when the router rejects a new policy.** The selector also stays unknown until the policy list is loaded.
- **Firmware updates started from Home Assistant no longer finish too early.** Update available stays unknown until the first check succeeds.
- **The integration icon no longer goes missing.** It now ships with the integration.

## 2.1.0

### ✨ New

- **Default route shows which uplink carries your traffic.** The sensor names the interface that holds the default route, and WAN failover events say whether they are a confirmed switch, a loss or a restoration.
- **Router observation shows whether Home Assistant's view of a router is up to date.** The diagnostic sensor reads current, delayed or unreachable.
- **Administrators can read the latest hotspot client list without another router sign-in.** The Get client snapshot action returns the integration's most recent observation.

### 🐛 Fixed

- **A failed ping check no longer looks like the internet came back.** WAN Connected keeps its last state for up to three refreshes, and downtime counting pauses wherever connectivity is uncertain.
- **An expired router session is renewed once.** Overlapping requests share one new sign-in, even when their authentication errors arrive late.
- **Bandwidth Limit shows the router's value when it differs from the one you set.** If the router does not apply the new limit, or it is changed in the router's web interface right after, the entity switches to the router's value within two refreshes, including for clients that are currently idle.
- **Connection Policy re-reads the router after a failed change.** When a policy change fails partway, the dropdown is refreshed from the router right away instead of showing the old policy for up to three minutes.

## 2.0.0

### 🔧 Changed

- **Wi-Fi, uplink, VPN and IPsec switches confirm a change with fewer router reads.** After a switch command the integration re-reads only what that switch shows (and, for Wi-Fi, connected clients and extenders) instead of every router section; a failed re-read is retried on the next refresh.

### 🐛 Fixed

- **Firmware updates no longer report a false error while the router or extender installs.** A lost or late reply to the install command means the update has started; Home Assistant shows it as in progress until the device is back and reports success only when the installed version has changed, or a clear error if it returns with the old version or does not return within 15 minutes.
- **A failed firmware check no longer shows "up to date".** The update entity keeps the last known available version, or stays unknown until the first successful check, and the check is retried every 15 minutes until it succeeds.
- **"New device" fires once per device, as documented.** It fires the first time a client appears in the router's client list after Home Assistant starts or the integration reloads, including when per-client sensors are off and the client was first seen in the neighbour table; a client that leaves and comes back fires only "client connected".
- **A brief client-list error no longer marks clients as away or new.** When the router's client list does not answer, the integration keeps the last list instead of using the router's saved-hosts list, so trackers do not switch to away and "new device" does not fire for known clients.
- **Connection policy changes are confirmed even if the first re-read fails.** The confirming read is retried on the next refresh instead of being dropped.
- **An extender update is never started twice.** When the controller's reply to the extender update command is lost, the integration waits for the result instead of sending the command again directly to the extender.
- **Reconfigure and reauthentication refuse a different router.** If the new address answers with another router's MAC addresses, the flow stops with "Connect to the same Keenetic router configured in this entry" instead of attaching that router's controls and history to the existing entry.

### 🔒 Privacy

- **Sign-in requests no longer follow redirects.** The router and extender sign-in requests stop at a redirect and report a connection error, so the login and its challenge response are never sent to another address.
- **Diagnostics hide VPN and WireGuard profile names.** The profile label, copied from the router's interface description, is now redacted like the description itself.

## 1.21.0

### ⚠️ Breaking

- **The IPsec VICI OOM Total, DNS Proxy Status and DNS Proxy Failed Requests sensors are removed.** The integration no longer reads the router log for IPsec memory errors or polls DNS proxy statistics. Existing history stays in the recorder; delete the leftover entities from Settings → Entities, and update dashboards, automations or templates that use them.
- **Sensors that repeated other entities are removed:** Firmware Version on the router and each extender (shown by the Firmware Update entity), WAN IP (the active uplink's Public IP), the router and extender IP (the configured address and the extender's Connected attribute), each uplink's Enabled binary sensor (its Enabled switch), Disconnected Clients, Extender Count and Active Connections. Existing history stays; delete the leftover entities from Settings → Entities and update anything that uses them.
- **Install 1.20.0 first when upgrading from a release older than 1.11.0.** This release no longer converts mesh entity IDs created before 1.7.44 or removes the interface switches that 1.10.0 briefly added; a direct jump would leave duplicate mesh entities.

### 🔧 Changed

- **Policy changes and mesh firmware progress checks read only what changed.** Selecting a connection policy re-reads that assignment instead of every router section, and each progress check during an extender firmware install reads only the mesh status.
- **Routers without tracked clients stop polling connection policies.** No policy selector exists for them, so the integration skips 576 policy reads a day per router.
- **Setup guidance for KeeneticOS 5.1.9.** The SSL hint and the plaintext-HTTP Repair tell you to use the router's KeenDNS name for HTTPS, because the router presents its certificate only for that name; the KeenDNS web-app mode is labelled for KeeneticOS 5.1.8 and older.

### 🐛 Fixed

- **Mesh extenders and router client triggers work with per-client sensors off.** When no client is tracked and client sensors are off, the client list is still read every 3 minutes, so extenders are discovered and "client connected/disconnected" triggers fire.
- **Signing in right after setup or reauthentication no longer fails as rejected credentials.** The integration uses its own HTTP session that keeps no cookies, so a router session cookie from an earlier sign-in is never replayed into the next challenge.
- **KeeneticOS 5.1.9 no longer causes a false "Authentication expired" prompt.** When the router refuses the configured address because 5.1.9 closed API port 79 (port forwards and KeenDNS proxies to 127.0.0.1:79), Repairs and the setup form now explain how to reconfigure the entry to the router web address with challenge auth instead of asking for the password again.

## 1.20.0

### ⚠️ Breaking

- **Only Internet Downtime and provider Downtime keep long-term statistics.** CPU, memory, Wi-Fi temperatures, client RSSI and Link Speed, client and connection counts, traffic totals and rates, and failover counts keep current readings and normal recorder history without new statistics. VPN tunnel downtime also stops creating statistics. Existing statistics remain; normal history follows your recorder retention setting. Statistics cards for affected sensors stop receiving aggregates, and Home Assistant may show a Repairs notice about changed statistics metadata.

### 🐛 Fixed

- **Provider downtime pauses while WAN observations cannot be read.** Cached link and ping-check failures no longer add downtime during the router's temporary read-failure grace period.
- **Downtime and failover totals survive a restart during a router outage.** Native totals, including downtime below the five-minute publication step, are restored even when the last displayed state was unavailable.
- **Missing interface traffic samples are unavailable instead of showing an idle link.** A failed read for one interface no longer publishes unknown byte counters or false zero throughput while other interfaces remain readable.
- **Connected-client counts agree with presence tracking.** A live link counts as connected even when the router's activity flag is false; expired neighbours no longer inflate the count.
- **Router automation triggers are offered on the router device.** WAN, mesh and client devices no longer offer router events that could never match their device ID.
- **Invalid saved downtime and bandwidth limits are rejected.** Non-finite or negative values no longer prevent entity setup or publish invalid numbers; restored limits also respect the control's maximum.
- **A corrupt uptime cannot crash its timestamp sensor.** Values outside the representable calendar recover on the next valid reading.

## 1.19.0

### ✨ New

- **Downtime per provider.** Each WAN gets a Downtime sensor with long-term statistics: the time its link was lost or it had no internet (the router's ping check, where configured), so a statistics card compares providers by day, week, month or year. A WAN switched off on purpose is not counted; the sensor starts disabled for WireGuard and OpenVPN tunnels.

### ⚠️ Breaking

- **Uptime sensors show when the router, mesh node, WAN, PPPoE or WireGuard session started**, as a timestamp ("3 days ago"), and no longer keep long-term statistics. One row per reboot or reconnect; templates that read seconds need updating. WireGuard uptime is unavailable while the profile is down instead of 0.
- **WAN Downtime is renamed Internet Downtime and counts lost internet, not only a lost default route.** The entity ID is unchanged. Time when the router could not be read, and its first five minutes after a boot, are no longer counted.
- **Last Seen is a timestamp.** Dashboards show it as "2 hours ago" in your language and automations can compare it; templates that parsed the `03.10.2026 09:26:16` text need updating.
- **Five counters no longer keep long-term statistics:** Disconnected Clients, DNS Proxy Failed Requests, IPsec VICI OOM Total, LAN RX and LAN TX. WireGuard RX/TX of a profile that is also a WAN uplink drop theirs too; the WAN's RX/TX Bytes sensors keep the same counter. Home Assistant shows a one-time Repairs notice for each.

### 🔧 Changed

- **WAN outages and failovers show within a minute instead of two.** WAN Connected, link, public IP, ping check and the active WAN update on every poll, at no extra request to the router.
- **One request to the router per update instead of about twenty.** The combined request now goes to `/rci/`; the router rejected `/rci` with HTTP 405, so every update fell back to separate requests. Behind a KeenDNS address with authentication, this also stops a `Lockout … invalid address '127.0.0.1'` line in the router's log on every update.
- **Fewer recorder rows.**
  - Traffic and throughput of a WAN without link, an IPsec tunnel that is not established, or a WireGuard profile that is down are unavailable instead of 0.
  - Internet Downtime updates every five minutes during an outage instead of every poll.
  - WAN Connected `all_ping_check_profiles` no longer carries the per-poll success and fail counters.
  - IPsec VICI OOM Total is disabled by default on new installations.
  - Last Seen is set once when a client goes offline instead of following the router's counter; a phone in Wi-Fi power-save moved it every minute.
  - WAN Connected `fail_count` stops at the ping check's failure threshold during an outage instead of counting every check.
- **Fewer duplicate entities on new installations.** Provider, Role and Interface per WAN, the WAN Enabled binary sensor, PPPoE Uptime and the router-level WAN RX/TX start disabled; WAN Connected carries provider, role and interface as attributes, and the Enabled switch shows the same state.

### 🐛 Fixed

- **Wi-Fi, WAN and VPN switch changes survive a router reboot.** The router configuration is now saved after each toggle.
- **IPsec VICI OOM Total counts events on KeeneticOS 5.x** and on Home Assistant installations whose clock runs in UTC; it stayed at 0 or counted hours late.
- **A single failed read no longer shows IPsec tunnels as down or DNS Proxy Status as unknown.** The last state is kept; after three failed IPsec reads in a row the tunnel entities become unavailable. DNS Proxy Status reports down only after at least 20 unanswered queries.
- **Mesh nodes are no longer duplicated** under their MAC address when the controller briefly returns no members, and no longer show a blank available firmware for one poll.
- **Bandwidth Limit shows the router's own limit**, including one set or removed in the router's web interface.
- **Wi-Fi Session no longer creeps forward** by about 90 seconds every half hour.
- **Unknown instead of a fake 0** for router and mesh-node uptime and Active Connections when the router reports no value.
- **Connection Policy `is_registered` shows the router's registration flag**; it was always false.
- **Unavailable VPN switches left over for interfaces that are now WAN uplinks are removed.**
- **Removing the integration clears its "unsupported features" notice in Repairs.**

### 🔒 Privacy

- **Diagnostics no longer contain client MAC and IPv6 addresses, public tunnel endpoints, the KeenDNS name or interface descriptions.** Interface descriptions are free text that may hold a contract or phone number.

## 1.18.0

### ⚠️ Breaking

- The router-level WAN RX and WAN TX sensors keep their entities and
  history, but no longer write long-term statistics. Use each WAN's own
  RX Bytes and TX Bytes sensors for traffic statistics: they record the
  same counter for the actual uplink. The router-level pair always reads
  GigabitEthernet1, which on some routers is not the main WAN.

### 🐛 Fixed

- DNS Proxy Status no longer switches between ok and degraded on a healthy
  resolver. It now reports degraded only when one upstream answers fewer
  than half of at least 20 queries. Previously the router's normal racing
  between two upstreams left 10–15 % of queries unanswered, which was
  enough to trip the old threshold.
- DNS Proxy Status no longer reports down when a filtering upstream
  answered only blocked names (NXDOMAIN).
- After a router reboot, clients and mesh nodes now recover by themselves.
  Previously, endpoints that answered "not found" while the router was
  booting stayed switched off until the integration was reloaded. During
  that time every client showed as disconnected and the mesh node entities
  were unavailable.
- A mesh node that the router no longer reports can be deleted from
  Settings → Devices together with its entities. Previously the delete was
  refused while the device still had entities.

### ✨ Improvements

- Fewer recorder writes: router memory usage holds within 2 percentage
  points, and Active Connections ignores changes under 5 % of the current
  count (minimum 50).

## 1.17.0

### ⚠️ Breaking

- Extender Count keeps its entity and history but no longer creates future
  long-term statistics rows.

### 🔒 Security

- Direct mesh updates accept literal IP addresses only and do not send Basic
  credentials when a node omits the Keenetic authentication challenge.

### 🐛 Fixed

- Traffic counter resets now publish immediately even when the new value is
  smaller than the recorder deadband, preventing inflated usage totals.
- Mesh and interface telemetry becomes unavailable after three failed source
  refreshes instead of remaining stale indefinitely.
- Failed persistence of the router out-of-memory diagnostic is retried on the
  next refresh.
- Device grouping now uses the current Home Assistant device-registry APIs.

### ✨ Improvements

- Mesh memory changes below two percentage points are held at the source,
  reducing recorder writes from harmless one-point fluctuations.

## 1.16.0

### ✨ Improvements

- HACS now installs and updates this integration from the `keenetic_router_pro.zip`
  asset attached to each GitHub release instead of downloading the repository
  source. Existing installations update in place; no reconfiguration is needed.

## 1.15.0

### ✨ Improvements

- Traffic counters update on every 100 MB instead of every 250 MB. The wider
  step introduced in 1.14.0 cut history writes hardest, but on a quiet link it
  left whole hours without a single reading, which made hourly traffic graphs
  lump one hour's usage into the next. The finer step keeps at least one
  reading per hour while still writing roughly half as much history as before
  1.14.0.

## 1.14.0

### 🐛 Fixed

- The active-connections sensor wrote history rows that carried nothing. Its
  `free` and `used_percent` attributes were read from the router's raw counters
  instead of the value the sensor actually published, so once 1.12.0 started
  holding the state steady the attributes kept moving underneath it and Home
  Assistant recorded a row anyway.

### ✨ Improvements

- All traffic counters are now damped, not just some. 1.12.0 covered the
  interface and per-WAN counters; the site-to-site tunnel, WireGuard, Wi-Fi and
  per-client counters were left writing a row on every poll. They now share one
  step, expressed once and converted into each sensor's unit.
- The step itself is wider — 250 MB on counters that read in the tens of
  gigabytes, and throughput now has to move 10 % (at least 500 kbit/s). The
  earlier values were narrow enough that a busy link crossed them on nearly
  every poll, which is why the first attempt did not reduce anything. Across a
  three-router setup this takes the counters from 8 400 history rows a day to
  around 800; long-term statistics and graphs are unaffected.
- The connection-count gauge holds until it moves by 50 connections, matching
  how far it actually swings between polls.

## 1.13.0

### ✨ Improvements

- Data now refreshes on fixed, predictable intervals. The integration used to
  slow itself down on a router it judged idle, stretching the poll from 30 to
  120 seconds — and because every refresh tier is counted in polls, that stretch
  multiplied through all of them: Wi-Fi, VPN tunnels, WAN throughput and the
  CPU / memory / connection gauges ended up refreshing once every six minutes,
  mesh and IPsec once every twelve, firmware and DNS state once an hour. The
  slowdown also misfired, treating a router carrying traffic non-stop as idle.
  It has been removed. Polling is now a flat 60 seconds, which puts the medium
  tier at 2 minutes, the slow tier at 3 and the very slow tier at 15 —
  regardless of how quiet the router is.
- The firmware update check still runs once a day, and the backoff that slows
  polling of a router that is actually down is unchanged.

## 1.12.0

### ✨ Improvements

- Traffic and connection sensors now record far less history for the same
  picture. The interface byte counters moved from a 10 MB step to a 54 MB one,
  the per-WAN raw byte counters gained a 50 MB step, throughput needs to move
  5 % (at least 100 kbit/s) before it updates, and the active-connections gauge
  holds until it shifts by 25 connections. Measured on a three-router setup
  this cuts the integration's database writes by roughly half; long-term
  statistics, energy-style totals and graphs are unaffected, and a counter
  reset after a router reboot still registers immediately.

## 1.11.0

### ✨ Improvements

- The integration now picks the login method the router actually offers. If the
  configured method is rejected it tries the other one and keeps using it for
  the session, so the Challenge Auth switch no longer has to be set correctly
  by hand. This keeps existing setups working on KeeneticOS 5.2, which changed
  the authentication used by the router's web interface: the router's own
  address now refuses Basic authentication and requires challenge auth, while
  a KeenDNS `rci.` address still accepts only Basic.

### 🐛 Fixed

- Mesh and extender entities no longer write a history row on every poll. The
  filter that is supposed to ignore the node's constantly-moving memory and
  CPU figures was checking for field names the router never sends, so nothing
  was ever filtered and every mesh sensor recorded a row per poll for the life
  of the node.
- A brief failure to read the router's client table no longer produces false
  "client connected" / "client disconnected" events. The integration was
  comparing last poll's client list against this poll's ARP data and reporting
  the difference as real comings and goings — an automation could fire an
  "everyone left" notification over a single dropped request. Client entities
  and the device trackers already ignored such a poll; the events now do too.
- If the router accepts the login request and then stops responding midway
  through it, Home Assistant now retries the setup instead of failing the
  integration with an unhandled error. Affects routers using Challenge Auth.
- The Wi-Fi network transmit-power attribute now shows a real `0` (minimum or
  automatic power) instead of blank.

## 1.10.1

### 🔒 Security

- Diagnostics downloads no longer contain client MAC addresses. The file
  already redacted the list of newly-seen clients, but the online, connected
  and disconnected client lists were written out in full — and a diagnostics
  file is exactly what you are asked to attach to a bug report.

### 🐛 Fixed

- Site-to-site IPsec tunnel throughput sensors now hold their reading until it
  actually moves, the same way the WAN throughput sensors have since 1.10.0.
  They were writing a history row on every poll for the life of the tunnel. A
  side effect is that tunnel keepalive traffic now reads a steady 0 instead of
  a few dozen bit/s.
- Saving the options no longer reloads the integration twice, which briefly
  made every entity unavailable a second time for no reason.
- The IPsec out-of-memory counter could restart from zero and overwrite its
  stored total if Home Assistant hit a storage read error while starting up.

## 1.10.0

### ⚠️ Breaking

- If you have set **Client sensors** to *Off* **and** track no clients, the
  integration now stops requesting the router's client list entirely. This
  removes the connected/disconnected/router-client count sensors for that
  configuration, because the data behind them is no longer fetched. Any other
  configuration is unaffected. If you want those counters back, set **Client
  sensors** to *Basic*.

### ✨ Added

- **Device triggers.** The client-connected, client-disconnected and WAN
  failover events now appear in the automation editor under the router device,
  so you can build automations on them without hand-writing YAML.
- **WAN Failover Count** and **WAN Downtime** sensors. Both feed long-term
  statistics, so you can finally answer "how bad was my connection this month?"
  with a number. Downtime only accrues while every WAN is down, so on a healthy
  router these cost nothing.
- Diagnostics downloads now include a health block: poll state, refresh count
  and which API capabilities this router turned out to support. That makes a
  bug report self-contained without any extra requests to the router.

### 🔧 Changed

- **Adaptive poll interval.** When nothing on the router has changed and no WAN
  is carrying traffic, polling stretches from 30 s up to a maximum of 2 minutes.
  Any change at all — a client appearing, a link dropping, traffic resuming —
  snaps it straight back to 30 s, so nothing is reported late.
- WAN throughput now holds its reading until it moves by 2 % instead of 10
  kbit/s. On a fast link the old step still wrote a history row every poll; the
  new band is finer than any graph can draw.

### 🐛 Fixed

- The WAN connection sensors published a ping-check failure counter that
  flickered between 0 and 1 on a perfectly healthy link, because a single lost
  ping bumps it and the next success clears it. It was responsible for the
  large majority of the history rows those sensors wrote. The counter now
  appears only while the check is actually failing, which is when it means
  something.
- CPU load flipped between 0 % and 1 % on an idle router, writing a history row
  every time. It now holds its reading until the load actually moves.
- Removing a device from the tracked-client list now removes its sensors, which
  previously stayed behind permanently as unavailable entities.
- Devices left behind with no entities at all are cleaned up on startup, and any
  that remain can now be deleted from the UI. These accumulate when a phone
  rotates its MAC address, or from older versions that named mesh and client
  devices differently.
- The DNS proxy failed-request counter could stop updating if the router ever
  reported an out-of-range value.

## 1.9.1

### 🐛 Fixed

- The Wi-Fi radio temperature sensors alternated between two readings 2 °C
  apart on every poll, writing about a thousand history rows a day each while
  the radio's temperature had not meaningfully changed. They now hold their
  reading until it moves by 3 °C. Trends and alerts are unaffected; a radio
  thermometer is an indicator, not an instrument.
- **Last Seen** wobbled by one second between polls, because it is computed
  from "now minus elapsed" and the router's counter and Home Assistant's clock
  round differently. It now holds the same instant unless the sighting really
  moved, instead of recording a row every poll for a client last seen hours ago.

## 1.9.0

### ⚠️ Breaking

- **Wi-Fi Session** now reports *when* the session started instead of how many
  seconds it has lasted. The old state was a clock: it advanced by the poll
  interval forever, so Home Assistant stored a history row for every connected
  client on every refresh — around 2,880 rows a day, per client. The start time
  is the same information in Home Assistant's native form, it stays constant
  for the whole session, and the dashboard still shows "3 hours ago".
  In templates, replace `states('sensor.…_wi_fi_session')` with
  `as_timestamp(now()) - as_timestamp(states('sensor.…_wi_fi_session'))` to get
  the duration back in seconds. Because the old sensor was numeric and had
  long-term statistics behind it, the new one is a separate entity: the old
  `..._wi_fi_session` entity is removed automatically on upgrade and a fresh one
  appears. Its history does not carry over.
- Interface RX/TX sensors no longer publish the `rxpackets` / `txpackets` or
  `rxdropped` / `txdropped` attributes. All four advance on every poll — even a
  perfectly healthy WAN drops broadcast traffic continuously — which forced a
  history row even when the sensor's own value had not moved.
  `rxerrors`/`txerrors` remain: they sit at 0 until something is actually
  wrong, so a change there is worth recording.
- WAN RX/TX Throughput is rounded to the nearest 10 kbit/s. An idle link still
  carries a few hundred bytes per second of ARP and keepalive traffic, which
  jittered on every poll; it now reads a flat 0. Real traffic is unaffected at
  any resolution a dashboard can show.
- Wi-Fi **Link Speed** is rounded to the nearest 6 Mbit/s, roughly one rate step.
  The negotiated rate renegotiates constantly and was recording a row each time.

### ✨ Added

- **Bandwidth Limit** — a per-client control that writes the router's traffic
  shaper (`ip traffic-shape host`). Set it to 0 to remove the cap. Disabled by
  default; enable it on the client's device page.
- **Events** for automations to trigger on directly, instead of watching entity
  state: `keenetic_router_pro_client_connected`,
  `keenetic_router_pro_client_disconnected` and
  `keenetic_router_pro_wan_failover`. Each client event carries the MAC, name,
  IP, interface and SSID; the failover event carries the old and new WAN.
- **Per-client sensors** option (Settings → Devices & services → Configure):
  `full` (unchanged, the default), `basic` (IP, session, last seen, connection
  type) or `off`. On a large network this family is most of the entity count.
  Entities the new choice no longer creates are removed rather than left behind
  as unavailable.
- A repair notice listing the feature groups your router turned out not to
  support, so missing entities are no longer indistinguishable from a fault.

### 🔧 Changed

- New installations no longer create these entities enabled by default: per-client
  RX, TX and Link Speed, and the per-interface RX/TX pair for each discovered
  interface. They are still there — enable the ones you want from the device
  page. Existing installations are unaffected; whatever you have enabled stays
  enabled.

## 1.8.0

### ⚠️ Breaking

- Several entity attributes that changed on every poll have been removed. Each
  one either duplicated a sensor you already have or was diagnostic noise, and
  because Home Assistant only skips a database write when the state *and* all
  attributes are unchanged, they were forcing a history row for every entity on
  every refresh — even for a WAN that had been up, untouched, for ten days.
  If you use one of these in a template or dashboard, switch to the entity
  named beside it:
  - WAN "Connected": `success_count` (removed), `last_check` (removed, it was
    never populated), and `check_targets` → `check_hosts`, which now lists only
    the host names you configured instead of the addresses the router
    re-resolves every poll.
  - WAN RX/TX Throughput: `rxbytes`, `txbytes` → the RX/TX Bytes sensors;
    `rxspeed`, `txspeed` (the sensor's own value) and `stats_timestamp` removed.
  - Mesh node "Connected": `uptime`, `cpuload`, `memory`, `associations` → the
    node's own Uptime, CPU Load, Memory and Clients sensors.
  - IPsec tunnel "Connected": `rx_bytes`, `tx_bytes` → the tunnel's RX/TX Bytes
    sensors.
  - DNS Proxy Status: `requests_sent`, `active_dns_server_count`, `proxies`
    removed; `failed_requests` → the Failed Requests sensor.
  - Mesh System State: the per-node `nodes` list removed; the node counts,
    health percentage and state remain.
- CPU load, memory usage and active connections now refresh every 90 seconds
  instead of every 30. Memory usage is reported as a whole percent, on the
  router and on mesh nodes, instead of jittering by a tenth of a percent
  between polls.

### Fixed

- The router no longer asks Keenetic's update service for a new firmware
  version every 15 minutes. It checks once a day, and immediately after you
  install an update. This also fixes the firmware channel and available-version
  attributes flickering between a real value and blank, which happened because
  back-to-back calls to that endpoint return different answers.
- On routers without log access, the IPsec diagnostics lookup is now remembered
  as unavailable after the first refusal instead of being retried on every slow
  poll.

## 1.7.77

### Fixed

- Tracked-client sensors no longer rewrite their state on every 30-second poll
  for clients the router also sees in its ARP/neighbour table — the intended
  filtering of those constantly-changing discovery counters was not actually
  applied, so the history database was being filled with duplicate readings.
- Starting a firmware update now reports a real router error instead of quietly
  moving on to the legacy update method when the response text merely happens
  to contain "404", and still falls back correctly when the router genuinely
  lacks the newer update endpoint.
- A plain IPv6 address (for example `2001:db8::1`) is now accepted as the router
  host during setup instead of being rejected with a misleading "port must be
  between 1 and 65535" error.

## 1.7.76

### Fixed

- Tracked-client entities now go unavailable while the router connection is
  down or while their last client list is being reused after a failed poll,
  instead of continuing to show the last reading as if it were current.
- Switching Wi-Fi networks, WAN and VPN interfaces, or site-to-site IPsec
  tunnels on or off now shows the new position immediately: the refresh that
  follows the command re-reads the router state those switches display
  instead of reusing the cached copy for up to three minutes.

## 1.7.75

### Fixed

- Changing connection policies twice in quick succession no longer loses
  the second change's fast confirmation — it is now confirmed on the very
  next poll instead of waiting for the slow refresh tier (~3 min).
- Tracked-client entities no longer rewrite their state on every 30-second
  poll for devices known to the router's ARP/ND table: the volatile
  neighbour bookkeeping fields are now excluded from change detection,
  restoring the intended reduction of Home Assistant database writes.
- A glitched Wi-Fi radio temperature reading (outside −40…150 °C) is now
  discarded instead of being recorded, protecting the sensor's long-term
  statistics from one-off outliers.
- Opening the integration's options right after the router rejected the
  saved credentials no longer crashes the dialog — it opens with the
  previously tracked client list instead.
- Rare aborts during re-authentication or reconfiguration (e.g. the entry
  was removed in another tab) now show a readable message instead of a raw
  "unknown" key.

## 1.7.74

### Fixed

- A temporary router error (e.g. a 5xx while the router is busy) whose
  message happened to contain "not found" no longer permanently disables
  optional features (mesh nodes, ping check, DNS proxy, NDNS, IPsec
  status, request batching) until the next firmware update — only a real
  HTTP 404 marks an endpoint as unsupported now.
- A corrupted or absurdly large router byte counter is now discarded
  instead of being recorded, protecting long-term traffic statistics for
  every data-usage sensor.
- The "new device connected" event no longer fires a duplicate for the
  same device when the router becomes unreachable right after the device
  joined.
- Changing a policy in the connection-policy select right before a failed
  poll no longer loses the fast confirmation — it retries on the next
  poll instead of waiting for the slow refresh tier (~3 min).
- Reconfiguring a router from KeenDNS mode back to direct LAN access no
  longer pre-fills the KeenDNS port 443/SSL values into the form, which
  made an unchanged submit fail with "cannot connect".
- Diagnostics downloads now show the integration's own domain field
  instead of redacting it (router network domain names remain redacted).

## 1.7.73

### Security

- The "Use SSL" toggle in the setup and reconfigure dialogs now explains
  that disabling it sends credentials over plaintext HTTP, so the choice
  is informed at setup time (previously only a repair issue warned about
  it after the fact).

## 1.7.72

### Improvements

- Router capability probes (composite batching, hotspot paths, optional
  IPsec/DNS/NDNS endpoints) are re-tested automatically after a firmware
  update instead of staying disabled until Home Assistant restarts.
- Polling slows to 60s/120s while the router is confirmed unreachable and
  returns to the normal 30s interval on the first successful update.
- Entity actions that write to the router (switches, selects, buttons,
  firmware update) are now serialized to reduce load on the router CPU.
- Improved internal code structure and test coverage; no user-visible
  behavior changed.

## 1.7.71

### Improvements

- Per-interface traffic statistics are fetched in a single composite RCI
  request when the router supports it, instead of one request per interface.
- The client list is served from the per-tick composite prefetch, removing
  one HTTP request per update cycle.

### Bug fixes

- The automatic retry after an expired auth session now gets its own timeout
  window; a slow first response no longer makes the retry fail.

## 1.7.70

### Improvements

- Improved internal code-quality checks; no user-visible behavior changed.

## 1.7.69

### Bug fixes

- The "Keenetic Release Notes" link on firmware update entities pointed at the retired help.keenetic.com portal, which now redirects every article to the generic support homepage. The link now resolves to the exact per-model changelog on the current support site (e.g. `support.keenetic.ua/titan/kn-1812/en/…-latest-main-release.html`), matching the link in the router's own web UI. Works for the main router and mesh nodes, follows the firmware channel (main/preview/LTS), prefers the router's regional support site, and falls back to the support homepage if the model page can't be resolved.

## 1.7.68

### Improvements

- Raised the per-request HTTP timeout from 15s to 25s. On routers with a large ACL/client list, the `interfaces` call could occasionally exceed 15s even though the router was healthy, producing "Transient critical router fetch failure" log warnings that then self-resolved. The longer timeout still leaves headroom before the next 30s poll.

## 1.7.67

### Improvements

- Improved internal code-quality checks; no user-visible behavior changed.

## 1.7.66

### 🐛 Fixed

- Changing a client's Connection Policy no longer snaps back to the previous value in the UI. The dropdown now updates immediately after the router accepts the change, and the confirming re-read happens on the next poll instead of waiting up to ~3 minutes for the slow refresh tier.
- A policy change is no longer missed by the change-detection filter when nothing else about the client changed.
- A transient failure while reading host policies keeps the last known values instead of briefly showing "Default" for every client.

## 1.7.65

### Improvements

- CI supply-chain hardening: all GitHub Actions pinned to full commit SHAs, checkout steps no longer persist the repo token on the runner, Dependabot keeps action pins updated (with a 7-day release cooldown), and new CodeQL + zizmor scans report to the Security tab. No functional changes to the integration.

## 1.7.64

### 🐛 Fixed

- Fixed a crash that occurred when the router was temporarily unreachable via KeenDNS (SSL certificate error). WiFi temperature sensors would throw `AttributeError: 'list' object has no attribute 'items'` because the interfaces fallback value was incorrectly converted to a list of key names instead of preserving the previous data dict.

## 1.7.63

### Improvements

- Reduced router polling from 10s to 30s to cut Home Assistant database write load.

## 1.7.62

### 🐛 Fixed

- A single dropped router request (such as a brief `system info` timeout) no
  longer marks every Keenetic entity unavailable for that update. The last
  known values are kept for a few cycles; a genuine, sustained outage still
  shows the integration as unavailable.

## 1.7.61

Fourth deep-audit round: privacy in diagnostics, steadier counters, and
sign-in/data hardening.

### 🔒 Privacy

- Downloaded diagnostics no longer expose new-client MAC addresses, mesh-node
  MAC identifiers, or WAN/VPN addresses, peer endpoints, and KeenDNS/domain
  names. These now join the existing redaction of credentials, IPs, and SSIDs.

### 🐛 Fixed

- **Multi-peer WireGuard interfaces report total traffic** even when the router
  sends per-peer byte counters as text.
- **A backup/VPN uplink whose role is reported as a list is recognised**
  correctly, so the active connection is no longer shown as down.
- A WAN "global" flag sent as text ("false"/"no") is no longer read as true.
- Malformed or absurdly large router values (uptime, CPU/memory, signal,
  byte counters, mesh client counts) can no longer disrupt a sensor update,
  fabricate a false counter reset in long-term statistics, or publish a
  negative client count.
- **Sign-in to challenge-auth routers that accept the request but stall
  mid-reply** now surfaces as a retryable connection error instead of failing
  setup with an unclassified error.
- The device tracker refreshes its presence-source and link attributes when the
  router changes how it proves a device is home.

## 1.7.60

### 🐛 Fixed

- **Per-WAN "Uptime" sensors now keep counting instead of freezing.** A WAN
  uplink's uptime was being captured only when the link last went up/down and
  then held at that value for hours — so a connection that had been up all day
  could still read a few seconds, or simply stop updating. Uptime (and the
  WAN's IP) now refresh on every poll while the link is stable.

## 1.7.59

### 🐛 Fixed

- **A WAN whose cable is up but has no internet (provider-side outage) now
  shows as "not connected" instead of going unavailable.** Previously, when the
  link was up but the ISP handed out no address, the per-WAN "Connected" sensor
  went unavailable, so dashboards and other displays rendered the uplink as if
  it were disabled — hiding a real outage. It now reports off (no internet),
  matching the router's red "NO INTERNET ACCESS" badge, while the "Enabled"
  sensor still shows the interface is on.

## 1.7.58

### 🐛 Fixed

- **Per-client "Wi-Fi Session" sensors no longer spam the log with "state is
  not strictly increasing" warnings.** Session length is now reported as an
  instantaneous gauge, which also stops nonsense monotonic totals in long-term
  statistics. Router/PPPoE/WireGuard/mesh uptimes are unchanged.

### 🔧 Internal

- Updated a device-tracker import ahead of a Home Assistant 2027.6 removal; no
  behaviour change.

## 1.7.57

Third deep-audit round: outage behaviour, sign-in robustness and data
integrity.

### 🐛 Fixed

- **A rebooting router can no longer flip the whole dashboard to
  empty/zero values.** A reply that came back technically successful but
  with an empty or garbled core payload used to publish a "ghost" update
  (every WAN/Wi-Fi/port entity empty-but-available); it now counts as a
  failed poll, and a momentary glitch in one data family (Wi-Fi, WireGuard,
  VPN, ports, traffic) keeps the previous snapshot instead of knocking
  those entities out for a tick.
- **Adding an already-configured router now says so** instead of failing
  with "Unexpected error".
- **The options dialog opens even for a damaged or legacy entry** that is
  missing a stored connection field, falling back to the saved client list.
- **Sign-in to the router can no longer stall indefinitely** when the
  router accepts the connection but freezes mid-response.
- **Router identity is validated** before it is derived from an interface
  MAC, so placeholder values like "unknown" or a malformed zero MAC can't
  create unstable duplicate entries.
- **Multi-peer WireGuard interfaces now report total traffic** across all
  peers instead of the first peer only.
- **A backup WAN reported with a text "no" default-gateway flag** is no
  longer mistaken for the default connection.
- **A brief IPsec status glitch no longer drops tunnel entities** for one
  update cycle.
- A firmware update "available" indicator now respects the router's
  explicit "no update available" verdict, matching the Update entity.
- Several malformed-payload crashes were hardened: a non-text device
  vendor record or mesh-node address, a list-shaped client interface
  field, numeric mesh port labels, out-of-range CPU percentages, and
  oversized counters can no longer break sensors or fabricate spikes.
- New Wi-Fi networks created on the router now appear in Home Assistant
  without a reload, like WAN and VPN switches already did.

### 🔒 Privacy

- Connection error messages no longer embed the router address from
  low-level network errors.

## 1.7.56

Second deep-audit round: steadier counters, sign-in resilience, less personal
data in logs and diagnostics.

### 🐛 Fixed

- **Sign-in now works on routers that send several cookies** (e.g. a CSRF
  cookie before the session cookie) — previously only the first cookie was
  kept and authentication could loop endlessly. A sign-in that returns no
  session cookie at all is now treated as a connection problem instead of
  silently looping.
- **A garbled traffic counter can no longer fabricate a huge throughput
  spike** after the next good reading — malformed samples are skipped instead
  of being read as zero.
- **Ping-check based internet status now works with a single ping-check
  profile** (the most common setup) — it was silently dropped on firmwares
  that report one profile instead of a list.
- **WAN addresses nested as objects are recognised**, so a connected WAN is no
  longer shown as disconnected on that firmware shape; unassigned IPv6
  placeholder addresses no longer count as "online".
- **Rejected router commands are detected more reliably** ("No such command",
  "Bad parameter", "Already exists" now count as errors instead of silent
  success).
- A mesh node or update server that accepts a connection but then stalls can
  no longer hang a firmware update indefinitely.
- The OOM-events counter ignores future-dated log lines after a clock
  correction, and its "recent events" diagnostic now shows the newest lines
  instead of the oldest.
- A device connected through a mesh node is no longer occasionally shown
  offline while roaming (duplicate records now prefer the online one).
- A mesh port that disappears from the node now shows **unavailable** instead
  of a phantom "not_found" state; per-WAN session uptime now records
  long-term statistics like the other uptime sensors.
- Boolean garbage from the firmware can no longer appear as tiny CPU /
  memory / temperature readings, and an absurdly large "last seen" value can
  no longer crash the client sensors.
- Selecting a connection policy that has just disappeared from the router now
  shows an error instead of silently reverting the dropdown.

### 🔒 Privacy

- Device and mesh-node hostnames are now redacted from the downloadable
  diagnostics file, the new-device log line, and firmware-update error
  messages shown in the interface.

## 1.7.55

Deep reliability and privacy audit.

### 🐛 Fixed

- Transient client and traffic fetch failures no longer publish false away
  states, zero WAN counters, or recovery throughput spikes.
- Router-rejected control commands and firmware update starts now surface as
  errors instead of false success.
- WireGuard traffic and uptime sensors and newly appearing main-router ports
  now appear dynamically; removed profiles and ports become unavailable.
- Client policy choices refresh from the router and survive transient failures.
- Temporary composite-RCI failures no longer disable efficient batching for
  the rest of the session.
- Connection targets containing embedded URL credentials are rejected.

### 🔒 Privacy

- Diagnostics and router/mesh update logs no longer expose router hosts, node
  names, IPs, or CIDs/MACs.

### 🧹 Maintenance

- Cleared the integration and test static-analysis errors and expanded
  regression coverage.

## 1.7.54

Reliability round: no more false re-authentication prompts, steadier mesh and
client entities.

### 🐛 Fixed

- **An offline or rebooting router no longer asks you to re-enter the
  password.** Connection timeouts, refused connections and router-side errors
  during sign-in were treated as rejected credentials, so every outage could
  pop a "re-authenticate" notice that vanished once the router came back.
  The notice now appears only when the router actually rejects the
  username/password; an unreachable router just shows its entities as
  unavailable until it returns.
- **Mesh devices no longer duplicate after a momentary hiccup.** A brief
  timeout while reading the Wi-Fi System member list could re-key every mesh
  node for one update and leave ghost/duplicate extender devices behind. A
  failed read now keeps the previous mesh snapshot instead.
- **A device that was merely seen in the ARP table no longer fires a "new
  device connected" event**, so new-device notifications stop false-alarming
  on hosts that were pinged once or linger in the neighbour cache.
- **The per-client "Wi-Fi Session" and "Last Seen" sensors no longer freeze**
  for a connected client that is idle (no traffic between polls).
- **A mesh-node firmware update no longer gets stuck after a momentary node
  error.** A transient error page during node sign-in used to lock in an
  unusable login method until Home Assistant restarted.
- **The OOM-events counter is more exact** around log rollover edges (events
  in the same second can no longer be counted twice, and a Feb 29 log line is
  no longer dropped).
- **DNS proxy health sensors now work on firmware that reports a single
  proxy** instead of staying unavailable.
- Mesh client counts now read correctly on firmware that lists the associated
  stations instead of reporting a count.
- The mesh node **Reboot** button no longer repeats the node name twice in
  its friendly name.
- Malformed boolean values from the router can no longer appear as tiny
  traffic/throughput readings; they show as unavailable instead.

### 🔒 Privacy

- Tracked-client device names (e.g. personal phone names) are now redacted
  from the downloadable diagnostics file, matching the existing MAC/IP
  redaction.

## 1.7.53

No user-visible behavior changed.

### 🧹 Maintenance
- Validation workflows now run only when code is pushed (or on demand), instead of also on a weekly schedule.

## 1.7.52

Internal code cleanup. No user-visible behavior changed.

### 🧹 Maintenance

- Consolidated shared entity logic and removed dead code to keep the
  integration easier to maintain. No change to entities, states, or behavior.

## 1.7.51

Keeps a turned-off site-to-site IPsec tunnel visible and controllable.

### 🐛 Fixed

- A site-to-site IPsec tunnel that is switched **off** (or that has dropped and
  isn't currently negotiating) is now shown as **off** with its **Enabled**
  switch and status sensors still **available** — instead of disappearing into
  an **unavailable** state. Previously a disabled tunnel vanished from the
  router's live status view, so its switch went unavailable and could not be
  toggled back on from Home Assistant, and any automation that re-enables the
  tunnel by checking the switch state was stranded. You can now reliably turn a
  site-to-site tunnel back on from its switch, and recovery automations can tell
  "intentionally off" apart from "down".

## 1.7.50

Reliability and accuracy improvements for sensors, statistics and setup flows.

### 🐛 Fixed

- A WAN that is up but has no real address yet (e.g. `0.0.0.0` while waiting
  for a DHCP/PPP lease) is no longer reported as **Connected**, so outage and
  failover automations are no longer fired by a false "online" state.
- Wi-Fi and LAN/WAN traffic byte counters now report **unavailable** instead
  of dropping to `0` during a brief stats gap — this stops false counter
  "resets" from inflating long-term statistics.
- Uptime, memory, Wi-Fi temperature and traffic sensors now ignore malformed
  router values (negative, NaN or infinity) instead of publishing them.
- Reconfiguring with an invalid host or port now shows a form error instead of
  failing the dialog.
- Opening the options dialog while the integration is offline or its
  credentials were rejected now still lets you manage tracked clients.
- Setting up an entry with missing or corrupt connection data now retries
  cleanly instead of failing with an unexpected error.
- A router or mesh-node firmware update no longer stops early when the router
  returns an unexpected version payload.
- Routers reached over an IPv6 address now build valid device links and
  firmware-update URLs.
- When two router connection policies share the same name, the client
  **Connection Policy** selector now lists them distinctly so the right one is
  applied.

### 🔧 Changed

- Connected / Router / Disconnected client counts, the per-node mesh client
  count, and WireGuard RX/TX traffic now use the correct statistics type.
  **Long-term statistics for these specific sensors restart once after this
  update**; their current values and history graphs are unaffected.
- A mesh-node firmware update now polls the router more gently while the node
  reboots.

### 🔒 Privacy

- Client hostnames are now redacted from the downloadable diagnostics file.

## 1.7.49

Maintenance release focused on public HACS release quality and safer failure boundaries.

- Tightened config-flow and update fallback handling so credential failures, required setup failures, and firmware command rejections stay visible while optional firmware endpoints still degrade safely.
- Added release contract checks for HACS metadata, version consistency, required public docs, and Home Assistant translation wording.
- Polished setup/reconfigure wording and README guidance for local polling, optional KeenDNS protected mode, diagnostics redaction, plaintext HTTP warnings, and unsupported firmware-feature fallbacks.

## 1.7.48

### 🔧 Maintenance

- Reduced runtime router load by making coordinator refresh tiers explicit. Fast ticks now keep critical live data fresh while reusing slower diagnostic and interface-detail snapshots between their scheduled refreshes.

## 1.7.47

### 🔧 Maintenance

- Refactored internal coordinator, platform setup, and parser structure to make the integration easier to maintain and safer to extend. No entity IDs, configuration data, or user-facing behavior changed.

## 1.7.46

### 🐛 Bug fixes
- **DNS Proxy Status** no longer sticks at `degraded` on healthy
  routers. A handful of timeouts from DoH probes against unused
  upstreams are now treated as normal noise; the sensor only flags
  `degraded` when the failure rate is meaningfully high.
- **DNS Proxy Failed Requests** now produces a clean per-hour rate
  graph in HA Statistics instead of a sawtooth — useful for
  spotting actual DNS health regressions over time.
- **Mesh client counts** no longer flicker to zero on a transient
  router hiccup. The previous client snapshot is kept until the
  next successful poll.
- **New device** events no longer fire repeatedly for the same
  client when the router uses different MAC formatting between
  payloads.
- **IPsec site-to-site** stays connected during normal IKE
  re-keying instead of briefly flipping to disconnected.
- Reload and shutdown of the integration are now clean — no more
  spurious "fetch failed" warnings during normal HA restarts.

### ✨ Improvements
- **Site-to-site IPsec** data now updates every minute (matching
  WAN/traffic stats) instead of every 10 minutes, so `Connected`,
  `Tunnel state`, `IKE state`, and RX/TX sensors react much faster
  to real changes. The underlying router-side memory issue that
  forced the 10-minute throttle in 1.7.45 has been worked around
  by switching to a different router endpoint.
- New **IPsec VICI OOM Total** sensor: a single cumulative counter
  that survives HA restarts, so HA Statistics gives you a real
  "events per hour / per day" graph instead of a snapshot of the
  log window.
- Each integration refresh now uses fewer HTTP round-trips to the
  router on supported firmware (KeeneticOS 5.x), reducing router
  CPU load and giving slightly snappier sensor updates. Older
  firmwares automatically fall back to the previous behavior.

### 🧹 Cleanup (only affects diagnostic sensors)
- The `IPsec VICI Status` and `IPsec VICI Out Of Memory` sensors
  have been removed — replaced by the single cumulative counter
  above.
- All other IPsec entities keep their unique IDs and history.

### 🔧 Maintenance
- Internal cleanup, reliability fixes, and expanded test coverage
  across the coordinator, IPsec parsing, and client tracking.

## 1.7.45

### 🐛 Bug fixes
- Site-to-site IPsec (`crypto map`) polling cadence increased from 5 min to
  10 min. On some KeeneticOS firmwares (observed on 5.00.C.10), each
  `show/crypto/map` request triggers an `IpSec::Vici::Stats: out of memory`
  event inside the router's `ndm` process. Polling the endpoint less often
  reduces those events proportionally without affecting WAN, interface, or
  traffic statistics polling (still 10 s). The `Connected` / `Tunnel state`
  / `IKE state` / RX·TX sensors now update every 10 min instead of every
  5 min; for faster site-to-site state detection, use a ground-truth health
  check (e.g. an HA `ping` binary_sensor through the tunnel).

## 1.7.44 – 1.7.34

- Maintenance cleanup only. No user-visible behavior changed.

## 1.7.33

### Security

- Diagnostics and warning logs now redact additional mesh identifiers that can expose MAC addresses.

## 1.7.32

### Bug fixes

- WAN, mesh-node, and IPsec value sensors now continue updating correctly between state changes.
- Wi-Fi switch and Wi-Fi temperature entities now report unavailable correctly when the router cannot be refreshed.
- Tracked client device trackers no longer write duplicate state updates on each refresh.

### Security

- Diagnostics and debug logs no longer expose MAC addresses through indexed diagnostic data or full MAC lists.
- NDNS debug logging now records only payload shape instead of dumping the full router response.

## 1.7.31

- Maintenance cleanup only. No user-visible behavior changed.

## 1.7.30

### Improvements

- WAN, mesh-node, IPsec, and client entities now reduce unnecessary Home Assistant state writes while still updating immediately on meaningful state changes.
- Mesh client association counts are calculated once per refresh, reducing repeated work on mesh installations.

### Reliability

- Router data fetches now avoid silently swallowing unexpected errors in several optional data paths.

## 1.7.29

### Improvements

- WAN and mesh-node sensors now use faster lookups during refreshes, reducing per-tick work on routers with several WAN interfaces or mesh nodes.

## 1.7.28

### Bug fixes

- WAN sensors no longer fail when the router returns an unexpected interface summary payload.
- Mesh nodes on older firmware are no longer reported as connected when they are offline.
- DNS-over-HTTPS URI redaction now tolerates malformed port values.

## 1.7.27

### Bug fixes

- Port information is no longer dropped when the router returns a non-empty port list.
- Controller firmware updates now handle empty success responses from the router.
- Mesh node firmware updates now stop cleanly when staging fails and can fall back from controller-driven updates to direct-node updates when needed.
- Per-host policy lookups now match MAC addresses consistently across casing and formatting differences.
- Optional router data parsers now tolerate one malformed row without dropping the rest of that sensor group.
- Mesh nodes on older firmware that omit internet availability now use a safer connection fallback.

### Security

- DNS-over-HTTPS upstream URIs are redacted in Home Assistant state and diagnostics so embedded IDs or credentials are not exposed.

## 1.7.26 – 1.7.23

- Maintenance cleanup only. No user-visible behavior changed.

## 1.7.22

### Bug fixes

- Coordinator setup no longer fails after upgrading from earlier 1.7.x builds.

## 1.7.21

- Maintenance cleanup only. No user-visible behavior changed.

## 1.7.20 - Quiet polling and sensor accuracy

### Bug fixes

- **Stopped flooding the router log with errors for unsupported features.**
  Diagnostics for IPsec site-to-site tunnels, the DNS proxy, the Ping Check
  service, NDNS / KeenDNS, and captive-portal client lists are now skipped on
  routers that do not expose those features, after the very first
  not-found response. Previously the integration retried each missing
  endpoint on every poll, producing thousands of ndm errors per hour in the
  router log on hardware without Guest Wi-Fi, IPsec, or DNS-proxy support.
- **Active Connections sensor now records a live count instead of a total.**
  The sensor switched to an instantaneous measurement, so HA long-term
  statistics stop treating it as a monotonic running total and the graph
  reflects what the router actually shows.
- **Memory Usage sensor never reports below 0% or above 100%.** Transient
  firmware payloads where memfree briefly exceeds memtotal no longer
  produce nonsense percentages.
- **CPU, memory, traffic and uptime sensors reject NaN and infinity.**
  A malformed numeric value from the router can no longer poison HA
  recorder statistics for those sensors.
- **Prevented spurious 401 auth errors during high-concurrency polling.**
  Auth refreshes are now serialised, so several RCI calls hitting an
  expired session at once cannot race and overwrite each other's
  credentials mid-flight.
- **Ping Check and DNS proxy diagnostics now accept single-entry payloads.**
  Routers that return one profile or one DoH upstream as a dict instead of
  a list no longer cause those WAN / DNS diagnostics to disappear.

## 1.7.19 - Tracked-client and coordinator stability

### Bug fixes

- **Tracked-client diagnostic sensors now handle availability consistently.**
  RX/TX, RSSI, Link Speed, Wi-Fi Session and Last Seen now use the same
  availability rules when the router data changes or a client disappears.
- **Kept tracked device trackers available when a client disappears from the
  router table.** Missing clients now continue to render as Away instead of
  becoming Unavailable, while real coordinator failures still mark the tracker
  unavailable.
- **Hardened optional coordinator payloads.** Malformed ping-check, DNS, IPsec,
  interface-stat and crypto-map diagnostic payloads now fall back to empty data
  instead of breaking the refresh tick.
- **Stopped fast refreshes from mutating cached crypto-map data in place.**
  Cached site-to-site IPsec data is copied before enrichment, and incomplete
  crypto-map counter rows no longer raise errors.

## 1.7.17 - Router payload hardening

### Bug fixes

- **Mesh discovery failures no longer fail the whole coordinator refresh.**
  Optional extender discovery now falls back to an empty mesh list for that
  tick, while core router/client/WAN data continues updating.
- **WAN backup ordering now handles priorities returned as strings.** Backup
  connection labels stay correct when Keenetic RCI returns `"80"` instead of
  `80`.
- **Platform setup and dynamic entity listeners now tolerate malformed router
  payload rows.** Bad non-dict rows in mesh, port, WAN, Wi-Fi and crypto-map
  payloads are skipped instead of crashing entity setup.
- **Mesh and main-router port sensors now ignore malformed port rows.**
  Existing valid ports still render normally.

## 1.7.16 - Sensor payload hardening

### Bug fixes

- **System CPU and memory sensors now tolerate malformed numeric router
  values.** Odd RCI payloads no longer risk raising from direct `float(...)`
  conversion; unavailable values now stay unavailable.
- **Mesh CPU, memory and client-count sensors now use the shared Keenetic
  parsing helpers.** This keeps extender diagnostics consistent with the main
  router sensors and avoids duplicated fallback logic.
- **Tracked-client lookup now falls back safely when the MAC index contains
  unexpected values.** Client entities and device trackers reuse the same
  normalized raw-list fallback instead of assuming every indexed value is a
  dict.

## 1.7.15 - Tracked-client parsing hardening

### Bug fixes

- **Tracked-client Wi-Fi parsing now handles numeric fields returned as
  strings.** Link speed and Wi-Fi band/type inference no longer risk failing
  when a Keenetic RCI path returns `txrate` or RSSI-like fields as text.
- **Device-tracker fallback lookup now normalizes MAC address variants.** If
  coordinator data ever falls back to the raw client list instead of the
  precomputed MAC index, `AA-BB-...`, `aa:bb:...`, and compact MAC forms still
  resolve to the same tracked client.

## 1.7.14 - Offline tracked-client live metrics

### Improvements

- **Offline tracked clients now show less diagnostic noise.** Live Wi-Fi
  session fields are unavailable when the router says the client is away:
  Wi-Fi Session, Link Speed, RSSI, and WiFi Mode no longer show misleading
  zero/unknown values for disconnected clients.
- **Offline zero traffic counters are unavailable at the entity level.** When
  Keenetic keeps an offline hotspot row with reset `rxbytes`/`txbytes`, RX/TX
  are marked unavailable instead of appearing as meaningful live counters.

## 1.7.13 - Last Seen frontend rendering hardening

### Bug fixes

- **Tracked-client Last Seen now avoids Home Assistant's relative-time
  rendering more aggressively.** The entity explicitly clears `device_class`
  and uses `DD.MM.YYYY HH:MM:SS`, so offline clients should show exact local
  date/time instead of “15 minutes ago”.

## 1.7.12 - Exact tracked-client Last Seen display

### Improvements

- **Tracked-client Last Seen now displays exact local date and time.** Home
  Assistant timestamp sensors are commonly rendered as relative text such as
  “9 minutes ago”, so Last Seen is now exposed as formatted diagnostic text
  (`YYYY-MM-DD HH:MM:SS`) while still remaining unavailable for online clients.

## 1.7.11 - Offline tracked-client Last Seen fix

### Bug fixes

- **Offline tracked-client Last Seen now has a second fetch path.** Some
  Keenetic firmware exposes `show ip neighbour` correctly through `/rci/parse`
  even when `/rci/show/ip/neighbour` is empty. The integration now falls back
  to the parse command, so offline clients can show the router's actual
  last-seen timestamp.
- **Offline hotspot rows now prefer neighbour Last Seen.** If Keenetic keeps an
  offline client in the hotspot table with zero-ish live data, the coordinator
  now treats the neighbour table as the authoritative source for the offline
  timestamp.
- **Online tracked-client Last Seen is marked unavailable.** The entity now
  becomes unavailable while the client is online instead of showing a confusing
  `Unknown` timestamp.
- **Offline zero traffic counters are no longer shown as real `0.00 GB`
  values.** If Keenetic resets `rxbytes`/`txbytes` to zero for an offline
  hotspot row, RX/TX become unavailable rather than misleading.

## 1.7.10 - Cleaner tracked-client diagnostics

### Improvements

- **Tracked-client Last Seen now only appears when it is meaningful.** Online
  clients report `Unavailable` for Last Seen instead of a constantly changing
  “seen a few seconds ago” timestamp. Offline clients still use Keenetic's
  neighbour data to show the last time the router saw the device.
- **New tracked-client setups no longer create First Seen and DHCP Registered
  sensors.** These fields were diagnostic noise for the common dashboard use
  case; presence, IP, link speed, signal, traffic, Wi-Fi session, band and mode
  remain available.

## 1.7.9 - Router-scoped tracked clients

### Bug fixes

- **The same tracked client can now be added to multiple Keenetic routers
  without merging into one Home Assistant device.** Client devices are now
  scoped by config entry plus MAC address, so a phone tracked on Orange and
  Yakhny appears as two independent devices instead of one mixed device with
  `_2` entity IDs.
- **Tracked-client MAC formats are canonicalized everywhere.** `80:07:...`,
  `80-07-...`, and `8007...` now resolve to the same tracked client key within
  one router, preventing duplicate sensors and duplicate Connection Policy
  controls.
- **Placeholder IP addresses are no longer treated as real client IPs.**
  `0.0.0.0` and `::` are ignored for tracked-client setup, entity IP values,
  and configuration URLs.

## 1.7.8 - Better tracked-client seen times

### Improvements

- **Tracked-client Last Seen now keeps working after a device goes offline.**
  The coordinator merges Keenetic's IP-neighbour table with the hotspot client
  table, so registered clients that disappear from Wi-Fi can still show the
  last time the router saw them instead of falling back to `Unavailable`.
- **Tracked-client First Seen is back as a timestamp.** New setups get a
  diagnostic First Seen sensor sourced from Keenetic neighbour/hotspot data,
  shown as a Home Assistant timestamp instead of raw seconds.
- **Tracked-client Uptime is now labelled Wi-Fi Session.** The existing entity
  identity is preserved, but the dashboard label now describes what Keenetic
  actually reports for Wi-Fi clients: the current connection session duration.
- **Device tracker diagnostics now explain neighbour-based presence.** Tracked
  clients expose `last_seen_source`, `first_seen_source`, `neighbour_expired`,
  `neighbour_wireless`, and `neighbour_leasetime` attributes to make offline
  troubleshooting easier.

## 1.7.7 - Presence and polling safety fixes

### Bug fixes

- **Tracked clients no longer flip to away on a transient client-table
  failure.** If the Keenetic hotspot client table fails after a successful
  refresh, the coordinator keeps the previous client snapshot for that tick and
  marks it stale instead of publishing an empty table.
- **Interface statistics now respect the router polling concurrency cap.**
  Large interface batches are limited to four in-flight per-interface stat
  requests, matching the coordinator's RCI concurrency guard.

## 1.7.6 - Cleaner tracked-client diagnostics

### Improvements

- **Removed the separate tracked-client Link Status sensor from new setups.**
  Presence already uses the same Keenetic `link=up` signal, so the extra sensor
  was redundant.
- **Renamed tracked-client TX Rate to Link Speed.** For Wi-Fi clients,
  Keenetic's `txrate` is the useful current link-speed signal shown in Mbps, so
  the entity now uses the clearer dashboard label.

## 1.7.5 - Router-based tracked-client presence

### Bug fixes

- **Tracked clients no longer depend on ICMP ping from Home Assistant.** Device
  trackers now use the Keenetic client table directly: `link=up` or
  `active=true` means `home`, which works for clients in isolated or routed
  networks where HA cannot ping the device.
- **Tracked-client presence attributes are easier to understand.** Device
  trackers now expose `tracking_method: router_link` and `presence_source`
  (`link`, `active`, `inactive`, or `missing`) so the reason for `home`/`away`
  is visible.
- **Last Seen is now a timestamp.** The tracked-client `Last Seen` sensor shows
  when the router last saw the device instead of a raw “seconds ago” duration.

### Improvements

- **Removed the unused ICMP dependency.** The integration no longer installs
  `icmplib`, reducing setup complexity and avoiding host/container ICMP
  permission issues.
- **Reduced tracked-client sensor noise.** New setups no longer create the
  low-value `First Seen`, `Link Speed`, or `Port` tracked-client sensors by
  default, because they commonly showed raw seconds or `unknown` for Wi-Fi
  clients.

## 1.7.4 - Payload parsing, options, and Ping Check hardening

### Bug fixes

- **Single-host client payloads are no longer dropped.** Some Keenetic RCI
  responses collapse one host into a plain object instead of a list; the
  integration now keeps that client visible.
- **Mesh fallback nodes survive blank MWS responses.** If `show/mws/member`
  returns an empty or incomplete payload, extenders discovered from the
  hotspot client table remain available instead of disappearing for that tick.
- **MWS single-object payloads are parsed correctly.** `show/mws/member`
  responses that collapse one member or port into a dict now still produce
  the correct mesh node and port entities.
- **String booleans from Keenetic are handled consistently.** Mesh extender
  activity, MWS internet availability, firmware update progress, and client
  statistics no longer treat values like `"no"` as truthy.
- **Options now reuse the running router client.** Opening the integration
  options no longer performs an avoidable extra client setup when Home
  Assistant already has an active runtime client.
- **Ping Check parsing is more faithful to Keenetic behaviour.** Persistent
  `_WEBADMIN_*` profiles from the web UI are treated as authoritative, while
  TEST-NET one-off probe targets are ignored so they do not create false WAN
  outages.
- **Cached IPsec throughput is not resampled on fast coordinator ticks.**
  Crypto-map throughput now preserves the last real sample until the next
  slow crypto-map refresh, avoiding misleading zero/underestimated rates.
- **New-device logs no longer expose full client MAC/IP identifiers.** Home
  Assistant events still contain the full data for automations, but info logs
  now use masked suffixes.

## 1.7.3 - State freshness and direct mesh update hardening

### Bug fixes

- **Tracked-client uptime and last-seen sensors now update on their own ticks.**
  The client entity base still suppresses noisy uptime/last-seen-only writes
  for unrelated tracked-client entities, but the dedicated uptime and last-seen
  sensors now opt back into those fields.
- **Removed mesh and WAN sub-devices now become unavailable instead of stale.**
  Dynamically created mesh and WAN entities stay in Home Assistant after the
  router removes them, but their availability now correctly reflects that the
  underlying node/uplink is gone.
- **Direct mesh firmware updates recover from stale node cookies.** If a mesh
  node rotates its auth cookie during challenge auth, the integration now keeps
  the final cookie. If a cached cookie expires during direct node update calls,
  the cache is invalidated so the next attempt can authenticate cleanly.

## 1.7.2 - Stability fixes for mesh, auth, and translations

### Bug fixes

- **Raw aiohttp responses are now released on auth and mesh update paths.**
  Challenge auth, mesh-node auth, and direct node firmware update requests
  now close every response object explicitly.
- **`/rci/parse` arguments use strict single-token validation.**
  Interface names, MACs, policies, crypto-map names, and mesh CIDs now reject
  whitespace, quotes, shell separators, control characters, and expansion
  characters before command construction.
- **English translations are synced with `strings.json`.** Reconfigure and
  connection-mode UI strings no longer drift from Home Assistant's source
  translation file.
- **Mesh-node and tracked-client uptime sensors use `TOTAL_INCREASING`.**
  This matches router, PPPoE, and WireGuard uptime statistics while leaving
  `last_seen` as a resetting measurement.

### Improvements

- **Mesh unique IDs are entry-scoped and collision-resistant.** Mesh sensors,
  connect/update binary sensors, reboot buttons, and firmware update entities
  now use the full sanitized mesh node id with the config entry id. Existing
  mesh entity registry entries are migrated from the old truncated IDs.
- **Mesh entities are added dynamically.** Newly discovered mesh nodes and
  mesh ports are added by coordinator listeners across sensor, binary sensor,
  button, and update platforms without requiring a Home Assistant restart.

## 1.7.1 - HACS validation fixes for 1.7.0

Hotfix for two HACS validation errors that 1.7.0 tripped:

- **`min_ha_version` is not a valid `manifest.json` key** — that field
  is not accepted for custom integrations. The minimum HA version is now
  declared in `hacs.json` via the standard `homeassistant: "2024.5.0"` key,
  which is what HACS actually reads.
- **`CONFIG_SCHEMA` warning** — hassfest requires every integration
  that defines `async_setup` to declare a config schema, even when
  it has no YAML support. The integration root now exposes
  `CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)` — the
  canonical "UI-only, no YAML" helper.

This release exists so HACS accepts installs again.

## 1.7.0 - Hardening, modern HA APIs, and statistics fixes

> ⚠️ **Minimum Home Assistant version bumped to 2024.5.0.** This release
> uses HA's `runtime_data` config-entry pattern, which is unavailable
> on older HA core versions. If you are still on 2024.4 or earlier,
> stay on 1.6.8 until you upgrade HA.

### 🔒 Security

- **`SECURITY.md` shipped.** Documents what the integration redacts
  (diagnostics, logs, repr) and — honestly — what it cannot protect:
  HA stores config-entry passwords as plaintext in
  `<config>/.storage/core.config_entries`, and no integration can fix
  that. If you have ever shared a HA backup or a `.storage/` snapshot,
  rotate your router admin password.
- **Cancellation safety in every error-handling path.** Every
  `except Exception` block in the API client, coordinator, firmware-
  update flow, and config flow now re-raises `asyncio.CancelledError`
  before falling through to its generic handler. The old broad catch
  swallowed HA's shutdown signal during integration reload, sometimes
  producing hangs that needed a HA restart to resolve.

### 🐛 Bug fixes

- **Uptime sensors no longer produce a sawtooth in long-term graphs.**
  Router uptime, PPPoE uptime, and WireGuard tunnel uptime were
  declared as `MEASUREMENT`, which made HA's recorder treat each poll
  as a separate gauge value and store a 1-week sawtooth in the LTS
  table. They are now `TOTAL_INCREASING` — the right state class for
  a monotonic counter that resets on reboot/reconnect — and the
  long-term-statistics graph for those sensors is now smooth.
- **Reauth and reconfigure use the modern HA helper.** Both flows now
  call `async_update_reload_and_abort` instead of the deprecated
  `async_update_entry` + `async_abort` pair. The previous pattern
  occasionally left users running with stale credentials until they
  manually reloaded the integration; the new flow reloads in the
  same step.

### ✨ Improvements

- **Modern Home Assistant runtime storage.** The integration now uses
  Home Assistant's current config-entry runtime storage. If you happen to
  write custom blueprints or scripts that poke at
  `hass.data["keenetic_router_pro"]`, they need updating.
- **`min_ha_version: 2024.5.0` declared in the manifest.** HACS will
  refuse to install on older HA cores rather than letting you hit a
  cryptic `runtime_data` AttributeError at setup time.

## 1.6.8 - Performance improvements

### Performance

- **Coordinator builds an O(1) MAC-keyed client index.** Per-client entities
  (sensors, switches, device-trackers) used to scan the full client list on
  every coordinator tick to find their own row. The coordinator now publishes
  `clients_by_mac`, and entities look themselves up directly. On a network
  with hundreds of tracked devices this turns an O(N²) per-tick cost into
  O(N).
- **Per-client entities skip no-op state writes.** `ClientEntity` now compares
  a fingerprint of its client row (excluding `last-seen` / `uptime` ticks) and
  short-circuits `_handle_coordinator_update` when nothing meaningful changed.
  Idle clients no longer trigger HA state writes every poll cycle.
- **Interface stats fetched in parallel.** `async_get_all_interface_stats`
  now uses `asyncio.gather` instead of sequential awaits, cutting WAN-stats
  fetch latency on multi-interface routers.
- **Interface list shared across the polling stages.** Stage 1 now fetches
  `iface_list` once and passes it through to stage 2, mesh fetch, and the
  WAN-status projection — eliminating ~3 redundant `show interface` round-trips
  per coordinator tick.
- **Mesh fetch reuses the already-fetched client list.** `_get_mesh_nodes_from_clients`
  accepts a pre-fetched `clients=` argument so we don't re-call
  `async_get_clients()` when the coordinator just fetched it.

### Notes

- Configuration is unchanged and entity unique IDs are preserved.
- 1.6.6 mesh `device_info` None-guard and 1.6.7 plaintext-HTTP repair card
  are preserved.

## 1.6.7 - Plaintext-HTTP repair warning

### 🔒 Security

- **Repair card now warns when the integration is configured for plaintext
  HTTP to a non-loopback router.** When SSL is disabled and the host is not
  a loopback address, the integration raises a Home Assistant Repair issue
  explaining that your router username, NDW2 password hash, and session
  cookie traverse the LAN unencrypted on every poll. The card links to the
  remediation steps in `SECURITY.md` and is automatically cleared once you
  reconfigure the entry to use HTTPS. No configuration changes required —
  existing setups will see the card on next reload.

## 1.6.6 - Mesh and client bug fixes

### Fixes

- **Mesh device info no longer crashes when a node briefly disappears.** The
  `MeshEntity.device_info` property could raise `AttributeError` when the
  underlying mesh node had been removed from the router response between
  ticks; it now safely returns the fallback router device info.
- **Hotspot client fetch no longer swallows unrelated exceptions.** The fallback
  loop in `async_get_clients` previously caught `Exception` indiscriminately,
  hiding unexpected errors; it now narrows to `KeeneticApiError` and logs
  fallthroughs at debug level.

## 1.6.5 - IPsec VICI diagnostics

### Improvements

- **Added IPsec VICI diagnostic sensors.** The integration now summarizes
  recent `IpSec::Vici::Stats: out of memory` router log entries so these
  firmware/IPsec-stat issues are visible in Home Assistant without manually
  scraping logs.
- **Reduced IPsec crypto-map polling pressure.** Site-to-site IPsec tunnel
  data now uses the very-slow coordinator cadence, matching other diagnostic
  endpoints and avoiding unnecessary hits to Keenetic's IPsec statistics path.

## 1.6.4 - KeenDNS protected web app access

### Improvements

- **Added a KeenDNS protected web app connection mode.** The integration can
  now be configured with a password-protected KeenDNS app hostname over HTTPS
  while keeping the existing direct/local API mode unchanged.
- **Setup and reconfigure now show mode-specific fields.** KeenDNS protected
  mode hides direct-only port, SSL and challenge-auth options and uses the
  HTTPS/443 Basic Auth defaults automatically.
- **Full URL input is normalized safely.** Setup and reconfigure accept either
  a bare host name or a full `https://...` URL, reject paths/query strings, and
  store a clean host/port/SSL target.
- **Clearer 502 errors for protected apps.** Bad Gateway responses now point to
  the KeenDNS published application/upstream configuration instead of looking
  like a generic router API failure.

### Documentation

- Documented the protected-access setup and the minimal `HTTP Proxy`
  permission needed for full proxied RCI access.
- Added a warning that verbose curl logs expose Basic Auth headers and should
  be followed by password rotation when shared.

## 1.6.3 - WireGuard entity cleanup

### Fixes

- **Removed duplicate WireGuard entities from the main router device.** The old
  WireGuard-specific RX/TX/Uptime sensors are no longer created because the
  per-interface/WAN device model already exposes the relevant state in the
  correct place.
- **Removed duplicate VPN controls on WireGuard WAN devices.** VPN uplinks now
  keep the WAN `Enabled` switch only, instead of showing both `Enabled` and a
  separate `WireGuard` switch.
- **Duration sensors now request whole-second display precision.** WAN and
  PPPoE uptime sensors set HA's suggested precision to `0`, avoiding noisy
  values like `212.00 s` where Home Assistant respects the hint.

## 1.6.2 - Interface device organization and VLAN WAN throughput

### Fixes

- **VLAN WAN throughput now works.** WAN VLAN interfaces such as
  `GigabitEthernet0/Vlan5` are no longer skipped when collecting interface
  statistics. The integration now uses Keenetic's working
  `show interface <name> stat` command first and keeps the older RCI GET form
  as a fallback.

### Improvements

- **WAN interfaces now have an Enable switch on their own HA device.** The
  switch uses the same Keenetic interface up/down control as the web UI and is
  grouped with the WAN's status, IP, role, counters and throughput sensors.
- **VPN controls are grouped with the interface they control.** VPN switches
  now attach to the matching WAN device when the VPN is an uplink; otherwise
  they appear under their own VPN/interface device instead of the main router.
- **Throughput sensors expose raw stat details.** Per-WAN throughput entities
  now include the raw `rxbytes`, `txbytes`, `rxspeed`, `txspeed`, stat
  interface and stat timestamp as attributes for easier troubleshooting.

## 1.6.1 - Mesh firmware update start fix

### Fixes

- **Mesh node firmware updates now use the controller MWS command first.**
  KeeneticOS starts extender updates with `mws member <member> update start`;
  the previous direct-node component update path could fail with "Could not
  start firmware update on node ...". The direct-node path remains as a
  fallback for older or unusual setups.

## 1.6.0 - DNS over HTTPS diagnostics

### Improvements

- **New DNS Proxy Status sensor** — shows whether the router's DNS proxy is
  healthy, degraded, down or unknown. This helps detect the failure mode where
  raw IP connectivity still works but DNS over HTTPS stops answering.
- **New DNS Proxy Failed Requests sensor** — exposes failed upstream DNS proxy
  requests from the router's own stats so you can build Home Assistant
  automations around DNS/DoH trouble without scraping router logs.

## 1.5.1 - Stability and reload hygiene

### Bug fixes

- **Memory leak when reloading the integration** — every "Reload" action (or
  options-flow change, which reloads the integration) used to leave behind an
  invisible event listener bound to the previous coordinator. Over enough
  reloads this could grow Home Assistant's memory footprint and cause
  duplicate "new device" events. The listener is now properly unregistered
  on unload.
- **Cleaner shutdown when Home Assistant is stopping** — the ICMP ping loop
  now correctly propagates cancellation during HA shutdown instead of
  swallowing it. Stopping HA mid-tick no longer logs spurious "ping failed"
  noise.
- **Friendlier error if the router host is missing from the config entry** —
  if a config entry somehow ends up without a `host` value (e.g. after a
  migration glitch), setup now fails fast with a clear "please reconfigure"
  message instead of crashing later with an opaque `NoneType` error.

### Improvements

- **Slightly faster fast-tick** — the 10-second coordinator tick no longer
  rebuilds two intermediate cache dicts on every iteration. Negligible by
  itself, but Home Assistant runs this loop ~8 600 times per day.
- **Cleaner setup-error logs** — fixed a duplicated error message when an
  unexpected exception happens during initial config-flow setup. The
  traceback was already included; the duplicate string is gone.

## 1.5.0 - Security hardening

### Security

- **Diagnostics downloads no longer leak your router password.** Before this
  release, the "Download diagnostics" button on the integration card produced
  a JSON file that could include your Keenetic credentials, session cookies,
  Wi-Fi PSKs, MAC addresses and SSIDs in plain text. If you attached that
  file to a GitHub issue or shared it for support, you were leaking secrets.
  The diagnostics dump is now passed through Home Assistant's redaction
  helper and all of those fields are replaced with `**REDACTED**` before the
  file is written.
- **Password input is now masked in the UI.** The router password field in
  the initial setup, re-auth and reconfigure dialogs is now a proper
  password input — characters render as dots instead of plain text. Prevents
  shoulder-surfing and accidental screenshot leaks during setup.
- **Router client details can no longer leak credentials in logs.** If a
  debug-log line or traceback includes the API client object, username and
  password now show as `<redacted>` while host/port/SSL stay visible for
  troubleshooting.

### Documentation

- New [`SECURITY.md`](SECURITY.md) explaining where Home Assistant stores
  the router password (`/config/.storage/core.config_entries`, plain text by
  HA design — this is not specific to this integration), recommended file
  permissions, password-rotation procedure, and what the integration
  redacts in logs and diagnostics.

### Notes

- No config-entry schema change → no migration required, just upgrade and
  restart.
- If you previously shared a diagnostics dump publicly, consider rotating your
  router password as a precaution.

## 1.4.0 - Bug fixes and throughput units

### Bug fixes

- **Re-auth and reconfigure flows finally work.** Previously, when Home
  Assistant prompted you to re-enter the router password (after a
  credential change or session expiry), submitting the form silently did
  nothing — the dialog re-rendered with cryptic error strings instead of
  completing. Both flows now correctly close on success.
- **Mesh nodes no longer get stuck after a password change.** If you
  rotated the password on a mesh node, the integration kept using the old
  cached auth token until you restarted Home Assistant. The bad token is
  now evicted automatically on the first `401 Unauthorized` response.
- **Local-IP sensor is more robust across upgrades.** The sensor no longer
  depends on a fragile API-client attribute name.

### Improvements

- **WAN and IPsec throughput shown in Mbit/s, not bytes/s.** All
  networking equipment and ISP plans are quoted in megabits per second,
  so the previous `B/s` reading required mental math. Sensors now report
  in Mbit/s with two decimal places, and Home Assistant offers automatic
  unit conversion (kbit/s ↔ Mbit/s ↔ Gbit/s) directly in the entity
  customisation dialog — no template tricks needed.

## 1.3.0 - Security and performance

The integration retains the Home Assistant domain `keenetic_router_pro`,
preserving existing dashboards, automations, and entity history.

### Security

- Safer Basic Auth header construction that no longer risks leaking
  credentials into debug logs.
- Support for the newer NDW2 challenge-auth scheme used by recent Keenetic
  firmwares, including session-cookie reuse so we don't re-authenticate on
  every call.
- Automatic one-shot re-authentication after expired session cookies before
  surfacing failure to Home Assistant.
- Sensitive values (passwords, PSKs, cookies, `Authorization` headers, keys,
  secrets) are now redacted from API error excerpts and debug logs.
- Raw config-flow form input is no longer logged at debug level — your
  password is no longer written to `home-assistant.log` if debug logging
  is enabled.
- CLI arguments sent to `/rci/parse` are now validated against an allow-list
  to prevent command-injection style input.
- The reconfigure form no longer pre-fills the existing password as a
  default value.

### Improvements

- **Proper re-auth and reconfigure flows.** When your router password
  changes, HA now correctly prompts you to re-enter it instead of marking
  the integration as permanently failed.
- **Lower router CPU load.** Slow-changing data (firmware version, mesh
  topology, NDNS info) is now polled on a much longer cycle. Interface
  statistics are only fetched for interfaces that back enabled sensors.
- Connected/disconnected/extender counts are now derived from already-
  fetched client data instead of issuing extra API calls.
- Fixed a class of bugs where device URLs could appear as `http://None` in
  the device registry.
- Wi-Fi presence-tracking interval is configurable from 5 to 300 seconds
  via the integration's options.
- The integration no longer requires the `pyqrcode` and `pypng`
  dependencies — the Wi-Fi QR-image platform was removed.

### Removed

- USB device polling (controller and mesh nodes) — produced more noise
  than value and added load to slower routers.
- Wi-Fi QR-code image platform.
- Non-English translation files (English only is shipped — translations
  can be contributed back via PR if there is demand).

### Documentation

- Lighter, more practical README focused on install / config /
  troubleshooting.
- Manifest documentation and issue-tracker links updated to point to this repository.
