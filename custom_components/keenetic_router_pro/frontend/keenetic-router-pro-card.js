/**
 * Keenetic Router Pro — "Internet" card.
 *
 * One card is one router: every uplink and VPN, what is in use, what is wrong
 * now and what went wrong in the last day or week. Lines are found through the
 * integration's own devices; the past comes from the Home Assistant history,
 * so the card adds nothing to the database.
 */
const DOMAIN = "keenetic_router_pro";
const CARD = "keenetic-internet-card";
const HOUR = 3600;
const CELLS = 24;
const DAYS = 7;
// Below this a line only carries its own checks, in bit/s.
const BUSY = 5000;
// A session start moves by seconds between polls; a reconnect moves it further.
const JITTER = 90;

const VPN_TYPES = {
  wireguard: "WireGuard", openvpn: "OpenVPN", openconnect: "OpenConnect", sstp: "SSTP", l2tp: "L2TP", pptp: "PPTP",
  ipsec: "IPsec", ike: "IKEv2", ikev1: "IKEv1", ikev2: "IKEv2", zerotier: "ZeroTier", proxy: "Proxy", tor: "Tor",
  gre: "GRE", eoip: "EoIP", ipip: "IPIP",
};
const vpnType = (type) => VPN_TYPES[String(type ?? "").toLowerCase()];

// Byte counters are published in steps of this many bytes, on a poll once a minute.
const STEP = 1e8;
const POLL = 60;
// The strip: how low and how high a part is, and the least traffic that reaches the top.
const [LOW, HIGH, FULL] = [7, 24, 5e8];

const DEFAULTS = { vpn: true, timeline: true, traffic: true, week: true, problems: true, expand: true, short: false, speed: false, uptime: false, address: false, errors: false, ports: false };
const shows = (config, part) => config[part] ?? DEFAULTS[part];

// ---------------------------------------------------------------- discovery

function classify(hass) {
  const owned = new Map();
  for (const e of Object.values(hass.entities ?? {})) {
    if (e.platform !== DOMAIN || !e.device_id) continue;
    if (!owned.has(e.device_id)) owned.set(e.device_id, []);
    owned.get(e.device_id).push(e);
  }
  const routers = new Map();
  const parts = [];
  for (const [id, list] of owned) {
    const device = hass.devices?.[id];
    if (!device) continue;
    const own = (device.identifiers ?? []).find(([domain]) => domain === DOMAIN)?.[1] ?? "";
    const part = /^(.+?)_(wan|cmap)_(.+)$/.exec(own);
    const keyed = (key) => list.find((e) => e.translation_key === key)?.entity_id;
    const having = (test) => list.map((e) => e.entity_id).filter((e) => hass.states[e] && test(hass.states[e].attributes, e));
    if (part) {
      const [entity] = having((a, e) => a.device_class === "connectivity" && e.startsWith("binary_sensor."));
      if (!entity) continue;
      parts.push({
        entry: part[1], kind: part[2], id: part[3], device, entity,
        session: having((a) => a.device_class === "timestamp")[0],
        down: having((a) => a.icon === "mdi:download-network")[0], up: having((a) => a.icon === "mdi:upload-network")[0],
        rxBytes: having((a) => a.device_class === "data_size" && a.icon === "mdi:download")[0],
        txBytes: having((a) => a.device_class === "data_size" && a.icon === "mdi:upload")[0],
        switches: list.map((e) => e.entity_id).filter((e) => e.startsWith("switch.")),
      });
    } else if (keyed("default_route") || keyed("router_observation")) {
      routers.set(own, {
        id, entry: own, name: device.name_by_user || device.name || "Router", route: keyed("default_route"),
        observation: keyed("router_observation"), boot: keyed("uptime"), ports: having((a) => a.appearance === "Port"), lines: [],
      });
    }
  }
  for (const p of parts) routers.get(p.entry)?.lines.push(p);
  return [...routers.values()].sort((a, b) => a.name.localeCompare(b.name));
}

/** The router to draw: `config.router` is its device, or any of its entities. */
export function discover(hass, config) {
  const all = classify(hass);
  if (!config.router) return all[0] ?? null;
  const id = hass.entities?.[config.router]?.device_id ?? config.router;
  return all.find((r) => r.id === id) ?? null;
}

/** Entities to follow: `detailed` need their attributes in the history, `plain` only states. */
export function watched(router, config) {
  if (!router) return { detailed: [], plain: [] };
  const plain = [router.route, router.observation, router.boot, ...(shows(config, "ports") ? router.ports : []),
    ...router.lines.flatMap((l) => [l.session, l.down, l.rxBytes, l.txBytes])];
  return { detailed: router.lines.map((l) => l.entity), plain: plain.filter(Boolean) };
}

// ------------------------------------------------------------------- history

/** "2 h 15 min": the two largest units. */
export function span(minutes) {
  const m = Math.max(1, Math.round(minutes));
  const [big, small, b, s] = m < 1440 ? [Math.floor(m / 60), m % 60, "h", "min"] : [Math.floor(m / 1440), Math.floor((m % 1440) / 60), "d", "h"];
  return [big && `${big} ${b}`, small && `${small} ${s}`].filter(Boolean).join(" ");
}

const KNOWN = (row) => row.s !== "unavailable" && row.s !== "unknown";

/** Recorded rows of one entity with its live state as the last one, as [{from, to, s, a}]. */
function segments(id, hass, history, now) {
  const rows = [...(history?.[id] ?? [])];
  const live = hass.states[id];
  const last = rows.at(-1);
  if (live) {
    const at = Date.parse(live.last_updated) / 1000 || now;
    if (!last || at > last.lu) rows.push({ s: live.state, a: live.attributes, lu: history || !last ? at : now });
  }
  // A gap says nothing: Home Assistant restarts, the line does not.
  const known = rows.filter(KNOWN);
  return known.map((r, i) => ({ s: r.s, a: r.a ?? {}, from: r.lu, to: known[i + 1]?.lu ?? now }));
}

/** Join neighbouring segments for which `of` gives a value. */
function runs(list, of, join = (a) => a) {
  const out = [];
  let open = null;
  for (const seg of list) {
    const value = of(seg);
    if (value && open) Object.assign(open, { to: seg.to, value: join(open.value, value) });
    else if (value) out.push((open = { from: seg.from, to: seg.to, value }));
    if (!value) open = null;
  }
  return out;
}

/** Moments when a start time jumped forward: reconnects of a line, restarts of a router. */
function starts(id, hass, history, now) {
  const out = [];
  let before = null;
  for (const { s } of segments(id, hass, history, now)) {
    const at = Date.parse(s) / 1000;
    if (Number.isNaN(at)) continue;
    if (before !== null && at - before > JITTER) out.push(at);
    before = Math.max(before ?? at, at);
  }
  return out;
}

const RATES = { "bit/s": 1, "kbit/s": 1e3, "Mbit/s": 1e6, "Gbit/s": 1e9, "B/s": 8, "kB/s": 8e3, "MB/s": 8e6, "GB/s": 8e9, "KiB/s": 8192, "MiB/s": 8388608 };
const BYTES = { B: 1, kB: 1e3, MB: 1e6, GB: 1e9, TB: 1e12, KiB: 2 ** 10, MiB: 2 ** 20, GiB: 2 ** 30, TiB: 2 ** 40 };

function rate(id, hass) {
  const state = hass.states[id];
  const value = Number.parseFloat(state?.state);
  return Number.isNaN(value) ? null : value * (RATES[state.attributes.unit_of_measurement] ?? 1);
}

// --------------------------------------------------------------------- lines

const TROUBLE = {
  port: { state: "Port down", log: "Port went down" },
  address: { state: "No address", log: "Lost its address" },
  internet: { state: "No internet", log: "No internet" },
  vpn: { state: "No answer", log: "Disconnected" },
};
const WORST = ["internet", "address", "port"];
const worse = (a, b) => (WORST.indexOf(b) > WORST.indexOf(a) ? b : a);

/** What a Connected state means: null is fine, "off" was switched off on purpose. */
function diagnose(state, a, vpn) {
  const layers = a.summary_layers ?? {};
  if (layers.conf === "disabled") return "off";
  if (vpn) return state === "on" ? null : "vpn";
  const address = layers.ipv4 && layers.ipv4 !== "disabled" ? layers.ipv4 === "running" : Boolean(a.public_ip);
  if (state === "on") return layers.ipv4 === "pending" ? "address" : null;
  const port = layers.link ? layers.link === "running" : a.link_state !== "down";
  if (!port) return "port";
  return address ? "internet" : "address";
}

const CHAINS = { port: ["no", "", ""], address: ["ok", "no", ""], internet: ["ok", "ok", "no"] };

function readLine(part, hass, config, history, now, fresh) {
  const live = hass.states[part.entity];
  const a = live.attributes;
  const type = part.kind === "cmap" ? "Site-to-site IPsec" : vpnType(a.type);
  const vpn = Boolean(type);
  const off = part.switches.some((id) => hass.states[id]?.state === "off");
  const known = fresh && KNOWN({ s: live.state });
  const problem = off ? "off" : known ? diagnose(live.state, a, vpn) : undefined;
  const history_ = segments(part.entity, hass, history, now);
  const outages = off ? [] : runs(history_, ({ s, a: x }) => {
    const found = diagnose(s, x, vpn);
    return found === "off" ? null : found;
  }, worse);
  return {
    ...part, vpn, type: type ?? "", problem, outages, seen: history_, rank: a.priority ?? 0,
    icon: vpn ? (part.kind === "cmap" ? "link" : "shield") : /lte|usb|modem|mobile/i.test(`${a.type} ${a.description}`) ? "mobile" : "port",
    name: config.names?.[part.entity] || (part.kind === "cmap" ? part.device.name_by_user || part.id : a.description || part.device.name_by_user || part.id),
    hidden: (config.hide ?? []).includes(part.entity), address: a.public_ip, route: known && a.defaultgw === true,
    reconnects: part.session ? starts(part.session, hass, history, now) : [],
  };
}

/** When the line carried traffic, from the default route, recorded rate or byte counters. */
function usage(line, routes, hass, history, now) {
  const unit = RATES[hass.states[line.down]?.attributes.unit_of_measurement] ?? 1;
  const busy = line.down ? segments(line.down, hass, history, now).filter((x) => Number.parseFloat(x.s) * unit > BUSY) : [];
  // Counters can grow while the throughput sensor is held at zero by its deadband.
  for (const id of [line.rxBytes, line.txBytes].filter(Boolean)) {
    const scale = BYTES[hass.states[id]?.attributes.unit_of_measurement];
    if (!Number.isFinite(scale)) continue;
    const rows = (history?.[id] ?? []).filter(KNOWN);
    for (let i = 1; i < rows.length; i++) {
      const before = rows[i - 1], after = rows[i];
      const seconds = after.lu - before.lu;
      const delta = (Number(after.s) - Number(before.s)) * scale;
      if (seconds > 0 && delta * 8 / seconds > BUSY) busy.push({ from: before.lu, to: after.lu });
    }
  }
  return [...routes.filter((x) => x.s === line.id || x.a.provider_id === line.id), ...busy];
}

const overlaps = (list, from, to) => list.some((x) => x.from < to && x.to > from);
const overlap = (list, from, to) => list.reduce((sum, x) => sum + Math.max(0, Math.min(x.to, to) - Math.max(x.from, from)), 0);

/** The first of the 24 clock hours drawn; the last one is the hour that runs now. */
const firstHour = (now) => (Math.ceil(now / HOUR) - CELLS) * HOUR;

/** The strip as [from, to]: the last 24 clock hours, or four parts of each of the last 7 days. */
function parts(now, week) {
  if (!week) return Array.from({ length: CELLS }, (_, i) => [firstHour(now) + i * HOUR, firstHour(now) + (i + 1) * HOUR]);
  const at = (day, hour) => {
    const date = new Date(now * 1000);
    date.setDate(date.getDate() + day);
    date.setHours(hour, 0, 0, 0);
    return date.getTime() / 1000;
  };
  return Array.from({ length: DAYS * 4 }, (_, i) => [at(Math.floor(i / 4) + 1 - DAYS, (i % 4) * 6), at(Math.floor(i / 4) + 1 - DAYS, (i % 4) * 6 + 6)]);
}

/** Bytes in every part of the strip, or null for a line without byte counters. */
function volume(line, hass, history, strip) {
  const sums = strip.map(() => 0);
  let counted = false;
  const add = (bytes, from, to) => strip.forEach((part, i) => {
    sums[i] += (bytes * overlap([{ from, to }], ...part)) / (to - from);
  });
  for (const id of [line.rxBytes, line.txBytes].filter(Boolean)) {
    const scale = BYTES[hass.states[id]?.attributes.unit_of_measurement];
    const rows = (history?.[id] ?? []).filter(KNOWN);
    if (!Number.isFinite(scale) || !rows.length) continue;
    counted = true;
    for (let i = 1; i < rows.length; i++) {
      const [before, after] = [rows[i - 1], rows[i]];
      if (!(after.lu > before.lu)) continue;
      const delta = (Number(after.s) - Number(before.s)) * scale;
      const growth = delta < 0 ? Number(after.s) * scale : delta;
      // Less than one step can go unpublished, so anything above it came in the last poll.
      const burst = Math.max(0, growth - STEP);
      add(growth - burst, before.lu, after.lu);
      if (burst) add(burst, Math.max(before.lu, after.lu - POLL), after.lu);
    }
  }
  return counted ? sums : null;
}

const total = (list) => list.reduce((sum, x) => sum + x, 0);

function amount(bytes) {
  if (bytes < STEP) return "under 100 MB";
  const [value, unit] = bytes >= 1e12 ? [bytes / 1e12, "TB"] : bytes >= 1e9 ? [bytes / 1e9, "GB"] : [bytes / 1e6, "MB"];
  return `${value >= 10 ? Math.round(value) : value.toFixed(1)} ${unit}`;
}

/** One letter per part: a in use, o standing by, w short problem, d down, n no data, f still to come. */
function cells(line, quiet, marks, blind, now, strip) {
  return strip.map(([from, end]) => {
    const to = Math.min(end, now);
    if (from >= now) return "f";
    if (quiet || line.problem === "off" || overlap(line.seen, from, to) === 0 || overlap(blind, from, to) > (end - from) / 2) return "n";
    const lost = overlap(line.outages, from, to);
    const current = end >= now && line.problem;
    if (lost >= HOUR / 2 || current) return "d";
    if (lost > 0 || marks.some((m) => m >= from && m < to + 1) || overlap(blind, from, to) > 0) return "w";
    return line.vpn || overlaps(line.used, from, to) ? "a" : "o";
  }).join("");
}

// ----------------------------------------------------------------------- log

/** Everything that went wrong, newest first; one cause is told once. */
function collect(router, lines, routes, hass, history, now, config) {
  const restarts = router.boot ? starts(router.boot, hass, history, now) : [];
  const blind = router.observation
    ? runs(segments(router.observation, hass, history, now), (x) => x.s === "unreachable") : [];
  const ended = (to) => (to >= now ? null : to);
  const events = restarts.map((at) => {
    const around = blind.find((b) => b.from - 300 <= at && at <= b.to + 300);
    return { text: "Router restarted", id: router.boot, kind: "restart", at, from: around ? Math.min(around.from, at) : at, to: around?.to ?? at, around };
  });
  const explained = (at) => events.some((e) => e.kind === "restart" && at >= e.from - 180 && at <= e.to + 360);
  for (const b of blind) {
    if (!events.some((e) => e.around === b)) events.push({ text: "Router not answering", id: router.observation, kind: "blind", from: b.from, to: ended(b.to) });
  }
  // The route held the longest is the usual one; leaving it without a failure is still news.
  const held = new Map();
  for (const r of routes) held.set(r.s, (held.get(r.s) ?? 0) + r.to - r.from);
  const usual = [...held].sort((x, y) => y[1] - x[1])[0]?.[0];
  const away = runs(routes, (x) => (x.s !== usual && lines.some((l) => l.id === x.s) ? x.s : null), (_, b) => b);
  const physical = lines.filter((l) => !l.vpn);
  for (const l of lines) {
    for (const o of l.outages) {
      if (explained(o.from) && o.to < now) continue;
      events.push({ text: o.to < now ? TROUBLE[o.value].log : TROUBLE[o.value].state, name: l.name, id: l.entity, line: l, kind: "line", from: o.from, to: ended(o.to) });
    }
    for (const at of l.reconnects) {
      const near = (list, room) => list.some((x) => at >= x.from - room && at <= x.to + room);
      const carried = l.vpn && physical.some((p) => near(p.outages, 360) || p.reconnects.some((x) => Math.abs(x - at) < 360));
      if (!explained(at) && !near(l.outages, 180) && !carried) {
        const gone = l.id === usual ? away.find((m) => at >= m.from - 180 && at <= m.to + 180) : null;
        events.push({ text: "Reconnected", name: l.name, id: l.entity, line: l, kind: "reconnect", from: gone?.from ?? at, to: gone?.to ?? at });
      }
    }
  }
  for (const m of away) {
    if (explained(m.from) || events.some((e) => e.from - 300 <= m.to && (e.to ?? now) + 300 >= m.from)) continue;
    const to = lines.find((l) => l.id === m.value);
    events.push({ text: "Traffic moved here", name: to.name, id: to.entity, kind: "move", from: m.from, to: m.to });
  }
  if (shows(config, "ports")) {
    for (const id of router.ports) {
      const label = hass.states[id].attributes.label;
      const seen = segments(id, hass, history, now);
      for (const p of runs(seen, (x) => x.s === "down")) {
        // An empty socket is not a problem: only a link that was there can be lost.
        if (p.from > (seen[0]?.from ?? 0) && !explained(p.from)) events.push({ text: `Port ${label} lost its link`, id, kind: "port", from: p.from, to: p.to });
      }
    }
  }
  return { restarts, blind, events: events.sort((x, y) => y.from - x.from) };
}

// --------------------------------------------------------------------- words

const clock = (at, hass) => new Date(at * 1000).toLocaleTimeString(hass.locale?.language ?? "en",
  { hour: "2-digit", minute: "2-digit", hour12: { 12: true, 24: false }[hass.locale?.time_format] });

function dayOf(at, now) {
  return new Date(at * 1000).toDateString() === new Date(now * 1000).toDateString() ? "today" : "yesterday";
}

const plural = (n, word) => `${n} ${word}${n === 1 ? "" : "s"}`;

/** One sentence about a line that is down now. */
function explain(line, from, start, now, lines, extra) {
  const t = from <= start ? "over 24 h" : span((now - from) / 60);
  if (line.problem === "port") return `${line.name} port has been down for ${t}. Check the cable and the provider’s box.`;
  if (line.problem === "address") return `${line.name} has had no address for ${t}. The port is fine, so it’s likely the provider.`;
  if (line.problem === "internet") return `${line.name} has had no internet for ${t}. Its port and address are fine, so it’s likely the provider.`;
  const to = extra?.moved ? lines.find((l) => l.id === extra.to) : null;
  return `${line.name} has been down for ${t}.${to ? ` Its ${plural(extra.moved, "device")} now use ${to.name}${to.vpn ? "" : " without VPN"}.` : ""}`;
}

/** One sentence about the last 24 hours when everything works now. */
function recall(events, hass, now) {
  const past = events.filter((e) => e.to !== null && e.kind !== "port");
  if (!past.length) return { tone: "ok", text: "No problems in 24 h." };
  const restart = past.find((e) => e.kind === "restart");
  if (restart && now - restart.at < 900) return { tone: "warn", text: `The router restarted ${span((now - restart.at) / 60)} ago. All lines are back.` };
  const longest = Math.max(...past.map((e) => e.to - e.from));
  const first = past.at(-1).from;
  const last = Math.max(...past.map((e) => e.to));
  const oneDay = dayOf(first, now) === dayOf(last, now);
  const day = oneDay ? ` ${dayOf(last, now)}` : "";
  const count = plural(past.length, longest < 600 ? "short problem" : "problem");
  if (past.length > 1 && !oneDay) return { tone: "warn", text: `${count} in 24 h, the last one at ${clock(past[0].from, hass)}.` };
  if (past.length > 1) return { tone: "warn", text: `${count}${day}, ${clock(first, hass)}–${clock(last, hass)}. None since.` };
  return { tone: "warn", text: `${count}${day} at ${clock(first, hass)}${longest >= 600 ? `, ${span(longest / 60)} long` : ""}. None since.` };
}

const weekday = (at) => new Date(at * 1000).toLocaleDateString("en", { weekday: "short" });
const dated = (at, hass) => `${weekday(at)} ${clock(at, hass)}`;

/** One sentence about the last days, as many as Home Assistant remembers. */
function recallWeek(events, days, hass) {
  const past = events.filter((e) => e.to !== null && e.kind !== "port");
  const period = `in ${plural(days, "day")}`;
  if (!past.length) return { tone: "ok", text: `No problems ${period}.` };
  const longest = past.reduce((a, b) => (b.to - b.from > a.to - a.from ? b : a));
  const length = longest.to - longest.from;
  const count = `${plural(past.length, length < 600 ? "short problem" : "problem")} ${period}`;
  if (past.length === 1) return { tone: "warn", text: `${count}, ${dated(past[0].from, hass)}${length < 600 ? "" : `, ${span(length / 60)} long`}.` };
  if (length >= 600) return { tone: "warn", text: `${count}, the longest ${span(length / 60)} on ${weekday(longest.from)}.` };
  const counts = new Map();
  for (const e of past) counts.set(weekday(e.from), (counts.get(weekday(e.from)) ?? 0) + 1);
  const [day, most] = [...counts].sort((a, b) => b[1] - a[1])[0];
  if (most > 2) return { tone: "warn", text: `${count}, ${most === past.length ? "all" : `${most} of them`} on ${day}.` };
  return { tone: "warn", text: `${count}, last ${dated(past[0].from, hass)}.` };
}

function verdict(lines, hass, extras, events, history, now, start) {
  const faults = lines.filter((l) => l.problem && l.problem !== "off" && !l.quiet && (!l.hidden || l.active));
  const wan = lines.filter((l) => !l.vpn && l.problem !== "off");
  const since = (l) => l.outages.at(-1)?.from ?? now;
  const told = (l) => explain(l, since(l), start, now, lines, extras?.lines?.[l.id]);
  if (wan.length && wan.every((l) => l.problem)) return { status: "No internet", tone: "bad", say: told(wan[0]), level: "bad" };
  if (lines.length && lines.every((l) => l.problem === undefined)) return { status: "No data", tone: "dim", say: "", level: "warn" };
  if (faults.length) {
    const [main] = faults;
    let status = "One line down";
    if (faults.length > 1) status = `${faults.length} lines down`;
    else if (main.vpn) status = main.kind === "cmap" ? "Tunnel down" : "VPN down";
    if (main === wan[0]) status = "On backup";
    const more = faults.length > 1 ? ` Also down: ${faults.slice(1).map((l) => l.name).join(", ")}.` : "";
    return { status, tone: "warn", say: told(main) + more, level: "bad" };
  }
  const past = history ? recall(events, hass, now) : { tone: "ok", text: "" };
  return { status: "Online", tone: "ok", say: past.text, level: past.tone };
}

// --------------------------------------------------------------------- model

/** Recorded rows from `start` on; the row that was valid then becomes the first one. */
function cut(history, start) {
  return Object.fromEntries(Object.entries(history).map(([id, rows]) => {
    const first = Math.max(0, rows.findLastIndex((row) => row.lu <= start));
    return [id, rows.slice(first).map((row) => (row.lu < start ? { ...row, lu: start } : row))];
  }));
}

/** Problems worth telling: on a line of this card, since `start`, and not simply how things are. */
function recent(events, lines, now, start) {
  const hidden = new Set(lines.filter((l) => l.hidden).map((l) => l.entity));
  return events.filter((e) => !hidden.has(e.id) && (e.to ?? now) > start && !(e.line?.quiet && e.to === null));
}

/** The last 7 days: strips, problems and traffic, but never the state of now. */
function lookBack(router, hass, config, history, now, today) {
  const strip = parts(now, true);
  const start = strip[0][0];
  const routes = router.route ? segments(router.route, hass, history, now) : [];
  const lines = today.map((l) => {
    const line = readLine(l, hass, config, history, now, true);
    return { ...line, problem: l.problem, used: usage(line, routes, hass, history, now), quiet: l.quiet && line.outages.at(-1)?.from <= start };
  });
  const { restarts, blind, events } = collect(router, lines, routes, hass, history, now, config);
  const known = Math.min(now, ...lines.flatMap((l) => l.seen.map((x) => x.from)));
  return {
    strip, events: recent(events, lines, now, start), days: strip.filter(([, to], i) => i % 4 === 3 && to > known).length,
    lines: new Map(lines.map((l) => [l.entity, { cells: cells(l, l.quiet, [...restarts, ...l.reconnects], blind, now, strip), volume: volume(l, hass, history, strip) }])),
  };
}

/** Facts and the week of the line that was opened. */
function details(l, row, day, back, hass) {
  const facts = [];
  if (row.speed) facts.push(["Now", `↓ ${megabits(row.speed[0])} ↑ ${megabits(row.speed[1])} Mbit/s`]);
  if (row.uptime) facts.push(["Connected for", row.uptime]);
  if (row.address) facts.push(["Address", row.address]);
  if (row.errors) facts.push(["Errors", String(row.errors)]);
  if (day) facts.push(["Last 24 h", amount(total(day))]);
  const bytes = back?.lines.get(l.entity).volume;
  if (bytes) facts.push(["Last 7 days", amount(total(bytes))]);
  const last = back?.events.find((e) => e.id === l.entity || e.kind === "restart");
  const days = bytes && total(bytes) >= STEP
    ? Array.from({ length: DAYS }, (_, i) => ({ day: weekday(back.strip[i * 4][0]), bytes: total(bytes.slice(i * 4, i * 4 + 4)) })) : null;
  return { facts, days, last: last ? `Last problem: ${last.text.toLowerCase()}, ${dated(last.from, hass)}` : "" };
}

/**
 * Everything the card says. `history` maps entities to recorded rows of the last
 * `days`, `extras` are the integration's own details; the card works without
 * either of them. `view` is what was tapped: `week`, the `open` line, `unfold`.
 */
export function model(router, hass, { config = {}, extras = null, history: recorded = null, now: ms, days = 1, view = {} }) {
  if (!router) return null;
  const now = ms / 1000;
  const start = now - CELLS * HOUR;
  const history = recorded && days > 1 ? cut(recorded, start) : recorded;
  const observation = hass.states[router.observation]?.state;
  const fresh = !router.observation || observation === "current" || observation === undefined;
  const routes = router.route ? segments(router.route, hass, history, now) : [];
  const route = hass.states[router.route];
  const lines = router.lines.map((p) => readLine(p, hass, config, history, now, fresh)).sort((a, b) => b.rank - a.rank || a.name.localeCompare(b.name));
  lines.filter((l) => l.kind === "wan").forEach((l, i) => { l.role = i ? `Backup ${i}` : "Primary"; });
  const more = (l) => extras?.lines?.[l.id] ?? {};
  for (const l of lines) {
    l.used = usage(l, routes, hass, history, now);
    l.route ||= fresh && route?.state === l.id;
    l.active = l.kind === "wan" && (l.route || more(l).devices > 0 || overlaps(l.used, now - HOUR, now + 1));
  }
  const working = lines.filter((l) => l.problem === null);
  // A provider that carries a VPN works as hard as one that serves devices itself.
  for (const l of working.filter((x) => x.vpn)) {
    const below = more(l).via ?? (l.route ? route?.attributes?.provider_id : null);
    l.below = lines.find((x) => x.id === below && !x.vpn);
    if (l.below && l.active) l.below.active = l.below.carries = true;
  }
  const top = lines.find((l) => !l.vpn && l.problem !== "off");
  for (const l of lines) {
    // Down for the whole day is how things are, unless it is the main line or the only one left.
    l.quiet = Boolean(history && l.problem && l !== top && l.outages.at(-1)?.from <= start);
  }
  const { restarts, blind, events } = collect(router, lines, routes, hass, history, now, config);
  const back = recorded && days > 1 && (view.week || view.open) ? lookBack(router, hass, config, recorded, now, lines) : null;
  const switchable = Boolean(history) && shows(config, "week") && shows(config, "timeline") && !shows(config, "short");
  const week = switchable && view.week && back !== null;
  const strip = week ? back.strip : parts(now, false);
  const volumes = new Map(lines.map((l) => [l, history ? volume(l, hass, history, parts(now, false)) : null]));
  const drawn = new Map(lines.map((l) => [l, week ? back.lines.get(l.entity).volume : volumes.get(l)]));
  const peak = Math.max(FULL, ...[...drawn.values()].flatMap((list) => list ?? []));
  const shared = lines.filter((l) => l.problem === null && more(l).shared);
  const flow = shared.reduce((sum, l) => sum + (rate(l.down, hass) ?? 0), 0);
  const rows = lines.map((l) => {
    const x = more(l);
    const ok = l.problem === null;
    const word = l.vpn ? (l.active ? "In use" : "Connected") : l.active ? "In use" : "Ready";
    const part = flow > BUSY ? ` ${Math.round(((rate(l.down, hass) ?? 0) / flow) * 100)}%` : "";
    const session = Date.parse(hass.states[l.session]?.state) / 1000;
    const bytes = shows(config, "traffic") && l.problem !== "off" ? drawn.get(l) : null;
    const letters = !history ? "" : week ? back.lines.get(l.entity).cells : cells(l, l.quiet, [...restarts, ...l.reconnects], blind, now, strip);
    const row = {
      id: l.entity, own: true, name: l.name, icon: l.icon, vpn: l.vpn, type: l.type, role: l.role ?? "", route: ok && l.route, hidden: l.hidden,
      state: ok ? word : l.problem === "off" ? "Off" : l.problem ? TROUBLE[l.problem].state : "Unknown",
      tone: ok ? (l.vpn || l.active ? "live" : "calm") : l.problem === "off" || l.quiet ? "off" : l.problem ? "bad" : "dim",
      chain: l.problem && !l.quiet ? CHAINS[l.problem] : undefined, share: ok && x.shared ? `Balanced${part}` : "",
      devices: !ok || !(x.devices > 0 || l.carries) ? "" : [x.devices > 0 && plural(x.devices, "device"), l.carries && "VPN"].filter(Boolean).join(" + "),
      via: l.below ? `via ${l.below.role}` : "",
      cells: letters, traffic: bytes && total(bytes) >= STEP ? `${amount(total(bytes))} in ${week ? "7 days" : "24 h"}` : "",
      bars: bytes ? bytes.map((x, i) => ("aw".includes(letters[i]) ? Math.max(LOW, Math.round(HIGH * Math.sqrt(x / peak))) : LOW)) : null,
      speed: ok && l.down ? [rate(l.down, hass), rate(l.up, hass)] : null, uptime: ok && session ? span((now - session) / 60) : "",
      address: ok ? l.address ?? "" : "", errors: x.errors ?? null, more: null,
    };
    if (shows(config, "expand") && view.open === l.entity) row.more = details(l, row, volumes.get(l), back, hass);
    return row;
  });
  for (const t of extras?.tunnels ?? []) {
    const state = { true: "Connected", false: "No answer", null: "Off" }[t.up ?? null];
    rows.push({ id: t.entity_id ?? router.route ?? router.observation, name: t.name, icon: "shield", vpn: true, type: vpnType(t.type) ?? t.type, role: "", route: false, state,
      tone: { true: "live", false: "bad", null: "off" }[t.up ?? null], share: "", devices: "", via: "", cells: "", bars: null, traffic: "", speed: null, uptime: "", address: "", errors: null, more: null });
  }
  const told = recent(events, lines, now, start);
  const result = verdict(lines, hass, extras, told, history, now, start);
  // The week tells the past; what is wrong now stays the same in both views.
  if (week && result.status === "Online") {
    const past = recallWeek(back.events, back.days, hass);
    Object.assign(result, { say: past.text, level: past.tone });
  }
  if (!fresh) {
    const since = blind.at(-1)?.from ?? Date.parse(hass.states[router.observation].last_changed) / 1000;
    Object.assign(result, { status: "No data", tone: "dim", level: "warn",
      say: observation === "unreachable" ? `The router has not answered for ${span((now - since) / 60)}. It may be off or restarting.`
        : observation === "delayed" ? "The last answer from the router was incomplete." : "Home Assistant is not connected to the router." });
  }
  const shown = rows.filter((l) => !l.hidden);
  return {
    name: config.name || extras?.site || router.name, id: router.route ?? router.observation, ...result,
    wan: shown.filter((l) => !l.vpn), vpn: shows(config, "vpn") ? shown.filter((l) => l.vpn) : [],
    week, switchable, asked: Boolean(view.week), unfold: Boolean(view.unfold),
    events: (week ? back.events : told).map((e) => ({ id: e.id, text: e.text, name: e.name, now: e.to === null,
      time: week ? dated(Math.max(e.from, strip[0][0]), hass) : clock(Math.max(e.from, start), hass),
      length: e.to === null ? "Now" : e.to - e.from >= 30 ? span((e.to - e.from) / 60) : "" })),
    axis: week ? Array.from({ length: DAYS }, (_, i) => weekday(strip[i * 4][0])) : [0, 6, 12, 18].map((i) => clock(strip[i][0], hass)),
  };
}

// -------------------------------------------------------------------- markup

const esc = (text) => String(text).replace(/[&<>"']/g, (c) => `&#${c.charCodeAt(0)};`);
const svg = (body) => `<svg class="icon" aria-hidden="true" viewBox="0 0 24 24">${body}</svg>`;
const ICONS = {
  shield: svg('<path d="M12 3l7 3v5c0 4.6-2.9 8.3-7 10-4.1-1.7-7-5.4-7-10V6z"/><path d="M9.2 12l2 2 3.6-3.8"/>'),
  port: svg('<rect x="4" y="4" width="16" height="13" rx="2"/><path d="M8 4v4m4-4v4m4-4v4M9 17v3h6v-3"/>'),
  mobile: svg('<path d="M5 19v-3m4.7 3v-6m4.6 6V9M19 19V5"/>'),
  link: svg('<path d="M9 15l6-6M7 11l-2 2a4.2 4.2 0 0 0 6 6l2-2M11 7l2-2a4.2 4.2 0 0 1 6 6l-2 2"/>'),
};
const EVENTS_SHOWN = 5;

const megabits = (value) => {
  const m = (value ?? 0) / 1e6;
  return m >= 9.95 ? String(Math.round(m)) : m.toFixed(m >= 0.05 ? 1 : m > 0.005 ? 2 : 0);
};

const chainMarkup = (chain) => `<div class="chain">${["Port", "Address", "Internet"].map((name, i) => `${
  i ? `<u class="${{ ok: "ok", no: "cut" }[chain[i]] ?? ""}"></u>` : ""}<span class="${chain[i]}"><i></i>${name}</span>`).join("")}</div>`;

function cellsMarkup({ cells: text, bars }, week) {
  const bad = (part) => /[wd]/.test(part);
  const groups = week ? text.match(/.{4}/g) : [...text];
  const count = groups.filter(bad).length;
  const label = /^[nf]+$/.test(text) ? "no data" : count ? `problems ${week ? "on" : "in"} ${plural(count, week ? "day" : "hour")}` : "no problems";
  const bits = [...text].map((c, i) => `<i class="${c}"${bars && bars[i] !== LOW ? ` style="height:${bars[i]}px"` : ""}></i>`);
  const drawn = week ? groups.map((_, i) => `<span>${bits.slice(i * 4, i * 4 + 4).join("")}</span>`) : bits;
  return `<div class="cells${week ? " week" : ""}" role="img" aria-label="Last ${week ? "7 days" : "24 hours"}: ${label}">${drawn.join("")}</div>`;
}

const CHEVRON = '<svg class="chevron" aria-hidden="true" viewBox="0 0 24 24"><path d="M6 9l6 6 6-6"/></svg>';

function moreMarkup(l) {
  const { facts, days, last } = l.more;
  const most = days ? Math.max(...days.map((d) => d.bytes)) : 0;
  return `<div class="more">${facts.map(([name, value]) => `<div class="fact"><span>${name}</span><span>${esc(value)}</span></div>`).join("")}${
    days ? `<div class="days">${days.map((d) => `<div><small>${d.bytes === most ? amount(d.bytes) : ""}</small><i style="height:${Math.max(3, Math.round((44 * d.bytes) / most))}px"></i><span>${d.day}</span></div>`).join("")}</div>` : ""}${
    last ? `<div class="last">${esc(last)}</div>` : ""}<button type="button" class="link" data-id="${esc(l.id)}">Open in Home Assistant</button></div>`;
}

/** Tapping a line opens it in place, or its entity where there is nothing more to show. */
const target = (l, config) => (shows(config, "expand") && l.own ? `data-open="${esc(l.id)}" aria-expanded="${Boolean(l.more)}"` : `data-id="${esc(l.id)}"`);

// Long names wrap between words; a phone number stays in one piece.
const words = (text) => text.split(" ").map((word) => `<span class="word">${esc(word)}</span>`).join(" ");

function rowMarkup(l, config, week) {
  const traffic = l.more ? "" : l.traffic;
  // Use and traffic take a second row where the first is full: under a VPN and beside the route.
  const below = l.vpn ? Boolean(l.devices || l.via) : Boolean(l.route && (traffic || l.share));
  const use = [l.devices, l.via, traffic].filter(Boolean);
  const first = [l.type, l.role, l.share, ...(below ? [] : use)].filter(Boolean);
  const second = below ? use : [];
  const facts = l.more ? [] : [shows(config, "speed") && l.speed && `↓ ${megabits(l.speed[0])} ↑ ${megabits(l.speed[1])} Mbit/s`,
    shows(config, "uptime") && l.uptime && `Up ${l.uptime}`, shows(config, "address") && l.address,
    shows(config, "errors") && l.errors !== null && plural(l.errors, "error")].filter(Boolean);
  const sub = (list, tag = "") => (list.length || tag ? `<div class="sub"><span>${list.map((t, i) => (i || tag === null ? esc(t) : `<b>${esc(t)}</b>`)).join(" · ")}</span>${tag ?? ""}</div>` : "");
  return `<div class="line ${l.tone}"><button type="button" class="row" ${target(l, config)}><div class="tile">${ICONS[l.icon]}</div><div class="body"><div class="top"><div>${words(l.name)}</div><em>${l.state}</em></div>${
    sub(first, l.route ? "<mark>Default route</mark>" : "")}${sub(second, second.length ? null : "")}${l.chain ? chainMarkup(l.chain) : ""}${
    facts.length ? `<div class="det">${facts.map((t) => `<span>${esc(t)}</span>`).join("")}</div>` : ""}${
    shows(config, "timeline") && l.cells ? cellsMarkup(l, week) : ""}</div></button>${l.more ? moreMarkup(l) : ""}</div>`;
}

const chipMarkup = (l, config) => `<div class="line chip ${l.tone}"><button type="button" class="row" ${target(l, config)}>${ICONS[l.icon]}<div>${words(l.name)}</div><em>${
  esc((l.tone === "live" && l.devices) || l.state)}</em></button></div>`;

/** Lines switched off on purpose take one row until it is tapped. */
function foldMarkup(off, open, draw) {
  if (!off.length) return "";
  const what = plural(off.length, off[0].vpn ? "VPN" : "line");
  const title = open ? `Hide ${what}` : `${what} ${off.length === 1 ? "is" : "are"} off: ${off.map((l) => l.name).join(", ")}`;
  const row = `<button type="button" class="fold" data-fold="1" aria-expanded="${open}"><div>${words(title)}</div>${CHEVRON}</button>`;
  return open ? off.map(draw).join("") + row : row;
}

function logMarkup(events, week) {
  if (!events.length) return "";
  const rest = events.length - EVENTS_SHOWN;
  return `<div class="log${week ? " week" : ""}"><div class="cap">${week ? "Problems in 7 days" : "Last problems"}</div>${events.slice(0, EVENTS_SHOWN).map((e) => `<button type="button" class="event${e.now ? " now" : ""}" data-id="${esc(e.id)}"><time>${
    esc(e.time)}</time><span>${esc(e.text)}${e.name ? `<small>${esc(e.name)}</small>` : ""}</span><em>${e.length}</em></button>`).join("")}${
    rest > 0 ? `<div class="cap">and ${rest} more</div>` : ""}</div>`;
}

const axisMarkup = (m) => `<div class="axis${m.week ? " week" : ""}">${m.axis.map((t) => `<span>${esc(t)}</span>`).join("")}${m.week ? "" : "<span>Now</span>"}</div>`;

const switchMarkup = (m) => (m.switchable ? `<div class="switch" role="group" aria-label="Period">${[[1, "24 h"], [DAYS, "7 days"]].map(([days, text]) => `<button type="button" data-days="${
  days}" aria-pressed="${m.asked === days > 1}">${text}</button>`).join("")}</div>` : "");

export function markup(m, config) {
  if (!m) return '<div class="empty">No Keenetic router found. Add one in the Keenetic Router Pro integration, or choose another one in the card settings.</div>';
  const head = `<button type="button" class="head" data-id="${esc(m.id)}"><b>${esc(m.name)}</b><strong class="${m.tone}">${m.status}</strong></button>${
    m.say ? `<div class="say ${m.level}">${esc(m.say)}</div>` : ""}`;
  const draw = (l) => rowMarkup(l, config, m.week);
  const folds = shows(config, "expand") || shows(config, "short");
  const off = (list) => (folds ? list.filter((l) => l.state === "Off") : []);
  const on = (list) => (folds ? list.filter((l) => l.state !== "Off") : list);
  const strips = (list) => shows(config, "timeline") && list.some((l) => l.cells);
  if (shows(config, "short")) {
    const all = [...m.wan, ...m.vpn];
    const full = on(all).filter((l) => l.tone === "bad" || l.more);
    return `${head}<div class="short">${full.map(draw).join("")}${strips(full) ? axisMarkup(m) : ""}${
      on(all).filter((l) => !full.includes(l)).map((l) => chipMarkup(l, config)).join("")}${[m.wan, m.vpn].map((list) => foldMarkup(off(list), m.unfold, draw)).join("")}</div>`;
  }
  const group = (title, list, tool = "") => (list.length ? `<div class="group"><span>${title}</span>${tool}</div>${on(list).map(draw).join("")}${foldMarkup(off(list), m.unfold, draw)}` : "");
  return `${head}${group("Internet", m.wan, switchMarkup(m))}${group("VPN", m.vpn, m.wan.length ? "" : switchMarkup(m))}${
    strips([...on(m.wan), ...on(m.vpn)]) ? axisMarkup(m) : ""}${shows(config, "problems") ? logMarkup(m.events, m.week) : ""}`;
}

const STYLES = `
:host{display:block}
ha-card{--accent:var(--keenetic-accent,#00796b);--ink:var(--primary-text-color,#142335);--sub:var(--secondary-text-color,#526271);
--bad:var(--error-color,#ba2535);--warn:#b26a00;--calm:color-mix(in srgb,var(--ink) 24%,transparent);--line:color-mix(in srgb,var(--ink) 11%,transparent);
display:block;box-sizing:border-box;padding:14px 16px 12px;color:var(--ink);font-size:15px;line-height:1.3}
ha-card.dark{--accent:var(--keenetic-accent,#58e0be);--warn:#f5bd5c}
ha-card.dark:not(.themed){--bad:#ff817b}
*{box-sizing:border-box}
b,strong{font-weight:500}em,i{font-style:normal}
button{appearance:none;background:none;border:0;padding:0;margin:0;color:inherit;font:inherit;text-align:left;cursor:pointer;width:100%;border-radius:8px}
button:focus-visible{outline:2px solid var(--accent);outline-offset:2px}
.icon{width:20px;height:20px;display:block;fill:none;stroke:currentColor;stroke-width:1.8;stroke-linecap:round;stroke-linejoin:round}
.head{display:flex;align-items:baseline;gap:10px}
.head b{font-size:22px;overflow-wrap:anywhere;min-width:0}.head strong{margin-left:auto;font-size:18px;white-space:nowrap}
strong.ok{color:var(--accent)}strong.warn{color:var(--warn)}strong.bad{color:var(--bad)}strong.dim{color:var(--sub)}
.say{margin-top:4px;overflow-wrap:anywhere}.say.ok{color:var(--sub)}
.group{display:flex;align-items:center;gap:10px;font-size:13px;color:var(--sub);margin:14px 0 2px}
.group:after{content:"";flex:1;height:1px;background:var(--line)}
.switch{order:1;display:flex;border:1px solid var(--calm);border-radius:14px;overflow:hidden}
.switch button{width:auto;padding:5px 12px;border-radius:0;white-space:nowrap}.switch button:focus-visible{outline-offset:-2px;border-radius:14px}
.switch [aria-pressed=true]{background:color-mix(in srgb,var(--accent) 18%,transparent);color:var(--accent);font-weight:500}
.line{padding:7px 0}.row{display:flex;gap:12px}
.short{margin-top:8px}.short .axis{margin-bottom:8px}
.chip{padding:0}.chip .row{align-items:center;padding:5px 0}.chip .icon{flex:none;width:36px;color:var(--sub)}.chip.live .icon{color:var(--accent)}
.chip .row div{flex:1;min-width:0}.chip em{font-size:14px;color:var(--sub);white-space:nowrap}
.fold{display:flex;align-items:center;gap:8px;padding:8px 0 8px 48px;font-size:14px;color:var(--sub)}.fold div{flex:1;min-width:0}
.chevron{flex:none;width:20px;height:20px;fill:none;stroke:currentColor;stroke-width:1.8;stroke-linecap:round;stroke-linejoin:round}[aria-expanded=true] .chevron{transform:rotate(180deg)}
.more{margin:9px 0 3px 48px;padding-top:8px;border-top:1px solid var(--line);font-size:14px}
.fact{display:flex;justify-content:space-between;gap:12px;padding:1px 0;font-variant-numeric:tabular-nums}.fact span:first-child,.last{color:var(--sub)}.fact span:last-child{text-align:right;overflow-wrap:anywhere;min-width:0}
.days{display:flex;gap:6px;margin:10px 0 8px}.days div{flex:1;min-width:0;height:80px;display:flex;flex-direction:column;align-items:center;justify-content:flex-end;font-size:12px;color:var(--sub)}
.days i{width:100%;margin:2px 0 3px;border-radius:3px 3px 1px 1px;background:var(--accent)}.days small{font-size:12px;color:var(--ink);white-space:nowrap}
.link{width:auto;padding:6px 0;color:var(--accent);font-weight:500}
.tile{flex:none;width:36px;height:36px;margin-top:1px;border-radius:50%;display:grid;place-items:center;background:var(--line);color:var(--sub)}
.live .tile{background:color-mix(in srgb,var(--accent) 18%,transparent);color:var(--accent)}
.line.bad .tile{background:color-mix(in srgb,var(--bad) 18%,transparent);color:var(--bad)}
.off .tile,.dim .tile{background:none;box-shadow:inset 0 0 0 1px var(--calm)}
.body{flex:1;min-width:0;align-self:center}
.top{display:flex;align-items:baseline;gap:8px}
.top div{flex:1;min-width:0}.word{display:inline-block;max-width:100%;overflow-wrap:anywhere;vertical-align:top}
.top em{font-size:14px;color:var(--sub);white-space:nowrap}
.live .top em{color:var(--accent);font-weight:500}.line.bad .top em{color:var(--bad);font-weight:500}
.off .top div,.dim .top div{color:var(--sub)}
.sub{display:flex;flex-wrap:wrap;align-items:center;gap:2px 6px;font-size:13px;color:var(--sub);margin-top:2px}
.sub b{color:var(--ink);font-weight:400}
mark{background:none;border:1px solid;color:var(--accent);border-radius:9px;padding:0 5px;font-size:12px;line-height:16px;white-space:nowrap}
.det{display:grid;grid-template-columns:1fr auto;gap:0 12px;font-size:13px;margin-top:2px;font-variant-numeric:tabular-nums}
.cells{display:flex;align-items:flex-end;gap:2px;margin-top:6px}.cells.week{gap:6px}.cells.week span{flex:1;display:flex;align-items:flex-end;gap:1.5px}
.cells i{flex:1;height:7px;border-radius:2px;background:var(--calm)}
.cells .a{background:var(--accent)}.cells .w{background:var(--warn)}.cells .d{background:var(--bad)}.cells .n{background:none;box-shadow:inset 0 0 0 1px var(--calm)}.cells .f{background:none}
.axis{display:flex;justify-content:space-between;margin-left:48px;font-size:12px;color:var(--sub);font-variant-numeric:tabular-nums}
.axis.week span{flex:1;text-align:center}
.chain{display:flex;align-items:center;margin:7px 0 3px;font-size:13px;color:var(--sub)}
.chain span{display:flex;align-items:center;gap:5px}
.chain i{width:10px;height:10px;border-radius:50%;border:2px solid var(--calm)}
.chain .ok{color:var(--ink)}.chain .ok i{background:var(--accent);border-color:var(--accent)}
.chain .no{color:var(--bad);font-weight:500}.chain .no i{background:var(--bad);border-color:var(--bad)}
.chain u{flex:1;height:2px;margin:0 8px;background:var(--calm)}
.chain u.ok{background:var(--accent)}.chain u.cut{background:repeating-linear-gradient(90deg,var(--bad) 0 4px,transparent 4px 8px)}
.log{border-top:1px solid var(--line);margin-top:12px;padding-top:8px}
.cap{font-size:13px;color:var(--sub);margin-bottom:2px}
.event{display:flex;gap:12px;padding:4px 0}
.event time{flex:none;min-width:36px;color:var(--sub);font-variant-numeric:tabular-nums}
.week .event time{min-width:72px}
.event span{flex:1;min-width:0;overflow-wrap:anywhere}.event small{display:block;font-size:13px;color:var(--sub)}
.event em{white-space:nowrap;color:var(--sub)}.event.now em{color:var(--bad);font-weight:500}
.empty{color:var(--sub)}
`;

// ------------------------------------------------------------------- element

const Base = globalThis.HTMLElement ?? class {};
// The recorder commits every few seconds; asking sooner misses the change itself.
const SETTLE_MS = 7000;
const REFRESH_MS = 300000;
const TICK_MS = 30000;

class KeeneticInternetCard extends Base {
  static getStubConfig(hass) {
    const router = hass && discover(hass, {})?.id;
    return router ? { router } : {};
  }

  static async getConfigElement() {
    // The card editor loads ha-form lazily; a built-in card brings it in.
    const helpers = await globalThis.loadCardHelpers?.();
    const card = await helpers?.createCardElement({ type: "entities", entities: [] });
    await card?.constructor.getConfigElement?.();
    return document.createElement(`${CARD}-editor`);
  }

  setConfig(config) {
    if (config.hide !== undefined && !Array.isArray(config.hide)) throw new Error('"hide" must be a list of entities');
    if (config.names !== undefined && (typeof config.names !== "object" || config.names === null)) throw new Error('"names" must map entities to names');
    this._config = config;
    this._entities = null;
    this._view = {};
    this._update();
  }

  set hass(hass) {
    this._hass = hass;
    this._update();
  }

  connectedCallback() {
    this._clock ??= setInterval(() => this._tick(), TICK_MS);
    this._update(true);
    this._load();
  }

  disconnectedCallback() {
    clearInterval(this._clock);
    clearTimeout(this._soon);
    this._clock = this._soon = null;
  }

  getCardSize() {
    return Math.max(3, Math.ceil((this.offsetHeight || 350) / 50));
  }

  getGridOptions() {
    return { columns: 12, min_columns: 6, rows: "auto" };
  }

  _tick() {
    if (document.hidden) return;
    if (Date.now() - (this._loaded ?? 0) > REFRESH_MS) this._load();
    else this._details().then(() => this._update(true));
  }

  /** A week is read only while something on the card shows it. */
  get _wanted() {
    return this._view?.week || this._view?.open ? DAYS : 1;
  }

  /** Read the last day, or week, and the integration's own details. */
  async _load() {
    if (!this._hass || !this._router || this._loading) return;
    this._loading = true;
    const days = this._wanted;
    const { detailed, plain } = watched(this._router, this._config);
    const router = this._router.id;
    const end = Date.now();
    const ask = (ids, attributes) => (ids.length ? this._hass.callWS({
      type: "history/history_during_period", entity_ids: ids, start_time: new Date(days > 1 ? parts(end / 1000, true)[0][0] * 1000 : end - CELLS * HOUR * 1000).toISOString(), end_time: new Date(end).toISOString(),
      minimal_response: !attributes, no_attributes: !attributes, significant_changes_only: false,
    }) : {});
    try {
      const [a, b] = await Promise.all([ask(detailed, true), ask([...plain], false), this._details()]);
      if (this._router?.id === router) [this._history, this._days] = [{ ...a, ...b }, days];
    } catch {
      // No recorder, no past: the card still shows the present. A week that
      // could not be read leaves the day that is already here.
      if (days === 1) this._history = null;
      else if (this._router?.id === router) this._view.week = false;
    } finally {
      this._loaded = Date.now();
      this._loading = false;
    }
    // Meanwhile another router was chosen, or a tap asked for the whole week.
    if (this._router && (this._router.id !== router || this._wanted > days)) this._load();
    this._update(true);
  }

  async _details() {
    if (!this._router || !this._hass) return;
    const { id, entry } = this._router;
    let extras = null;
    try {
      extras = await this._hass.callWS({ type: `${DOMAIN}/lines`, entry_id: entry });
    } catch {
      // An older integration is still running, or the router is not loaded.
    }
    // Routers share line ids, so a late answer about another one would fit in.
    if (this._router?.id === id) this._extras = extras;
  }

  _prepare() {
    if (this._card) return;
    this.attachShadow({ mode: "open" }).innerHTML = `<style>${STYLES}</style><ha-card></ha-card>`;
    this._card = this.shadowRoot.querySelector("ha-card");
    this.shadowRoot.addEventListener("click", (event) => {
      const button = event.target.closest("button");
      if (button) this._tap(button.dataset);
    });
  }

  _tap({ id: entityId, open, days, fold }) {
    if (entityId) {
      this.dispatchEvent(new CustomEvent("hass-more-info", { detail: { entityId }, bubbles: true, composed: true }));
      return;
    }
    if (open) this._view.open = this._view.open === open ? null : open;
    if (days) this._view.week = Number(days) > 1;
    if (fold) this._view.unfold = !this._view.unfold;
    if (this._wanted > (this._days ?? 1)) this._load();
    this._update(true);
  }

  _update(force = false) {
    const hass = this._hass;
    if (!hass || !this._config || !this.isConnected) return;
    if (this._entities !== hass.entities || this._devices !== hass.devices || !this._router) {
      const before = this._router?.id;
      this._router = discover(hass, this._config);
      const { detailed, plain } = watched(this._router, this._config);
      this._ids = [detailed, [...plain, ...(this._router?.lines.map((l) => l.up) ?? [])].filter(Boolean)];
      [this._entities, this._devices] = [hass.entities, hass.devices];
      if (this._router && this._router.id !== before) {
        this._history = this._extras = null;
        [this._days, this._view] = [1, {}];
        this._load();
      }
      force = true;
    }
    const seen = this._ids.map((ids) => ids.map((id) => hass.states[id]));
    const same = (i) => this._seen?.[i].length === seen[i].length && seen[i].every((s, j) => s === this._seen[i][j]);
    if (this._seen && !same(0) && !this._soon) {
      this._soon = setTimeout(() => { this._soon = null; this._load(); }, SETTLE_MS);
    }
    if (!force && this._seen && same(0) && same(1) && this._dark === hass.themes?.darkMode) return;
    this._seen = seen;
    this._dark = hass.themes?.darkMode;
    this._render();
  }

  _render() {
    this._prepare();
    this._card.classList.toggle("dark", this._dark ?? matchMedia("(prefers-color-scheme:dark)").matches);
    const html = markup(model(this._router, this._hass, { config: this._config, extras: this._extras, history: this._history, days: this._days, view: this._view, now: Date.now() }), this._config);
    if (html === this._html) return;
    this._html = html;
    const key = (button) => JSON.stringify({ ...button.dataset });
    const active = this.shadowRoot.activeElement;
    const focused = active && key(active);
    this._card.innerHTML = html;
    if (focused) [...this._card.querySelectorAll("button")].find((b) => key(b) === focused)?.focus({ preventScroll: true });
  }
}

// -------------------------------------------------------------------- editor

const PARTS = {
  vpn: "VPN and tunnels", timeline: "Timeline", traffic: "Traffic as bar height", week: "Switch to the last 7 days", problems: "Last problems",
  expand: "Open a line in place when tapped", short: "Short card, only problems open", speed: "Speed of each line", uptime: "Uptime of each line",
  address: "IP address of each line", errors: "Errors of each line", ports: "Ethernet ports in the last problems",
};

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
    const router = discover(this._hass, this._config);
    const label = (l) => (l.kind === "cmap" ? `Tunnel ${l.id}` : this._hass.states[l.entity]?.attributes.description || l.id);
    const lines = (router?.lines ?? []).map((l) => ({ value: l.entity, label: label(l) }));
    this._labels = { router: "Router", name: "Name on the card", hide: "Hide lines", ...PARTS,
      ...Object.fromEntries(lines.map((l) => [`name ${l.value}`, l.label])) };
    return [
      { name: "router", selector: { select: { mode: "dropdown", options: classify(this._hass).map((r) => ({ value: r.id, label: r.name })) } } },
      { name: "name", selector: { text: {} } },
      { type: "grid", name: "", flatten: true, schema: Object.keys(PARTS).map((name) => ({ name, selector: { boolean: {} } })) },
      { name: "hide", selector: { select: { multiple: true, mode: "list", options: lines } } },
      { type: "expandable", name: "", flatten: true, title: "Names of the lines", schema: lines.map((l) => ({ name: `name ${l.value}`, selector: { text: {} } })) },
    ];
  }

  _update() {
    if (!this._hass || !this._config) return;
    if (!this._form) {
      this._form = document.createElement("ha-form");
      this._form.computeLabel = (field) => this._labels[field.name] ?? field.title;
      this._form.addEventListener("value-changed", (event) => {
        event.stopPropagation();
        this._config = fromForm(this._config, event.detail.value);
        this._update();
        this.dispatchEvent(new CustomEvent("config-changed", { detail: { config: this._config }, bubbles: true, composed: true }));
      });
      this.append(this._form);
    }
    if (this._entities !== this._hass.entities || this._shown !== this._config.router) {
      [this._entities, this._shown] = [this._hass.entities, this._config.router];
      this._form.schema = this._schema();
    }
    this._form.hass = this._hass;
    this._form.data = toForm(this._config);
  }
}

export const toForm = (config) => ({ router: config.router ?? "", name: config.name ?? "", hide: config.hide ?? [],
  ...Object.fromEntries(Object.keys(DEFAULTS).map((part) => [part, shows(config, part)])),
  ...Object.fromEntries(Object.entries(config.names ?? {}).map(([id, name]) => [`name ${id}`, name])) });

/** The form back to card configuration, leaving out everything that is empty or a default. */
export function fromForm(config, value) {
  const { router, name, hide, names, ...rest } = config;
  for (const part of Object.keys(DEFAULTS)) delete rest[part];
  const entered = Object.entries(value).filter(([k, v]) => k.startsWith("name ") && String(v ?? "").trim());
  return { ...rest, ...(value.router ? { router: value.router } : {}), ...(value.name ? { name: value.name } : {}),
    ...Object.fromEntries(Object.entries(DEFAULTS).filter(([part, usual]) => (value[part] ?? usual) !== usual).map(([part]) => [part, value[part]])),
    ...(entered.length ? { names: Object.fromEntries(entered.map(([k, v]) => [k.slice(5), v])) } : {}),
    ...(value.hide?.length ? { hide: value.hide } : {}) };
}

if (globalThis.customElements && !customElements.get(CARD)) {
  customElements.define(CARD, KeeneticInternetCard);
  customElements.define(`${CARD}-editor`, KeeneticInternetCardEditor);
  globalThis.customCards = globalThis.customCards ?? [];
  globalThis.customCards.push({ type: CARD, name: "Keenetic Internet", preview: true,
    description: "Every uplink and VPN of one Keenetic router: what is in use, what is wrong and what went wrong today." });
}
