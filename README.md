<p align="center"><img src="custom_components/keenetic_router_pro/brand/icon.png" width="80" height="80" alt=""></p>

<h1 align="center">Keenetic Router Pro</h1>

<p align="center">Monitor your internet connection, track devices and manage your Keenetic mesh network in Home Assistant.</p>

[![HACS Custom](https://img.shields.io/badge/HACS-Custom-orange.svg?style=for-the-badge)](https://my.home-assistant.io/redirect/hacs_repository/?owner=ABovsh&repository=Keenetic-Router-Pro&category=integration)
![Version](https://img.shields.io/badge/version-2.1.0-blue?style=for-the-badge)
![Home Assistant](https://img.shields.io/badge/Home%20Assistant-2024.5%2B-41BDF5?style=for-the-badge&logo=home-assistant)

[![Quality Gate](https://sonarcloud.io/api/project_badges/measure?project=ABovsh_Keenetic-Router-Pro&metric=alert_status)](https://sonarcloud.io/summary/new_code?id=ABovsh_Keenetic-Router-Pro)
[![Reliability](https://sonarcloud.io/api/project_badges/measure?project=ABovsh_Keenetic-Router-Pro&metric=reliability_rating)](https://sonarcloud.io/component_measures?id=ABovsh_Keenetic-Router-Pro&metric=reliability_rating)
[![Security](https://sonarcloud.io/api/project_badges/measure?project=ABovsh_Keenetic-Router-Pro&metric=security_rating)](https://sonarcloud.io/component_measures?id=ABovsh_Keenetic-Router-Pro&metric=security_rating)
[![Maintainability](https://sonarcloud.io/api/project_badges/measure?project=ABovsh_Keenetic-Router-Pro&metric=sqale_rating)](https://sonarcloud.io/component_measures?id=ABovsh_Keenetic-Router-Pro&metric=sqale_rating)
[![Coverage](https://img.shields.io/sonar/coverage/ABovsh_Keenetic-Router-Pro?server=https%3A%2F%2Fsonarcloud.io&style=for-the-badge&logo=sonarcloud&label=coverage)](https://sonarcloud.io/component_measures?id=ABovsh_Keenetic-Router-Pro&metric=coverage)

[Installation](#installation) · [Setup](#setup) · [Switch to a token](#switch-an-existing-installation-to-a-token) · [Dashboard card](#dashboard-card) · [Automations](#automations) · [Client options](#client-options) · [Troubleshooting](#troubleshooting)

## Features

Home Assistant polls your router directly. Local monitoring has no cloud dependency.
For firmware release notes, the integration looks up your model on Keenetic's support site.
Available features depend on your router and its installed components.

- **Internet** — See which uplink holds the **Default route**, compare speeds and downtime, and get alerts when the router switches lines.
- **Clients** — Track when devices come home or leave. Set a **Connection Policy** for each tracked device or limit its bandwidth.
- **Wi-Fi and VPNs** — Turn Wi-Fi networks, uplinks and VPN tunnels on or off. Monitor WireGuard traffic and site-to-site IPsec connections.
- **Router and mesh** — Check CPU load, memory, uptime and Ethernet ports. Reboot the router or a mesh extender and install firmware updates from Home Assistant.

## Installation

Home Assistant 2024.5 or later must be able to reach the router's web interface.

### HACS

[![Open Keenetic Router Pro in HACS](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=ABovsh&repository=Keenetic-Router-Pro&category=integration)

Open the link above or go to **HACS → ⋮ → Custom repositories** and add
`https://github.com/ABovsh/Keenetic-Router-Pro` as an **Integration**.
Download **Keenetic Router Pro** and restart Home Assistant.

### Manual installation

Download the `keenetic_router_pro.zip` release asset from the [latest release](https://github.com/ABovsh/Keenetic-Router-Pro/releases/latest).
Extract it into `custom_components/keenetic_router_pro/` in your Home Assistant configuration directory and restart Home Assistant.

## Setup

[![Add Keenetic Router Pro to Home Assistant](https://my.home-assistant.io/badges/config_flow_start.svg)](https://my.home-assistant.io/redirect/config_flow_start/?domain=keenetic_router_pro)

Open **Settings → Devices & services**. Select the discovered router or choose **Add integration → Keenetic Router Pro**.

For **Connection mode**, choose **Direct / local**. Enter the router's HTTPS settings.

| Field | What to enter |
| --- | --- |
| **Host** | The KeenDNS name on the router's certificate, for example `myrouter.keenetic.pro` |
| **Port** | `443` or your router's custom HTTPS port |
| **Use SSL** | On |

On your local network, make sure the KeenDNS name resolves to the router's local address.

### Sign in with an access token (KeeneticOS 5.2 or later)

The integration requires HTTPS with a trusted certificate for access tokens.

1. On the router, open **Management → Users and Access** and create a user with **Web interface** permission.
2. Sign in to the router as that user.
3. Open **Users and Access → Access Tokens → Add token** and copy the token. It appears only once.
4. In Home Assistant, paste it into **Access token**.

On **KeeneticOS versions before 5.2**, enter **Username** and **Password**. For **Direct / local**, turn on **Use challenge authentication**.

If Home Assistant lists clients, select the devices you want to track. You can change this later under **Configure**.

### Switch an existing installation to a token

If **Use SSL** is off, use **Reconfigure** to set up [HTTPS](#setup) first.
In Home Assistant, open the **Switch <router> to an access token** Repair and paste the token.
This replaces your saved username and password without changing your tracked clients.

## Dashboard card

The included **Keenetic Internet** card shows which lines are in use, which are ready as backups and when problems occurred.

<p align="center"><img src="docs/images/internet-card.png" width="900" alt="The same Keenetic Internet card in three sizes: compact, standard and with everything on"></p>

Edit a dashboard, choose **Add card → Keenetic Internet** and select your router.
Add one card per router. If the card is missing, refresh the browser page.

### Choose what to show

Use the card editor to rename or hide individual lines and turn these options on or off.

| Card option | YAML key | Default |
| --- | --- | --- |
| VPN and tunnels | `vpn` | On |
| Timeline of the last 24 hours | `timeline` | On |
| Last problems | `problems` | On |
| Speed of each line | `speed` | Off |
| Uptime of each line | `uptime` | Off |
| IP address of each line | `address` | Off |
| Errors of each line | `errors` | Off |
| Ethernet ports in the last problems | `ports` | Off |

### Read the timeline

<p align="center"><img src="docs/images/internet-card-problems.png" width="900" alt="Keenetic Internet card with two lines sharing the traffic, with no internet on the main line, and with a VPN that is down"></p>

Each cell represents one hour of Home Assistant history. Tap a line to open its entity.

- **Teal** shows a line in use or a connected VPN. **Gray** shows a line on standby.
- **Amber** can indicate a brief outage, restart or reconnect.
- **Red** means the line was down for at least 30 minutes that hour or is down now.

### Compact card with speeds

Replace the example `router` value with the entity ID of your router's **Default route** sensor.

```yaml
type: custom:keenetic-internet-card
router: sensor.router_default_route
vpn: false
timeline: false
problems: false
speed: true
```

### Compare monthly downtime

Add a statistics card for each internet line's **Downtime** sensor and show the change over the same month.
Compare it with the router's **Internet Downtime**, which counts time when all enabled uplinks lacked internet access.

## Automations

- **Get a WAN alert.** Create an automation with a **Device** trigger, select the router and choose **… switches to a different WAN**. Add a phone notification. This trigger also covers loss and restoration of the default connection.
- **Watch a mesh extender.** Trigger a notification when the extender's **Connected** sensor stays off for five minutes.
- **Schedule internet access.** At bedtime, set a tracked device's **Connection Policy** to **Deny (Blocked)**. In the morning, restore its usual policy.

## Client options

Open **Keenetic Router Pro → Configure**. Use **Clients to track** to choose devices and **Per-client sensors** to set the level of detail.

| Setting | Sensors for each tracked client |
| --- | --- |
| `full` (default) | Everything in `basic` plus RSSI, WiFi Band, WiFi Mode, RX, TX and Link Speed |
| `basic` | IP, Wi-Fi Session, Last Seen and Connection Type |
| `off` | None. Presence tracking and client controls still work. |

## Troubleshooting

**HTTPS or sign-in fails.** Check that Home Assistant can reach the **Host** on the chosen **Port** and that the certificate matches the hostname. Confirm the router user has **Web interface** permission. If the router rejects the token, create a new one.

**The router refuses the configured API address.** Open **Reconfigure**, choose **Direct / local** and enter the router's web address. The **KeenDNS protected web app** mode is for KeeneticOS 5.1.8 and older.

**An entity is missing.** These entities are disabled by default. Enable them in the entity settings.

| Device | Disabled entities |
| --- | --- |
| Router | WAN RX, WAN TX, PPPoE Uptime |
| Uplink | Provider, Role, Interface |
| WireGuard, OpenVPN or SSTP uplink | Downtime |
| Tracked client | Bandwidth Limit, plus RX, TX and Link Speed in `full` mode |

If a Repair lists missing features, check **System → Components** on the router. Install the relevant component if available, then reload the integration.

**Connected looks out of date.** An uplink uses the router's ping check when configured. If a result is missing, **Connected** can keep its last state for up to three polls before becoming unavailable. Without a ping check, it uses link and IP address information.

**HACS can't download the integration.** Check the custom repository URL and choose a published release that includes `keenetic_router_pro.zip`.

For support, download diagnostics from the integration entry and review the file before sharing it. Report vulnerabilities privately using the [security policy](SECURITY.md).

[Release notes](CHANGELOG.md) · [Apache License 2.0](LICENSE) · [Report an issue](https://github.com/ABovsh/Keenetic-Router-Pro/issues)
