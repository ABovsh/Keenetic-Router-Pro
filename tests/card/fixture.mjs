// A Home Assistant snapshot shaped like the integration's own registry entries,
// with the recorded history the card reads.
export const NOW = Date.parse("2026-12-19T18:00:00Z");
const T = NOW / 1000;
/** Seconds since the epoch, `minutes` before now. */
export const ago = (minutes) => T - minutes * 60;

const UP = { conf: "running", link: "running", ipv4: "running", ctrl: "running" };
export const PENDING = { link_state: "up", summary_layers: { ...UP, ipv4: "pending" } };
export const UNPLUGGED = { link_state: "down", public_ip: null, summary_layers: { ...UP, link: "pending", ipv4: "pending" } };
export const PING = { link_state: "up", ping_check_status: "fail" };

/**
 * One router. Every line takes `past`: [minutes ago, state, attributes] rows before the live state.
 * `boots` and a line's `sessions` are start times in minutes ago, oldest first.
 * `rxBytes` and `txBytes` are optional histories of the line's byte counters,
 * with display units `rxBytesUnit` and `txBytesUnit` (B by default).
 */
export function home(spec = {}, { darkMode = true, now = NOW } = {}) {
  const ago = (minutes) => now / 1000 - minutes * 60;
  const iso = (minutes) => new Date(ago(minutes) * 1000).toISOString();
  const r = { key: "home", name: "Home", lines: [{}], tunnels: [], boots: [9000], routePast: [], ...spec };
  const hass = { entities: {}, devices: {}, states: {}, themes: { darkMode }, locale: { language: "en", time_format: "24" }, history: {} };
  const entry = `ENTRY${r.key.toUpperCase()}`;
  const device = (id, identifier, fields) => {
    hass.devices[id] = { id, identifiers: [["keenetic_router_pro", identifier]], name_by_user: null, model: null, ...fields };
  };
  const put = (entity_id, device_id, state, attributes = {}, past = [], extra = {}) => {
    hass.entities[entity_id] = { entity_id, device_id, platform: "keenetic_router_pro", ...extra };
    const last = past.at(-1)?.[0] ?? 900;
    hass.states[entity_id] = { entity_id, state, attributes, last_changed: iso(last), last_updated: iso(last) };
    const rows = past.length ? past : [[1500, state, attributes]];
    hass.history[entity_id] = rows.map(([m, s, a]) => ({ s, a: { ...attributes, ...a }, lu: ago(m) }));
  };
  const starts = (id, device_id, list, extra) => {
    put(id, device_id, iso(list.at(-1)), { device_class: "timestamp" }, list.map((m, i) => [i ? m - 1 : 1500, iso(m)]), extra);
  };

  device(r.key, entry, { name: "Keenetic Router", name_by_user: r.name, model: "Titan (KN-1811)" });
  put(`sensor.${r.key}_observation`, r.key, r.observation ?? "current", {}, r.observationPast, { translation_key: "router_observation" });
  starts(`sensor.${r.key}_uptime`, r.key, r.boots, { translation_key: "uptime" });
  (r.ports ?? []).forEach((p) => put(`sensor.${r.key}_port_${p.label}`, r.key, p.state ?? "up", { label: p.label, appearance: "Port" }, p.past));
  const lines = r.lines.map((l, i) => ({ iface: `Line${i}`, description: `Provider ${i + 1}`, type: "GigabitEthernet", priority: 60000 - i * 100, ...l }));
  const first = lines.find((l) => l.defaultgw) ?? lines[0];
  put(`sensor.${r.key}_route`, r.key, r.route ?? first.iface, { kind: "provider", ...r.routeAttributes }, r.routePast, { translation_key: "default_route" });
  lines.forEach((l, i) => {
    const id = `${r.key}_line${i + 1}`;
    device(id, `${entry}_wan_${l.iface}`, { name: `Keenetic Router — ${l.description}`, model: `WAN (${l.type})` });
    put(`binary_sensor.${id}`, id, l.state ?? "on", {
      device_class: "connectivity", interface: l.iface, description: l.description, type: l.type, priority: l.priority,
      defaultgw: (r.route ?? first.iface) === l.iface, link_state: "up", public_ip: `192.0.2.${i + 1}`, summary_layers: UP, ...l.attributes,
    }, l.past);
    put(`switch.${id}`, id, l.off ? "off" : "on");
    starts(`sensor.${id}_uptime`, id, l.sessions ?? [9000]);
    for (const way of ["download", "upload"]) {
      put(`sensor.${id}_${way}`, id, String(l[way] ?? 0), { device_class: "data_rate", unit_of_measurement: l.unit ?? "bit/s", icon: `mdi:${way}-network` },
        way === "download" ? l.rates : undefined);
    }
    for (const [field, direction, icon] of [["rxBytes", "rx", "download"], ["txBytes", "tx", "upload"]]) {
      const past = l[field];
      if (past?.length) put(`sensor.${id}_${direction}_bytes`, id, past.at(-1)[1],
        { device_class: "data_size", unit_of_measurement: l[`${field}Unit`] ?? "B", icon: `mdi:${icon}` }, past);
    }
  });
  r.tunnels.forEach((t, i) => {
    const id = `${r.key}_tunnel${i + 1}`;
    device(id, `${entry}_cmap_${t.name}`, { name: `Keenetic Router — IPsec ${t.name}`, model: "IPsec site-to-site tunnel" });
    put(`binary_sensor.${id}`, id, t.state ?? "on", { device_class: "connectivity", state: "PHASE2_ESTABLISHED" }, t.past);
    put(`switch.${id}`, id, t.off ? "off" : "on");
  });
  return hass;
}

export const FIBRE = { iface: "GigabitEthernet1", description: "0670000000 - Village Broadband" };
export const LTE = { iface: "UsbLte0", description: "LTE antenna", type: "UsbLte" };
export const VPN = { iface: "Wireguard2", description: "vpn-nl121", type: "Wireguard", priority: 20000 };
export const SITE = { name: "office" };
