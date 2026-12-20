/**
 * Keenetic Router Pro — "Internet" card.
 *
 * Draws the path from every router to the internet: the uplink in use, the
 * ones standing by and the ones that failed. Routers, uplinks, tunnels and
 * mesh nodes are found through the integration's own devices, so the card
 * works without configuration.
 */
const DOMAIN = "keenetic_router_pro";
const CARD = "keenetic-internet-card";
const VPN_TYPES = new Set(["wireguard", "openvpn", "ipsec", "l2tp", "pptp", "sstp", "zerotier", "tor"]);
// States set this soon after a start describe an outage of unknown age.
const STARTUP_MS = 180000;

// ---------------------------------------------------------------- discovery

/** "0670000000 - Village Broadband" → "Village Broadband": no contract numbers, no bare "ISP". */
export function shortName(text) {
  const parts = String(text ?? "").split(/\s+[-–—|]\s+/).map((p) => p.trim()).filter(Boolean);
  const kept = parts.filter((p) => !/^(isp|wan)$/i.test(p)
    && !(/^[\d\s()+-]+$/.test(p) && p.replace(/\D/g, "").length >= 6));
  return (kept.length ? kept : parts).join(" ");
}

/** "Keenetic Router — Fibre (Backup connection 1)" → "Fibre". */
function nameFromDevice(device) {
  return String(device.name ?? "").split(" — ").pop().replace(/\s*\([^()]*connection[^()]*\)\s*$/i, "");
}

const byDomain = (entities, domain) => entities.filter((e) => e.entity_id.startsWith(`${domain}.`)).map((e) => e.entity_id);

function classify(hass) {
  const entities = new Map();
  for (const e of Object.values(hass.entities ?? {})) {
    if (e.platform !== DOMAIN || !e.device_id) continue;
    if (!entities.has(e.device_id)) entities.set(e.device_id, []);
    entities.get(e.device_id).push(e);
  }
  const routers = new Map();
  const parts = [];
  for (const [id, list] of entities) {
    const device = hass.devices?.[id];
    if (!device) continue;
    const keyed = (key) => list.find((e) => e.translation_key === key)?.entity_id;
    const own = (device.identifiers ?? []).find(([domain]) => domain === DOMAIN)?.[1] ?? "";
    const part = /^(.+?)_(wan|cmap|mesh)_(.+)$/.exec(own);
    if (part) parts.push({ device, list, entry: part[1], kind: part[2], key: part[3] });
    else if (keyed("default_route") || keyed("router_observation")) {
      routers.set(own, {
        id, device, route: keyed("default_route"), observation: keyed("router_observation"),
        updates: byDomain(list, "update"), wan: [], cmap: [], mesh: [],
      });
    }
  }
  for (const p of parts) {
    routers.get(p.entry)?.[p.kind].push({
      device: p.device, key: p.key, probes: byDomain(p.list, "binary_sensor"),
      switches: byDomain(p.list, "switch"), updates: byDomain(p.list, "update"),
    });
  }
  return routers;
}

/** Find the routers to show. Any entity of a device names, orders or hides that device. */
export function discover(hass, config) {
  const deviceOf = (entityId) => hass.entities?.[entityId]?.device_id;
  const names = new Map(Object.entries(config.names ?? {}).filter(([, name]) => name).map(([id, name]) => [deviceOf(id), name]));
  const hidden = new Set((config.hide ?? []).map(deviceOf));
  const label = (device, fallback) => names.get(device.id) ?? fallback;
  const shown = (p) => !hidden.has(p.device.id);
  const all = [...classify(hass).values()].filter(shown).map((r) => ({
    ...r, name: label(r.device, r.device.name_by_user || r.device.name || "Router"),
    // A hidden uplink still carries traffic: the site needs it to know whether it is online.
    wan: r.wan.map((l) => ({ ...l, custom: names.get(l.device.id), hidden: !shown(l) })),
    cmap: r.cmap.filter(shown).map((t) => ({ ...t, custom: names.get(t.device.id) })),
    mesh: r.mesh.filter(shown).map((m) => ({ ...m, name: label(m.device, m.device.name_by_user || m.device.name || "Extender") })),
  }));
  if (config.routers?.length) {
    const wanted = config.routers.map(deviceOf);
    return all.filter((r) => wanted.includes(r.id)).sort((a, b) => wanted.indexOf(a.id) - wanted.indexOf(b.id));
  }
  return all.sort((a, b) => a.name.localeCompare(b.name));
}

/** Entities whose changes can alter the picture. */
function watched(routers) {
  return routers.flatMap((r) => [r.route, r.observation, ...r.updates,
    ...[...r.wan, ...r.cmap, ...r.mesh].flatMap((p) => [...p.probes, ...p.switches, ...p.updates])]).filter(Boolean);
}

// -------------------------------------------------------------------- state

const bit = (state) => ({ on: true, off: false })[state?.state] ?? null;

/** How long the given states have held, as the newest of them; a lower bound across a restart. */
export function age(ids, hass, now) {
  const times = ids.map((id) => Date.parse(hass.states[id]?.last_changed));
  if (!times.length || times.some(Number.isNaN)) return "";
  const since = Math.max(...times);
  // Nothing in Home Assistant is older than its last start.
  let start = Infinity;
  for (const s of Object.values(hass.states)) start = Math.min(start, Date.parse(s.last_changed) || Infinity);
  const minutes = Math.max(0, Math.floor((now - since) / 60000));
  if (minutes < 1) return "just now";
  return (since - start <= STARTUP_MS ? "over " : "") + span(minutes);
}

function span(minutes) {
  const hours = Math.floor(minutes / 60);
  if (minutes < 60) return `${minutes} min`;
  return hours < 24 ? `${hours} h ${minutes % 60} min` : `${Math.floor(hours / 24)} d ${hours % 24} h`;
}

function readPart(part, hass) {
  const entity = part.probes.find((id) => hass.states[id]?.attributes?.device_class === "connectivity");
  const state = hass.states[entity];
  return state && !state.attributes.restored ? { ...part, entity, state, attributes: state.attributes, ok: bit(state) } : null;
}

function readLine(part, hass) {
  const line = readPart(part, hass);
  if (!line) return null;
  const { attributes } = line;
  if (attributes.summary_layers?.conf === "disabled" || part.switches.some((id) => hass.states[id]?.state === "off")) return null;
  const type = attributes.type ?? /\((.+)\)/.exec(part.device.model ?? "")?.[1] ?? "";
  return {
    entity: line.entity, iface: part.key, hidden: part.hidden, ok: line.ok, priority: attributes.priority ?? 0, carrying: attributes.defaultgw === true,
    name: part.custom ?? shortName(attributes.description || nameFromDevice(part.device)),
    vpn: VPN_TYPES.has(type.toLowerCase()), standby: /backup/i.test(attributes.role_label ?? part.device.name ?? ""),
  };
}

/** Mark the standby lines. Role labels follow the active route, so only priorities tell which line is the main one. */
function rank(lines) {
  const physical = lines.filter((l) => !l.vpn);
  const top = Math.max(...physical.map((l) => l.priority));
  if (top > 0) for (const l of physical) l.standby = l.priority < top;
  return lines;
}

/** The uplink holding the default route, or null when nothing proves which one does. */
function chosenLine(route, lines, physical) {
  const { kind, label, provider_id: via } = route?.attributes ?? {};
  if (route?.state === "no_route" || route?.state === "multiple_defaults") return null;
  if (!kind) return lines.find((l) => l.carrying) ?? null;
  const known = lines.find((l) => l.iface === route.state);
  if (known) return known;
  // A tunnel that is not ranked as an uplink has no Connected sensor of its own.
  const carrier = via ? physical.filter((l) => l.iface === via) : physical;
  return { entity: route.entity_id, iface: route.state, name: shortName(label || route.state), vpn: kind === "tunnel",
    standby: false, priority: 0, ok: kind === "tunnel" && carrier.some((l) => l.ok) ? true : null };
}

function readSite(router, hass, now) {
  const base = { name: router.name, entity: router.route ?? router.observation, up: null, lines: [], backup: false, problem: true, age: "" };
  const dated = (ids) => age(ids, hass, now);
  const observation = hass.states[router.observation]?.state;
  if (router.observation && observation !== "current") {
    const known = observation === "unreachable" || observation === "delayed";
    return { ...base, entity: router.observation, detail: "Internet unknown", age: known ? dated([router.observation]) : "",
      status: { unreachable: "Router unreachable", delayed: "Data delayed" }[observation] ?? "No data" };
  }
  const every = rank(router.wan.map((l) => readLine(l, hass)).filter(Boolean).sort((a, b) => b.priority - a.priority));
  const route = hass.states[router.route];
  const active = chosenLine(route, every, every.filter((l) => !l.vpn));
  // A hidden line is drawn only while it carries the traffic.
  const lines = every.filter((l) => !l.hidden || l === active);
  const physical = lines.filter((l) => !l.vpn);
  const down = physical.filter((l) => l.ok === false);
  const site = { ...base, lines: physical, via: route?.attributes?.provider_id };
  if (physical.length && down.length === physical.length && !(active?.vpn && active.ok)) {
    return { ...site, up: false, entity: physical[0].entity, status: "No internet", age: dated(down.map((l) => l.entity)),
      detail: physical.length === 1 ? `${physical[0].name} down` : "All lines down" };
  }
  if (!active) {
    return { ...site, detail: "Internet unknown",
      status: { no_route: "No default route", multiple_defaults: "Several routes" }[route?.state] ?? "Route unknown" };
  }
  if (!active.ok) {
    return { ...site, entity: active.entity, detail: active.ok === false ? "No other route yet" : "Internet unknown",
      status: active.ok === false ? `${active.name} down` : active.name, age: active.ok === false ? dated([active.entity]) : "" };
  }
  // Behind a VPN every provider is a "backup"; only a known carrier tells which one works.
  const carrier = active.vpn ? physical.find((l) => l.iface === site.via) : active;
  const better = lines.filter((l) => l.vpn && l.ok === false && l.priority > active.priority);
  const backup = Boolean(carrier?.standby) && (better.length > 0 || physical.some((l) => !l.standby) || active.vpn);
  const faults = [...better, ...physical.filter((l) => l.ok !== true)];
  // One fault is dated by its own line, a switch without a fault by the route itself.
  let since = [];
  if (faults.length === 1 && faults[0].ok === false) since = [faults[0].entity];
  else if (backup && !faults.length && route) since = [router.route];
  return { ...site, up: true, active, backup, problem: backup || faults.length > 0, status: active.name,
    entity: faults[0]?.entity ?? base.entity,
    detail: faults.map((l) => `${l.name} ${l.ok === false ? "down" : "unknown"}`).join(" · "),
    age: dated(since) };
}

/** How sure it is that two ends belong to one tunnel: 2 when each points at the other, 0 when nothing says so. */
function kinship(a, b) {
  const [x, y] = [a.attributes, b.attributes];
  const there = x.remote_endpoint && x.remote_endpoint === y.local_endpoint;
  const back = y.remote_endpoint && y.remote_endpoint === x.local_endpoint;
  if (there || back) return there && back ? 2 : 1;
  // A tunnel that is down may report no addresses: two ends with one name are still one tunnel.
  const addressed = x.remote_endpoint && x.local_endpoint && y.remote_endpoint && y.local_endpoint;
  return Number(!addressed && a.key === b.key);
}

/** Join the ends of each tunnel, the certain pairs first: several tunnels of one router can share an address. */
function pairEnds(ends) {
  const left = [...ends];
  const pairs = new Map();
  for (const sure of [2, 1]) {
    for (const a of ends) {
      if (!left.includes(a)) continue;
      const matches = left.filter((b) => b.site !== a.site && kinship(a, b) >= sure);
      if (matches.length !== 1) continue;
      pairs.set(a, [a, matches[0]]);
      for (const end of pairs.get(a)) left.splice(left.indexOf(end), 1);
    }
  }
  return ends.filter((a) => pairs.has(a) || left.includes(a)).map((a) => pairs.get(a) ?? [a]);
}

function readTunnels(routers, sites, hass) {
  const ends = routers.flatMap((r, i) => r.cmap.map((t) => readPart(t, hass)).filter(Boolean)
    .filter((t) => !t.switches.some((id) => hass.states[id]?.state === "off"))
    .map((t) => ({ ...t, site: sites[i], fresh: sites[i].status !== "Router unreachable" })));
  return pairEnds(ends).map((pair) => {
    const [a, b] = pair;
    const fresh = pair.filter((t) => t.fresh && t.ok !== null);
    const failed = fresh.find((t) => !t.ok);
    return { kind: "tunnel", ok: fresh.length ? !failed : null, entity: (failed ?? fresh[0] ?? a).entity,
      name: a.custom ?? b?.custom ?? a.site.name + (b ? `–${b.site.name}` : `: ${a.key}`) };
  });
}

/** Everything the card says, worked out from entity states alone. */
export function model(routers, hass, config, now) {
  const sites = routers.map((r) => readSite(r, hass, now));
  const mesh = routers.flatMap((r, i) => r.mesh.map((m) => readPart(m, hass)).filter(Boolean)
    .map((m) => ({ kind: "mesh", name: m.name, entity: m.entity, ok: sites[i].status === "Router unreachable" ? null : m.ok })));
  const words = { tunnel: { true: "Tunnel up", false: "Tunnel down", null: "Tunnel unknown" },
    mesh: { true: "Mesh up", false: "Mesh offline", null: "Mesh unknown" } };
  const links = [...readTunnels(routers, sites, hass), ...mesh].map((l) => ({ ...l,
    status: words[l.kind][l.ok], age: l.ok === false ? age([l.entity], hass, now) : "" }));
  const updates = routers.flatMap((r) => [r, ...r.mesh].flatMap((d) => d.updates
    .filter((id) => hass.states[id]?.state === "on").map((entity) => ({ name: d.name, entity }))));
  return { sites, links, updates };
}

export function summary({ sites }) {
  const online = sites.filter((s) => s.up).length;
  const offline = sites.filter((s) => s.up === false).length;
  const unknown = sites.length - online - offline;
  const [alone, level] = (offline && ["Offline", "bad"]) || (unknown && ["Unknown", "unknown"]) || ["Online", "ok"];
  if (sites.length === 1) return { text: alone, tone: level };
  if (online === sites.length) return { text: `${online} of ${online} online`, tone: level };
  return { tone: level, text: [`${online} online`, offline && `${offline} offline`, unknown && `${unknown} unknown`].filter(Boolean).join(" · ") };
}

// ------------------------------------------------------------------ drawing
// A row is laid out in real pixels from measured text, so a name of any length
// gets the room it needs: labels share a row while they fit and otherwise move
// to a lane of their own. Only a name wider than the card itself is shortened.

const LABEL = 16;
const SMALL = 14;
const PAD = 12;

const curve = (x0, y0, x1, y1) => `C${(x0 + x1) / 2} ${y0} ${(x0 + x1) / 2} ${y1} ${x1} ${y1}`;

function sized(text, max, measure, extra = 0) {
  const full = measure(text, LABEL) + PAD + extra;
  return full <= max ? { size: LABEL, width: full } : { size: SMALL, width: measure(text, SMALL) + PAD + extra };
}

function caption(line, site) {
  if (line === site.active) return site.backup ? `${line.name} backup` : line.name;
  return line.ok && line.standby ? `${line.name} ready` : line.name;
}

function tone(line, site) {
  if (line === site.active) return "live";
  return line.ok === false ? "bad" : "quiet";
}

function mark(line, via) {
  if (line.ok === null) return "unknown";
  if (line.ok === false) return "cross";
  return line.iface === via ? "via" : "dot";
}
const MARK_TONES = { cross: "bad", via: "live" };
const ENDS = { live: "arrow", bad: "cross" };

/** One path with its label in the middle. */
function single(text, kind, width, measure, { icon, compact }) {
  const max = width - 70;
  const height = compact ? 30 : 44;
  return { kind: "single", height, labels: [{ text, x: width / 2, y: height / 2, max, tone: kind, icon, ...sized(text, max, measure, icon ? 18 : 0) }],
    paths: [{ d: `M10 ${height / 2}H${width - (kind === "bad" ? 18 : 6)}`, tone: kind === "bad" ? "quiet" : kind }],
    end: ENDS[kind] ?? "ring", start: kind };
}

/** Two uplinks on one row: each path bends around the other one's label. */
function weave(site, width, measure) {
  for (const texts of [site.lines.map((l) => caption(l, site)), site.lines.map((l) => l.name)]) {
    const [w1, w2] = texts.map((t) => measure(t, LABEL) + PAD);
    const free = width - 106 - w1 - w2;
    if (free < 0) continue;
    const mid = 34 + w1 + free / 2;
    const out = width - 40;
    const [a, b] = site.lines;
    const over = `M10 23H${mid}${curve(mid, 23, mid + 28, 7)}H${out}${curve(out, 7, out + 26, 23)}H${width - 6}`;
    const under = `M10 23${curve(10, 23, 34, 39)}H${mid}${curve(mid, 39, mid + 28, 23)}H${width - 6}`;
    const x1 = 26 + (w1 + free / 2) / 2;
    const x2 = mid + 32 + (w2 + free / 2) / 2;
    const stop = [x1 + w1 / 2 + 8, x2 + w2 / 2 + 8];
    const paths = [
      { d: a.ok === false ? `M10 23H${stop[0]}` : over, tone: tone(a, site) },
      { d: b.ok === false ? `M10 23${curve(10, 23, 34, 39)}H${mid}${curve(mid, 39, mid + 28, 23)}H${stop[1]}` : under, tone: tone(b, site) },
    ];
    return { kind: "weave", height: 46, paths, start: "live", end: "arrow",
      crosses: [a, b].flatMap((l, i) => (l.ok === false ? [{ x: stop[i], y: 23 }] : [])),
      labels: [a, b].map((l, i) => ({ text: texts[i], x: [x1, x2][i], y: 23, max: [w1, w2][i], width: [w1, w2][i], size: LABEL, tone: tone(l, site) })) };
  }
  return null;
}

/** Any number of uplinks, one lane each. */
function lanes(site, width, measure) {
  const pitch = 26;
  const height = Math.max(46, site.lines.length * pitch);
  const cy = height / 2;
  const max = width - 100;
  const top = (height - site.lines.length * pitch) / 2 + pitch / 2;
  const drawing = { kind: "lanes", height, start: "live", end: "arrow", paths: [], labels: [], crosses: [] };
  site.lines.forEach((l, i) => {
    const y = top + i * pitch;
    const long = caption(l, site);
    const text = measure(long, LABEL) + PAD <= max ? long : l.name;
    const label = { text, x: width / 2, y, max, tone: tone(l, site), ...sized(text, max, measure) };
    const stop = label.x + Math.min(label.width, max) / 2 + 10;
    const enter = y === cy ? `M10 ${cy}H40` : `M10 ${cy}${curve(10, cy, 40, y)}`;
    const leave = y === cy ? `H${width - 6}` : `H${width - 44}${curve(width - 44, y, width - 16, cy)}H${width - 6}`;
    drawing.paths.push({ d: enter + (l.ok === false ? `H${stop}` : leave), tone: l.ok === null ? "dashed" : tone(l, site) });
    if (l.ok === false) drawing.crosses.push({ x: stop, y });
    drawing.labels.push(label);
  });
  return drawing;
}

/** A VPN drawn around the provider lines it runs over; the router does not always say which one. */
function tunnel(site, width, measure) {
  const name = { text: site.active.name, y: 10, x: width / 2, max: width - 110, tone: "live", icon: "lock" };
  const inner = site.lines.map((l) => {
    const dot = mark(l, site.via);
    return { text: l.name, dot, tone: MARK_TONES[dot] ?? "plain" };
  });
  const room = width - 84;
  const widths = inner.map((l) => measure(l.text, LABEL) + PAD + 14);
  const total = widths.reduce((a, b) => a + b, 0);
  const oneRow = total <= room;
  const height = oneRow ? 52 : 30 + inner.length * 22;
  const cy = height / 2;
  let x = 42 + (room - total) / (2 * inner.length);
  const labels = inner.map((l, i) => {
    if (!oneRow) return { ...l, x: width / 2, y: 32 + i * 22, max: room, ...sized(l.text, room, measure, 14) };
    const label = { ...l, x: x + widths[i] / 2, y: 30, max: widths[i], width: widths[i], size: LABEL };
    x += widths[i] + (room - total) / inner.length;
    return label;
  });
  const side = (y) => `M14 ${cy}${curve(14, cy, 40, y)}H${width - 44}${curve(width - 44, y, width - 18, cy)}`;
  return { kind: "tunnel", height, start: "live", end: "arrow", crosses: [],
    labels: [{ ...name, ...sized(name.text, name.max, measure, 18) }, ...labels],
    paths: [{ d: `M10 ${cy}H14${side(10).slice(side(10).indexOf("C"))}H${width - 6}`, tone: "live" }, { d: side(height - 5), tone: "live", still: true }] };
}

export function layout(site, width, measure, compact = false) {
  if (site.up === false) return single(site.status, "bad", width, measure, { compact });
  if (!site.up) return single(site.status, "dashed", width, measure, { compact });
  if (site.active.vpn) return site.lines.length ? tunnel(site, width, measure) : single(site.status, "live", width, measure, { compact, icon: "lock" });
  if (site.lines.length < 2) return single(caption(site.active, site), "live", width, measure, { compact });
  return (site.lines.length === 2 && site.lines.every((l) => l.ok !== null) && weave(site, width, measure)) || lanes(site, width, measure);
}

/** Width of the column with place names, or `stacked` when a name needs a line of its own. */
export function nameColumn(names, width, measure) {
  const limit = Math.min(100, width * 0.3);
  const needed = names.map((name) => {
    if (measure(name, 18) <= limit) return measure(name, 18);
    const words = name.split(/\s+/);
    const splits = words.slice(1).map((_, i) => Math.max(measure(words.slice(0, i + 1).join(" "), 16), measure(words.slice(i + 1).join(" "), 16)));
    return Math.min(Infinity, ...splits);
  });
  const widest = Math.ceil(Math.max(0, ...needed)) + 1;
  return widest <= limit + 1 ? { stacked: false, width: widest, small: names.some((n) => measure(n, 18) > limit) } : { stacked: true, width: 0, small: false };
}

// ------------------------------------------------------------------- markup

const esc = (text) => String(text).replace(/[&<>"']/g, (c) => `&#${c.charCodeAt(0)};`);
const svg = (body) => `<svg class="icon" aria-hidden="true" viewBox="0 0 24 24">${body}</svg>`;
const ICONS = {
  globe: svg('<g transform="rotate(-26 12 12)"><circle cx="12" cy="12" r="10"/><ellipse cx="12" cy="12" rx="4.8" ry="10"/><path d="M2 12h20M4 6.2Q12 9 20 6.2M4 17.8Q12 15 20 17.8"/></g>'),
  lock: svg('<rect x="5" y="10" width="14" height="11" rx="2"/><path d="M8 10V7a4 4 0 0 1 8 0v3m-4 4v3"/>'),
  tunnel: svg('<path d="M9 15l6-6M7 11l-2 2a4.24 4.24 0 0 0 6 6l2-2M11 7l2-2a4.24 4.24 0 0 1 6 6l-2 2"/>'),
  broken: svg('<path d="M7 11l-2 2a4.24 4.24 0 0 0 6 6l2-2M11 7l2-2a4.24 4.24 0 0 1 6 6l-2 2M4 4l16 16"/>'),
  mesh: svg('<circle cx="5" cy="16" r="3"/><circle cx="19" cy="16" r="3"/><circle cx="12" cy="5" r="3"/><path d="M8 16h8M7 13l3.5-5.5M17 13l-3.5-5.5"/>'),
  update: svg('<path d="M12 16V3m-5 5 5-5 5 5M4 16v4h16v-4"/>'),
};
const DOTS = { dot: "<i></i>", via: "→ ", cross: "× ", unknown: "? " };

function drawingMarkup(d, width, id) {
  const cy = d.height / 2;
  // Lines stop at the labels through a mask, so any card background works.
  const area = `x="0" y="-8" width="${width}" height="${d.height + 16}"`;
  const gaps = d.labels.map((l) => {
    const w = Math.min(l.width, l.max);
    return `<rect x="${l.x - w / 2}" y="${l.y - 10}" width="${w}" height="20" fill="#000"/>`;
  }).join("");
  const ordered = [...d.paths].sort((a, b) => (a.tone === "live") - (b.tone === "live"));
  const line = (p) => `<path class="${p.tone}" pathLength="100" d="${p.d}"/>${p.tone === "live" && !p.still ? `<path class="pulse" pathLength="100" d="${p.d}"/>` : ""}`;
  const x = (c) => `<path class="cut" d="M${c.x - 4} ${c.y - 4}l8 8m0-8-8 8"/>`;
  const end = { arrow: `<path class="live tip" d="M${width - 11} ${cy - 6}l6 6-6 6"/>`, cross: x({ x: width - 10, y: cy }),
    ring: `<circle class="quiet" cx="${width - 6}" cy="${cy}" r="3"/>` }[d.end];
  // Dashes need real pixels, so that path drops the normalised length.
  const paths = ordered.map(line).join("").replace(/(class="dashed") pathLength="100"/g, "$1");
  const labels = d.labels.map((l) => `<span class="label ${l.tone}" title="${esc(l.text)}" style="left:${l.x}px;top:${l.y}px;max-width:${l.max}px;font-size:${l.size}px">${
    l.icon ? ICONS[l.icon] : ""}${l.dot ? DOTS[l.dot] : ""}<span>${esc(l.text)}</span></span>`).join("");
  return `<div class="drawing" style="height:${d.height}px"><svg aria-hidden="true" width="${width}" height="${d.height}"><mask id="${id}" maskUnits="userSpaceOnUse" ${area}><rect ${area} fill="#fff"/>${gaps}</mask><g mask="url(#${id})">${paths}</g>${
    (d.crosses ?? []).map(x).join("")}${end}<circle class="${{ bad: "cut", live: "live" }[d.start] ?? "quiet"}" cx="6" cy="${cy}" r="4"/></svg>${labels}</div>`;
}

const time = (text) => (text ? `<time>${esc(text)}</time>` : "");

function siteMarkup(site, index, width, column, measure) {
  const room = width - (column.stacked ? 0 : column.width + 10);
  const d = layout(site, room, measure, column.stacked);
  const shown = d.labels.some((l) => l.text.endsWith(" backup"));
  const detail = [site.backup && !shown && "On backup", site.detail].filter(Boolean).join(" · ") || (site.backup ? "On backup" : "");
  const label = [site.name, site.backup ? `${site.status} backup` : site.status, site.detail, site.age].filter(Boolean).join(", ");
  const name = `<b class="place${site.up === false ? " bad" : ""}${column.small ? " small" : ""}" style="${column.stacked ? "" : `width:${column.width}px;height:${d.height}px`}">${esc(site.name)}</b>`;
  return `<button type="button" class="site${column.stacked ? " stacked" : ""}" data-id="${esc(site.entity)}" aria-label="${esc(label)}">${name}<div class="map">${
    drawingMarkup(d, room, `gaps${index}`)}${site.problem && (detail || site.age) ? `<div class="detail"><span>${esc(detail)}</span>${time(site.age)}</div>` : ""}</div></button>`;
}

function footerMarkup(m, width, measure) {
  const icon = (l) => ICONS[l.kind === "tunnel" && l.ok === false ? "broken" : l.kind];
  const rows = m.links.filter((l) => !l.ok).map((l) => `<button type="button" class="link${l.ok === false ? " bad" : ""}" data-id="${esc(l.entity)}">${
    icon(l)}<span><b>${esc(l.name)}</b> ${l.status}</span>${time(l.age)}</button>`);
  const calm = m.links.filter((l) => l.ok);
  const fits = calm.reduce((sum, l) => sum + measure(`${l.name} ${l.status}`, 15) + 40, 0) <= width;
  if (calm.length && fits) {
    rows.push(calm.map((l) => `<button type="button" class="link" data-id="${esc(l.entity)}">${icon(l)}<span><b>${esc(l.name)}</b> ${l.status}</span></button>`).join(""));
  } else if (calm.length) {
    const nouns = { tunnel: ["tunnel", "tunnels"], mesh: ["mesh node", "mesh nodes"] };
    rows.push(Object.keys(nouns).map((kind) => [kind, calm.filter((l) => l.kind === kind)]).filter(([, list]) => list.length)
      .map(([kind, list]) => `<button type="button" class="link" data-id="${esc(list[0].entity)}" title="${esc(list.map((l) => l.name).join(", "))}">${
        ICONS[kind]}<span><b>${list.length} ${nouns[kind][Number(list.length > 1)]}</b> up</span></button>`).join(""));
  }
  if (m.updates.length) {
    rows.push(`<button type="button" class="link" data-id="${esc(m.updates[0].entity)}">${ICONS.update}<span><b>Firmware update</b> ${
      esc(m.updates.map((u) => u.name).join(", "))}</span></button>`);
  }
  return rows.length ? `<footer>${rows.map((r) => `<div>${r}</div>`).join("")}</footer>` : "";
}

const STYLES = `
:host{display:block}
ha-card{--accent:var(--keenetic-accent,#006f64);--ink:var(--primary-text-color,#172427);--sub:var(--secondary-text-color,#536363);
--bad:var(--error-color,#be2837);
--line:color-mix(in srgb,var(--ink) 13%,transparent);--faint:color-mix(in srgb,var(--ink) 37%,transparent);
display:block;box-sizing:border-box;padding:0 15px 3px;color:var(--ink);font-size:15px;line-height:1.25;overflow:hidden}
ha-card.dark{--accent:var(--keenetic-accent,#58e0be)}
*{box-sizing:border-box}
b,strong,time{font-weight:500}
.icon{width:21px;height:21px;flex:none;fill:none;stroke:currentColor;stroke-width:1.7;stroke-linecap:round;stroke-linejoin:round}
header{display:flex;flex-wrap:wrap;align-items:center;gap:2px 9px;padding:12px 0 6px;color:var(--ink)}
header .icon{width:25px;height:25px;stroke-width:1.45}
header b{font-size:22px;letter-spacing:-.02em;color:var(--ink);overflow-wrap:anywhere}
header strong{margin-left:auto;font-size:16px}
header.ok{color:var(--accent)}header.bad,.bad{color:var(--bad)}
button{appearance:none;background:none;border:0;padding:0;margin:0;color:inherit;font:inherit;text-align:left;cursor:pointer;min-width:0;border-radius:6px}
button:focus-visible{outline:2px solid var(--accent);outline-offset:1px}
.site{display:flex;gap:10px;width:100%}
.site.stacked{display:block;padding-top:7px}
.place{flex:none;display:flex;align-items:center;font-size:18px;line-height:1.15}
.place.small{font-size:16px}
.stacked .place{font-size:16px;overflow-wrap:anywhere}
.map{flex:1;min-width:0}
.drawing{position:relative}
.drawing svg:not(.icon){display:block;overflow:visible;fill:none;stroke-linecap:round;stroke-linejoin:round;stroke-width:2}
.quiet,.dashed{stroke:var(--faint)}
.dashed{stroke-dasharray:3 6;stroke:var(--sub)}
.drawing svg .bad{stroke:var(--faint)}
.drawing svg .live{stroke:var(--accent);stroke-width:3}
.drawing svg .cut{stroke:var(--bad);stroke-width:3}
.label{position:absolute;transform:translate(-50%,-50%);display:flex;align-items:center;gap:4px;padding:0 6px;line-height:1.15;white-space:nowrap;font-weight:500}
.label>span{overflow:hidden;text-overflow:ellipsis}
.label.live{color:var(--accent)}.label.quiet{color:var(--sub);font-weight:400}.label.plain{font-weight:400}
.label .icon{width:14px;height:14px}
.label i{flex:none;width:7px;height:7px;margin-right:3px;border:1.6px solid;border-radius:50%}
.detail{display:flex;justify-content:space-between;gap:10px;padding:0 1px 7px 2px;overflow-wrap:anywhere}
.stacked .detail{padding-left:0}
time{margin-left:auto;white-space:nowrap;color:var(--ink);font-variant-numeric:tabular-nums}
footer>div{display:flex;flex-wrap:wrap;justify-content:space-between;gap:0 12px;border-top:1px solid var(--line)}
footer{margin-top:4px}
.link{display:flex;align-items:center;gap:7px;min-height:40px;overflow-wrap:anywhere}
.link:only-child{width:100%}
.link .icon{color:var(--accent)}.link.bad .icon{color:inherit}
.empty{padding:4px 0 14px;color:var(--sub)}
.pulse{opacity:0}
@media(prefers-reduced-motion:no-preference){
.changed path.live:not(.tip){animation:draw 1.25s linear}
.changed .tip{animation:arrive 1.25s linear}
.changed .pulse{stroke:var(--accent);stroke-width:6;stroke-dasharray:5 200;animation:flow 1.35s linear}}
@keyframes draw{from{stroke-dasharray:100;stroke-dashoffset:100}to{stroke-dasharray:100;stroke-dashoffset:0}}
@keyframes arrive{0%,85%{opacity:0}100%{opacity:1}}
@keyframes flow{0%{stroke-dashoffset:5;opacity:0}10%,90%{opacity:1}100%{stroke-dashoffset:-100;opacity:0}}
`;

export function markup(m, config, width, measure) {
  const head = summary(m);
  const column = nameColumn(m.sites.map((s) => s.name), width, measure);
  const title = `<b>${esc(config.title || "Internet")}</b>`;
  if (!m.sites.length) return `<header>${ICONS.globe}${title}</header><div class="empty">No Keenetic routers found. Add a router in the Keenetic Router Pro integration.</div>`;
  return `<header class="${head.tone}">${ICONS.globe}${title}<strong>${head.text}</strong></header>${
    m.sites.map((s, i) => siteMarkup(s, i, width, column, measure)).join("")}${footerMarkup(m, width, measure)}`;
}

// ------------------------------------------------------------------ element

const Base = globalThis.HTMLElement ?? class {};

class KeeneticInternetCard extends Base {
  static getStubConfig() {
    return {};
  }

  static async getConfigElement() {
    // The card editor loads ha-form lazily; a built-in card brings it in.
    const helpers = await globalThis.loadCardHelpers?.();
    const card = await helpers?.createCardElement({ type: "entities", entities: [] });
    await card?.constructor.getConfigElement?.();
    return document.createElement(`${CARD}-editor`);
  }

  setConfig(config) {
    for (const key of ["routers", "hide"]) {
      if (config[key] !== undefined && !Array.isArray(config[key])) throw new Error(`"${key}" must be a list of entities`);
    }
    if (config.names !== undefined && (typeof config.names !== "object" || config.names === null)) throw new Error('"names" must map entities to names');
    this._config = config;
    this._found = null;
    this._update();
  }

  set hass(hass) {
    this._hass = hass;
    this._update();
  }

  connectedCallback() {
    this._observer ??= new ResizeObserver(() => this._update(true));
    this._observer.observe(this);
    document.fonts?.ready.then(() => this._update(true));
    this._update(true);
  }

  disconnectedCallback() {
    this._observer?.disconnect();
    clearInterval(this._clock);
    this._clock = null;
  }

  getCardSize() {
    return Math.max(3, Math.ceil((this.offsetHeight || 250) / 50));
  }

  getGridOptions() {
    return { columns: 12, min_columns: 6, rows: "auto" };
  }

  _prepare() {
    if (this._card) return;
    this.attachShadow({ mode: "open" }).innerHTML = `<style>${STYLES}</style><ha-card></ha-card>`;
    this._card = this.shadowRoot.querySelector("ha-card");
    this.shadowRoot.addEventListener("click", (event) => {
      const entityId = event.target.closest("[data-id]")?.dataset.id;
      if (entityId) this.dispatchEvent(new CustomEvent("hass-more-info", { detail: { entityId }, bubbles: true, composed: true }));
    });
    this._context = document.createElement("canvas").getContext("2d");
  }

  _measure(family) {
    return (text, size) => {
      this._context.font = `500 ${size}px ${family}`;
      return this._context.measureText(text).width;
    };
  }

  _update(force = false) {
    const hass = this._hass;
    if (!hass || !this._config || !this.isConnected) return;
    const registryChanged = !this._found || this._entities !== hass.entities || this._devices !== hass.devices;
    if (registryChanged) {
      this._found = discover(hass, this._config);
      this._watched = watched(this._found);
      [this._entities, this._devices] = [hass.entities, hass.devices];
    }
    const seen = this._watched.map((id) => hass.states[id]);
    const same = !registryChanged && this._seen?.length === seen.length && seen.every((s, i) => s === this._seen[i]);
    if (same && !force && this._dark === hass.themes?.darkMode) return;
    this._seen = seen;
    this._dark = hass.themes?.darkMode;
    this._render();
  }

  _render() {
    this._prepare();
    this._card.classList.toggle("dark", this._dark ?? matchMedia("(prefers-color-scheme:dark)").matches);
    const width = Math.floor(this._card.clientWidth - 30);
    if (width < 120) return;
    const m = model(this._found, this._hass, this._config, Date.now());
    const html = markup(m, this._config, width, this._measure(getComputedStyle(this._card).fontFamily));
    // Ages advance without a state change.
    const ticking = m.sites.some((s) => s.age) || m.links.some((l) => l.age);
    if (ticking && !this._clock) this._clock = setInterval(() => this._update(true), 30000);
    if (!ticking) {
      clearInterval(this._clock);
      this._clock = null;
    }
    if (html === this._html) return;
    this._html = html;
    const focused = this.shadowRoot.activeElement?.dataset.id;
    const before = this._routes ?? {};
    this._card.innerHTML = html;
    this._routes = Object.fromEntries(m.sites.map((s) => [s.name, s.active?.iface]));
    this._card.querySelectorAll(".site").forEach((row, i) => {
      const { name, active } = m.sites[i];
      if (before[name] && active && before[name] !== active.iface) row.classList.add("changed");
    });
    if (focused) [...this._card.querySelectorAll("button")].find((b) => b.dataset.id === focused)?.focus({ preventScroll: true });
  }
}

class KeeneticInternetCardEditor extends Base {
  setConfig(config) {
    this._config = config;
    this._update();
  }

  set hass(hass) {
    this._hass = hass;
    this._update();
  }

  _schema() {
    const text = (id) => ({ name: `name ${id}`, selector: { text: {} } });
    const entities = { entity: { multiple: true, filter: { integration: DOMAIN } } };
    const key = (p) => p.route ?? p.observation ?? p.probes[0];
    this._labels = { title: "Title", routers: "Routers to show, in order (any entity of each router; empty shows all)",
      hide: "Hide (any entity of an uplink, tunnel, extender or router)" };
    const groups = discover(this._hass, { ...this._config, names: {}, hide: [], routers: [] }).map((r) => {
      const fields = [[key(r), `${r.name}: name on the card`],
        ...r.wan.map((l) => [key(l), shortName(this._hass.states[l.probes[0]]?.attributes?.description || nameFromDevice(l.device))]),
        ...r.cmap.map((t) => [key(t), `Tunnel ${t.key}`]), ...r.mesh.map((n) => [key(n), n.name])].filter(([id]) => id);
      fields.forEach(([id, label]) => { this._labels[`name ${id}`] = label; });
      return { type: "expandable", name: "", flatten: true, title: `Names: ${r.name}`, schema: fields.map(([id]) => text(id)) };
    });
    return [{ name: "title", selector: { text: {} } }, ...groups,
      { name: "routers", selector: entities }, { name: "hide", selector: entities }];
  }

  _update() {
    if (!this._hass || !this._config) return;
    if (!this._form) {
      this._form = document.createElement("ha-form");
      this._form.computeLabel = (field) => this._labels[field.name] ?? field.title;
      this._form.addEventListener("value-changed", (event) => {
        event.stopPropagation();
        this._config = fromForm(this._config, event.detail.value);
        this.dispatchEvent(new CustomEvent("config-changed", { detail: { config: this._config }, bubbles: true, composed: true }));
      });
      this.append(this._form);
    }
    if (this._entities !== this._hass.entities) {
      this._entities = this._hass.entities;
      this._form.schema = this._schema();
    }
    this._form.hass = this._hass;
    this._form.data = toForm(this._config);
  }
}

export const toForm = (config) => ({ title: config.title ?? "", routers: config.routers ?? [], hide: config.hide ?? [],
  ...Object.fromEntries(Object.entries(config.names ?? {}).map(([id, name]) => [`name ${id}`, name])) });

/** The form back to card configuration, leaving out everything that is empty. */
export function fromForm(config, value) {
  const { title, routers, hide, names, ...rest } = config;
  const entered = Object.entries(value).filter(([k, v]) => k.startsWith("name ") && String(v ?? "").trim());
  return { ...rest, ...(value.title ? { title: value.title } : {}), ...(value.routers?.length ? { routers: value.routers } : {}),
    ...(entered.length ? { names: Object.fromEntries(entered.map(([k, v]) => [k.slice(5), v])) } : {}),
    ...(value.hide?.length ? { hide: value.hide } : {}) };
}

if (globalThis.customElements && !customElements.get(CARD)) {
  customElements.define(CARD, KeeneticInternetCard);
  customElements.define(`${CARD}-editor`, KeeneticInternetCardEditor);
  globalThis.customCards = globalThis.customCards ?? [];
  globalThis.customCards.push({ type: CARD, name: "Keenetic Internet", preview: true,
    description: "Which uplink each Keenetic router is using, what is standing by and what is down." });
}
