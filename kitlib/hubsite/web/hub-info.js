  // The usage chip is one figure, the highest of every account's two windows: it says whose and which. A tie goes to
  // the weekly window (it lasts longer) whichever account it is on, then to the first account by name. A stale reading
  // still counts (its figure is the last known one) but the chip says so; an unknown one (?) has no figure to count.
  function usagePeak(rows){
    let top = { pct: -1, win: "", account: "", stale: false };
    for (const u of rows.slice().sort((a,b) => String(a.account).localeCompare(String(b.account), [], {numeric:true})))
      for (const [win, v] of [["wk", u.seven_day], ["5h", u.five_hour]]) { const n = pctOf(v); if (n > top.pct || (n === top.pct && n >= 0 && win === "wk" && top.win !== "wk")) top = { pct: n, win, account: String(u.account), stale: !!u.stale }; }
    return top;
  }
  const usageChip = t => t.pct < 0 ? "–" : t.pct + "% " + t.win + " · " + (/^\d+$/.test(t.account) ? "acct " + t.account : t.account) + (t.stale ? " · stale" : "");
  function pctOf(v){ const n = typeof v === "number" ? v : parseFloat(v); return isNaN(n) ? -1 : Math.round(n); }
  // An unknown reading is "?" with an empty bar, never 0%; a stale one keeps its figure, dimmed and marked.
  function meter(label, v, stale, resetAt){
    const n = pctOf(v), shown = (n < 0 ? (v === "reset" ? "0%" : "?") : n + "%") + (stale && n >= 0 ? " (stale)" : ""), w = n < 0 ? 0 : Math.min(100, n);
    const fill = el("div", {class:"fill"}); fill.style.width = w + "%";      // set through the style object, so the page has no inline style attribute
    return el("div", {class: "meter" + (n >= 95 ? " crit" : n >= 90 ? " high" : "") + (stale ? " stale" : "")},
      el("div", {class:"lab"}, el("span", {text: label}), el("span", {class:"pct", text: shown})),
      el("div", {class:"rst", "data-reset": typeof resetAt === "string" ? resetAt : "", text: resetText(resetAt, Date.now())}),
      el("div", {class:"track", role:"meter", "aria-label": label, "aria-valuemin":"0", "aria-valuemax":"100", "aria-valuenow": String(w)}, fill));
  }
  // The page redraws only when something changed, so a countdown would outlive its reset: every 30 s each shown reset is
  // worked out again from the clock (a reset that has passed turns to "reset unknown").
  function tickResets(){
    for (const n of document.querySelectorAll(".meter .rst[data-reset]")) n.textContent = resetText(n.getAttribute("data-reset"), Date.now());
    setTimeout(tickResets, 30000);
  }
  let resetTick = false;
  function renderUsage(){
    if (!resetTick) { resetTick = true; setTimeout(tickResets, 30000); }
    const rows = state.usage.filter(u => u.account).sort((a,b) => String(a.account).localeCompare(String(b.account), [], {numeric:true}));
    if (!rows.length) { show(["usage"], state.gone.usage ? null : el("div", {class:"empty"}, el("strong", {text: ready ? "No usage to show" : "Usage needs the hub server"}), "Each account's five-hour and weekly usage is read on this machine when the page loads.")); return; }
    const at = settle(rows.map(u => ["usage", { ...u, id: u.account }]));
    const tx = n => n < 0 ? "?" : n + "%", hi = n => n >= 90 ? " need" : "";
    const usageRow = u => { const f = pctOf(u.five_hour), w = pctOf(u.seven_day);
      return rowCard("usage", { ...u, id: u.account, title: /^\d+$/.test(String(u.account)) ? "Account " + u.account : String(u.account) },
        [...(f < 0 ? [] : [el("span", {class: "chip" + hi(f), text: "5h " + tx(f)})]), el("span", {class: "chip" + hi(w), text: "wk " + tx(w)})],
        u.missing ? "no usage file" : (u.measured_at ? "updated " + when(u.measured_at) : "time unknown") + (u.stale ? " · stale" : "")); };
    show(["usage"], el("p", {class:"unote", text: "Read on this machine by the hub server; 90% is amber, 95% red. A reading refreshes only while a session on that account runs: stale means over an hour old, ? means unknown."}), rows.map(u => drawn(usageRow, { ...u, id: u.account })));
    pickDetail(at);
  }
  // The detail of an account: both windows as meters, and when they were measured.
  function usageCard(u){
    const age = u.measured_at ? Math.round((Date.now() - new Date(u.measured_at)) / 60000) : null;
    const stale = u.stale || age == null || age > 60;      // 60: kitlib.pmwatch STALE_MINUTES
    return el("article", {class: "acct", id: "u-" + u.account},
      el("h3", {}, el("span", {text: /^\d+$/.test(String(u.account)) ? "Account " + u.account : String(u.account)})),
      ...(pctOf(u.five_hour) < 0 ? [] : [meter("Five-hour", u.five_hour, u.stale, u.five_reset)]),   // the host may give no five_hour
      meter("Weekly", u.seven_day, u.stale, u.week_reset),
      el("div", {class: "foot" + (stale ? " stale" : ""), text: u.missing ? "No usage file: no session on this account has written one" : u.measured_at ? "Measured " + when(u.measured_at) + (age != null && age > 60 ? " (" + (age >= 1440 ? Math.round(age / 1440) + " d" : Math.round(age / 60) + " h") + " old, stale)" : "") : "Measurement time unknown"}));
  }

  // Info: usage and the lock notices (Agents is its own section under More).
  function renderInfo(){
    document.querySelectorAll("#ftabs .tab").forEach(t => t.setAttribute("aria-selected", String(t.dataset.nf === state.infotab)));
    state.infotab === "notices" ? renderNotices() : renderUsage();
  }
  // Lock notices: the machine lock's start and end notice of each heavy run, newest first, the latest NOTICES_SHOWN.
  const NOTICES_SHOWN = 100;
  function renderNotices(){
    const rows = state.notices;
    if (!rows.length) { show(["notices"], state.gone.notices ? null : el("div", {class:"empty"}, el("strong", {text: ready ? "No lock notices" : "Lock notices needs the hub server"}), "The machine lock writes a notice when a heavy run starts and when it ends.")); return; }
    const open = openRuns(rows).length, older = rows.length - NOTICES_SHOWN;
    const cards = rows.slice(0, NOTICES_SHOWN).map(row => drawn(n => el("article", {class:"q", id: "ln-" + n.id},
      el("div", {class:"meta"}, el("span", {class:"id", text: n.id}),
        el("span", {class:"chip", text: n.phase === "end" ? "ended" : n.phase === "start" ? "started" : n.phase || "?"}),
        n.repo ? el("span", {class:"chip", text: n.repo}) : null,
        n.at ? el("span", {text: when(n.at)}) : null),
      el("h3", {text: n.title || n.id}),
      n.text ? el("p", {text: n.text}) : null), row));
    show(["notices"], el("p", {class:"unote", text: open ? open + (open === 1 ? " run" : " runs") + " started with no end notice yet." : "Every run that started has its end notice."}),
      cards, older > 0 ? el("p", {class:"unote", text: older + (older === 1 ? " older notice is" : " older notices are") + " not shown."}) : null);
  }
  function renderAgents(){
    const tier = {opus: 0, sonnet: 1, haiku: 2};
    const rows = state.agents.slice().sort((a,b) => ((tier[a.model] ?? 3) - (tier[b.model] ?? 3)) || String(a.id).localeCompare(String(b.id)));
    if (!rows.length) { show(["agents"], state.gone.agents ? null : el("div", {class:"empty"}, el("strong", {text: ready ? "No agent definitions found" : "Agents needs the hub server"}), "Each agent's default model and effort is read from its definition file.")); return; }
    const at = settle(rows.map(a => ["agent", a]));
    const agentRow = a => rowCard("agent", { ...a, title: a.role || "(no description)" }, [el("span", {class:"chip", text: a.model || "inherit"}), el("span", {class:"chip", text: a.effort || "default"})], "");
    show(["agents"], el("p", {class:"unote", text: "Defaults from the agent definition files. Coordinators may raise a model by risk at dispatch."}), rows.map(a => drawn(agentRow, a)));
    pickDetail(at);
  }
  function agentCard(a){
    const kv = (k, v) => el("p", {class:"kv"}, el("b", {text: k + ": "}), String(v));
    return el("article", {class:"q", id: "a-" + a.id},
      el("div", {class:"meta"}, el("span", {class:"id", text: a.id})),
      el("h2", {text: a.role || "(no description)"}), kv("Model", a.model || "inherit"), kv("Effort", a.effort || "default"));
  }

  // Landings: the event tools/land.py posts for each branch it landed (docs/hub-approvals.md "landings/L-NNN"), as one
  // card per repository and one line per landing, newest first, the latest LANDINGS_SHOWN (api.FEED_MAX). A line opens
  // in place to its gate summary, tip and new main, and the event as it was posted. The filters (state.lf) are the
  // page's own and start fresh each time the section is shown.
  const LANDINGS_SHOWN = 200;
  const lnum = d => parseInt(String(d.id).replace(/^\D+/, ""), 10) || 0;
  const short = c => String(c || "").slice(0, 10);
  const lfNew = () => ({ repo: "", result: "", range: "", from: "", to: "" });
  const LF_RANGES = [["", "Any time"], ["24", "Last 24 hours"], ["168", "Last 7 days"], ["720", "Last 30 days"]];
  // The verdicts a landing event carries (kitlib.gate.result): only pass is a clean pass; any other, a string this page
  // does not know included, is shown as it is and counts as not clean.
  const LANDING_SAID = { "pass": ["Passed", "ok"], "landed-ungated": ["Landed, not gated", "mid"], "fail": ["Failed", "bad"], "refused": ["Refused", "bad"],
    "stuck": ["Stuck", "bad"], "busy": ["Busy", "bad"], "usage": ["Usage", "bad"], "error": ["Error", "bad"], "stopped": ["Stopped", "bad"], "not-run": ["Not run", "bad"] };
  // The lines the owner has open (by event id, and "<id>:raw" for the raw-event fold): each refresh draws the lines
  // again, and an open one stays open.
  const lnOpen = new Set();
  const keepOpen = (node, key) => { if (lnOpen.has(key)) node.open = true; node.addEventListener("toggle", () => { if (node.open) lnOpen.add(key); else lnOpen.delete(key); }); return node; };
  const landingResult = d => (Object.prototype.hasOwnProperty.call(LANDING_SAID, d.verdict) && LANDING_SAID[d.verdict]) || [String(d.verdict || "?"), "bad"];
  const landingClean = d => d.verdict === "pass";
  // "1 h ago", "yesterday", "4 d ago": read when the section is drawn, not kept up to date.
  function agoText(iso, now){
    const t = new Date(iso).getTime(); if (!iso || isNaN(t)) return "";
    const m = Math.max(0, Math.floor((now - t) / 60000));
    return m < 1 ? "just now" : m < 60 ? m + " min ago" : m < 1440 ? Math.floor(m / 60) + " h ago" : m < 2880 ? "yesterday" : Math.floor(m / 1440) + " d ago";
  }
  // A record's title, for the ids a landing closed: the open and the closed records the page already holds, by repo and
  // id, then by id alone; an id found nowhere stays the bare id.
  function landingTitles(){
    const byRepo = new Map(), byId = new Map();
    for (const b of [...state.completed, ...state.backlog]) {
      if (!b.item || !b.title) continue;
      byRepo.set(String(b.repo).toLowerCase() + ":" + b.item, b.title);
      if (!byId.has(b.item)) byId.set(b.item, b.title);
    }
    return (repo, id) => byRepo.get(String(repo || "").toLowerCase() + ":" + id) || byId.get(id) || "";
  }
  function landingKeeps(d, f, now){
    if (f.repo && String(d.repo || "") !== f.repo) return false;
    if (f.result === "pass" && !landingClean(d)) return false;
    if (f.result === "other" && landingClean(d)) return false;
    const t = new Date(d.posted_at).getTime();
    if (f.range && (isNaN(t) || t < now - Number(f.range) * 3600000)) return false;
    if (f.from) { const a = new Date(f.from + "T00:00:00").getTime(); if (!isNaN(a) && (isNaN(t) || t < a)) return false; }
    if (f.to) { const z = new Date(f.to + "T23:59:59.999").getTime(); if (!isNaN(z) && (isNaN(t) || t > z)) return false; }
    return true;
  }
  function landingFilters(repos){
    const f = state.lf, set = (k, v) => { f[k] = v; if (k === "range" && v) f.from = f.to = ""; if ((k === "from" || k === "to") && v) f.range = ""; render(); };
    const pick = (k, label, opts) => { const s = el("select", {id: "lf-" + k, onchange: e => set(k, e.target.value)}, opts.map(([val, txt]) => el("option", {value: val, text: txt}))); s.value = f[k]; return el("label", {}, label, s); };
    const date = (k, label) => { const i = el("input", {type:"date", id: "lf-" + k, onchange: e => set(k, e.target.value)}); i.value = f[k]; return el("label", {}, label, i); };
    return el("div", {class:"lfilters", id:"lf"},
      pick("repo", "Repo", [["", "All repos"], ...repos.map(r => [r, r])]),
      pick("result", "Result", [["", "All results"], ["pass", "Passed"], ["other", "Not a clean pass"]]),
      pick("range", "Quick range", LF_RANGES), date("from", "From"), date("to", "To"),
      el("button", {class:"link", type:"button", id:"lf-clear", text:"Clear", onclick: () => { state.lf = lfNew(); render(); }}));
  }
  function landingLine(d, title, now){
    const [said, cls] = landingResult(d), recs = Array.isArray(d.records) ? d.records : [];
    const kv = (k, v) => el("p", {class:"kv"}, el("b", {text: k + ": "}), String(v));
    const sum = d.summary ? String(d.summary) : [d.verdict || "?", d.mode].filter(Boolean).join(", ");
    const closed = recs.length ? recs.map(id => title(d.repo, id) ? id + " " + title(d.repo, id) : id).join("; ") : sum;
    return keepOpen(el("details", {class:"ln", id: "l-" + d.id},
      el("summary", {},
        el("span", {class:"br", text: String(d.branch || "(no branch)")}),
        el("span", {class:"cl", text: closed}),
        el("span", {class:"rt"}, el("span", {class:"chip " + cls, text: said}), d.deploy ? el("span", {class:"chip mid", text:"Deploy"}) : null, el("span", {text: agoText(d.posted_at, now)}))),
      el("div", {class:"raw"},
        kv("Summary", sum), kv("Tip", short(d.tip) || "unknown"), kv("New " + (d.main_branch || "main"), short(d.main) || "unknown"), kv("Gate", d.mode || "unknown"),
        d.deploy ? kv("Deploy", d.deploy) : null,
        keepOpen(el("details", {class:"rawev"}, el("summary", {text:"Raw event"}), el("pre", {text: JSON.stringify(d, null, 2)})), d.id + ":raw"))), d.id);
  }
  function renderLandings(){
    const now = Date.now(), f = state.lf, all = state.landings;
    const repos = [...new Set(all.map(d => String(d.repo || "")).filter(Boolean))].sort((a, b) => a.localeCompare(b));
    if (f.repo && !repos.includes(f.repo)) f.repo = "";
    if (!all.length) { show([], el("div", {class:"empty"}, el("strong", {text: !ready ? NOT_READY : "No landings yet"}), ready ? "Each branch tools/land.py lands is posted here once its push is verified." : NOT_READY_WHY)); return; }
    const rows = all.filter(d => landingKeeps(d, f, now)).sort((a, b) => lnum(b) - lnum(a)).slice(0, LANDINGS_SHOWN);
    const bad = rows.filter(d => !landingClean(d)).length, byRepo = new Map();
    for (const d of rows) { const r = String(d.repo || "(no repo)"); if (!byRepo.has(r)) byRepo.set(r, []); byRepo.get(r).push(d); }
    const title = landingTitles();
    const head = el("p", {class:"sum", id:"lf-sum", text: rows.length + (rows.length === 1 ? " landing" : " landings") + " in " + byRepo.size + (byRepo.size === 1 ? " repo" : " repos") + " · " + bad + " not a clean pass"});
    let body;
    // The hub holds the newest LANDINGS_SHOWN landings: a date range that reaches past the oldest of them is said so.
    const oldest = Math.min(...all.map(d => new Date(d.posted_at).getTime()).filter(t => !isNaN(t)));
    const lo = f.from ? new Date(f.from + "T00:00:00").getTime() : f.to ? -Infinity : f.range ? now - Number(f.range) * 3600000 : null;
    const cut = all.length >= LANDINGS_SHOWN && lo != null && lo < oldest ? el("p", {class:"unote", id:"lf-cut", text:"The hub holds only the newest " + LANDINGS_SHOWN + " landings, and this range reaches past the oldest of them."}) : null;
    if (!rows.length) {
      body = el("div", {class:"empty"}, el("strong", {text:"No landings match these filters"}), "Clear a filter to see more.");
    } else {
      body = el("div", {class:"lout"}, [...byRepo].map(([r, ds]) => { const nb = ds.filter(d => !landingClean(d)).length;
        return el("section", {class:"lgrp"}, el("h2", {}, r, " ", el("span", {class:"n", text: String(ds.length)}), nb ? el("span", {class:"n bad", text: nb + " not pass"}) : null), ds.map(d => drawn(x => landingLine(x, title, now), d))); }));
    }
    show([], el("div", {class:"lpage"}, head, landingFilters(repos), cut, body));
  }

  // Skills: the kit's skill sources (content/skills/<name>/SKILL.md, a pack's content/packs/<pack>/skills/<name>/SKILL.md). A row is a skill's name and description; its
  // card has the header (name, description), the skill's edits (skillEditRow), an Edit button and the body as the
  // text it is. The owner edits a skill's text here and an agent commits it (skillEditor).
  function renderSkills(){
    const rows = state.skills.slice().sort((a,b) => String(a.id).localeCompare(String(b.id)));
    if (!rows.length) { show(["skills"], state.gone.skills ? null : el("div", {class:"empty"}, el("strong", {text: ready ? "No skills found" : "Skills needs the hub server"}), "Each skill is read from its source file, content/skills/<name>/SKILL.md or a pack's content/packs/<pack>/skills/<name>/SKILL.md.")); return; }
    const at = settle(rows.map(s => ["skill", s]));
    const skillRow = s => rowCard("skill", { ...s, title: s.description || "(no description)" }, [], "");
    show(["skills"], el("p", {class:"unote", text: "The skill sources in the kit's content/skills folder and each pack's content/packs/<pack>/skills folder. Edit writes a skill's new text; an agent commits it."}), rows.map(s => drawn(skillRow, s)));
    pickDetail(at);
  }
  // A skill's body is not in the snapshot: it is read (GET /skills/<name>) when its card is drawn, kept for
  // SKILL_KEEP_MS, and put into the card in place when it arrives.
  const SKILL_KEEP_MS = 60000, skillBodies = new Map();
  function skillBody(id, into){
    const k = skillBodies.get(id), say = (t, bad) => { into.textContent = t; into.classList.toggle("gone", !!bad); };
    if (k && k.text != null) say(k.text); else say(k && k.err ? "Not read: " + k.err + "." : "Reading the skill from the hub server…", !!(k && k.err));
    if (k && (k.busy || Date.now() - k.at < SKILL_KEEP_MS)) return;
    const mine = { ...(k || {}), busy: true, at: k ? k.at : 0 };
    skillBodies.set(id, mine);
    hub.call("GET", "/skills/" + seg(id)).then(r => ({ at: Date.now(), text: typeof r.body === "string" ? r.body : "" }),
      err => ({ at: Date.now(), err: err.status === 404 ? "this skill is no longer on the hub server" : why(err) })).then(res => {
      skillBodies.set(id, res);
      const now = document.getElementById("sk-body-" + id);
      if (now) { now.textContent = res.text != null ? res.text : "Not read: " + res.err + "."; now.classList.toggle("gone", res.text == null); }
    });
  }
  // Skill edits (docs/hub-skill-pages.md "skill_edits/E-NNN"): the owner's new text for a skill's source, which an agent
  // commits; the page writes only the edit, never a file. An open editor is state.skEdit's {id, version, text, status,
  // node}, keyed by the skill: id is null for a new edit, text null until the source is read, and the card is built once
  // so a redraw never loses what is typed.
  const SKILL_EDIT_SAID = { draft: "Draft, not sent", submitted: "Submitted: waiting on an agent to commit it", committed: "Committed",
    superseded: "Superseded: the skill changed since this edit was written", failed: "Not committed", withdrawn: "Withdrawn" };
  const SKILL_EDIT_OPEN = ["draft", "submitted", "superseded", "failed"], SKILL_EDIT_CHANGE = ["draft", "superseded", "failed"];
  const SKILL_LAG = "The hub's copy of a skill can lag the kit's main: the agent checks main before it commits, and an edit written on an older copy comes back superseded.";
  const skillEdits = name => state.skilledits.filter(x => x.skill === name).sort((a, b) => String(b.created_at || "").localeCompare(String(a.created_at || "")));
  function skillEditor(s, ed){
    const ta = el("textarea", {class:"ske", id: "ske-" + s.id, spellcheck: "false", "aria-label": "The new text of skill " + s.id});
    const st = el("span", {class:"status", role:"status"});
    const save = el("button", {class:"link", type:"button", id: "ske-save-" + s.id, text:"Save draft"});
    const submit = el("button", {class:"primary", type:"button", id: "ske-submit-" + s.id, text:"Submit"});
    const cancel = el("button", {class:"link", type:"button", text:"Cancel", onclick: () => { state.skEdit.delete(s.id); render(); }});
    const busy = on => { save.disabled = submit.disabled = on; };
    if (ed.text != null) ta.value = ed.text;
    else {
      ta.disabled = true; busy(true); st.textContent = "Reading the skill from the hub server…";
      hub.call("GET", "/skills/" + seg(s.id) + "/source").then(r => { ta.value = typeof r.text === "string" ? r.text : ""; ta.disabled = false; busy(false); st.textContent = ""; },
        err => { st.className = "status err"; st.textContent = "Not read: " + why(err) + "."; });
    }
    const send = async sub => {
      if (!ta.value.trim()) { st.className = "status err"; st.textContent = "The text cannot be empty."; return; }
      busy(true); st.className = "status"; st.textContent = sub ? "Submitting…" : "Saving…";
      try {
        if (ed.id) await hub.post("/skill_edits/" + seg(ed.id) + "/edit", { text: ta.value, submit: sub, ...pinAt(ed.version) });
        else await hub.post("/skill_edits", { skill: s.id, text: ta.value, submit: sub });
        state.skEdit.delete(s.id); await refresh().catch(() => {}); render();
      } catch (err) {
        busy(false); st.className = "status err";
        st.textContent = (sub ? "Not submitted: " : "Not saved: ") + why(err) + ". Your text is kept.";
        if (err.status === 409 && ed.id) {
          await refresh().catch(() => {});
          const cur = state.skilledits.find(x => x.id === ed.id);
          if (cur && Number.isInteger(cur.version)) { ed.version = cur.version; st.textContent += " It changed on the hub server meanwhile (it is now " + (SKILL_EDIT_SAID[cur.status] || cur.status) + "); press again to put your text in its place."; }
        }
      }
    };
    save.addEventListener("click", () => send(false)); submit.addEventListener("click", () => send(true));
    const again = ed.status === "superseded" || ed.status === "failed";
    const now = again ? el("p", {class:"ctx", id: "sk-body-" + s.id}) : null;
    // the source to re-apply onto: the text at the edit's source_blob (often main's) when the hub reads it, else the copy it serves
    if (now) { now.textContent = "Reading the skill from the hub server…";
      hub.call("GET", "/skill_edits/" + seg(ed.id)).then(r => { if (r.source && typeof r.source.text === "string") now.textContent = r.source.text; else skillBody(s.id, now); },
        () => skillBody(s.id, now)); }
    return el("article", {class:"q", id: "sk-" + s.id},
      el("div", {class:"meta"}, el("span", {class:"id", text: s.id}), ed.id ? el("span", {class:"chip need", text: "Editing " + ed.id}) : el("span", {class:"chip need", text:"New edit"})),
      el("h2", {text: s.description || "(no description)"}),
      el("p", {class:"unote", text: "Your text replaces the whole of " + (s.source || "the skill's SKILL.md") + " once an agent commits it; Submit sends it to the kit's coordinator. " + SKILL_LAG}),
      again ? el("p", {class:"unote", text: "Re-apply on the new text: the skill as it is now is below your text. Bring your change onto it; Save or Submit puts your edit on that text."}) : null,
      ta, el("div", {class:"act"}, save, submit, cancel, st), now);
  }
  function skillEditRow(x){
    const st = el("span", {class:"status", role:"status"}), acts = [];
    if (SKILL_EDIT_CHANGE.includes(x.status)) acts.push(el("button", {class:"link", type:"button", id: "ske-open-" + x.id, text: x.status === "draft" ? "Edit" : "Re-apply on the new text",
      onclick: () => { state.skEdit.set(x.skill, { id: x.id, version: x.version, text: typeof x.text === "string" ? x.text : "", status: x.status }); render(); }}));
    if (SKILL_EDIT_OPEN.includes(x.status)) acts.push(delButton("/skill_edits/" + seg(x.id) + "/withdraw", st, x.version, "Withdraw", "withdrawn"));
    const say = x.status === "failed" && x.why ? "Not committed: " + x.why : x.status === "committed" && x.branch ? "Committed on branch " + x.branch + "; it lands as any branch does" : SKILL_EDIT_SAID[x.status] || String(x.status);
    return el("div", {class:"ske-row", id: "ske-row-" + x.id},
      el("div", {class:"meta"}, el("span", {class:"id", text: x.id}), el("span", {class: "chip" + (x.status === "committed" ? " ok" : x.status === "superseded" || x.status === "failed" ? " need" : ""), text: say}),
        x.created_at ? el("span", {text: "written " + when(x.created_at)}) : null),
      acts.length ? el("div", {class:"act"}, ...acts, st) : null);
  }
  function skillCard(s){
    const ed = state.skEdit.get(s.id);
    if (ed) return ed.node || (ed.node = skillEditor(s, ed));
    const body = el("p", {class:"ctx", id: "sk-body-" + s.id});
    skillBody(s.id, body);
    // its open edits, and the last three that are closed
    const edits = skillEdits(s.id), open = edits.filter(x => SKILL_EDIT_OPEN.includes(x.status));
    const rows = [...open, ...edits.filter(x => !SKILL_EDIT_OPEN.includes(x.status)).slice(0, 3)].map(x => drawn(skillEditRow, x));
    const start = open.length ? null : el("div", {class:"act"}, el("button", {class:"link", type:"button", id: "ske-new-" + s.id, text:"Edit",
      onclick: () => { state.skEdit.set(s.id, { id: null, version: null, text: null, status: null }); render(); }}));
    return el("article", {class:"q", id: "sk-" + s.id},
      el("div", {class:"meta"}, el("span", {class:"id", text: s.id})),
      el("h2", {text: s.description || "(no description)"}), ...rows, start, body);
  }

  // Parked: the backlog items whose state is parked, as the server's backlog view gives them. Nothing stores
  // them: the page derives the list (hubState) and groups it by repository (parkedGroups), and only reads.
  const PARKED_FROM = {status: " (the day in the record)", updated: " (the record's last change)", store: " (when the store saw it)"};
  const ageOf = iso => { const t = new Date(iso); if (!iso || isNaN(t)) return null; const m = Math.max(0, Math.round((Date.now() - t) / 60000)); return m < 60 ? m + "m" : m < 1440 ? Math.floor(m / 60) + "h" : Math.floor(m / 1440) + "d"; };
  function renderParked(){
    const groups = parkedGroups(state.parked.filter(inB), Date.now());
    if (!groups.length) { show(["backlog"], state.gone.backlog ? null : el("div", {class:"empty"}, el("strong", {text: ready ? "Nothing parked" : "Parked needs the hub server"}), "When a coordinator parks a backlog item waiting on you, it shows here with its question and how long it has waited.")); return; }
    const at = settle(groups.flatMap(g => g.items.map(p => ["parked", p])));
    const out = [];
    for (const g of groups) {
      out.push(el("h3", {class:"pk-h", text: g.repo}));
      for (const item of g.items) out.push(drawn(x => itemRow(x, "parked"), item));
    }
    show(["backlog"], out);
    pickDetail(at);
  }

  // Inbox: the agents' answers to questions the owner asks in a note (on a question, to-do or story).
  function goInbox(ref){
    const m = state.inbox.filter(x => x.ref === ref);
    state.section = "inbox"; if (m.length) state.ifilter = m.some(x => !x.read) ? "unread" : "read"; state.repo = ""; $("#repo").value = "";
    render();
    const n = m.length && document.getElementById("m-" + m[0].id); if (n) n.scrollIntoView({block:"start"});
  }
  const inboxFor = ref => state.inbox.filter(m => m.ref === ref);
  function renderInbox(){
    const counts = {unread: 0, read: 0};
    for (const m of state.inbox) counts[m.read ? "read" : "unread"]++;
    $("#n-iunread").textContent = counts.unread; $("#n-iread").textContent = counts.read;
    document.querySelectorAll("#itabs .tab").forEach(t => t.setAttribute("aria-selected", String(t.dataset.if === state.ifilter)));
    fillRepos(state.inbox);
    const rows = state.inbox.filter(m => (state.ifilter === "read") === !!m.read && inR(m))
      .sort((a,b) => String(b.at||"").localeCompare(String(a.at||"")));
    if (!rows.length) {
      const msg = state.ifilter === "unread"
        ? ["No unread answers", "Ask anything in a question's note; the answer lands here."]
        : ["Nothing read yet", "Answers you mark read move here."];
      show([], el("div", {class:"empty"}, el("strong", {text: ready ? msg[0] : NOT_READY}), ready ? msg[1] : NOT_READY_WHY));
      return;
    }
    show([], rows.map(row => drawn(m => {
      const q = m.ref ? state.docs.find(d => d.id === m.ref) : null;
      const t = !q && m.ref ? state.todos.find(x => x.id === m.ref) : null;
      const st = !q && !t && m.ref ? state.stories.find(x => x.id === m.ref) : null;
      const go = q ? () => goQuestion(q.id) : st ? () => goStory(st.id) : null;
      const refText = q ? q.id + ": " + (q.title || "") : t ? "To do: " + (t.title || t.id) : st ? "Story: " + (st.title || st.id) : m.ref;
      const head = el("div", {class:"meta"},
        el("span", {class:"id", text: m.id}),
        m.repo ? el("span", {class:"chip", text: m.repo}) : null,
        el("span", {text: "from " + (m.from || "an agent")}),
        m.at ? el("span", {text: when(m.at)}) : null);
      const parts = [head];
      if (m.title) parts.push(el("h2", {text: m.title}));
      if (refText) parts.push(go ? el("div", {class:"links"}, el("button", {class:"link", type:"button", text: "Re " + refText, onclick: go})) : el("div", {class:"refs", text: "Re " + refText}));
      if (m.asked) parts.push(el("div", {class:"ans"}, el("b", {text: "You asked:"}), el("p", {class:"quote", text: m.asked})));
      parts.push(el("p", {class:"reply", text: m.text || ""}));
      parts.push(refsLine(m.refs, "", " · "));
      {
        const status = el("span", {class:"status", role:"status"});
        const b = el("button", {class: m.read ? "link" : "primary", type:"button", text: m.read ? "Mark unread" : "Mark read"});
        // Painted at once; the mark is not pinned to a version, so the button stays live (see writeQuick).
        let read = !!m.read;
        b.addEventListener("click", () => {
          const on = !read, card = b.closest("article");
          const paint = v => { read = v; b.textContent = v ? "Mark unread" : "Mark read"; b.className = v ? "link" : "primary"; if (card) card.classList.toggle("unread", !v); };
          paint(on); status.className = "status"; status.textContent = "";
          writeQuick("/inbox/" + seg(m.id) + "/read", { read: on }, () => paint(!on), status);
        });
        parts.push(el("div", {class:"act"}, b, status));
      }
      return el("article", {class: "q" + (m.read ? "" : " unread"), id: "m-" + m.id}, ...parts);
    }, row)));
  }

