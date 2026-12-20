import assert from "node:assert/strict";
import test from "node:test";
import { age, discover, fromForm, layout, markup, model, nameColumn, shortName, summary, toForm } from
  "../../custom_components/keenetic_router_pro/frontend/keenetic-router-pro-card.js";
import { home, long, NOW, outage, small } from "./fixture.mjs";

const measure = (text, size) => text.length * size * 0.53;
const view = (routers, config = {}) => {
  const hass = home(routers);
  return { hass, ...model(discover(hass, config), hass, config, NOW) };
};
const site = (m, name) => m.sites.find((s) => s.name === name);

test("finds routers, uplinks, tunnels and mesh nodes without configuration", () => {
  const m = view(small());
  assert.deepEqual(m.sites.map((s) => s.name), ["Flat", "Home", "Office"]);
  assert.deepEqual(site(m, "Home").lines.map((l) => l.name), ["Fibre", "LTE"]);
  assert.deepEqual(m.links.map((l) => [l.kind, l.name, l.status]), [
    ["tunnel", "Home–Office", "Tunnel up"], ["mesh", "Loft", "Mesh up"]]);
  assert.equal(summary(m).text, "3 of 3 online");
  assert.equal(m.updates.length, 0);
});

test("configuration chooses, orders, renames and hides", () => {
  const m = view(small(), {
    routers: ["sensor.office_route", "sensor.home_observation"],
    names: { "sensor.office_route": "HQ", "binary_sensor.home_line2": "Mobile", "binary_sensor.home_mesh1": "Attic" },
    hide: ["binary_sensor.office_line3"],
  });
  assert.deepEqual(m.sites.map((s) => s.name), ["HQ", "Home"]);
  assert.equal(m.sites[0].active.name, "VPN");
  assert.deepEqual(m.sites[0].lines.map((l) => l.name), ["Line 1"]);
  assert.equal(m.sites[1].lines[1].name, "Mobile");
  assert.equal(m.links[1].name, "Attic");
});

test("provider names lose contract numbers and the generic prefix", () => {
  assert.equal(shortName("0670000000 - Village Broadband"), "Village Broadband");
  assert.equal(shortName("ISP - Example - 093-000-00-00"), "Example");
  assert.equal(shortName("vpn-nl121"), "vpn-nl121");
  assert.equal(shortName("093-000-00-00"), "093-000-00-00");
});

test("a failed main line shows the backup in use and how long the line is down", () => {
  const m = view(outage("backup")(small));
  const s = site(m, "Home");
  assert.equal(s.up, true);
  assert.equal(s.active.name, "LTE");
  assert.equal(s.backup, true);
  assert.equal(s.detail, "Fibre down");
  assert.equal(s.age, "24 min");
  assert.deepEqual(summary(m), { text: "3 of 3 online", tone: "ok" });
});

test("a silent router is unknown, not offline, whatever its last readings say", () => {
  const m = view(outage("unreachable")(small));
  const s = site(m, "Flat");
  assert.equal(s.up, null);
  assert.equal(s.status, "Router unreachable");
  assert.equal(s.detail, "Internet unknown");
  assert.equal(s.age, "6 min");
  assert.deepEqual(summary(m), { text: "2 online · 1 unknown", tone: "unknown" });
});

test("several faults keep their own place, state and age", () => {
  const m = view(outage("many")(small));
  assert.equal(site(m, "Flat").status, "No internet");
  assert.equal(site(m, "Flat").age, "38 min");
  assert.deepEqual(m.links.map((l) => [l.name, l.status, l.age]), [
    ["Home–Office", "Tunnel down", "8 min"], ["Loft", "Mesh offline", "12 min"]]);
  assert.deepEqual(summary(m), { text: "2 online · 1 offline", tone: "bad" });
});

test("no internet is dated by the last line that failed", () => {
  const down = (age) => ({ state: "off", age });
  const m = view(small({ home: { route: { state: "no_route" }, lines: [
    { iface: "GigabitEthernet1", description: "Fibre", ...down(90) },
    { iface: "UsbLte0", description: "LTE", type: "UsbLte", ...down(15) }] } }));
  assert.equal(site(m, "Home").detail, "All lines down");
  assert.equal(site(m, "Home").age, "15 min");
});

test("a standby line that fails is reported while the main line works", () => {
  const m = view(small({ home: { lines: [{ iface: "GigabitEthernet1", description: "Fibre" },
    { iface: "UsbLte0", description: "LTE", type: "UsbLte", state: "off", age: 200 }] } }));
  const s = site(m, "Home");
  assert.equal(s.up, true);
  assert.equal(s.backup, false);
  assert.equal(s.detail, "LTE down");
  assert.equal(s.age, "3 h 20 min");
});

test("a line switched off on purpose is left out and is no fault", () => {
  const m = view(small({ home: { lines: [{ iface: "GigabitEthernet1", description: "Fibre" },
    { iface: "UsbLte0", description: "LTE", state: "off", disabled: true }] } }));
  assert.deepEqual(site(m, "Home").lines.map((l) => l.name), ["Fibre"]);
  assert.equal(site(m, "Home").problem, false);
});

test("leaving the VPN route for a provider names the failed VPN", () => {
  const office = small()[0];
  const m = view(small({ office: {
    route: { state: "Vlan5", kind: "provider", label: "Line 1", provider_id: "Vlan5" },
    lines: [{ ...office.lines[0], state: "off", age: 5 }, ...office.lines.slice(1)] } }));
  const s = site(m, "Office");
  assert.equal(s.active.name, "Line 1");
  assert.equal(s.detail, "VPN down");
  assert.equal(s.age, "5 min");
});

test("an idle VPN uplink is not drawn as a line", () => {
  const m = view(small({ home: { lines: [{ iface: "GigabitEthernet1", description: "Fibre" },
    { iface: "Wireguard2", description: "VPN", type: "Wireguard", role: "Backup connection 1" }] } }));
  assert.deepEqual(site(m, "Home").lines.map((l) => l.name), ["Fibre"]);
});

test("a tunnel the router no longer has is skipped, an unmatched one keeps its own name", () => {
  const m = view(small({
    office: { tunnels: [{ name: "(unnamed)", state: "unavailable", restored: true }] },
    home: { tunnels: [{ name: "to-cloud", local: "100.64.0.2", remote: "203.0.113.5" }] } }));
  assert.deepEqual(m.links.filter((l) => l.kind === "tunnel").map((l) => l.name), ["Home: to-cloud"]);
});

test("a tunnel between two known ends is one link even after its addresses disappear", () => {
  const gone = { tunnels: [{ name: "site-2-site", state: "off", age: 8 }] };
  const m = view(small({ office: gone, home: gone }));
  assert.deepEqual(m.links.filter((l) => l.kind === "tunnel").map((l) => [l.name, l.status]), [["Home–Office", "Tunnel down"]]);
});

test("firmware updates are listed without raising an alarm", () => {
  const m = view(small({ home: { update: true }, flat: { update: true } }));
  assert.deepEqual(m.updates.map((u) => u.name), ["Flat", "Home"]);
  assert.equal(summary(m).tone, "ok");
});

test("an outage that started before Home Assistant did is a lower bound", () => {
  const states = { a: { state: "off", last_changed: new Date(NOW - 30 * 60000).toISOString() },
    old: { state: "x", last_changed: new Date(NOW - 31 * 60000).toISOString() } };
  assert.equal(age(["a"], { states }, NOW), "over 30 min");
  states.old.last_changed = new Date(NOW - 9000 * 60000).toISOString();
  assert.equal(age(["a"], { states }, NOW), "30 min");
  assert.equal(age(["a"], { states }, NOW + 3 * 86400000), "3 d 0 h");
  assert.equal(age(["missing"], { states }, NOW), "");
});

test("the route sensor being unavailable falls back to the line that carries traffic", () => {
  const hass = home(small());
  hass.states["sensor.home_route"].state = "unavailable";
  hass.states["sensor.home_route"].attributes = {};
  let s = site(model(discover(hass, {}), hass, {}, NOW), "Home");
  assert.equal(s.status, "Route unknown");
  hass.states["binary_sensor.home_line1"].attributes.defaultgw = true;
  s = site(model(discover(hass, {}), hass, {}, NOW), "Home");
  assert.equal(s.active.name, "Fibre");
});

test("a hidden backup still counts, and is drawn while it carries the traffic", () => {
  const routers = outage("backup")(small);
  const hide = ["binary_sensor.home_line2"];
  const s = site(view(routers, { hide }), "Home");
  assert.equal(s.up, true);
  assert.equal(s.active.name, "LTE");
  assert.deepEqual(s.lines.map((l) => l.name), ["Fibre", "LTE"]);
  assert.deepEqual(site(view(small(), { hide }), "Home").lines.map((l) => l.name), ["Fibre"]);
});

test("several default routes name no line as the one in use", () => {
  const hass = home(small({ home: { route: { state: "multiple_defaults" } } }));
  for (const i of [1, 2]) hass.states[`binary_sensor.home_line${i}`].attributes.defaultgw = true;
  assert.equal(site(model(discover(hass, {}), hass, {}, NOW), "Home").active ?? null, null);
});

test("a backup is recognised by priority when the router calls it the default connection", () => {
  const hass = home(outage("backup")(small));
  const label = (i, role_label) => { hass.states[`binary_sensor.home_line${i}`].attributes.role_label = role_label; };
  label(1, "Backup connection 1");
  label(2, "Default connection");
  const s = site(model(discover(hass, {}), hass, {}, NOW), "Home");
  assert.equal(s.active.name, "LTE");
  assert.equal(s.backup, true);
});

test("a router with two tunnels is paired by both ends, in any order", () => {
  const tunnels = [
    { name: "Branch", local: "192.0.2.1", remote: "198.51.100.1" },
    { name: "Cloud", local: "192.0.2.1", remote: "203.0.113.1", state: "off" },
  ];
  for (const own of [tunnels, [...tunnels].reverse()]) {
    const m = view([{ key: "hub", name: "Hub", tunnels: own },
      { key: "office", name: "Office", tunnels: [{ name: "HQ", local: "198.51.100.1", remote: "192.0.2.1" }] }]);
    assert.deepEqual(Object.fromEntries(m.links.map((l) => [l.name, l.status])),
      { "Hub–Office": "Tunnel up", "Hub: Cloud": "Tunnel down" });
  }
});

// Drawing ---------------------------------------------------------------

const boxes = (d) => d.labels.map((l) => {
  const w = Math.min(l.width, l.max);
  return { text: l.text, l: l.x - w / 2, r: l.x + w / 2, t: l.y - 9, b: l.y + 9 };
});

function assertClean(d, width, where) {
  const all = boxes(d);
  for (const b of all) {
    assert.ok(b.l >= 10 && b.r <= width - 10, `${where}: "${b.text}" leaves the drawing (${b.l}..${b.r} of ${width})`);
    assert.ok(b.t >= -4 && b.b <= d.height + 4, `${where}: "${b.text}" leaves the row`);
  }
  for (const a of all) for (const b of all) {
    if (a !== b) assert.ok(a.r <= b.l || b.r <= a.l || a.b <= b.t + 4 || b.b <= a.t + 4, `${where}: "${a.text}" overlaps "${b.text}"`);
  }
}

test("labels never overlap or leave the drawing, for short and long names on narrow and wide cards", () => {
  for (const homes of [small, long]) for (const kind of ["fine", "backup", "unreachable", "tunnel", "many"]) {
    const m = view(outage(kind)(homes));
    for (const width of [200, 240, 280, 330, 460, 800]) for (const s of m.sites) {
      for (const compact of [false, true]) {
        assertClean(layout(s, width, measure, compact), width, `${homes.name} ${kind} ${s.name} at ${width}`);
      }
    }
  }
});

test("short names share one row, long names get a lane each and stay whole", () => {
  const calm = layout(site(view(small()), "Home"), 290, measure);
  assert.equal(calm.kind, "weave");
  assert.equal(calm.height, 46);
  const lanes = layout(site(view(long()), "Country house"), 330, measure);
  assert.equal(lanes.kind, "lanes");
  assert.ok(lanes.labels.every((l) => l.width <= l.max), "no label is cut");
  const tunnel = layout(site(view(long()), "Main office, third floor"), 330, measure);
  assert.equal(tunnel.kind, "tunnel");
  assert.equal(tunnel.labels.length, 3);
});

test("a name wider than the card is limited, never spilled", () => {
  const m = view(small({ flat: { lines: [{ iface: "GigabitEthernet1", description: "W".repeat(90) }] } }));
  const d = layout(site(m, "Flat"), 250, measure);
  assertClean(d, 250, "one very long name");
  assert.ok(d.labels[0].width > d.labels[0].max);
});

test("three providers are drawn as three lanes", () => {
  const m = view(small({ home: { lines: ["One", "Two", "Three"].map((description, i) => ({ iface: `G${i}`, description })) } }));
  const d = layout(site(m, "Home"), 290, measure);
  assert.equal(d.kind, "lanes");
  assert.equal(d.labels.length, 3);
});

test("place names use a side column only when every one of them fits", () => {
  assert.equal(nameColumn(["OP", "NH", "PP"], 330, measure).stacked, false);
  const two = nameColumn(["Country house", "Office"], 330, measure);
  assert.equal(two.stacked, false);
  assert.ok(two.width <= 100);
  assert.equal(nameColumn(["Grandmother's apartment", "Office"], 330, measure).stacked, true);
});

// Card and editor ---------------------------------------------------------

test("names are escaped in the markup", () => {
  const m = view(small({ flat: { name: "<img src=x>", lines: [{ iface: "G1", description: "A & \"B\" <b>" }] } }));
  const html = markup(m, { title: "<i>" }, 330, measure);
  assert.doesNotMatch(html, /<img|<i>&|"B"/);
  assert.match(html, /&#60;img src=x&#62;/);
});

test("the backup state is written out when its name leaves no room on the line", () => {
  const html = markup(view(outage("backup")(long)), {}, 330, measure);
  assert.match(html, /On backup · Village Broadband down/);
  assert.doesNotMatch(markup(view(outage("backup")(small)), {}, 330, measure), /On backup/);
});

test("one router needs no count, none explains itself", () => {
  const one = home(small().slice(2));
  assert.equal(summary(model(discover(one, {}), one, {}, NOW)).text, "Online");
  assert.match(markup({ sites: [], links: [], updates: [] }, {}, 330, measure), /No Keenetic routers found/);
});

test("the editor keeps unknown options and drops empty ones", () => {
  const config = { type: "custom:keenetic-internet-card", grid_options: { columns: 6 }, names: { "sensor.a": "A" }, title: "T" };
  const form = toForm(config);
  assert.equal(form["name sensor.a"], "A");
  assert.deepEqual(fromForm(config, { ...form, title: "", "name sensor.a": " ", "name sensor.b": "B", hide: ["sensor.c"] }),
    { type: "custom:keenetic-internet-card", grid_options: { columns: 6 }, names: { "sensor.b": "B" }, hide: ["sensor.c"] });
});
