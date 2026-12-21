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

[Installation](#installation) · [Setup](#setup) · [Switch to a token](#already-set-up-with-a-password-switch-to-a-token) · [Dashboard card](#dashboard-card) · [Automations](#automations) · [Client options](#client-options) · [Troubleshooting](#troubleshooting)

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

### 1. Create an access token on the router

On **KeeneticOS 5.2 or later** sign in with an access token. This is the recommended way: Home Assistant never gets your admin password, and you can revoke the token on the router at any time.

1. In the router's web interface, open **Management → Users and Access** and add a user with **Web interface** permission.
2. Sign out and sign in again as that user.
3. Open **Users and Access → Access Tokens → Add token**. Copy the token: it is shown only once.

### 2. Add the router to Home Assistant

1. Open **Settings → Devices & services**. Select the discovered router or choose **Add integration → Keenetic Router Pro**.
2. For **Connection mode**, choose **Direct / local** and enter:

   | Field | What to enter |
   | --- | --- |
   | **Host** | The KeenDNS name on the router's certificate, for example `myrouter.keenetic.pro` |
   | **Port** | `443` or your router's custom HTTPS port |
   | **Use SSL** | On |

3. Paste the token into **Access token**.
4. Optionally select the clients to track. You can change them later under **Configure**.

The token is sent only over HTTPS with a verified certificate. The integration refuses it on plain HTTP.
On your local network, make sure the KeenDNS name resolves to the router's local address.

<details>
<summary><b>Routers before KeeneticOS 5.2: username and password</b></summary>

Older firmware has no access tokens. In step 2, enter the router's **Username** and **Password** instead and turn on **Use challenge authentication**.
After you update the router to 5.2 or later, switch to a token as described below.

</details>

### Already set up with a password? Switch to a token

1. Create a token on the router as in [step 1](#1-create-an-access-token-on-the-router).
2. In Home Assistant, open **Settings → Repairs**, select **Switch *router* (*host*) to an access token** and paste the token.

Your tracked clients and entities stay as they are. If **Use SSL** is off, first use **Reconfigure** to connect over HTTPS.

## Dashboard card

The included **Keenetic Internet** card shows which internet lines are in use, which are ready as backups and when problems occurred.
Edit a dashboard, choose **Add card → Keenetic Internet** and select your router. Turn its parts on or off in the card editor.

<p align="center"><img src="docs/images/internet-card.png" width="900" alt="The Keenetic Internet card: short, the last 24 hours, the last 7 days and an opened line"></p>

The timeline has one bar per hour: **teal** in use, **gray** standby, **amber** a brief outage or reconnect, **red** down for 30 minutes or more. A taller bar means more traffic.

- **24 h / 7 days** switches the timeline and the list of problems. In the week view, one bar is six hours.
- **Tap a line** to open its speed, connection time, address and traffic for each day. Lines you switched off fold into one row.
- **Short card, only problems open** lists just the names while everything works. It is off by default.

The card reads the Home Assistant history, so the week goes back only as far as your recorder keeps data. Traffic needs the line's **RX Bytes** and **TX Bytes** sensors and is approximate on quiet lines.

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

## How often readings update

| Every | Readings |
| --- | --- |
| 1 minute | Uplink state and internet checks, failover, traffic and throughput, Wi-Fi, VPN tunnels, ports, client presence |
| 2 minutes | CPU, memory, connections |
| 3 minutes | Mesh extenders, IPsec tunnels, client connection policies |
| 15 minutes | Firmware version, KeenDNS, the list of connection policies |
| 1 day | Firmware update check (every 15 minutes after a failed check) |

A change you make from Home Assistant is read back right away. An uplink's **RX Bytes** and **TX Bytes** keep long-term statistics, so a **Statistics graph** card can show traffic per day or month.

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
