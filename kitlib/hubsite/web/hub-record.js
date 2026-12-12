  // ---- The record page: one backlog record, each section edited through the store (docs/hub-views.md "The record page").
  // state.rec is {repo, id} (id null: a blank record); recView is the page drawn for it, kept across redraws.
  const HOLD = ["blocked_on", "owner_ask", "hold_ruling", "q"];
  let recView = null;
  const recPage = inner => el("div", {class:"pmf rec"}, el("div", {class:"links"}, el("button", {class:"link", type:"button", text:"Back to the backlog", onclick: closeRecord})), inner);
  const recSay = (n, cls, text) => { n.className = cls; n.textContent = text; };
  function closeRecord(){ state.rec = null; recView = null; render(); }
  function openRecord(repo, id, act){ state.rec = {repo, id, act: act || null}; recView = recPage(el("p", {class:"status", role:"status", text:"Reading…"})); render(); loadRecord(); }
  async function loadRecord(){
    const r = state.rec; if (!r) return;
    let inner;
    try {
      const d = await hub.call("GET", "/records/" + seg(r.repo) + "/" + (r.id == null ? "new" : seg(r.id)));
      inner = r.id == null ? blankRecord(r.repo, d) : recordView(d);
    } catch (e) { inner = el("p", {class:"status err", role:"status", text: "Cannot read " + (r.id == null ? "a blank record" : r.id) + ": " + why(e)}); }
    if (state.rec !== r) return;
    recView = recPage(inner); render();
    // A detail's Edit fields, Edit body or Retire opens the record page with that section's editor already open.
    const open = recOpeners[REC_ACT[r.act]]; r.act = null;
    if (open) open();
  }
  // The sections of the record page being drawn, by title, each with the function that opens its editor (or the delete form).
  const REC_ACT = {fields: "Fields", body: "Body", retire: "Delete"};
  let recOpeners = {};
  function showRecord(d){ recView = recPage(recordView(d)); render(); }
  // One section: what it shows, and an Edit that opens its text; post turns the text into the edit's body
  // (null: nothing changed). Every save is pinned to the version the page read.
  function recSection(d, title, shown, text, post, again){
    const box = el("div", {class:"pk"}, el("h2", {text: title}), el("div", {}, ...shown));
    if (!post || d.where !== "open") return box;
    const ta = el("textarea", {"aria-label": title}), status = el("span", {class:"status", role:"status"});
    const save = el("button", {class:"primary", type:"button", text:"Save"}), cancel = el("button", {class:"link", type:"button", text:"Cancel"});
    // Each section is pinned to its own version: a re-read after a refusal moves this section only, so another open section still holds
    // the version its text was read at and is refused if the record changed under it.
    let ver = d.version;
    const theirs = el("div", {class:"ans", hidden:true});
    const pane = el("div", {class:"pmf", hidden:true}, ta, theirs, el("div", {class:"act"}, save, cancel, status));
    const open = el("button", {class:"link", type:"button", text:"Edit " + title.toLowerCase()});
    const show = () => { ta.value = text; theirs.hidden = true; pane.hidden = false; open.hidden = true; recSay(status, "status", ""); };
    open.addEventListener("click", show); recOpeners[title] = show;
    cancel.addEventListener("click", () => { pane.hidden = true; open.hidden = false; });
    save.addEventListener("click", async () => {
      let body;
      try { body = post(ta.value); } catch (e) { recSay(status, "status err", why(e)); return; }
      if (!body) { recSay(status, "status", "Nothing changed."); return; }
      save.disabled = true; recSay(status, "status", "Saving…");
      try { const out = await write("/records/" + seg(d.repo) + "/" + seg(d.id) + "/edit", Object.assign({version: ver}, body)); showRecord(out.record); }
      catch (e) {
        save.disabled = false;
        if (e.status !== 409 || !again) { recSay(status, "status err", "Not saved: " + why(e)); return; }
        // The record changed meanwhile: it is read again, the next Save is pinned to the version now held, and what the server
        // holds is shown under the draft. The draft stays; nothing is put in place of the server's text until Save is pressed again.
        try {
          const cur = await hub.call("GET", "/records/" + seg(d.repo) + "/" + seg(d.id));
          ver = cur.version;
          theirs.replaceChildren(el("b", {text: "The hub server now holds:"}), el("pre", {class:"kv", text: again(cur)})); theirs.hidden = false;
          recSay(status, "status err", "Not saved: this record changed on the hub server while you were editing. Your text is kept; press Save again to put it in place of what the server holds now.");
        } catch (e2) { recSay(status, "status err", "Not saved: this record changed on the hub server and could not be read again (" + why(e2) + "). Your text is kept; press Save again to try reading the record again."); }
      }
    });
    box.append(open, pane);
    return box;
  }
  // A field section's text is one "key: value" line per value; a key left out is unset.
  const kvText = rows => rows.map(f => f[0] + ": " + f[1]).join("\n");
  function fieldPost(d, rows){
    return txt => {
      const now = {}, was = {};
      for (const line of txt.split("\n").map(s => s.trim()).filter(Boolean)) {
        const i = line.indexOf(":"); if (i < 1) throw new Error("Each line is key: value");
        (now[line.slice(0, i).trim()] ||= []).push(line.slice(i + 1).trim());
      }
      for (const [k, v] of rows) (was[k] ||= []).push(v);
      const changes = {}, unset = Object.keys(was).filter(k => !(k in now));
      for (const k of Object.keys(now)) if (JSON.stringify(now[k]) !== JSON.stringify(was[k])) changes[k] = now[k];
      return Object.keys(changes).length || unset.length ? {changes, unset} : null;
    };
  }
  function recordView(d){
    recOpeners = {};
    const kv = (k, v) => el("p", {class:"kv"}, el("b", {text: k + ": "}), String(v == null ? "" : v));
    const plain = d.fields.filter(f => !HOLD.includes(f[0])), hold = d.fields.filter(f => HOLD.includes(f[0]));
    const parts = [el("div", {class:"meta"}, el("span", {class:"id", text: d.id}), el("span", {class:"chip", text: d.repo}), el("span", {class:"chip", text: d.where}))];
    if (d.removed) parts.push(el("p", {class:"gone", role:"status", text: "This record is " + d.removed.how + (d.removed.at ? " (" + d.removed.at + ")" : "") + (d.removed.subject ? ": " + d.removed.subject : "") + "."}));
    if (!d.readable) parts.push(el("p", {class:"gone", role:"status", text: "A header line of this record is not key: value; the store refuses edits until it is fixed."}));
    parts.push(recSection(d, "Fields", plain.map(f => kv(f[0], f[1])), kvText(plain), fieldPost(d, plain), r => kvText(r.fields.filter(f => !HOLD.includes(f[0])))));
    const held = [...d.blockers.map(b => el("p", {class:"kv"}, el("b", {text: "blocked on: "}), b.value + " ", b.target ? el("button", {class:"link", type:"button", text:"open " + b.target, onclick: () => openRecord(d.repo, b.target)}) : null)),
      ...["owner_ask", "hold_ruling", "q"].filter(k => d.hold[k]).map(k => kv(k, d.hold[k]))];
    parts.push(recSection(d, "Blocker or hold", held.length ? held : [el("p", {class:"status", text:"Not blocked or held."})], kvText(hold), fieldPost(d, hold), r => kvText(r.fields.filter(f => HOLD.includes(f[0])))));
    parts.push(recSection(d, "Body", [el("p", {class:"kv", text: d.body || "(no body)"})], d.body || "", txt => txt === (d.body || "") ? null : {body: txt}, r => r.body || ""));
    const b = d.branch;
    parts.push(recSection(d, "Branch", b ? [kv("branch", b.name + " (" + b.source + ")"),
      ...(b.error ? [kv("error", b.error)] : b.exists ? [kv("tip", b.tip + " " + b.subject), kv("date", b.date), kv("worktree", b.worktree || "none"), kv("ahead / behind main", b.ahead + " / " + b.behind)] : [kv("tip", "not found")])]
      : [el("p", {class:"status", text:"No branch: the record is not pulled or parked."})], "", null));
    if (d.where === "open") parts.push(deletePanel(d));
    return el("div", {class:"pmf"}, ...parts);
  }
  // Delete is the owner's: the record's id typed again and a reason, then the store's own checks.
  function deletePanel(d){
    const reason = el("input", {type:"text", placeholder:"Why delete it", "aria-label":"Why delete it"});
    const typed = el("input", {type:"text", placeholder:"Type " + d.id + " to confirm", "aria-label":"Type the id to confirm"});
    const status = el("span", {class:"status", role:"status"});
    const go = el("button", {class:"danger", type:"button", text:"Delete " + d.id, disabled:true});
    const check = () => { go.disabled = !(reason.value.trim() && typed.value.trim() === d.id); };
    reason.addEventListener("input", check); typed.addEventListener("input", check);
    const pane = el("div", {class:"pmf", hidden:true}, reason, typed, el("div", {class:"act"}, go, status));
    const show = () => { pane.hidden = false; open.hidden = true; };
    const open = el("button", {class:"link", type:"button", text:"Delete…", onclick: show});
    recOpeners.Delete = show;
    go.addEventListener("click", async () => {
      go.disabled = true; recSay(status, "status", "Deleting…");
      try { await write("/records/" + seg(d.repo) + "/" + seg(d.id) + "/delete", {why: reason.value.trim(), confirm: typed.value.trim()}); loadRecord(); }
      catch (e) { recSay(status, "status err", "Not deleted: " + why(e)); check(); }
    });
    return el("div", {class:"pk"}, el("h2", {text:"Delete"}), open, pane);
  }
  // A blank record: what the store needs to add one (id, summary, scope); the rest is edited once it exists.
  function blankRecord(repo, t){
    const sel = el("select", {"aria-label":"Backlog"}, ...knownRepos().map(r => el("option", {value: r, text: r})));
    sel.value = repo; sel.addEventListener("change", () => openRecord(sel.value, null));
    const id = el("input", {type:"text", placeholder:"Id (" + t.id_grammar + ")", "aria-label":"Id"});
    const summary = el("input", {type:"text", placeholder:"Summary", "aria-label":"Summary"});
    const scope = el("textarea", {placeholder:"Scope: one path per line", "aria-label":"Scope"});
    const effort = el("select", {"aria-label":"Effort"}, ...t.efforts.map(v => el("option", {value: v, text: "effort " + v})));
    effort.value = t.efforts[0];
    const go = el("button", {class:"primary", type:"button", text:"Create", disabled:true}), status = el("span", {class:"status", role:"status"});
    const lines = () => scope.value.split("\n").map(s => s.trim()).filter(Boolean);
    const check = () => { go.disabled = !(id.value.trim() && summary.value.trim() && lines().length); };
    [id, summary, scope].forEach(n => n.addEventListener("input", check));
    go.addEventListener("click", async () => {
      const rid = id.value.trim(); go.disabled = true; recSay(status, "status", "Adding…");
      try { await write("/records/" + seg(repo), {id: rid, summary: summary.value.trim(), scope: lines(), effort: effort.value}); openRecord(repo, rid); }
      catch (e) { recSay(status, "status err", "Not added: " + why(e)); check(); }
    });
    return el("div", {class:"pk"}, el("h2", {text:"New story"}), sel, id, summary, scope, effort, el("div", {class:"act"}, go, status));
  }

  // The Questions, Inbox and To-do repo menu: every repo the machine config knows plus any the rows name.
  const inR = x => forRepo(x, state.repo);
  // The id box (Questions and To-do): a card matches when the text is in its id or title.
  const inId = x => { const q = state.idq.trim().toLowerCase(); return !q || (String(x.id) + " " + String(x.title || "")).toLowerCase().includes(q); };
  $("#idq").addEventListener("input", e => { state.idq = e.target.value; render(); });
  function fillRepos(rows){
    const sel = $("#repo"), want = ["", ...activeRepos(rows, state.repo)];
    if ([...sel.options].map(o=>o.value).join("|") !== want.join("|")) sel.replaceChildren(...want.map(r => el("option", {value:r, text: r || "All repos"})));
    state.repo = want.find(r => r && r.toLowerCase() === state.repo.toLowerCase()) || ""; sel.value = state.repo;
  }

  function renderQuestions(){
    const counts = {open:0, answered:0, filed:0, logged:0, other:0};
    for (const d of state.docs) counts[pmQBucket(d)]++;
    for (const k of Object.keys(counts)) $("#n-"+k).textContent = counts[k];
    $("#tab-other").hidden = !counts.other;
    $("#tab-filed").hidden = !counts.filed;
    if (state.filter === "other" && !counts.other || state.filter === "filed" && !counts.filed) state.filter = "open";
    document.querySelectorAll("#tabs .tab").forEach(t => t.setAttribute("aria-selected", String(t.dataset.f === state.filter)));
    fillRepos(state.docs);

    let rows = state.docs.filter(d => pmQBucket(d) === state.filter && inR(d) && inId(d));
    rows.sort((a,b) => (b.urgent ? 1 : 0) - (a.urgent ? 1 : 0) || (state.filter === "open"
      ? String(a.asked_at||"").localeCompare(String(b.asked_at||""))
      : String(b.answer?.at||"").localeCompare(String(a.answer?.at||""))));

    if (!rows.length) {
      const msg = {
        open: ["No open questions", "New questions from agents appear here, oldest first."],
        answered: ["Nothing waiting to be logged", "Answers you submit move here until their asker files them."],
        filed: ["No filed answers", "An answer filed into its record shows here until its asker logs it."],
        logged: ["No logged answers yet", "Once an answer is filed, logged or marked done, it shows here."],
        other: ["Nothing here", "Questions with an unknown or missing status show here."]
      }[state.filter];
      if (ready && state.idq.trim()) { msg[0] = "No match for \"" + state.idq.trim() + "\""; msg[1] = "Clear the id box to see every question in this tab."; }
      const at = settle(rows.map(d => ["q", d]));
      show(["repos"], el("div", {class:"empty"}, el("strong", {text: ready ? msg[0] : NOT_READY}), ready ? msg[1] : NOT_READY_WHY));
      pickDetail(at);
      return;
    }
    const at = settle(rows.map(d => ["q", d]));
    show(["repos"], rows.map(d => drawn(questionRow, d)));
    pickDetail(at);
  }

  // ---- Approvals: what an agent asks to run or change, waiting for the owner's Approve or Deny, and (Decided) the ones
  // already decided, newest first. A row opens its card in the detail pane, like a question's.
  function renderApprovals(){
    const waiting = state.afilter !== "decided", rows = (waiting ? state.approvals : state.decided).filter(d => inId(d));
    document.querySelectorAll("#atabs .tab").forEach(t => t.setAttribute("aria-selected", String(t.dataset.af === (waiting ? "waiting" : "decided"))));
    if (!rows.length) {
      const msg = !ready ? [NOT_READY, NOT_READY_WHY] : state.idq.trim() ? ["No match for \"" + state.idq.trim() + "\"", "Clear the id box to see every approval in this tab."]
        : waiting ? ["Nothing waiting for approval", "When an agent asks to run or change something, the request shows here."] : ["Nothing decided yet", "Approvals you have approved or denied show here, newest first."];
      const at = settle([]);
      show([], el("div", {class:"empty"}, el("strong", {text: msg[0]}), msg[1]));
      pickDetail(at);
      return;
    }
    const at = settle(rows.map(d => ["approval", d]));
    show([], rows.map(d => drawn(approvalRow, d)));
    pickDetail(at);
  }

  // ---- More (the phone's last tab): the sections the tab bar has no room for, each with its count.
  const MORE_ROWS = [["todo", "To-dos", "n-t"], ["backlog", "Backlog", "n-s"], ["docs", "Docs", "n-d"], ["landings", "Landings", "n-l"], ["info", "Usage", "n-u"], ["agents", "Agents", "n-a"], ["skills", "Skills", "n-sk"], ["settings", "Settings", ""], ["reviewers", "Demo reviewers", ""], ["findings", "Lint findings", "n-f"], ["autotasks", "Automatic tasks", ""]];
  function renderMore(){
    place($("#list"), MORE_ROWS.map(([sec, label, of]) => {
      const o = of ? document.getElementById(of) : null;
      return el("button", {class:"morerow", type:"button", id:"more-" + sec, onclick: () => pickSection(sec)}, label, o ? el("span", {class:o.className, text:o.textContent, "data-of": of}) : null);
    }));
  }

  // ---- Settings: the owner's crossover mode and coordinator switches, which the hub's jobs read on their next run
  // (docs/hub-records.md "settings/<setting>"), one switch per repo, and the coordinators running now with a start per
  // repo (docs/hub-records.md "Coordinators"). They are not in the snapshot: GET /settings and GET /coordinators read
  // them each time the section is shown and after each save or start. POST /settings, the owner's route, sets one,
  // pinned to the version read; POST /coordinators/start (the owner's) queues a start; a refusal (conflict:
  // changed meanwhile; invalid; forbidden) is said under the control it came from, and the section reads again.
  const MODES = ["notify", "normal", "full"];
  const SWITCH_TEXT = { on: "On", off: "Off", default: "Default (restarts after a crash or a wake only)" };
  // got: GET /settings's answer; said: the last save's answer by setting id ("usage_crossover", "coordinator-<key>").
  // coords: GET /coordinators's answer (null: not read, or it failed: coordsErr).
  const sets = { got: null, err: "", read: false, busy: false, said: new Map(), coords: null, coordsErr: "" };
  async function readSettings(){
    if (sets.busy) return;
    sets.busy = true;
    try { sets.got = await hub.call("GET", "/settings"); sets.err = ""; }
    catch (e) { sets.err = (e && e.message) || "no reason given"; }
    try { sets.coords = await hub.call("GET", "/coordinators"); sets.coordsErr = ""; }
    catch (e) { sets.coords = null; sets.coordsErr = (e && e.message) || "no reason given"; }
    finally { sets.busy = false; sets.read = true; }
    if (state.section === "settings") render();
  }
  async function startCoordinator(repo, account){
    const id = "start-" + repo;
    sets.said.delete(id);
    try { await hub.post("/coordinators/start", {repo, account}); sets.said.set(id, "Queued: the hub starts it now. It shows under Running once its window is open."); }
    catch (e) { sets.said.set(id, "Not started: " + ((e && e.message) || "no reason given")); }
    await readSettings();
  }
  async function saveSetting(id, body, version){
    sets.said.delete(id);
    try { await hub.post("/settings", { ...body, ...pinAt(version) }); sets.said.set(id, "Saved. The hub's jobs act on it on their next run."); }
    catch (e) {
      sets.said.set(id, e && e.code === "conflict" ? "Not saved: it was changed meanwhile. It is shown as it is now; set it again to change it."
        : "Not saved: " + ((e && e.message) || "no reason given"));
    }
    await readSettings();
  }
  const setFrom = d => "From " + (d.source === "hub" ? "the hub" : String(d.source || "?")) + (d.set_at ? ", set " + when(d.set_at) + (d.via ? " via " + d.via : "") : "");
  const setSaid = id => sets.said.has(id) ? el("p", {class: "status", role: "status", id: "set-" + id + "-status", text: sets.said.get(id)}) : null;
  function renderSettings(){
    if (!sets.read && !sets.busy) readSettings();
    const g = sets.got || {}, m = g.usage_crossover || {}, rows = Array.isArray(g.coordinators) ? g.coordinators : [];
    const mode = el("select", {id: "set-mode", "aria-label": "Usage crossover mode", disabled: !ready || !sets.got,
      onchange: e => saveSetting("usage_crossover", {setting: "usage_crossover", value: e.target.value}, m.version)},
      ...MODES.map(v => el("option", {value: v, text: v})));
    mode.value = m.value || "";
    const c = sets.coords || {}, accounts = Array.isArray(c.accounts) ? c.accounts : [];
    const running = Array.isArray(c.running) ? c.running : [], queued = Array.isArray(c.queued) ? c.queued : [];
    const starter = r => {
      if (!r.repo || !r.key || !sets.coords) return null;
      const pick = el("select", {id: "set-start-" + r.repo + "-account", "aria-label": "Account to start " + r.repo + "'s coordinator on", disabled: !ready},
        el("option", {value: "auto", text: "auto (the launcher picks)"}),
        ...accounts.map(a => el("option", {value: String(a.n), text: "account " + a.n + (a.signed_in ? "" : " (not signed in)"), disabled: !a.signed_in})));
      const last = (c.last_start || {})[r.repo];
      return el("div", {class: "act"}, pick,
        el("button", {type: "button", id: "set-start-" + r.repo, text: queued.includes(r.repo) ? "Queued" : "Start",
          disabled: !ready || queued.includes(r.repo) || running.some(x => x.key === r.key), onclick: () => startCoordinator(r.repo, pick.value)}),
        last ? el("p", {class: "sch-line", id: "set-start-" + r.repo + "-last", text: "Last start from here: account " + last.account + ", " + (last.code === 0 ? "started" : "failed: " + ((last.lines || []).slice(-1)[0] || "exit " + last.code))}) : null);
    };
    const row = r => {
      if (!r.key) return el("div", {class: "setrow", id: "set-repo-" + r.repo},
        el("strong", {text: String(r.repo)}), el("p", {class: "gone", text: String(r.problem || "no coordinator")}));
      const id = "coordinator-" + r.key, set = v => saveSetting(id, {setting: "coordinator", key: r.key, value: v}, r.version);
      return el("div", {class: "setrow", id: "set-" + id},
        el("strong", {text: String(r.repo || r.key)}),
        el("span", {class: "chip", id: "set-" + id + "-state", text: SWITCH_TEXT[r.state] || String(r.state)}),
        el("p", {class: "sch-line", text: setFrom(r)}),
        el("div", {class: "act"},
          el("button", {type: "button", id: "set-" + id + "-on", text: "On", disabled: !ready || r.state === "on", onclick: () => set("on")}),
          el("button", {type: "button", id: "set-" + id + "-off", text: "Off", disabled: !ready || r.state === "off", onclick: () => set("off")})),
        setSaid(id), starter(r), setSaid("start-" + r.repo));
    };
    const runRow = x => el("div", {class: "setrow", id: "run-" + x.key},
      el("strong", {text: String(x.repo)}),
      el("p", {class: "sch-line", text: x.session + (x.by ? " (started by " + x.by + ")" : "") + " · account " + (x.account || "?") +
        (x.since ? " · since " + when(new Date(x.since * 1000).toISOString()) : "")}));
    show([], el("h3", {class: "sch-group", text: "Usage crossover"}),
      sets.err ? el("p", {class: "gone", role: "status", text: "The settings could not be read: " + sets.err}) : null,
      !sets.got ? el("div", {class: "empty"}, el("strong", {text: "Reading the settings…"})) : [
        el("label", {}, "Mode ", mode), el("p", {class: "sch-line", id: "set-mode-from", text: setFrom(m)}),
        m.error ? el("p", {class: "gone", text: m.error}) : null, setSaid("usage_crossover"),
        el("h3", {class: "sch-group", text: "Coordinators"}),
        g.coordinators_error ? el("p", {class: "gone", text: g.coordinators_error}) : null,
        ...(rows.length ? rows.map(row) : [el("div", {class: "empty"}, el("strong", {text: "No repo has a coordinator in sessions.json"}))]),
        el("h3", {class: "sch-group", text: "Running coordinators"}),
        sets.coordsErr ? el("p", {class: "gone", role: "status", text: "The running coordinators could not be read: " + sets.coordsErr}) : null,
        c.running_error ? el("p", {class: "gone", text: c.running_error}) : null,
        ...(running.length ? running.map(runRow) : sets.coords ? [el("div", {class: "empty", id: "run-none"}, el("strong", {text: "No coordinator is running"}))] : [])]);
  }

