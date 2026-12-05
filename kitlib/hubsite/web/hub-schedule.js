  // ---- Schedule: the machine lock as the owner reads it (docs/hub-using.md "Using the hub"). It draws from the one lock
  // view `mach` holds (the watcher above keeps it current) and changes the lock only through the owner routes /lock/...,
  // whose answer carries the lock's view after the change. Now: what runs, what waits, today's holds, and a History of
  // finished runs with the run stats. Week: the half-hour grid, where two clicks pick a window to reserve. Holds: every
  // hold, the owner's and the agents', with New hold and each hold's Edit and Release. Settings: Game mode with its
  // games list, and the Division.
  // Times are the PC's: the view's `now` carries its offset from UTC, and every time here is read at that offset.
  // A control this login may not use is disabled and says why (the route's own `writes` answer).
  const SCH_DAY = 86400000, SCH_HALF = 1800000, SCH_DAYS = 7, SCH_ROWS = 48, SCH_BACK = 14, SCH_AHEAD = 28;
  const SCH_WD = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];
  const SCH_MO = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
  const msOf = iso => { const t = Date.parse(iso || ""); return isNaN(t) ? null : t; };
  const p2 = n => String(n).padStart(2, "0");
  const schOff = () => { const m = /([+-])(\d\d):(\d\d)$/.exec((mach.view && mach.view.now) || ""); return m ? (m[1] === "-" ? -1 : 1) * (Number(m[2]) * 60 + Number(m[3])) : 0; };
  // The PC's offset at instant t. The view carries only the offset now; where this browser is in that same zone
  // right now (the usual case), its own rules give the offset at t, so a DST change inside the week is followed.
  const schOffAt = t => { const n = schNow(); return -new Date(n).getTimezoneOffset() === schOff() ? -new Date(t).getTimezoneOffset() : schOff(); };
  const schPc = t => new Date(t + schOffAt(t) * 60000);                   // read with getUTC*: the PC's wall clock
  // A wall-clock reading (ms as if UTC, so calendar arithmetic is exact) back to the instant it names on the PC.
  const schFromWall = w => { const t = w - schOff() * 60000; return w - schOffAt(t) * 60000; };
  const schHm = t => { const d = schPc(t); return p2(d.getUTCHours()) + ":" + p2(d.getUTCMinutes()); };
  const schDay = t => { const d = schPc(t); return SCH_WD[d.getUTCDay()] + " " + d.getUTCDate() + " " + SCH_MO[d.getUTCMonth()]; };
  const schWhen = iso => { const t = msOf(iso); return t == null ? "" : schDay(t) + " " + schHm(t); };
  const schNow = () => msOf(mach.view && mach.view.now) || Date.now();
  const schTodayWall = () => { const d = schPc(schNow()); return Date.UTC(d.getUTCFullYear(), d.getUTCMonth(), d.getUTCDate()); };
  const schToday = () => schFromWall(schTodayWall());
  const schIso = t => new Date(t).toISOString().replace(/\.\d{3}Z$/, "Z");
  const schDur = s => { if (s == null || isNaN(s)) return ""; s = Math.round(Number(s)); if (s < 90) return s + " s"; const m = Math.round(s / 60); if (m < 90) return m + " min"; return Math.floor(m / 60) + " h " + p2(m % 60) + " min"; };
  const schMb = n => n == null ? "" : n >= 1024 ? (n / 1024).toFixed(1) + " GB" : Math.round(n) + " MB";
  const schRanges = list => {
    const xs = [...new Set((list || []).filter(n => Number.isInteger(n)))].sort((a, b) => a - b), out = [];
    for (let i = 0; i < xs.length; i++) { let j = i; while (j + 1 < xs.length && xs[j + 1] === xs[j] + 1) j++; out.push(j > i ? xs[i] + "-" + xs[j] : String(xs[i])); i = j; }
    return out.join(", ");
  };
  const schPools = c => { c = c || {}; const out = []; if ((c.cpu || []).length) out.push("cpu " + schRanges(c.cpu)); if ((c.gpu || []).length) out.push("gpu " + schRanges(c.gpu)); return out.join("; "); };
  const schWho = h => h.owner === "owner" ? "you" : h.owner === "game" ? "game" + (h.game && h.game.name ? ": " + h.game.name : "") : [h.repo, h.slug].filter(Boolean).join("/") || "agent";
  const schScope = h => (h.scope || "") + (h.scope === "whole" ? "" : schPools(h.covers || h.slots) ? " (" + schPools(h.covers || h.slots) + ")" : "");
  const schName = x => [x.repo, x.slug].filter(Boolean).join("/") || String(x.id != null ? x.id : "run");
  const schColour = id => { const c = mach.view && mach.view.colour && mach.view.colour[id]; return typeof c === "string" && /^#[0-9a-fA-F]{6}$/.test(c) ? c : ""; };
  const schSeg = id => encodeURIComponent(String(id));
  const objs = x => (Array.isArray(x) ? x : []).filter(o => o && typeof o === "object");

  // What the view holds, in the order the Now tab lists it: [key, kind, item, strip item].
  function schItems(){
    const v = mach.view;
    if (!v) return { runs: [], queue: [], holds: [] };
    const strip = objs(v.strip), byId = new Map(strip.filter(x => x.type === "run").map(x => [String(x.id), x]));
    const runs = objs(v.runs).filter(r => r.id != null).map(r => ["run:" + r.id, "run", r, byId.get(String(r.id)) || {}]);
    const queue = objs(v.queue_items).filter(q => q.id != null).map(q => ["q:" + q.id, "queue", q, {}]);
    const day0 = schToday(), day1 = schFromWall(schTodayWall() + SCH_DAY);
    const today = (h, i, kind) => { const s = msOf(h.start), e = msOf(h.end); return s != null && e != null && s < day1 && e > day0 ? [kind + ":" + (h.id != null ? h.id : i), kind, h, {}] : null; };
    const holds = [...objs(v.holds).map((h, i) => today(h, i, "hold")), ...objs(v.agent_holds).map((h, i) => today(h, i, "agenthold"))].filter(Boolean);
    return { runs, queue, holds };
  }
  function schCounts(){
    const v = mach.view, runs = v ? objs(v.runs).length : null, holds = v ? objs(v.holds).length + objs(v.agent_holds).length : null;
    const set = (id, n, hot) => { const x = document.getElementById(id); if (x) { x.textContent = n == null ? "–" : String(n); x.classList.toggle("hot", !!hot); } };
    set("n-sch", runs, runs > 0); set("n-scnow", runs, false); set("n-schold", holds, false);
    document.querySelectorAll('[data-of="n-sch"]').forEach(n => { n.textContent = runs == null ? "–" : String(runs); n.className = "n" + (runs > 0 ? " hot" : ""); });
  }

  // ---- gates and writes
  const schWhyNot = e => e.unpaired ? "Not changed: " + PAIR_AGAIN
    : e.code === "network" ? "The hub server did not answer, so the change may or may not have been made. The page shows the lock as it is when it next reads it."
    : "Not changed: " + (e.message || "the hub server answered " + e.status) + ".";
  // A button that needs `need` ("lock" or "strong") of this login; one it may not use is disabled and says why.
  function schBtn(text, need, on, attrs){
    const w = mach.writes || {}, ok = !need || (!!mach.view && w[need] === true);
    const b = el("button", { type: "button", ...(attrs || {}), title: ok ? null : (w.why || "this login may not change the machine lock"), "data-need": need || null, onclick: on }, text);
    if (!ok || state.sch.busy) b.disabled = true;
    return b;
  }
  // One change: POST `path` with `body`; the answer's view is drawn at once; done(result) is what to tell the owner.
  async function schWrite(path, body, done){
    const s = state.sch;
    if (s.busy) return false;
    s.busy = true; s.bad = false; s.status = "Sending..."; render();
    try {
      const j = await hub.call("POST", path, body);
      const result = j && j.result && typeof j.result === "object" ? j.result : {};
      const said = [done(result)].concat((Array.isArray(result.notes) ? result.notes : []).filter(n => typeof n === "string"));
      s.busy = false; s.status = said.join(" ");
      if (j && j.view && typeof j.view === "object") takeMachine(j);
      render();
      return true;
    } catch (e) { s.busy = false; s.bad = true; s.confirm = null; s.status = schWhyNot(e || {}); render(); return false; }
  }
  async function schStats(){
    const s = state.sch, rev = mach.rev, days = s.days;
    s.statsRev = rev;
    try { const r = await hub.call("GET", "/lock/stats?days=" + days); if (days === s.days) { s.stats = r; s.statsWhy = ""; } }
    catch (e) { if (days === s.days) s.statsWhy = (e && e.message) || "no reason given"; }
    if (days !== s.days) s.statsRev = null;                                  // the days changed meanwhile: read them again
    if (state.section === "schedule" && state.sch.tab === "now") render();
  }

  // ---- rows
  function schRow(key, chips, title, since, extra){
    const on = !!state.sel && state.sel.kind === "sch" && state.sel.id === key;
    const open = () => { state.sch.confirm = null; if (key === "hist") state.sch.histOpen = !state.sch.histOpen; state.sel = { kind: "sch", id: key }; render(); const c = $("#pane-detail article"); if (c && key !== "hist") { c.tabIndex = -1; c.focus(); } };
    const row = el("article", { class: "q row sch-row", id: "row-" + key, tabindex: "0", role: "button", "aria-label": title, "aria-current": on ? "true" : null },
      el("div", { class: "meta" }, ...chips.filter(Boolean), since ? el("span", { text: since }) : null),
      el("h2", { text: title }), extra || null);
    row.addEventListener("click", e => { const c = e.target && e.target.closest ? e.target.closest(ROW_CONTROL) : null; if (c && c !== row && row.contains(c)) return; open(); });
    row.addEventListener("keydown", e => { if ((e.key === "Enter" || e.key === " ") && e.target === row) { e.preventDefault(); open(); } });
    return row;
  }
  function schProgress(r, it){
    const s = msOf(it.start || r.held_since || r.since), e = msOf(it.expect_end || r.expected_end), now = schNow();
    if (s == null || e == null || e <= s) return null;
    const pct = Math.max(0, Math.min(100, Math.round((now - s) / (e - s) * 100)));
    const fill = el("div", { class: "fill" }); fill.style.width = pct + "%";
    return el("div", { class: "sch-prog" }, el("div", { class: "track", role: "progressbar", "aria-label": "Progress against the expected end", "aria-valuemin": "0", "aria-valuemax": "100", "aria-valuenow": String(pct) }, fill),
      el("span", { class: "pct", text: pct + "% of the time expected" + (now > e ? ", past it" : "") }));
  }
  function schRunRow([key, , r, it]){
    const late = !!(it.late || r.overrun);
    return schRow(key, [r.kind ? el("span", { class: "chip", text: String(r.kind) }) : null, late ? el("span", { class: "chip urgent st-late", text: "Late" }) : null, r.background ? el("span", { class: "chip", text: "background" }) : null],
      schName(r), r.held_since || r.since ? "since " + schHm(msOf(r.held_since || r.since)) : "", schProgress(r, it));
  }
  function schQueueRow([key, , q]){
    const est = msOf(q.est_start);
    return schRow(key, [q.kind ? el("span", { class: "chip", text: String(q.kind) }) : null, q.parked ? el("span", { class: "chip", text: "parked" }) : q.backfill ? el("span", { class: "chip", text: "backfill" }) : null],
      schName(q), "#" + (q.position != null ? q.position : "?") + (est != null ? " · about " + schHm(est) : ""));
  }
  function schHoldRow([key, kind, h]){
    return schRow(key, [el("span", { class: "chip", text: kind === "agenthold" ? "Agent hold" : h.owner === "game" ? "Game" : "Hold" })], schWho(h) + " " + schScope(h), schHm(msOf(h.start)) + " to " + schHm(msOf(h.end)));
  }

  // ---- cards
  const schLine = (...t) => el("p", { class: "sch-line", text: t.filter(Boolean).join(" · ") });
  function schRunCard([key, , r, it]){
    const u = r.usage || {}, id = String(r.id), ask = state.sch.confirm === key, late = !!(it.late || r.overrun);
    return el("article", { class: "q", id: "sch-card" },
      el("div", { class: "meta" }, el("span", { class: "chip", text: "Running now" }), late ? el("span", { class: "chip urgent st-late", text: "Late" }) : null, el("span", { class: "id", text: id })),
      el("h2", { text: schName(r) }),
      schLine(r.kind, r.state + (r.background ? ", background run" : "")),
      schLine(schPools({ cpu: r.cores, gpu: r.gpus }) || "no slots"),
      schLine(r.held_since || r.since ? "since " + schWhen(r.held_since || r.since) : "", r.expected_end ? "expected end " + schWhen(r.expected_end) + (late ? " (late)" : "") : ""),
      u.peak_cpu_cores != null || u.peak_mem_mb != null ? schLine("peak " + [u.peak_cpu_cores != null ? u.peak_cpu_cores + " cores" : "", schMb(u.peak_mem_mb)].filter(Boolean).join(", ")) : null,
      schProgress(r, it),
      el("div", { class: "act" },
        ask ? [schBtn("End run " + id, "lock", () => schWrite("/lock/runs/" + schSeg(id) + "/end", { confirm: id }, () => { state.sch.confirm = null; return "Asked run " + id + " to end."; }), { class: "stop", id: "sch-end-go" }),
               schBtn("Let it run", null, () => { state.sch.confirm = null; render(); }, { id: "sch-end-keep" })]
          : schBtn("End run", "lock", () => { state.sch.confirm = key; render(); }, { id: "sch-end" }),
        schBtn("Reserve time", null, () => { state.sch.tab = "week"; state.sch.pick = null; state.sel = null; render(); }, { id: "sch-reserve-time" })),
      el("p", { class: "status" + (state.sch.bad ? " err" : ""), role: "status", id: "sch-status", text: state.sch.status }));
  }
  function schQueueCard([key, , q]){
    const id = String(q.id), est = msOf(q.est_start);
    return el("article", { class: "q", id: "sch-card" },
      el("div", { class: "meta" }, el("span", { class: "chip", text: "Next up" }), q.parked ? el("span", { class: "chip", text: "parked" }) : null, el("span", { class: "id", text: id })),
      el("h2", { text: schName(q) }),
      schLine(q.kind, "place " + (q.position != null ? q.position : "?") + " in line"),
      schLine(q.needs_cpu != null ? "needs " + q.needs_cpu + " cpu" : "", q.needs_gpu ? "needs " + q.needs_gpu + " gpu" : ""),
      schLine(est != null ? "expected to start about " + schDay(est) + " " + schHm(est) : "no start time yet", q.backfill_text || "", q.since ? "waiting since " + schWhen(q.since) : ""),
      q.why ? schLine(String(q.why)) : null,
      el("div", { class: "act" }, schBtn("Move to top", "lock", () => schWrite("/lock/runs/" + schSeg(id) + "/top", {}, r => "Run " + (r.id || id) + " is now first in line."), { id: "sch-top" })),
      el("p", { class: "status" + (state.sch.bad ? " err" : ""), role: "status", id: "sch-status", text: state.sch.status }));
  }
  function schHoldCard([key, kind, h]){
    return el("article", { class: "q", id: "sch-card" },
      el("div", { class: "meta" }, el("span", { class: "chip", text: kind === "agenthold" ? "Agent hold" : "Hold" }), h.id != null ? el("span", { class: "id", text: String(h.id) }) : null),
      el("h2", { text: schWho(h) + " " + schScope(h) }),
      schLine(schWhen(h.start) + " to " + schWhen(h.end)), h.note ? schLine(String(h.note)) : null,
      schLine(h.lost && h.lost.cpu ? "lost " + schPools(h.lost) + " to " + (h.lost_to || []).join(", ") : h.state || (h.live ? "in force" : "booked")),
      schHoldActs(h), schStatus());
  }
  // The slot boxes of one pool (the lock view's cores.cpu or cores.gpu): the Schedule's machine card and Home's strip draw them.
  function schBoxes(list, id){
    return el("div", { class: "boxes", id }, ...(Array.isArray(list) ? objs(list) : []).map(d => {
      const b = el("div", { class: ["box", d.holder ? "held" : "free", d.background ? "bg" : "", d.outline ? "o-" + d.outline : ""].filter(Boolean).join(" "),
        title: [d.title, d.holder ? "run " + d.holder : "", d.hold ? "hold " + d.hold : "", d.background ? "background run" : ""].filter(Boolean).join(", "), text: String(d.label || "") });
      if (schColour(d.holder)) b.style.borderLeftColor = schColour(d.holder);
      return b;
    }));
  }
  function schMachineCard(){
    const v = mach.view, cores = v.cores || {}, s = state.sch;
    const m = v.memory, rows = s.stats && Array.isArray(s.stats.rows) ? objs(s.stats.rows) : null;
    const sum = k => rows.reduce((n, r) => n + (Number(r[k]) || 0), 0);
    const warns = (Array.isArray(v.warnings) ? v.warnings : []).map(t => el("li", { text: String(t) }));
    return el("article", { class: "q", id: "sch-machine" },
      el("div", { class: "meta" }, el("span", { class: "chip", text: "Machine" })),
      el("h2", { text: cores.head ? String(cores.head) : "The machine" }),
      schBoxes(cores.cpu, "sch-cpu"), schBoxes(cores.gpu, "sch-gpu"),
      m ? schLine(m.free_mb == null ? "Memory: " + schMb(m.total_mb) + " in all; free not measured yet" : "Memory: " + schMb(m.free_mb) + " free of " + schMb(m.total_mb),
        m.commit_mb != null && m.commit_limit_mb ? "committed " + schMb(m.commit_mb) + " of its " + schMb(m.commit_limit_mb) + " limit" : "") : null,
      warns.length ? el("ul", { class: "warns" }, ...warns) : null,
      rows ? el("p", { class: "sch-line", id: "sch-stats", text: "Last " + (s.days === 1 ? "day" : s.days + " days") + ": " + sum("runs") + " runs, " + sum("done") + " done, " + (sum("failed") + sum("interrupted")) + " failed or stopped." })
        : s.statsWhy ? el("p", { class: "sch-line", id: "sch-stats", text: "The run history could not be read: " + s.statsWhy }) : null);
  }
  // History: the view's finished runs, newest first. Failed or stopped is failed, cancelled and interrupted.
  const SCH_RESULTS = [["", "All results"], ["ok", "Done"], ["bad", "Failed or stopped"]];
  const schBad = r => r === "failed" || r === "cancelled" || r === "interrupted";
  function schHistCard(){
    const s = state.sch, all = objs(mach.view.strip).filter(it => it.type === "hist").sort((a, b) => (msOf(b.end) || 0) - (msOf(a.end) || 0));
    const have = key => [...new Set(all.map(it => it[key]).filter(x => typeof x === "string" && x))].sort();
    if (s.repo && !have("repo").includes(s.repo)) s.repo = "";
    if (s.kind && !have("kind").includes(s.kind)) s.kind = "";
    const chip = (key, val, text) => el("button", { type: "button", class: "chip fchip", "data-key": key, "data-val": val, "aria-pressed": String(s[key] === val), text,
      onclick: () => { s[key] = val; render(); } });
    const rows = all.filter(it => (!s.repo || it.repo === s.repo) && (!s.kind || it.kind === s.kind) && (!s.result || (s.result === "ok" ? it.result === "ok" : schBad(it.result))));
    return el("article", { class: "q", id: "sch-history" },
      el("div", { class: "meta" }, el("span", { class: "chip", text: "History" })),
      el("h2", { text: "Finished runs" }),
      el("div", { class: "chips" }, ...["", ...have("repo")].map(x => chip("repo", x, x || "All repos"))),
      el("div", { class: "chips" }, ...["", ...have("kind")].map(x => chip("kind", x, x || "All kinds"))),
      el("div", { class: "chips" }, ...SCH_RESULTS.map(([val, text]) => chip("result", val, text))),
      all.length ? el("p", { class: "sch-line", text: "Showing " + rows.length + " of " + all.length + " finished runs." }) : null,
      rows.length ? el("ul", { class: "hist" }, ...rows.map(it => {
        const a = msOf(it.start), z = msOf(it.end), e = msOf(it.expect_end);
        const took = a != null && z != null ? "Took " + schDur((z - a) / 1000) + (e != null && e > a ? " of " + schDur((e - a) / 1000) + " expected" : "") : "";
        return el("li", { "data-hist": String(it.id || ""), class: it.late ? "late" : null },
          el("strong", { text: schName(it) }), " ", el("span", { class: "chip" + (it.result === "ok" ? " ok st-done" : it.result === "failed" ? " urgent st-failed" : schBad(it.result) ? " urgent st-stopped" : ""), text: it.result === "ok" ? "Done" : it.result || "ended" }),
          el("span", { class: "sch-line", text: [it.kind, z != null ? "ended " + schDay(z) + " " + schHm(z) : "", took].filter(Boolean).join(" · ") }));
      })) : el("p", { class: "sch-line", text: all.length ? "No finished run matches." : "No finished runs in the lock's history." }),
      el("h3", { class: "sch-group", text: "What ran" }),
      el("div", { class: "chips", role: "group", "aria-label": "Days of stats" }, ...[1, 7, 30, 90].map(d => el("button", { type: "button", class: "chip fchip", "data-days": String(d), "aria-pressed": String(s.days === d), text: d === 1 ? "1 day" : d + " days",
        onclick: () => { s.days = d; s.stats = null; s.statsWhy = ""; s.statsRev = null; render(); } }))),
      schStatsList());
  }
  // What ran in the days chosen, one entry per kind and repository (GET /lock/stats).
  function schStatsList(){
    const s = state.sch, rows = s.stats && Array.isArray(s.stats.rows) ? objs(s.stats.rows) : null, n = x => x == null ? "" : String(x);
    if (s.statsWhy) return el("p", { class: "sch-line", role: "status", text: "The run history could not be read: " + s.statsWhy });
    if (!rows) return el("p", { class: "sch-line", text: "Reading what ran…" });
    if (!rows.length) return el("p", { class: "sch-line", text: "No run in the last " + (s.days === 1 ? "day" : s.days + " days") + "." });
    return el("ul", { class: "hist", id: "sch-statslist" }, ...rows.map(r => { const h = r.held_s || {}, w = r.wait_s || {};
      return el("li", { "data-kind": String(r.kind || ""), "data-repo": String(r.repo || "") }, el("strong", { text: [r.kind, r.repo].filter(Boolean).join(" · ") }),
        el("span", { class: "sch-line", text: n(r.runs) + " runs: " + n(r.done) + " done, " + n(r.failed) + " failed, " + n(r.interrupted) + " stopped" }),
        el("span", { class: "sch-line", text: "Held (median, p90, max) " + [schDur(h.median), schDur(h.p90), schDur(h.max)].join(" / ") + " · waited (median, max) " + [schDur(w.median), schDur(w.max)].join(" / ") }),
        el("span", { class: "sch-line", text: "CPU time " + schDur(r.cpu_s) + " · peak " + n(r.peak_cpu_cores) + " cores · " + schMb(r.peak_mem_mb) })); }));
  }

  // ---- the Week tab
  const SCH_RANK = { agent: 1, game: 2, half: 3, own: 4 };
  function schSpans(){
    const v = mach.view, out = [];
    for (const h of objs(v.holds)) out.push({ s: msOf(h.start), e: msOf(h.end), kind: h.owner === "game" ? "game" : h.scope === "half" ? "half" : "own", text: schWho(h) + " " + schScope(h) + (h.note ? ": " + h.note : "") });
    for (const h of objs(v.agent_holds)) out.push({ s: msOf(h.start), e: msOf(h.end), kind: "agent", text: schWho(h) + " " + schPools(h.slots || h.covers) });
    for (const it of objs(v.strip)) if (it.type === "run") out.push({ s: msOf(it.start), e: msOf(it.end || it.expect_end) || schNow(), kind: "run", id: it.id, text: String(it.text || "") });
    return out.filter(x => x.s != null && x.e != null && x.e > x.s);
  }
  const schPicked = () => {
    const p = state.sch.pick;
    if (!p) return null;
    const b = p.b == null ? p.a : p.b;
    return { s: Math.min(p.a, b), e: Math.max(p.a, b) + SCH_HALF, done: p.b != null };
  };
  function schWeek(){
    // Each day and half hour is read from the PC's wall clock, so a DST change inside the week moves nothing off it.
    const s = state.sch, baseWall = schTodayWall() + s.shift * SCH_DAY, now = schNow(), cover = schSpans(), pick = schPicked();
    const base = schFromWall(baseWall), lastDay = schFromWall(baseWall + (SCH_DAYS - 1) * SCH_DAY + SCH_DAY / 2);
    const head = el("tr", null, el("th", { text: "" }), Array.from({ length: SCH_DAYS }, (_, d) => el("th", { scope: "col", text: schDay(schFromWall(baseWall + d * SCH_DAY + SCH_DAY / 2)) })));
    const rows = [];
    for (let r = 0; r < SCH_ROWS; r++) {
      const cells = [];
      for (let d = 0; d < SCH_DAYS; d++) {
        const t = schFromWall(baseWall + d * SCH_DAY + r * SCH_HALF), e = schFromWall(baseWall + d * SCH_DAY + (r + 1) * SCH_HALF), on = cover.filter(x => x.s < e && x.e > t);
        let kind = "";
        for (const x of on) if ((SCH_RANK[x.kind] || 0) > (SCH_RANK[kind] || 0)) kind = x.kind;
        const run = on.find(x => x.kind === "run");
        const cls = [e <= now ? "past" : "", kind, t <= now && now < e ? "now" : "", pick && t >= pick.s && t < pick.e ? "pick" : ""].filter(Boolean).join(" ");
        const c = el("td", { class: cls || null, "data-t": String(t), title: schDay(t) + " " + schHm(t) + (on.length ? ": " + on.map(x => x.text).join("; ") : "") });
        if (run && schColour(run.id)) c.style.borderLeftColor = schColour(run.id);
        cells.push(c);
      }
      rows.push(el("tr", { class: r % 2 === 0 ? "hour" : null }, el("th", { scope: "row", text: r % 2 === 0 ? p2(r / 2) + ":00" : "" }), cells));
    }
    const grid = el("table", { class: "t sch-grid", id: "sch-grid" }, el("thead", null, head), el("tbody", null, rows));
    grid.addEventListener("click", e => {
      const c = e.target && e.target.closest ? e.target.closest("td") : null, t = c ? Number(c.getAttribute("data-t")) : NaN;
      if (isNaN(t)) return;
      const p = state.sch.pick;
      state.sch.pick = !p || p.b != null ? { a: t, b: null } : { a: p.a, b: t };
      render();
    });
    const nav = el("div", { class: "act" },
      schBtn("Earlier", null, () => { s.shift = Math.max(-SCH_BACK, s.shift - SCH_DAYS); render(); }, { id: "sch-earlier" }),
      schBtn("This week", null, () => { s.shift = 0; render(); }, { id: "sch-thisweek" }),
      schBtn("Later", null, () => { s.shift = Math.min(SCH_AHEAD - SCH_DAYS, s.shift + SCH_DAYS); render(); }, { id: "sch-later" }));
    if (s.shift <= -SCH_BACK) nav.childNodes[0].disabled = true;
    if (s.shift === 0) nav.childNodes[1].disabled = true;
    if (s.shift + SCH_DAYS >= SCH_AHEAD) nav.childNodes[2].disabled = true;
    const out = [el("p", { class: "sch-line", id: "sch-weekhead", text: schDay(base + SCH_HALF) + " to " + schDay(lastDay) + ", PC time." }), nav, grid, schStatus()];
    if (pick) {
      const from = pick.s <= now ? "now" : schDay(pick.s) + " " + schHm(pick.s);
      const note = el("input", { type: "text", id: "sch-note", "aria-label": "Note for the reservation", value: s.note, maxlength: "200" });
      note.addEventListener("input", () => { s.note = note.value; });
      const go = scope => () => schWrite("/lock/holds", { kind: "reserve", scope, start: schIso(pick.s), end: schIso(pick.e), note: s.note }, r => { s.pick = null; s.note = ""; return schHeld(r); });
      const full = (text, scope, id) => { const b = schBtn(text, "strong", go(scope), { id }); if (!pick.done) b.disabled = true; return b; };
      out.push(el("article", { class: "q", id: "sch-pick" },
        el("p", { class: "sch-line", id: "sch-picked", text: pick.done ? "Reserve from " + from + " to " + schDay(pick.e) + " " + schHm(pick.e) + ", PC time." : "From " + from + ": now click the half hour the window ends in." }),
        el("label", { for: "sch-note", text: "Note " }), note,
        el("div", { class: "act" }, full("Reserve the whole machine", "whole", "sch-reserve-whole"), full("Reserve half the machine", "half", "sch-reserve-half"),
          schBtn("Clear", null, () => { s.pick = null; render(); }, { id: "sch-clear" }))));
    } else out.push(el("p", { class: "sch-line", text: "Click a half hour to start a reservation, then the half hour it ends in." }));
    return out;
  }

  // ---- forms: a field keeps what is typed in the state's form object, so a redraw never loses it
  function schInput(id, label, obj, key, attrs){
    const i = el("input", { type: "text", id, value: obj[key] || "", ...(attrs || {}) });
    i.addEventListener("input", () => { obj[key] = i.value; });
    return el("label", { class: "sch-fld", for: id }, el("span", { text: label }), i);
  }
  const schStatus = () => el("p", { class: "status" + (state.sch.bad ? " err" : ""), role: "status", id: "sch-status", text: state.sch.status });
  const schHeld = r => { const h = (r && r.hold) || {}; return "Held " + (h.scope === "half" ? "half the machine" : h.scope === "whole" ? "the whole machine" : "slots") + " to " + (schWhen(h.end) || "the end you gave") + "."; };
  // Focus a field the form just drew: a redraw puts the focus back only on a field that had it.
  const schFocus = id => { const f = document.getElementById(id); if (f && f.focus) f.focus(); };
  // A hold's Edit and Release (Release asks once more before anything is sent), and the Edit form under them.
  function schHoldActs(h){
    const s = state.sch, id = String(h.id || ""), key = "hold:" + id;
    if (!id) return null;
    const e = s.edit && s.edit.id === id ? s.edit : null;
    const acts = s.confirm === key
      ? [schBtn("Release it", "strong", () => schWrite("/lock/holds/" + schSeg(id) + "/end", {}, () => { s.confirm = null; return "Released hold " + id + "."; }), { class: "stop", "data-act": "release-go" }),
         schBtn("Keep it", null, () => { s.confirm = null; render(); }, { "data-act": "release-keep" })]
      : [schBtn("Edit", "strong", () => { s.confirm = null; s.edit = { id, start: "", end: "", note: h.note || "" }; render(); schFocus("sch-eend"); }, { "data-act": "edit" }),
         schBtn("Release", "strong", () => { s.confirm = key; render(); }, { "data-act": "release" })];
    const form = !e ? null : el("div", { class: "sch-form", "data-form": "edit" },
      schLine("Hold " + id + ", " + schWho(h) + " " + schScope(h) + ": " + schWhen(h.start) + " to " + schWhen(h.end) + ". Type times as for New hold; leave a field blank to keep it."),
      schInput("sch-estart", "From (blank: keep)", e, "start"), schInput("sch-eend", "To (blank: keep)", e, "end"), schInput("sch-enote", "Note", e, "note", { maxlength: "200" }),
      el("div", { class: "act" },
        schBtn("Change the hold", "strong", async () => {
          if (await schWrite("/lock/holds/" + schSeg(id) + "/edit", { start: e.start, end: e.end, note: e.note },
            r => { const x = (r && r.hold) || {}; return "Changed hold " + id + ": " + (schWhen(x.start) || "now") + " to " + schWhen(x.end) + "."; })) { s.edit = null; render(); }
        }, { class: "primary", "data-act": "edit-go" }),
        schBtn("Cancel", null, () => { s.edit = null; render(); }, { "data-act": "edit-cancel" })));
    return el("div", { class: "sch-form" }, el("div", { class: "act" }, ...acts), form);
  }
  // New hold: typed times (18:00, 2026-10-21 18:00, +30m; a blank From is now) for the whole machine, half, or named slots.
  function schNewHold(){
    const s = state.sch, f = s.hold;
    if (!f) return el("div", { class: "act" }, schBtn("New hold", "strong", () => { s.hold = { scope: "whole", start: "", end: "", note: "", cpu: "", gpu: "" }; render(); schFocus("sch-hend"); }, { id: "sch-newhold" }));
    const slots = f.scope === "slots";
    return el("article", { class: "q sch-form", id: "sch-holdform" },
      el("div", { class: "meta" }, el("span", { class: "chip", text: "New hold" })),
      el("div", { class: "chips", role: "group", "aria-label": "What the hold takes" }, ...[["whole", "The whole machine"], ["half", "Half"], ["slots", "Named slots"]].map(([v, t]) =>
        el("button", { type: "button", class: "chip fchip", "data-scope": v, "aria-pressed": String(f.scope === v), text: t, onclick: () => { f.scope = v; render(); } }))),
      schInput("sch-hstart", "From (blank: now)", f, "start", { placeholder: "18:00, 2026-10-21 18:00 or +30m" }),
      schInput("sch-hend", "To", f, "end", { placeholder: "20:00, 2026-10-21 20:00 or +2h" }),
      slots ? schInput("sch-hcpu", "CPU slots", f, "cpu", { placeholder: "0-3, 6" }) : null,
      slots ? schInput("sch-hgpu", "GPU slots", f, "gpu", { placeholder: "0" }) : null,
      schInput("sch-hnote", "Note", f, "note", { maxlength: "200", placeholder: "reserve window" }),
      el("div", { class: "act" },
        schBtn("Make the hold", "strong", async () => {
          if (await schWrite("/lock/holds", { kind: "hold", scope: f.scope, start: f.start, end: f.end, note: f.note, cpu: slots ? f.cpu : "", gpu: slots ? f.gpu : "" }, schHeld)) { s.hold = null; render(); }
        }, { class: "primary", id: "sch-holdgo" }),
        schBtn("Cancel", null, () => { s.hold = null; render(); }, { id: "sch-holdcancel" })));
  }

  // ---- the Settings tab: Game mode with its games list, and the Division
  // The games list as the editor's text: the program, pin or nopin, then the name when it is not the program's.
  const schGamesText = games => objs(games).map(g => [String(g.exe || ""), g.pin ? "pin" : "nopin", g.name && g.name !== g.exe ? String(g.name) : ""].filter(Boolean).join("  ") + "\n").join("");
  function schGameCard(){
    const s = state.sch, g = mach.view.game || {}, games = objs(g.games), on = g.enabled === true;
    const run = g.running && typeof g.running === "object" ? g.running : null;
    const held = on && (g.slots || []).length ? "It holds cpu slots " + schRanges(g.slots) + "." : !on && (g.would_take || []).length ? "Turned on, it would take cpu slots " + schRanges(g.would_take) + "." : "";
    let area = null;
    if (s.games != null) {
      const ta = el("textarea", { id: "sch-gamestext", spellcheck: "false", "aria-label": "The games list" });
      ta.value = s.games; ta.addEventListener("input", () => { s.games = ta.value; });
      area = el("div", { class: "sch-form", "data-form": "games" },
        el("label", { class: "sch-fld", for: "sch-gamestext", text: "One game a line: the program, then pin or nopin (pin: the game gets its own slots), then a name. A line that starts with # is skipped." }), ta,
        el("div", { class: "act" },
          schBtn("Save the games list", "lock", async () => {
            if (await schWrite("/lock/games", { text: s.games }, r => { const n = (Array.isArray(r.games) ? r.games : []).length; return "The games list has " + n + (n === 1 ? " game." : " games."); })) { s.games = null; render(); }
          }, { class: "primary", id: "sch-gamesgo" }),
          schBtn("Cancel", null, () => { s.games = null; render(); }, { id: "sch-gamescancel" })));
    }
    return el("article", { class: "q", id: "sch-game" },
      el("div", { class: "meta" }, el("span", { class: "chip", text: "Game mode" })),
      el("h2", { text: "Game mode is " + (on ? "on" : "off") }),
      held ? schLine(held) : null,
      run ? schLine("Running now: " + (run.name || run.exe || "a game")) : null,
      games.length ? el("ul", { class: "hist", id: "sch-games" }, ...games.map(x => el("li", null, el("strong", { text: String(x.name || x.exe || "") }),
        el("span", { class: "sch-line", text: [x.exe, x.pin ? "pinned" : "", x.anti_cheat ? "anti-cheat" : ""].filter(Boolean).join(" · ") })))) : el("p", { class: "sch-line", text: "No games are listed." }),
      el("div", { class: "act" },
        schBtn(on ? "Turn game mode off" : "Turn game mode on", "lock", () => schWrite("/lock/game_mode", { enabled: !on }, r => "Game mode is " + ((typeof r.enabled === "boolean" ? r.enabled : !on) ? "on" : "off") + "."), { id: "sch-gametoggle" }),
        schBtn("Change the games list", "lock", () => { s.games = schGamesText(g.games); render(); schFocus("sch-gamestext"); }, { id: "sch-gamesedit" })),
      area);
  }
  const SCH_DIV = ["threads", "cpu_slot_threads", "cpu_slots", "gpu_share", "half_cpu_slots", "half_gpu_slots", "agent_cap", "medium_cores"];
  const schShown = x => x == null ? "" : Array.isArray(x) ? x.join(", ") : String(x);
  const schDivided = r => r.applied ? "The new division is in force." : "The new division waits: " + (r.reason || "it changes once nothing runs or waits") + ".";
  function schDivCard(){
    const s = state.sch, d = mach.view.division;
    if (!d) return el("article", { class: "q", id: "sch-division" }, el("div", { class: "meta" }, el("span", { class: "chip", text: "Division" })), el("p", { class: "sch-line", text: "The lock did not say how the machine is divided." }));
    const now = d.division || {}, def = d.default_division || {}, own = d.owner_division || {};
    // Only the owner's own keys fill the fields; a blank one is the default, shown as a hint, so saving never turns a default into an owner-set value.
    const open = () => { s.div = Object.fromEntries(SCH_DIV.map(k => [k, schShown(own[k])])); render(); schFocus("sch-div-" + SCH_DIV[0]); };
    const form = !s.div ? null : el("div", { class: "sch-form", "data-form": "division" },
      schLine("A blank field takes its default. gpu_share is one number, or one per card like 4, 2."),
      ...SCH_DIV.map(k => schInput("sch-div-" + k, k, s.div, k, { placeholder: schShown(def[k] != null ? def[k] : now[k]), "data-key": k })),
      el("div", { class: "act" },
        schBtn("Save the division", "strong", async () => {
          const fields = {};
          for (const k of SCH_DIV) if (String(s.div[k] || "").trim()) fields[k] = s.div[k];
          if (await schWrite("/lock/division", { fields }, schDivided)) { s.div = null; render(); }
        }, { class: "primary", id: "sch-divgo" }),
        schBtn("Cancel", null, () => { s.div = null; render(); }, { id: "sch-divcancel" })));
    return el("article", { class: "q", id: "sch-division" },
      el("div", { class: "meta" }, el("span", { class: "chip", text: "Division" })),
      el("h2", { text: d.cpu_slots + " cpu slots, " + d.gpu_slots + " gpu slots" }),
      schLine("An agent run takes at most " + d.agent_cap + "."),
      d.changed || d.reason ? schLine("Waiting to change: " + (d.reason || "the division changes once nothing holds the slots.")) : null,
      el("ul", { class: "hist", id: "sch-divlist" }, ...SCH_DIV.map(k => el("li", { "data-key": k }, el("strong", { text: k }),
        el("span", { class: "sch-line", text: "in force " + (schShown(now[k]) || "-") + " · yours " + (schShown(own[k]) || "-") + " · default " + (schShown(def[k]) || "-") })))),
      el("div", { class: "act" },
        schBtn("Change the division", "strong", open, { id: "sch-divedit" }),
        schBtn("Use the defaults", "strong", async () => { if (await schWrite("/lock/division", { defaults: true }, schDivided)) { s.div = null; render(); } }, { id: "sch-divdefaults" })),
      form);
  }

  // ---- the Holds tab: New hold, then every hold, then the agents' holds, each with Edit and Release
  function schHolds(){
    const v = mach.view, mk = (h, agent) => el("article", { class: "q", "data-hold": String(h.id || "") },
      el("div", { class: "meta" }, el("span", { class: "chip", text: agent ? "Agent hold" : h.owner === "game" ? "Game" : "Hold" }), h.id != null ? el("span", { class: "id", text: String(h.id) }) : null),
      el("h2", { text: schWho(h) + " " + schScope(h) }),
      schLine(schWhen(h.start) + " to " + schWhen(h.end)), h.note ? schLine(String(h.note)) : null,
      schLine(h.lost && h.lost.cpu ? "lost " + schPools(h.lost) + " to " + (h.lost_to || []).join(", ") : h.state || (h.live ? "in force" : "booked")),
      schHoldActs(h));
    const own = objs(v.holds), ag = objs(v.agent_holds);
    return [schNewHold(), schStatus(), el("h3", { class: "sch-group", text: "Holds (" + own.length + ")" }), ...(own.length ? own.map(h => drawn(x => mk(x, false), h)) : [el("p", { class: "sch-line", text: "No holds." })]),
      el("h3", { class: "sch-group", text: "Agent holds (" + ag.length + ")" }), ...(ag.length ? ag.map(h => drawn(x => mk(x, true), h)) : [el("p", { class: "sch-line", text: "No agent holds." })])];
  }

  function renderSchedule(){
    const s = state.sch, v = mach.view;
    document.querySelectorAll("#sctabs .tab").forEach(t => t.setAttribute("aria-selected", String(t.dataset.sc === s.tab)));
    if (!v) { show([], el("p", { class: mach.err ? "gone" : "status", id: "sch-wait", role: "status", text: mach.err ? "The machine lock could not be read (" + mach.err + ")." : "Reading the machine lock…" })); return; }
    const w = mach.writes || {};
    const writer = mach.writer === "agent" ? "Read only: " + (w.why || "the machine lock takes this hub for an agent.") : !w.lock ? "Read only: " + (w.why || "this login may not change the machine lock.") : !w.strong ? "Some changes are closed: " + w.why : "";
    const top = [mach.err ? el("p", { class: "gone", role: "status", text: "Out of date: the machine lock could not be read again (" + mach.err + ")." }) : null,
      writer ? el("p", { class: "status", id: "sch-writer", role: "status", text: writer }) : null];
    if (s.statsRev !== mach.rev && !s.statsBusy) { s.statsBusy = true; schStats().finally(() => { s.statsBusy = false; if (s.statsRev !== mach.rev && state.section === "schedule") render(); }); }
    if (s.tab === "week") { show([], top, schWeek()); return; }
    if (s.tab === "holds") { show([], top, schHolds()); return; }
    if (s.tab === "settings") { show([], top, drawn(schGameCard, null), drawn(schDivCard, null), schStatus()); return; }
    const it = schItems(), all = [...it.runs, ...it.queue, ...it.holds];
    const sel = state.sel && state.sel.kind === "sch" ? state.sel.id : null;
    let at = all.find(x => x[0] === sel) || null;
    if (!at && sel === "hist") at = null;
    else if (!at && state.sel !== false && !phone()) at = all[0] || null;
    if (!at && sel !== "hist") state.sel = state.sel === false ? false : null;
    else state.sel = { kind: "sch", id: at ? at[0] : "hist" };
    const group = (title, rows, mk) => rows.length ? [el("h3", { class: "sch-group", text: title }), ...rows.map(x => drawn(mk, x))] : [];
    const histN = objs(v.strip).filter(x => x.type === "hist").length;
    show([], top, group("Running now", it.runs, schRunRow), group("Next up", it.queue, schQueueRow), group("Holds today", it.holds, schHoldRow),
      !all.length ? el("div", { class: "empty" }, el("strong", { text: "Nothing is running or waiting" }), "Runs, the line behind them and today's holds appear here.") : null,
      drawn(() => schRow("hist", [el("span", { class: "chip", text: "History" })], "History (" + histN + " finished runs)", s.histOpen ? "shown" : "hidden"), null));
    const kids = [];
    if (at) { const c = drawn(at[1] === "run" ? schRunCard : at[1] === "queue" ? schQueueCard : schHoldCard, at); c.tabIndex = -1; kids.push(c); openId = at[0]; }
    if (at || s.histOpen) {
      place(dview, [dlinks, drawn(schMachineCard, null), ...kids, s.histOpen ? drawn(schHistCard, null) : null].filter(Boolean));
      detailKids = [dview];
    }
    if (!at && s.histOpen) openId = "hist";
  }
  $("#sctabs").addEventListener("click", e => {
    const t = e.target.closest(".tab"); if (!t || !t.dataset.sc) return;
    state.sch.tab = t.dataset.sc; state.sch.confirm = null; state.sel = null; render();
  });

