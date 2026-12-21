import assert from "node:assert/strict";
import test from "node:test";
import { discover, fromForm, markup, model, span, toForm, watched } from
  "../../custom_components/keenetic_router_pro/frontend/keenetic-router-pro-card.js";
import { ago, FIBRE, home, LTE, NOW, PENDING, PING, SITE, UNPLUGGED, VPN } from "./fixture.mjs";

const view = (spec, { config = {}, extras = null, history = true } = {}) => {
  const hass = home(spec);
  const router = discover(hass, config);
  return model(router, hass, { config, extras, history: history ? hass.history : null, now: NOW });
};
const row = (m, name) => [...m.wan, ...m.vpn].find((l) => l.name.includes(name));
const log = (m) => m.events.map((e) => [e.text, e.name ?? null, e.length]);

test("one card shows one router with full names, roles, VPN and its type", () => {
  const m = view({ lines: [FIBRE, LTE, VPN], tunnels: [SITE] });
  assert.equal(m.name, "Home");
  assert.deepEqual([m.status, m.tone, m.say], ["Online", "ok", "No problems in 24 h."]);
  assert.deepEqual(m.wan.map((l) => [l.name, l.role, l.state, l.route]), [
    ["0670000000 - Village Broadband", "Primary", "In use", true], ["LTE antenna", "Backup 1", "Ready", false]]);
  assert.deepEqual(m.vpn.map((l) => [l.name, l.type, l.role, l.state, l.tone]), [
    ["vpn-nl121", "WireGuard", "Backup 2", "Connected", "live"], ["office", "Site-to-site IPsec", "", "Connected", "live"]]);
});

test("the card takes the chosen router, the first one by default, and none when there is none", () => {
  const a = home({ key: "flat", name: "Flat" });
  const b = home({ key: "home", name: "Home" });
  const both = { ...a, entities: { ...b.entities, ...a.entities }, devices: { ...b.devices, ...a.devices }, states: { ...b.states, ...a.states } };
  assert.equal(discover(both, {}).name, "Flat");
  assert.equal(discover(both, { router: "home" }).name, "Home");
  assert.equal(discover(both, { router: "sensor.home_route" }).name, "Home");
  assert.equal(discover(both, { router: "gone" }), null);
  assert.equal(discover({ ...a, entities: {}, devices: {} }, {}), null);
});

test("names, hidden lines and the VPN group follow the configuration", () => {
  const config = { name: "NH", names: { "binary_sensor.home_line1": "Fibre", "binary_sensor.home_tunnel1": "Tunnel to the office" }, hide: ["binary_sensor.home_line2"] };
  const m = view({ lines: [FIBRE, LTE, VPN], tunnels: [SITE] }, { config });
  assert.equal(m.name, "NH");
  assert.deepEqual(m.wan.map((l) => l.name), ["Fibre"]);
  assert.equal(m.vpn[1].name, "Tunnel to the office");
  assert.deepEqual(view({ lines: [FIBRE, VPN] }, { config: { vpn: false } }).vpn, []);
});

test("a connected VPN is active for the whole day, whether or not a device uses it", () => {
  const m = view({ lines: [FIBRE, VPN], tunnels: [SITE] });
  for (const l of m.vpn) assert.equal(l.cells, "a".repeat(24));
});

test("VPN types get their usual names", () => {
  const types = { OpenVPN: "OpenVPN", SSTP: "SSTP", L2TP: "L2TP", PPTP: "PPTP", OpenConnect: "OpenConnect", IKE: "IKEv2", ZeroTier: "ZeroTier", Proxy: "Proxy", Gre: "GRE", EoIP: "EoIP", IPIP: "IPIP" };
  for (const [type, name] of Object.entries(types)) {
    const m = view({ lines: [FIBRE, { ...VPN, type }] });
    assert.equal(m.vpn[0]?.type, name);
  }
});

test("every line that carries traffic is in use, not only the default route", () => {
  const m = view({ lines: [{ ...VPN, priority: 64000, defaultgw: true }, { ...FIBRE, download: 2e6 }, { ...LTE, download: 9, unit: "Mbit/s" }, { description: "Spare" }] });
  assert.deepEqual(m.wan.map((l) => l.state), ["In use", "In use", "Ready"]);
  assert.deepEqual(m.wan.map((l) => l.role), ["Backup 1", "Backup 2", "Backup 3"]);
  assert.equal(m.vpn[0].state, "In use");
  assert.equal(m.vpn[0].route, true);
  assert.equal(m.vpn[0].role, "Primary");
});

test("RX counter growth marks hours of traffic even when throughput stays at zero", () => {
  const m = view({ lines: [FIBRE, { ...LTE, rates: [[1500, "0"]], rxBytes: [[1020, "10000000000"], [660, "12600000000"]] }] });
  assert.equal(m.wan[1].cells, "o".repeat(7) + "a".repeat(6) + "o".repeat(11));
});

test("TX counter growth also marks hours of traffic independently of RX", () => {
  const m = view({ lines: [FIBRE, { ...LTE, rxBytes: [[360, "200000000"], [180, "200000000"]],
    txBytes: [[360, "100000000"], [180, "200000000"]] }] });
  assert.equal(m.wan[1].cells, "o".repeat(18) + "a".repeat(3) + "o".repeat(3));
});

test("a counter in GiB uses binary units when estimating traffic", () => {
  const m = view({ lines: [FIBRE, { ...LTE, rxBytesUnit: "GiB", rxBytes: [[360, "1"], [300, "1.0022"]] }] });
  assert.equal(m.wan[1].cells, "o".repeat(18) + "a" + "o".repeat(5));
});

test("a counter in MB uses decimal units when estimating traffic", () => {
  const m = view({ lines: [FIBRE, { ...LTE, txBytesUnit: "MB", txBytes: [[360, "100"], [300, "102.2"], [240, "104.5"]] }] });
  assert.equal(m.wan[1].cells, "o".repeat(19) + "a" + "o".repeat(4));
});

test("a counter with an unknown unit is ignored while the other counter still works", () => {
  const m = view({ lines: [FIBRE, { ...LTE, rxBytesUnit: "unknown", rxBytes: [[360, "0"], [180, "300000000"]],
    txBytes: [[120, "0"], [60, "100000000"]] }] });
  assert.equal(m.wan[1].cells, "o".repeat(22) + "a" + "o");
});

test("a byte counter reset does not mark traffic, but later growth does", () => {
  const m = view({ lines: [FIBRE, { ...LTE, rxBytes: [[360, "2600000000"], [180, "0"], [120, "100000000"]] }] });
  assert.equal(m.wan[1].cells, "o".repeat(21) + "a" + "o".repeat(2));
});

test("lines without byte counters still use the route and throughput history", () => {
  const m = view({ lines: [FIBRE, { ...LTE, rates: [[1500, "0"], [360, "6000"], [180, "0"]] }, { description: "Spare" }] });
  assert.deepEqual(m.wan.map((l) => l.cells), ["a".repeat(24), "o".repeat(18) + "a".repeat(3) + "o".repeat(3), "o".repeat(24)]);
});

test("byte counter growth below the busy threshold leaves a line standing by", () => {
  const m = view({ lines: [FIBRE, { ...LTE, rxBytes: [[360, "100000000"], [180, "101000000"]] }] });
  assert.equal(m.wan[1].cells, "o".repeat(24));
});

test("the provider under a VPN is in use when the router names it", () => {
  const m = view({ lines: [{ ...VPN, priority: 64000 }, FIBRE, LTE], routeAttributes: { kind: "tunnel", provider_id: "GigabitEthernet1" } });
  assert.deepEqual(m.wan.map((l) => l.state), ["In use", "Ready"]);
  assert.equal(m.vpn[0].via, "via Backup 1");
});

test("details from the integration add devices, balancing and the line under a VPN", () => {
  const extras = { lines: {
    GigabitEthernet1: { devices: 5, shared: false }, UsbLte0: { devices: 0, shared: false },
    Wireguard2: { devices: 22, shared: false, via: "GigabitEthernet1" } } };
  const m = view({ lines: [FIBRE, LTE, VPN] }, { extras });
  assert.equal(row(m, "Village").devices, "5 devices + VPN");
  assert.equal(row(m, "LTE").devices, "");
  assert.deepEqual([row(m, "vpn").state, row(m, "vpn").devices, row(m, "vpn").via], ["In use", "22 devices", "via Primary"]);

  const both = { lines: { GigabitEthernet1: { devices: 12, shared: true }, UsbLte0: { devices: 12, shared: true } } };
  const balanced = view({ lines: [{ ...FIBRE, download: 64e6 }, { ...LTE, download: 36e6 }] }, { extras: both });
  assert.deepEqual(balanced.wan.map((l) => [l.state, l.share]), [["In use", "Balanced 64%"], ["In use", "Balanced 36%"]]);
  const idle = view({ lines: [FIBRE, LTE] }, { extras: both });
  assert.deepEqual(idle.wan.map((l) => l.share), ["Balanced", "Balanced"]);
});

test("a VPN that is not an uplink comes from the integration", () => {
  const extras = { lines: {}, tunnels: [{ id: "OpenVPN0", name: "Parents", type: "OpenVPN", up: true }, { id: "Wireguard5", name: "Old", type: "Wireguard", up: null }] };
  const m = view({ lines: [FIBRE] }, { extras });
  assert.deepEqual(m.vpn.map((l) => [l.name, l.type, l.state, l.cells]), [["Parents", "OpenVPN", "Connected", ""], ["Old", "WireGuard", "Off", ""]]);
});

test("port up without internet: what fails, for how long and who carries the traffic", () => {
  const m = view({ lines: [{ ...FIBRE, state: "off", attributes: PING, past: [[1500, "on", { ping_check_status: "pass" }], [24, "off"]] }, LTE],
    route: "UsbLte0", routePast: [[1500, "GigabitEthernet1"], [24, "UsbLte0"]] });
  assert.deepEqual([m.status, m.tone], ["On backup", "warn"]);
  assert.equal(m.say, "0670000000 - Village Broadband has had no internet for 24 min. Its port and address are fine, so it’s likely the provider.");
  assert.deepEqual([m.wan[0].state, m.wan[0].tone, m.wan[0].chain], ["No internet", "bad", ["ok", "ok", "no"]]);
  assert.equal(m.wan[0].role, "Primary");
  assert.equal(m.wan[1].state, "In use");
  assert.equal(m.wan[0].cells, "a".repeat(23) + "d");
  assert.deepEqual(log(m), [["No internet", "0670000000 - Village Broadband", "Now"]]);
});

test("port down points at the cable, a missing address at the provider", () => {
  const down = view({ lines: [{ ...FIBRE, state: "off", attributes: UNPLUGGED, past: [[1500, "on", { summary_layers: undefined }], [6, "off"]] }, LTE], route: "UsbLte0" });
  assert.equal(down.wan[0].state, "Port down");
  assert.match(down.say, /port has been down for 6 min\. Check the cable/);
  assert.deepEqual(down.wan[0].chain, ["no", "", ""]);
  const lease = view({ lines: [{ ...FIBRE, state: "off", attributes: { ...PENDING, public_ip: null }, past: [[1500, "on", { summary_layers: undefined }], [38, "off"]] }] });
  assert.deepEqual([lease.status, lease.tone, lease.wan[0].state], ["No internet", "bad", "No address"]);
  assert.match(lease.say, /has had no address for 38 min\. The port is fine/);
});

test("a short loss of the address is found although Connected stayed on", () => {
  const m = view({ lines: [{ ...FIBRE, past: [[1500, "on"], [120, "on", PENDING], [118, "on"]], sessions: [9000, 119] }, LTE],
    routePast: [[1500, "GigabitEthernet1"], [120, "UsbLte0"], [118, "GigabitEthernet1"]] });
  assert.deepEqual([m.status, m.tone], ["Online", "ok"]);
  assert.deepEqual(log(m), [["Lost its address", "0670000000 - Village Broadband", "2 min"]]);
  assert.equal(m.wan[0].cells[22], "w");
  assert.equal(m.wan[1].cells[22], "a");
  assert.equal(m.wan[1].cells[21], "o");
  assert.match(m.say, /^1 short problem (today |yesterday )?at \d\d:\d\d\. None since\.$/);
});

test("a reconnect shorter than a poll is visible by the session start", () => {
  const m = view({ lines: [{ ...FIBRE, sessions: [9000, 300] }] });
  assert.deepEqual(log(m), [["Reconnected", "0670000000 - Village Broadband", ""]]);
  const jitter = view({ lines: [{ ...FIBRE, sessions: [300.05, 300] }] });
  assert.deepEqual(log(jitter), []);
});

test("a restart explains every line it took down", () => {
  const blip = [[1500, "on"], [3, "off", UNPLUGGED], [1, "on"]];
  const m = view({ lines: [{ ...FIBRE, past: blip, sessions: [9000, 2] }, { ...LTE, sessions: [9000, 2] }], tunnels: [{ ...SITE, past: blip }],
    boots: [9000, 3], observationPast: [[1500, "current"], [4, "unreachable"], [2, "current"]] });
  assert.deepEqual(log(m), [["Router restarted", null, "2 min"]]);
  assert.equal(m.say, "The router restarted 3 min ago. All lines are back.");
  assert.equal(m.wan[0].cells[23], "w");
});

test("restarts of Home Assistant are not outages", () => {
  const gap = [[1500, "on"], [300, "unavailable", {}], [297, "on"]];
  const m = view({ lines: [{ ...FIBRE, past: gap }], tunnels: [{ ...SITE, past: gap }], observationPast: [[1500, "current"], [300, "unavailable"], [297, "current"]] });
  assert.deepEqual([m.say, log(m)], ["No problems in 24 h.", []]);
  assert.equal(m.wan[0].cells, "a".repeat(24));
});

test("a failed VPN is a problem of its own and says where its devices went", () => {
  const broken = { ...VPN, state: "off", attributes: { link_state: "up" }, past: [[1500, "on"], [4, "off"]] };
  const extras = { lines: { GigabitEthernet1: { devices: 27 }, Wireguard2: { devices: 0, moved: 22, to: "GigabitEthernet1" } } };
  const m = view({ lines: [{ ...FIBRE, description: "Fibre" }, broken] }, { extras });
  assert.deepEqual([m.status, m.tone, m.vpn[0].state], ["VPN down", "warn", "No answer"]);
  assert.equal(m.say, "vpn-nl121 has been down for 4 min. Its 22 devices now use Fibre without VPN.");
  const site = view({ lines: [FIBRE], tunnels: [{ ...SITE, state: "off", past: [[1500, "on"], [9, "off"]] }] });
  assert.deepEqual([site.status, site.say], ["Tunnel down", "office has been down for 9 min."]);
});

test("a failed standby line is named, a line down all day stays quiet", () => {
  const spare = (minutes) => ({ ...LTE, state: "off", attributes: UNPLUGGED, past: minutes > 1440 ? [[1500, "off"]] : [[1500, "on", { summary_layers: undefined }], [minutes, "off"]] });
  const fresh = view({ lines: [FIBRE, spare(30)] });
  assert.deepEqual([fresh.status, fresh.tone, fresh.wan[1].tone], ["One line down", "warn", "bad"]);
  const old = view({ lines: [FIBRE, spare(2000)] });
  assert.deepEqual([old.status, old.wan[1].tone, old.wan[1].state, old.say], ["Online", "off", "Port down", "No problems in 24 h."]);
  assert.equal(old.wan[1].cells, "n".repeat(24));
  const main = view({ lines: [{ ...FIBRE, ...spare(2000), description: "Main" }, LTE], route: "UsbLte0" });
  assert.deepEqual([main.status, main.say], ["On backup", "Main port has been down for over 24 h. Check the cable and the provider’s box."]);
});

test("lines switched off on purpose are shown as off and never as a problem", () => {
  const m = view({ lines: [FIBRE, { ...LTE, state: "off", attributes: { link_state: "down", summary_layers: { conf: "disabled", link: "disabled" } } }], tunnels: [{ ...SITE, state: "off", off: true }] });
  assert.deepEqual([m.status, m.wan[1].state, m.wan[1].tone, m.vpn[0].state], ["Online", "Off", "off", "Off"]);
  assert.deepEqual(m.events, []);
});

test("without fresh router data nothing is claimed", () => {
  const m = view({ observation: "unreachable", observationPast: [[1500, "current"], [6, "unreachable"]] });
  assert.deepEqual([m.status, m.tone, m.wan[0].state], ["No data", "dim", "Unknown"]);
  assert.equal(m.say, "The router has not answered for 6 min. It may be off or restarting.");
  assert.deepEqual(log(m), [["Router not answering", null, "Now"]]);
  const line = view({ lines: [{ ...FIBRE, state: "unavailable" }] });
  assert.equal(line.wan[0].state, "Unknown");
  assert.equal(line.status, "No data");
});

test("traffic that moved without a failure is still told", () => {
  const m = view({ lines: [FIBRE, LTE], routePast: [[1500, "GigabitEthernet1"], [200, "UsbLte0"], [180, "GigabitEthernet1"]] });
  assert.deepEqual(log(m), [["Traffic moved here", "LTE antenna", "20 min"]]);
});

test("Ethernet ports join the problems on request", () => {
  const spec = { ports: [{ label: "2", past: [[1500, "up"], [200, "down"], [190, "up"]] }, { label: "3", state: "down" }] };
  assert.deepEqual(log(view(spec)), []);
  assert.deepEqual(log(view(spec, { config: { ports: true } })), [["Port 2 lost its link", null, "10 min"]]);
});

test("several finished problems are summed up with their hours", () => {
  const past = [[1500, "on"], [600, "off", PING], [599, "on"], [580, "off", PING], [578, "on"], [570, "off", PING], [569, "on"]];
  const m = view({ lines: [{ ...FIBRE, past }] });
  assert.match(m.say, /^3 short problems .*\d\d:\d\d–\d\d:\d\d\. None since\.$/);
  const long = view({ lines: [{ ...FIBRE, past: [[1500, "on"], [600, "off", PING], [540, "on"]] }] });
  assert.match(long.say, /^1 problem .*at \d\d:\d\d, 1 h long\. None since\.$/);
  assert.equal(long.wan[0].cells.includes("d"), true);
});

test("without history the card makes no promise about the past", () => {
  const m = view({ lines: [FIBRE] }, { history: false });
  assert.deepEqual([m.status, m.say, m.wan[0].cells], ["Online", "", ""]);
  const down = view({ lines: [{ ...FIBRE, state: "off", attributes: PING, past: [[12, "off"]] }] }, { history: false });
  assert.match(down.say, /no internet for 12 min/);
});

test("speed, uptime, address and errors are optional", () => {
  const spec = { lines: [{ ...FIBRE, download: 14.2e6, upload: 360e3, sessions: [9000] }] };
  const extras = { lines: { GigabitEthernet1: { devices: 1, errors: 3 } } };
  const html = (config) => markup(view(spec, { extras, config }), config);
  const plain = html({});
  for (const text of ["Mbit/s", "Up 6 d", "192.0.2.1", "errors"]) assert.ok(!plain.includes(text), text);
  const full = html({ speed: true, uptime: true, address: true, errors: true });
  for (const text of ["↓ 14 ↑ 0.4 Mbit/s", "Up 6 d 6 h", "192.0.2.1", "3 errors"]) assert.ok(full.includes(text), text);
  const bare = html({ timeline: false, problems: false });
  assert.ok(!bare.includes('class="cells"') && !bare.includes("Last problems"));
});

test("markup escapes names, opens entities and describes itself to screen readers", () => {
  const html = markup(view({ lines: [{ ...FIBRE, description: "<b>Fibre</b>" }] }), {});
  assert.ok(html.includes("&#60;b&#62;Fibre") && !html.includes("<b>Fibre"));
  assert.ok(html.includes('data-open="binary_sensor.home_line1" aria-expanded="false"'));
  assert.ok(html.includes('aria-label="Last 24 hours: no problems"'));
  assert.match(markup(null, {}), /No Keenetic router found/);
});

test("only the needed entities are watched and read from history", () => {
  const hass = home({ lines: [FIBRE], tunnels: [SITE], ports: [{ label: "2" }] });
  const w = watched(discover(hass, {}), {});
  assert.ok(w.detailed.includes("binary_sensor.home_line1") && w.detailed.includes("binary_sensor.home_tunnel1"));
  assert.ok(w.plain.includes("sensor.home_route") && w.plain.includes("sensor.home_line1_download"));
  assert.ok(!w.plain.includes("sensor.home_port_2") && !w.plain.includes("sensor.home_line1_upload"));
  assert.ok(watched(discover(hass, {}), { ports: true }).plain.includes("sensor.home_port_2"));
});

test("enabled byte counters are watched as plain entities", () => {
  const hass = home({ lines: [FIBRE, { ...LTE, rxBytes: [[360, "0"]], txBytes: [[360, "0"]] }] });
  const w = watched(discover(hass, {}), {});
  for (const id of ["sensor.home_line2_rx_bytes", "sensor.home_line2_tx_bytes"]) {
    assert.ok(w.plain.includes(id));
    assert.ok(!w.detailed.includes(id));
  }
});

test("the editor form keeps defaults and foreign options out of the configuration", () => {
  const config = { type: "custom:keenetic-internet-card", router: "home", speed: true, names: { "binary_sensor.home_line1": "Fibre" }, grid_options: { columns: 6 } };
  assert.deepEqual(fromForm(config, toForm(config)), config);
  assert.deepEqual(fromForm({ type: "x" }, { ...toForm({}), vpn: false, "name binary_sensor.a": " " }), { type: "x", vpn: false });
  assert.deepEqual(toForm({}).timeline, true);
});

test("durations read naturally", () => {
  assert.deepEqual([0.4, 24, 60, 135, 1440, 9000].map(span), ["1 min", "24 min", "1 h", "2 h 15 min", "1 d", "6 d 6 h"]);
});

test("the site name set on the router titles the card, a name in the card settings wins", () => {
  const extras = { site: "Lake house", lines: {} };
  assert.equal(view({}, { extras }).name, "Lake house");
  assert.equal(view({}, { extras: { site: null, lines: {} } }).name, "Home");
  assert.equal(view({}, { extras, config: { name: "Cabin" } }).name, "Cabin");
});

test("a reconnect lasts as long as the traffic was away", () => {
  const m = view({ lines: [{ ...FIBRE, sessions: [9000, 120] }, LTE], routePast: [[1500, "GigabitEthernet1"], [122, "UsbLte0"], [119, "GigabitEthernet1"]] });
  assert.deepEqual(log(m), [["Reconnected", "0670000000 - Village Broadband", "3 min"]]);
});

test("a line with traffic in the last hour is in use through a quiet minute", () => {
  const rates = (minutes) => [[1500, "2000000"], [minutes, "0"]];
  const states = [20, 90].map((minutes) => view({ lines: [FIBRE, { ...LTE, rates: rates(minutes) }] }).wan[1].state);
  assert.deepEqual(states, ["In use", "Ready"]);
});

test("Ethernet ports never count as internet problems in the headline", () => {
  const spec = { ports: [{ label: "2", past: [[1500, "up"], [200, "down"], [190, "up"]] }] };
  assert.equal(view(spec, { config: { ports: true } }).say, "No problems in 24 h.");
});

test("problems on both sides of midnight name the last one", () => {
  const past = [[1500, "on"], [1380, "off", PING], [1379, "on"], [5, "off", PING], [4, "on"]];
  assert.match(view({ lines: [{ ...FIBRE, past }] }).say, /^2 short problems in 24 h, the last one at \d\d:\d\d\.$/);
});

test("a site-to-site tunnel is connected, its traffic is not counted as internet use", () => {
  const hass = home({ lines: [FIBRE], tunnels: [SITE] });
  hass.entities["sensor.home_tunnel_rx"] = { entity_id: "sensor.home_tunnel_rx", device_id: "home_tunnel1", platform: "keenetic_router_pro" };
  hass.states["sensor.home_tunnel_rx"] = { entity_id: "sensor.home_tunnel_rx", state: "900000", last_updated: new Date(NOW - 60000).toISOString(),
    attributes: { device_class: "data_rate", unit_of_measurement: "bit/s", icon: "mdi:download-network" } };
  assert.equal(model(discover(hass, {}), hass, { history: hass.history, now: NOW }).vpn[0].state, "Connected");
});

test("only the last 24 hours and the lines on the card count", () => {
  const blip = [[1500, "on"], [300, "off", PING], [299, "on"]];
  const hass = home({ lines: [FIBRE, { ...LTE, past: blip }] });
  hass.history["sensor.home_line1_uptime"] = [{ s: new Date((ago(9000)) * 1000).toISOString(), lu: ago(1500) }, { s: new Date(ago(1460) * 1000).toISOString(), lu: ago(1459) }];
  hass.states["sensor.home_line1_uptime"].state = new Date(ago(1460) * 1000).toISOString();
  const say = (config) => model(discover(hass, config), hass, { config, history: hass.history, now: NOW }).say;
  assert.match(say({}), /^1 short problem /);
  assert.equal(say({ hide: ["binary_sensor.home_line2"] }), "No problems in 24 h.");
  const hidden = view({ lines: [FIBRE, { ...LTE, state: "off", attributes: PING, past: [[1500, "on"], [30, "off"]] }] }, { config: { hide: ["binary_sensor.home_line2"] } });
  assert.equal(hidden.status, "Online");
});

test("a router that Home Assistant has not loaded is not called incomplete", () => {
  const m = view({ observation: "unavailable", lines: [{ ...FIBRE, state: "unavailable" }] });
  assert.deepEqual([m.status, m.say], ["No data", "Home Assistant is not connected to the router."]);
  assert.equal(view({ observation: "delayed" }).say, "The last answer from the router was incomplete.");
});

test("a VPN row opens something even when the default route sensor is disabled", () => {
  const hass = home({ lines: [FIBRE] });
  delete hass.entities["sensor.home_route"];
  const m = model(discover(hass, {}), hass, { extras: { lines: {}, tunnels: [{ id: "OpenVPN0", name: "Parents", type: "OpenVPN", up: true }] }, now: NOW });
  assert.equal(m.vpn[0].id, "sensor.home_observation");
});

const defined = {};
const node = () => ({ classList: { toggle() {} }, querySelectorAll: () => [], innerHTML: "" });
globalThis.HTMLElement = class {
  isConnected = true;
  attachShadow() {
    this.box = node();
    this.shadowRoot = { set innerHTML(_) {}, querySelector: () => this.box, addEventListener() {}, activeElement: null };
    return this.shadowRoot;
  }
};
globalThis.customElements = { get: (name) => defined[name], define: (name, type) => { defined[name] = type; } };
await import("../../custom_components/keenetic_router_pro/frontend/keenetic-router-pro-card.js?element");
delete globalThis.HTMLElement;
delete globalThis.customElements;

/** The real element with a Home Assistant that answers when told to. */
function element(hass, config) {
  const waiting = [];
  const card = new defined["keenetic-internet-card"]();
  card.setConfig(config);
  card.hass = { ...hass, callWS: (message) => new Promise((resolve, reject) => { waiting.push([message, resolve, reject]); }) };
  const answer = async (fail = false) => {
    const asked = waiting.splice(0);
    for (const [message, resolve, reject] of asked) {
      if (fail && message.entity_ids) reject(new Error("recorder"));
      else resolve(message.entry_id ? { owner: message.entry_id, lines: {}, tunnels: [] } : Object.fromEntries(message.entity_ids.map((id) => [id, hass.history[id] ?? []])));
    }
    await new Promise((resolve) => { setTimeout(resolve); });
    return asked.map(([message]) => message).filter((message) => message.start_time);
  };
  return { card, answer };
}
const reach = (message) => (Date.parse(message.end_time) - Date.parse(message.start_time)) / 86400000;

test("changing the router while its data loads never shows or keeps the other router's data", async () => {
  const [a, b] = [home({ key: "flat", name: "Flat" }), home({ key: "home", name: "Home" })];
  const both = Object.fromEntries(["entities", "devices", "states", "history"].map((k) => [k, { ...a[k], ...b[k] }]));
  const { card, answer } = element({ ...a, ...both }, { router: "flat" });
  card.setConfig({ router: "home" });
  await answer();
  assert.notEqual(card._extras?.owner, "ENTRYFLAT");
  await answer();
  assert.equal(card._extras?.owner, "ENTRYHOME");
  assert.ok(Object.keys(card._history ?? {}).includes("sensor.home_route"));
  assert.ok(!Object.keys(card._history).some((id) => id.includes("flat")));
});

test("a week of history is read only after a tap asks for it", async () => {
  const { card, answer } = element(home({ lines: [FIBRE] }), { router: "home" });
  assert.ok((await answer()).every((m) => reach(m) === 1));
  card._tap({ days: "7" });
  const asked = await answer();
  assert.ok(asked.length && asked.every((m) => reach(m) > 6 && reach(m) <= 7.1));
  assert.equal(card._days, 7);
  assert.match(card.box.innerHTML, /cells week/);
  card._tap({ days: "1" });
  assert.deepEqual(await answer(), []);
  assert.doesNotMatch(card.box.innerHTML, /cells week/);
  card._tap({ open: "binary_sensor.home_line1" });
  assert.match(card.box.innerHTML, /Open in Home Assistant/);
  card._tap({ open: "binary_sensor.home_line1" });
  assert.doesNotMatch(card.box.innerHTML, /Open in Home Assistant/);
});

test("a tap during the first load still brings the week, a failed week keeps the day", async () => {
  const { card, answer } = element(home({ lines: [FIBRE] }), { router: "home" });
  card._tap({ days: "7" });
  await answer();
  assert.equal(card._days, 1);
  await answer(true);
  assert.ok(card._history);
  assert.equal(card._view.week, false);
  assert.deepEqual(await answer(), []);
  assert.match(card.box.innerHTML, /data-days="1" aria-pressed="true"/);
});

// ------------------------------------------------- week, traffic, open, short
const LOCAL = new Date(2026, 11, 19, 18, 0, 0).getTime();
const minutesAgo = (d, h, m = 0) => (LOCAL - new Date(2026, 11, d, h, m).getTime()) / 60000;
/** The same view with `now` at 18:00 local time on a Saturday and a week of history. */
const week = (spec, { config = {}, extras = null, view: chosen = { week: true }, days = 7 } = {}) => {
  const hass = home(spec, { now: LOCAL });
  return model(discover(hass, config), hass, { config, extras, history: hass.history, now: LOCAL, days, view: chosen });
};
const GB = 1e9;

test("the week has four parts a day, today is last and its future is empty", () => {
  const m = week({ routePast: [[20000, "GigabitEthernet1"]], lines: [{ ...FIBRE, past: [[20000, "on"], [minutesAgo(16, 19, 58), "off", PING], [minutesAgo(16, 20), "on"]] }] });
  assert.equal(m.wan[0].cells, "a".repeat(12) + "aaaw" + "a".repeat(8) + "aaaf");
  assert.deepEqual(m.axis, ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"]);
  assert.equal(m.say, "1 short problem in 7 days, Wed 19:58.");
  assert.deepEqual(m.events.map((e) => [e.time, e.text, e.length]), [["Wed 19:58", "No internet", "2 min"]]);
  assert.equal(m.status, "Online");
});

test("the sentence about the week names the worst day or the last problem", () => {
  const blips = (list) => [[20000, "on"], ...list.flatMap(([d, h]) => [[minutesAgo(d, h), "off", PING], [minutesAgo(d, h, 2), "on"]])];
  const say = (list) => week({ lines: [{ ...FIBRE, past: blips(list) }] }).say;
  assert.equal(say([]), "No problems in 7 days.");
  assert.equal(say([[14, 9], [16, 9], [16, 11], [16, 13]]), "4 short problems in 7 days, 3 of them on Wed.");
  assert.equal(say([[14, 9], [16, 9]]), "2 short problems in 7 days, last Wed 09:00.");
  const long = [[20000, "on"], [minutesAgo(14, 9), "off", PING], [minutesAgo(14, 11), "on"]];
  assert.equal(week({ lines: [{ ...FIBRE, past: long }] }).say, "1 problem in 7 days, Mon 09:00, 2 h long.");
});

test("a week promises no more days than Home Assistant remembers", () => {
  const rows = [[minutesAgo(17, 6), "on"]];
  const m = week({ lines: [{ ...FIBRE, past: rows }] });
  assert.equal(m.wan[0].cells.slice(0, 16), "n".repeat(16));
  assert.equal(m.say, "No problems in 3 days.");
});

test("the week never changes what is wrong now, and today's view ignores older days", () => {
  const past = [[20000, "on"], [minutesAgo(16, 9), "off", PING], [minutesAgo(16, 11), "on"]];
  const today = week({ lines: [{ ...FIBRE, past }] }, { view: {} });
  assert.deepEqual([today.say, today.events, today.wan[0].cells], ["No problems in 24 h.", [], "a".repeat(24)]);
  const down = { lines: [{ ...FIBRE, state: "off", attributes: PING, past: [[20000, "on"], [24, "off"]] }, LTE] };
  const [day, whole] = [{}, { week: true }].map((v) => week(down, { view: v }));
  assert.deepEqual([whole.status, whole.say, whole.level], [day.status, day.say, day.level]);
  assert.match(whole.say, /no internet for 24 min/);
});

test("the switch waits for the week to load and is gone without history", () => {
  const m = week({}, { days: 1 });
  assert.equal(m.wan[0].cells.length, 24);
  const html = markup(m, {});
  assert.match(html, /data-days="7" aria-pressed="true"/);
  assert.ok(!markup(week({}, { config: { week: false } }), { week: false }).includes("data-days"));
  assert.ok(!markup(week({}, { config: { timeline: false } }), { timeline: false }).includes("data-days"));
  assert.ok(!markup(view({}, { history: false }), {}).includes("data-days"));
});

test("bar height follows the traffic of all lines on one scale", () => {
  const m = view({ lines: [{ ...FIBRE, rxBytes: [[1500, "0"], [121, "0"], [120, String(4 * GB)], [61, String(4 * GB)], [60, String(5 * GB)]] },
    { ...LTE, rxBytes: [[1500, "0"], [1400, "90000000"]] }] });
  const [fibre, lte] = m.wan;
  assert.equal(Math.max(...fibre.bars), 24);
  assert.equal(fibre.bars.filter((h) => h > 7).length, 2);
  assert.equal(fibre.traffic, "5.0 GB in 24 h");
  assert.ok(lte.bars.every((h) => h === 7));
  assert.equal(lte.traffic, "");
  const off = view({ lines: [{ ...FIBRE, rxBytes: [[1500, "0"], [120, String(4 * GB)]] }] }, { config: { traffic: false } }).wan[0];
  assert.deepEqual([off.bars, off.traffic], [null, ""]);
  assert.equal(view({ lines: [FIBRE] }).wan[0].bars, null);
});

test("a jump of the counter belongs to the last minute, only one step can be older", () => {
  const m = view({ lines: [{ ...FIBRE, rxBytes: [[1500, "0"], [660, "0"], [60, String(6 * GB)]] }] });
  const { bars } = m.wan[0];
  assert.equal(bars.filter((h) => h > 7).length, 1);
  assert.equal(bars.indexOf(24), 22);
});

test("a restarted counter counts from zero", () => {
  const m = view({ lines: [{ ...FIBRE, rxBytes: [[1500, String(9 * GB)], [180, String(9 * GB)], [120, String(2 * GB)]] }] });
  assert.equal(m.wan[0].traffic, "2.0 GB in 24 h");
});

test("a tapped line opens in place with its week", () => {
  const id = "binary_sensor.home_line1";
  const spec = { lines: [{ ...FIBRE, download: 14.2e6, sessions: [9000], rxBytes: [[20000, "0"], [minutesAgo(16, 9), "0"], [minutesAgo(16, 9, 1), String(3 * GB)]],
    past: [[20000, "on"], [minutesAgo(16, 9), "off", PING], [minutesAgo(16, 9, 2), "on"]] }] };
  const m = week(spec, { view: { open: id } });
  const { more } = m.wan[0];
  assert.deepEqual(more.facts, [["Now", "↓ 14 ↑ 0 Mbit/s"], ["Connected for", "6 d 6 h"], ["Address", "192.0.2.1"], ["Last 24 h", "under 100 MB"], ["Last 7 days", "3.0 GB"]]);
  assert.deepEqual(more.days.map((d) => d.day), ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"]);
  assert.equal(more.last, "Last problem: no internet, Wed 09:00");
  const html = markup(m, {});
  assert.match(html, new RegExp(`data-open="${id}" aria-expanded="true"`));
  assert.ok(html.includes(`data-id="${id}"`) && html.includes("Open in Home Assistant") && html.includes("3.0 GB"));
  assert.equal(week(spec, { view: { open: id }, days: 1 }).wan[0].more.days, null);
  assert.ok(!markup(week(spec, { view: {} }), {}).includes("Open in Home Assistant"));
  const plain = markup(week(spec, { config: { expand: false }, view: { open: id } }), { expand: false });
  assert.ok(plain.includes(`data-id="${id}"`) && !plain.includes("data-open"));
});

test("traffic joins the first row that has room and never pushes the route badge away", () => {
  const rxBytes = [[1500, "0"], [120, String(4 * GB)]];
  const html = (lines, extras = null) => markup(view({ lines }, { extras }), {}).split('<div class="sub">').slice(1).map((x) => x.split("</div>")[0].replace(/<[^>]*>/g, ""));
  const use = { lines: { GigabitEthernet1: { devices: 5 }, UsbLte0: { devices: 1 } } };
  assert.deepEqual(html([{ ...FIBRE, rxBytes }, { ...LTE, rxBytes }], use), ["PrimaryDefault route", "5 devices · 4.0 GB in 24 h", "Backup 1 · 1 device · 4.0 GB in 24 h"]);
  assert.deepEqual(html([FIBRE, { ...VPN, rxBytes }]).slice(1), ["WireGuard · Backup 1 · 4.0 GB in 24 h"]);
});

test("lines that are switched off fold into one row", () => {
  const off = { state: "off", attributes: { link_state: "down", summary_layers: { conf: "disabled" } } };
  const spec = { lines: [FIBRE, { ...LTE, ...off }, { ...VPN, ...off }] };
  const words = (html) => html.replace(/<\/?span[^>]*>/g, "");
  const shut = words(markup(view(spec), {}));
  assert.ok(shut.includes("1 line is off: LTE antenna") && shut.includes("1 VPN is off: vpn-nl121"));
  assert.ok(!shut.includes("Backup 1"));
  const open = markup(week(spec, { view: { unfold: true } }), {});
  assert.ok(open.includes("Backup 1") && open.includes('aria-expanded="true"'));
  assert.ok(markup(view(spec, { config: { expand: false } }), { expand: false }).includes("Backup 1"));
});

test("the short card lists names and opens only what is broken", () => {
  const config = { short: true };
  const extras = { lines: { GigabitEthernet1: { devices: 5 } } };
  const calm = markup(view({ lines: [FIBRE, LTE, VPN] }, { config, extras }), config);
  for (const text of ['class="cells', "data-days", "Primary", "Last problems", 'class="group"']) assert.ok(!calm.includes(text), text);
  for (const text of ["Village", "5 devices", "Ready", "vpn-nl121"]) assert.ok(calm.includes(text), text);
  const bad = markup(view({ lines: [{ ...FIBRE, state: "off", attributes: PING, past: [[1500, "on"], [24, "off"]] }, LTE], route: "UsbLte0" }, { config, extras }), config);
  assert.equal(bad.split('class="cells').length - 1, 1);
  assert.ok(bad.includes("Primary") && bad.includes("No internet") && !bad.includes("Backup 1"));
  assert.equal(toForm({}).short, false);
});
