  // The pure logic between the markers has no DOM; tests/hubsite/test_page.py runs it under node.
  // pm-pure:begin
  const PM_DAY = 86400000;
  // Refs may be question ids (Q-nnn); entries shaped like a ledger id are never shown.
  const keptRefs = a => Array.isArray(a) ? a.filter(r => !/^(?:R-\d+|H-[a-z0-9][a-z0-9-]*-\d+)$/.test(String(r))) : [];
  // A todo's commands as a list: an array, a lone string, or the older `command`.
  const pmCommands = t => Array.isArray(t.commands) ? t.commands.filter(c => typeof c === "string" && c.trim()) : typeof t.commands === "string" && t.commands.trim() ? [t.commands] : typeof t.command === "string" && t.command.trim() ? [t.command] : [];
  // The question tab a doc belongs to: a done one (no ruling needed) sits with logged, and an
  // unknown or missing status lands in "other".
  const pmQBucket = d => d.status === "open" || d.status === "answered" || d.status === "filed" || d.status === "logged" ? d.status : d.status === "done" ? "logged" : "other";
  // How current a view the server reads is, from its rows' posted_at (stale after 3 days).
  function pmFresh(items, now){
    const t = items.map(x => x.posted_at).filter(Boolean).sort().pop();
    if (!t) return { kind: "never" };
    const ms = new Date(t).getTime();
    return !isNaN(ms) && ms < now - 3 * PM_DAY ? { kind: "stale", since: t } : { kind: "fresh" };
  }
  // The hub server's page. Everything below reads what GET /api/v1/snapshot answers.
  const pmAgo = ms => { const m = Math.max(0, Math.round(ms / 60000)); return m < 1 ? "under a minute" : m < 60 ? m + " min" : m < 1440 ? Math.floor(m / 60) + " h" : Math.floor(m / 1440) + " d"; };
  // The hub's session watch (the snapshot's watcher; null: no push worker, nothing said) as one line.
  function watcherText(watcher){
    return !watcher || typeof watcher !== "object" ? "" : watcher.state === "up" ? "The hub's session watch is running."
      : watcher.state === "down" ? (Number.isFinite(watcher.age) ? "The hub's session watch has had no success for " + pmAgo(watcher.age * 1000) + "." : "The hub's session watch has had no recent success.")
      : "No session watch runs on this hub.";
  }
  // The snapshot's push (null: this hub server sends no push notifications) as one line: delivery up or down, and
  // how many items still wait for a written delivery.
  function pushText(p){
    if (!p || typeof p !== "object") return "Push notifications are off on this hub server.";
    const n = Number.isInteger(p.undelivered) ? p.undelivered : null;
    const owed = n == null ? "" : n === 0 ? "; nothing undelivered." : "; " + n + (n === 1 ? " item" : " items") + " undelivered.";
    if (p.state === "down") return "Push delivery is down" + (owed || ".");
    return "Push delivery is up" + (owed || ".");
  }
  // A parked item is amber once it has been parked for more than 2 days. A bare day (2026-01-02) counts from its start.
  const PARKED_OLD_DAYS = 2;
  const parkedOld = (at, now) => { const t = new Date(at || NaN).getTime(); return !isNaN(t) && now - t > PARKED_OLD_DAYS * PM_DAY; };
  // The parked rows as [{repo, items}], repositories by name, each one's items longest parked first (an unknown time last).
  function parkedGroups(rows, now){
    const by = new Map();
    for (const p of rows) { const r = String(p.repo || "other"); if (!by.has(r)) by.set(r, []); by.get(r).push({ ...p, old: parkedOld(p.parked_at, now) }); }
    const k = p => String(p.parked_at || "￿");
    return [...by.keys()].sort((a, b) => a.localeCompare(b)).map(repo => ({ repo, items: by.get(repo).sort((a, b) => k(a).localeCompare(k(b)) || String(a.item).localeCompare(String(b.item))) }));
  }
  // The agents' documents (pages/<id>), newest first by updated_at, else at; every field is read as text, and
  // version is kept only when it is a whole number. A body (page_html/<id>) is not in the snapshot: the reader
  // asks the server for it (GET /api/v1/pages/<id>) when a document is opened.
  const pageStr = v => typeof v === "string" ? v : typeof v === "number" && isFinite(v) ? String(v) : "";
  function pageRows(col){
    const rows = col("pages").map(d => ({ id: d.id, title: pageStr(d.title), repo: pageStr(d.repo), from: pageStr(d.from), summary: pageStr(d.summary),
      refs: Array.isArray(d.refs) ? d.refs.filter(r => typeof r === "string") : [], at: pageStr(d.at), updated_at: pageStr(d.updated_at),
      kind: pageStr(d.kind), folder: pageStr(d.folder), bytes: Number.isInteger(d.bytes) && d.bytes >= 0 ? d.bytes : null,
      version: Number.isInteger(d.version) ? d.version : null }));
    const k = p => p.updated_at || p.at;
    rows.sort((a, b) => k(b).localeCompare(k(a)) || a.id.localeCompare(b.id));
    return rows;
  }
  // The machine lock's notices (views.notices), newest first by at, then id; a notice needs a text id, and every
  // other field is read as text.
  function noticeRows(v){
    const rows = (Array.isArray(v) ? v : []).filter(n => n && typeof n === "object" && typeof n.id === "string" && n.id)
      .map(n => ({ id: n.id, title: pageStr(n.title), text: pageStr(n.text), repo: pageStr(n.repo), at: pageStr(n.at), run: pageStr(n.run), phase: pageStr(n.phase) }));
    rows.sort((a, b) => b.at.localeCompare(a.at) || b.id.localeCompare(a.id));
    return rows;
  }
  // The runs that have a start notice and no end notice yet: the lock may still hold them.
  function openRuns(rows){
    const ended = new Set(rows.filter(n => n.phase === "end").map(n => n.run));
    return [...new Set(rows.filter(n => n.phase === "start" && n.run && !ended.has(n.run)).map(n => n.run))];
  }
  // The page's lists from one snapshot. gone is {view: reason} for a view the server could not give at all;
  // partial is {view: [text]} for a repository whose part of a view failed while the rest is shown; stale is
  // {view: [{repo, reason, since}]} for a repository whose items are those of an earlier read, the last one
  // having failed (reason is the server's own phrase for the failure, since the time the hub server last
  // fetched that repository, which is not the time of the read shown).
  // The statuses of an approval once the owner (or time) has decided it: the Decided tab.
  const APPROVAL_SAID = { approved: "Approved", denied: "Denied", consumed: "Approved and used", expired: "Expired" };
  const DECIDED = ["approved", "denied", "consumed", "expired"];
  function hubState(snap){
    const s = snap && typeof snap === "object" ? snap : {};
    const obj = v => v && typeof v === "object" && !Array.isArray(v) ? v : {};
    const col = n => Object.entries(obj(obj(s.collections)[n])).map(([id, d]) => ({ ...obj(d), id }));
    const views = obj(s.views), list = v => Array.isArray(v) ? v.filter(x => x && typeof x === "object") : [];
    const gone = {}, partial = {}, stale = {};
    for (const [k, v] of Object.entries(obj(s.unavailable))) gone[k] = String(v);
    const rows = (name, make) => list(views[name]).flatMap(d => {
      const bad = d.fetch_error || d.error;
      if (d.stale || d.fetch_error) (stale[name] = stale[name] || []).push({ repo: String(d.repo || "?"), reason: bad ? String(bad) : "", since: d.fetched_at ? String(d.fetched_at) : "" });
      else if (d.error) (partial[name] = partial[name] || []).push(String(d.repo || "?") + ": " + String(d.error));
      return list(d.items).map(i => make(d, i));
    });
    const base = (d, i) => ({ id: d.repo + ":" + i.id, repo: d.repo, item: i.id, title: i.t, posted_at: d.fetched_at });
    const backlog = rows("backlog", (d, i) => ({ ...base(d, i), priority: i.p, status: i.s, q: i.q ?? null, parked_at: i.parked_at ?? null, parked_at_from: i.parked_at_from ?? null, branch: i.branch ?? null, session: i.session ?? null }));
    const completed = rows("completed", (d, i) => ({ ...base(d, i), done_at: i.d, days: d.days }));
    const u = obj(views.usage), a = obj(views.agents), sk = obj(views.skills);
    if (u.available === false && !gone.usage) gone.usage = String(u.reason || "no reason given");
    if (a.available === false && !gone.agents) gone.agents = String(a.reason || "no reason given");
    const pct = v => v && typeof v === "object" ? v.pct ?? v.used ?? null : v;
    if (sk.available === false && !gone.skills) gone.skills = String(sk.reason || "no reason given");
    // Each reading carries its own age (minutes before as_of): an old usage file is shown as old, not as read now. No
    // age (unknown, or a server from before ages) leaves the time unknown, or as_of for an older server's payload.
    const readAt = v => { if (!("age" in v)) return u.as_of; const t = Date.parse(u.as_of); return Number.isInteger(v.age) && !isNaN(t) ? new Date(t - v.age * 60000).toISOString() : null; };
    const usage = Object.entries(obj(u.accounts)).map(([account, v]) => ({ id: account, account, five_hour: pct(obj(v).five), seven_day: pct(obj(v).week), measured_at: readAt(obj(v)), ...(obj(v).five_reset !== undefined ? {five_reset: obj(v).five_reset} : {}), ...(obj(v).week_reset !== undefined ? {week_reset: obj(v).week_reset} : {}), ...(obj(v).stale === true ? {stale: true} : {}), ...(obj(v).missing === true ? {missing: true} : {}) }));
    const agents = list(a.agents).map(x => ({ id: String(x.name || ""), model: x.model, effort: x.effort === "-" ? "" : x.effort, role: x.description }));
    const skills = list(sk.skills).map(x => ({ id: String(x.name || ""), description: x.description, source: typeof x.source === "string" ? x.source : "" }));
    const pages = pageRows(col);
    return { pages, revision: Number.isInteger(s.revision) ? s.revision : 0, gone, partial, stale,
      push: s.push && typeof s.push === "object" ? s.push : null, code: s.code && typeof s.code === "object" ? s.code : null, watcher: s.watcher && typeof s.watcher === "object" ? s.watcher : null,
      docs: col("questions").map(d => ({ status: "open", ...d })), inbox: col("inbox"), todos: col("todos").map(d => ({ status: "open", ...d })),
      stories: col("stories").map(d => ({ status: "submitted", ...d })), skilledits: col("skill_edits"), landings: col("landings"),
      repos: list(views.repos).map(r => ({ id: String(r.name || ""), ...r })), backlog, completed, parked: backlog.filter(b => b.status === "parked"), usage, agents, skills, notices: noticeRows(views.notices),
      approvals: col("approvals").filter(d => d.status === "pending").sort((x, y) => String(x.created_at || "").localeCompare(String(y.created_at || ""))),
      decided: col("approvals").filter(d => DECIDED.includes(d.status)).sort((x, y) => String(y.decided_at || "").localeCompare(String(x.decided_at || ""))), strong: s.strong === true };
  }
  // The wait before the next try after `fails` failures in a row: the server's Retry-After when it gave one (1 s to 300 s), else 2 s doubling to 60 s.
  // An unpaired browser waits at least HUB_UNPAIRED_MS: it keeps reading, slowly, so that it carries on by itself once
  // the server accepts its session again (a refusal at a hub server restart), and is never a tight loop.
  const HUB_UNPAIRED_MS = 45000;
  const hubRetryMs = (fails, retryAfter, unpaired) => {
    const r = Number(retryAfter), asked = r > 0 ? Math.max(1, Math.min(r, 300)) * 1000 : 0;
    return unpaired ? Math.max(HUB_UNPAIRED_MS, asked) : asked || Math.min(60000, 1000 * 2 ** Math.min(Math.max(fails, 1), 6));
  };
  // The watch loop's wait after a failure. When it was the long-poll that failed and the snapshot read just before it
  // answered (read), the server is there and only the long request is cut (a proxy or tunnel closing it, a 502 or a
  // 524): the snapshot is read again within HUB_POLL_MS whatever the run of failures, so the page still follows the
  // hub by polling. A wait the server asked for (Retry-After) and an unpaired browser keep hubRetryMs's.
  const HUB_POLL_MS = 15000;
  const hubNextMs = (fails, retryAfter, unpaired, read) => {
    const ms = hubRetryMs(fails, retryAfter, unpaired);
    return read && !unpaired && !(Number(retryAfter) > 0) ? Math.min(ms, HUB_POLL_MS) : ms;
  };
  // A question bound to a record (its record is an object): only its card offers the standing-rule box and button.
  const qBound = d => !!(d && d.record && typeof d.record === "object" && !Array.isArray(d.record));
  // An answer as the card sends it (POST /questions/<id>/answer, the version added by pin): the choice and the note,
  // and standing when the owner ticked the box on a bound question. Its asker logs a standing rule in the rulebook.
  const answerBody = (d, draft) => ({ choice: draft.choice, note: String(draft.note || "").trim(), ...(qBound(d) && draft.standing === true ? { standing: true } : {}) });
  // A filed answer the hub marked done once its asker had it (done_by "hub"): it still takes a new answer and a promote.
  const hubDone = d => !!d && d.status === "done" && d.done_by === "hub";
  // A filed answer the owner may still make a standing rule: the same route with standing and no choice.
  const canPromote = d => qBound(d) && (d.status === "filed" || hubDone(d)) && !d.standing;
  // The next reset of a usage window: local time and a countdown, from the UTC time the hub serves. A missing, unreadable
  // or already-past time is "reset unknown": a reset that has gone by is not the next one.
  const resetText = (iso, nowMs) => {
    const t = typeof iso === "string" && iso ? Date.parse(iso) : NaN, ms = t - nowMs;
    if (isNaN(t) || !(ms > 0)) return "reset unknown";
    const m = Math.round(ms / 60000), h = Math.floor(m / 60), d = Math.floor(h / 24);
    const left = m < 60 ? m + " m" : h < 48 ? h + " h " + (m % 60) + " m" : d + " d " + (h % 24) + " h";
    return "resets " + new Date(t).toLocaleString([], {weekday:"short", hour:"2-digit", minute:"2-digit"}) + " · in " + left;
  };
  // pm-pure:end

