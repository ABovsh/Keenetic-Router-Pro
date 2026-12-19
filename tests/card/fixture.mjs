// A Home Assistant snapshot shaped like the integration's own registry entries.
const AGO = (minutes) => new Date(NOW - minutes * 60000).toISOString();
export const NOW = Date.parse("2026-12-19T18:00:00Z");
export const BOOT_MINUTES = 5000;

/** Build `hass` from a compact description of routers, uplinks, tunnels and mesh nodes. */
export function home(routers, { darkMode = true } = {}) {
  const hass = { entities: {}, devices: {}, states: {}, themes: { darkMode } };
  const put = (entity_id, device_id, state, attributes = {}, minutes = 900, extra = {}) => {
    hass.entities[entity_id] = { entity_id, device_id, platform: "keenetic_router_pro", ...extra };
    hass.states[entity_id] = { entity_id, state, attributes, last_changed: AGO(minutes) };
  };
  const device = (id, identifier, fields) => {
    hass.devices[id] = {
      id, identifiers: [["keenetic_router_pro", identifier]], name_by_user: null, model: null, ...fields,
    };
  };
  // Something that has not changed since Home Assistant started.
  hass.states["zone.home"] = { entity_id: "zone.home", state: "0", attributes: {}, last_changed: AGO(BOOT_MINUTES) };

  for (const r of routers) {
    const key = r.key;
    const entry = `ENTRY${key.toUpperCase()}`;
    device(key, entry, { name: "Keenetic Router", name_by_user: r.name, model: "Titan (KN-1811)" });
    put(`sensor.${key}_observation`, key, r.observation ?? "current", {}, r.observationAge ?? BOOT_MINUTES - 1, {
      translation_key: "router_observation",
    });
    const route = r.route ?? {};
    put(`sensor.${key}_route`, key, route.state ?? r.lines?.[0]?.iface ?? "no_route", route.state ? route : {
      kind: "provider", label: r.lines?.[0]?.description, provider_id: r.lines?.[0]?.iface,
    }, route.age ?? 900, { translation_key: "default_route" });
    put(`update.${key}_firmware`, key, r.update ? "on" : "off", { device_class: "firmware" });
    (r.lines ?? []).forEach((l, i) => {
      const id = `${key}_line${i + 1}`;
      const type = l.type ?? "GigabitEthernet";
      const role = l.role ?? (i ? `Backup connection ${i}` : "Default connection");
      device(id, `${entry}_wan_${l.iface}`, {
        name: `Keenetic Router — ${l.description} (${role})`, model: `WAN (${type})`, name_by_user: l.userName ?? null,
      });
      const gone = l.state === "unavailable";
      put(`binary_sensor.${id}`, id, l.state ?? "on", gone ? { device_class: "connectivity" } : {
        device_class: "connectivity", interface: l.iface, description: l.description, type, role_label: role,
        priority: l.priority ?? 60000 - i * 100, defaultgw: false,
        summary_layers: { conf: l.disabled ? "disabled" : "running" },
      }, l.age ?? 900);
      put(`switch.${id}`, id, l.disabled ? "off" : "on");
    });
    (r.mesh ?? []).forEach((m, i) => {
      const id = `${key}_mesh${i + 1}`;
      device(id, `${entry}_mesh_node${i}`, { name: m.name, model: "Giga (KN-1011)" });
      put(`binary_sensor.${id}`, id, m.state ?? "on", { device_class: "connectivity" }, m.age ?? 900);
      put(`binary_sensor.${id}_update`, id, "off", { device_class: "update" });
      put(`update.${id}_firmware`, id, m.update ? "on" : "off", { device_class: "firmware" });
    });
    (r.tunnels ?? []).forEach((t, i) => {
      const id = `${key}_tunnel${i + 1}`;
      device(id, `${entry}_cmap_${t.name}`, { name: `Keenetic Router — IPsec ${t.name}`, model: "IPsec site-to-site tunnel" });
      put(`binary_sensor.${id}`, id, t.state ?? "on", {
        device_class: "connectivity", local_endpoint: t.local, remote_endpoint: t.remote, remote_peer: t.remote,
        ...(t.restored ? { restored: true } : {}),
      }, t.age ?? 900);
    });
  }
  return hass;
}

const FIXED = { iface: "GigabitEthernet1", description: "Fibre" };
const LTE = { iface: "UsbLte0", description: "LTE", type: "UsbLte" };
const VPN = { iface: "Wireguard2", description: "VPN", type: "Wireguard", role: "Default connection", priority: 64000 };
const TUNNEL = { name: "site-2-site" };

/** Short names: an office behind a VPN, a home with LTE backup and a flat with one line. */
export function small(patch = {}) {
  return [
    {
      key: "office", name: "Office", route: { state: "Wireguard2", kind: "tunnel", label: "VPN" },
      lines: [VPN, { iface: "Vlan5", description: "Line 1", role: "Backup connection 1" },
        { iface: "Vlan6", description: "Line 2", role: "Backup connection 2" }],
      tunnels: [{ ...TUNNEL, local: "192.0.2.10", remote: "198.51.100.1" }], ...patch.office,
    },
    {
      key: "home", name: "Home", lines: [FIXED, LTE], mesh: [{ name: "Loft" }],
      tunnels: [{ ...TUNNEL, local: "100.64.0.2", remote: "192.0.2.10" }], ...patch.home,
    },
    { key: "flat", name: "Flat", lines: [FIXED], ...patch.flat },
  ];
}

/** Long names of places and providers, the way they arrive from real routers. */
export function long(patch = {}) {
  return [
    {
      key: "office", name: "Main office, third floor", route: { state: "Wireguard2", kind: "tunnel", label: "x" },
      lines: [{ ...VPN, description: "vpn-netherlands-121" },
        { iface: "Vlan5", description: "ISP - Example Telecom - 093-000-00-00", role: "Backup connection 1" },
        { iface: "Vlan6", description: "ISP - Metropolitan Fibre Networks", role: "Backup connection 2" }],
      tunnels: [{ ...TUNNEL, local: "192.0.2.10", remote: "198.51.100.1" }], ...patch.office,
    },
    {
      key: "home", name: "Country house",
      lines: [{ ...FIXED, description: "0670000000 - Village Broadband" }, { ...LTE, description: "Mikrotik LTE outdoor antenna" }],
      mesh: [{ name: "Guest house extender" }, { name: "Workshop" }],
      tunnels: [{ ...TUNNEL, local: "100.64.0.2", remote: "192.0.2.10" }], ...patch.home,
    },
    { key: "flat", name: "Grandmother's apartment", lines: [{ ...FIXED, description: "Northern Residential Unlimited" }], ...patch.flat },
  ];
}

/** The outages shown in the documentation and checked by the tests. */
export function outage(kind) {
  const down = { state: "off" };
  const lteActive = (base) => ({
    route: { state: "UsbLte0", kind: "provider", label: base[1].description, provider_id: "UsbLte0", age: 23 },
    lines: [{ ...base[0], ...down, age: 24 }, base[1]],
  });
  return (homes) => {
    const of = (key) => homes().find((r) => r.key === key);
    if (kind === "backup") return homes({ home: lteActive(of("home").lines) });
    if (kind === "unreachable") return homes({ flat: { observation: "unreachable", observationAge: 6 } });
    if (kind === "tunnel") {
      return homes({
        office: { tunnels: [{ ...of("office").tunnels[0], ...down, age: 8 }] },
        home: { tunnels: [{ ...of("home").tunnels[0], ...down, age: 8 }] },
      });
    }
    if (kind === "many") {
      return homes({
        office: { tunnels: [{ ...of("office").tunnels[0], ...down, age: 8 }] },
        home: {
          ...lteActive(of("home").lines), mesh: [{ ...of("home").mesh[0], ...down, age: 12 }, ...of("home").mesh.slice(1)],
          tunnels: [{ ...of("home").tunnels[0], ...down, age: 8 }],
        },
        flat: { lines: [{ ...of("flat").lines[0], ...down, age: 38 }], route: { state: "no_route", age: 38 } },
      });
    }
    return homes();
  };
}
