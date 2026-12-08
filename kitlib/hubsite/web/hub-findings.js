  // ---- Findings: the maintenance lint's last findings (docs/maint-lint.md), each with what can be done about it
  // (docs/hub-records.md "finding_marks/<fingerprint>"). They are not in the snapshot: GET /findings (the unmarked ones,
  // with each repo's last run) and GET /finding_marks (the marked ones, which stay listed with their mark) are read each
  // time the section is shown and after each mark. A target or fix is shown as the server gives it: the server cuts its
  // paths for every caller but the local owner, and the page never puts a path together itself.
  // forms: the open form of each unmarked finding by fingerprint ({node, ta, st, btns, shape, edits, saving, passed}),
  // kept while the owner works on it; said: what the last write of a finding answered, by fingerprint. As for a
  // schedule, a step after an await (a post, the read after it) drops a form only when nothing changed meanwhile: the
  // form is still the one drawn, its edits count is the one read before the await and no write of it is in flight.
  const lint = { items: [], marks: [], runs: [], err: "", read: false, busy: false, again: false, reading: null, forms: new Map(), said: new Map() };
  const lintRows = (j, key) => j && Array.isArray(j[key]) ? j[key].filter(x => x && typeof x === "object") : [];
  function readFindings(){
    if (lint.reading) { lint.again = true; return lint.reading; }
    lint.busy = true;
    lint.reading = (async () => {
      try {
        do {
          lint.again = false;
          const errs = [], got = (what, p) => p.catch(e => { errs.push("the " + what + " (" + ((e && e.message) || "no reason given") + ")"); return null; });
          const [f, m] = await Promise.all([got("findings", hub.call("GET", "/findings")), got("marks", hub.call("GET", "/finding_marks"))]);
          if (f) { lint.items = lintRows(f, "items").filter(x => typeof x.fingerprint === "string"); state.lintOpen = lint.items.length; lint.runs = lintRows(f, "runs").filter(r => typeof r.repo === "string"); }
          if (m) lint.marks = lintRows(m, "items").filter(x => x.id != null);
          lint.err = errs.join(" and ");
        } while (lint.again);
      } finally { lint.busy = false; lint.read = true; lint.reading = null; }
    })();
    const read = lint.reading;
    read.then(lintRedraw);
    return read;
  }
  // The sidebar's Lint findings count is read behind the page's draw: one GET /findings at the start and after each wait
  // wake that brought a new revision or after FINDINGS_EVERY, without drawing the section. A failed read keeps the last count (or the dash).
  // The findings are not in the snapshot and a change in them moves no revision (they come from the lint run's files), so
  // a wait that timed out is also followed by a read once the last count is FINDINGS_EVERY old.
  let counting = false, countedAt = 0;
  const FINDINGS_EVERY = 300000;
  async function countFindings(){
    if (counting || lint.reading) return;
    counting = true; countedAt = Date.now();
    try {
      const f = await hub.call("GET", "/findings");
      state.lintOpen = lintRows(f, "items").filter(x => typeof x.fingerprint === "string").length;
      const mr = document.getElementById("more-findings");
      for (const x of [$("#n-f"), mr && mr.querySelector(".n")]) if (x) { x.textContent = state.lintOpen; x.classList.toggle("hot", state.lintOpen > 0); }
    } catch (e) {} finally { counting = false; }
  }
  function lintRedraw(){
    try { if (state.section === "findings") render(); }
    catch (e) { loadSay("This page could not show the findings it read (" + ((e && e.message) || "no reason given") + "). Open the section again to redraw it."); }
  }
  // What the owner can do about a finding of each check, besides Dismiss: the record it names opens on
  // its record page, where its priority, scope, blocker or hold is edited, or it is deleted.
  const FINDING_ACTS = { "unpriced": "Set priority", "keyword-hold": "Unblock", "dead-blocker": "Unblock", "answered-question": "Unblock",
    "scope-path-gone": "Edit scope", "body-path-gone": "Edit scope", "file-moved": "Edit scope", "duplicate": "Retire", "dead-pull": "Retire", "landed-still-pulled": "Retire" };
  const MARKED = { passed_on: "Passed on", dismissed: "Dismissed", done: "Done" };
  // A record check's target starts with the record's id; a duplicate's is the ids, each one a record to retire.
  function findingRecords(d){
    if (!FINDING_ACTS[d.check] || typeof d.target !== "string") return [];
    const ids = d.target.trim().split(/\s+/).filter(t => /^[A-Za-z][A-Za-z0-9_.-]*$/.test(t));
    return d.check === "duplicate" ? ids : ids.slice(0, 1);
  }
  const ageText = a => a == null || a === "" ? "" : "age " + String(a);
  function findingChips(d){
    return [el("span", {class:"chip rec", text: String(d.check || "?")}), d.repo ? el("span", {class:"chip", text: String(d.repo)}) : null,
      d.new === true ? el("span", {class:"chip urgent", text:"New"}) : null,
      d.status != null ? el("span", {class: "chip" + (d.status === "dismissed" ? "" : " ok"), text: MARKED[d.status] || String(d.status)}) : null];
  }
  function findingRow(d){
    const row = rowCard("finding", { id: d.id, title: d.target || "(no target)" }, findingChips(d),
      d.status != null ? (d.marked_at ? "marked " + when(d.marked_at) : "") : ageText(d.age));
    row.append(el("p", {class:"ctx", text: String(d.text || "")}));
    if (d.status != null) row.classList.add("muted");
    return row;
  }
  // Each repo's last run, as context: its ledger as counts only, and a skip only when the skip marker is later than
  // the run (the server says so; the page checks both times parse and leaves the line out when one does not).
  function runLines(){
    const out = [];
    for (const r of lint.runs) {
      const led = r.ledger && typeof r.ledger === "object" ? r.ledger : null;
      const n = led ? [["stale_cites", "stale cites"], ["conflict_pairs", "conflict pairs"], ["overrides", "overrides"]].filter(([k]) => Number.isInteger(led[k])).map(([k, t]) => led[k] + " " + t) : [];
      if (n.length) out.push(el("p", {class:"status", text: r.repo + " ledger: " + n.join(", ") + "."}));
      const sk = r.skipped && typeof r.skipped === "object" ? r.skipped : null;
      const at = sk && typeof sk.at === "string" ? Date.parse(sk.at) : NaN, ran = typeof r.started === "string" ? Date.parse(r.started) : NaN;
      if (sk && typeof sk.reason === "string" && isFinite(at) && isFinite(ran) && at > ran)
        out.push(el("p", {class:"gone", role:"status", text: r.repo + ": last run skipped: " + sk.reason + ", " + when(sk.at) + "."}));
    }
    return out;
  }
  function renderFindings(){
    if (!lint.read && !lint.busy) readFindings();
    const open = lint.items.map(f => ({ ...f, id: f.fingerprint }));
    for (const [id, f] of [...lint.forms]) if (!f.saving && !f.reading && !open.some(x => x.id === id)) lint.forms.delete(id);
    // New this run: the lint flags it `new` (its fingerprint was not in the repo's previous run). Still open: the rest.
    // Handled: the marked ones, muted. A group with no rows is left out.
    const groups = [["New this run", open.filter(d => d.new === true)], ["Still open", open.filter(d => d.new !== true)], ["Handled", lint.marks]].filter(g => g[1].length);
    const all = groups.flatMap(g => g[1]);
    const at = settle(all.map(d => ["finding", d]));
    const head = [lint.err ? el("p", {class:"gone", role:"status", text: "Could not read " + lint.err + "."}) : null, ...runLines()];
    show([], head, all.length ? groups.flatMap(([t, rows]) => [el("h3", {class:"sch-group", text: t + " (" + rows.length + ")"}), ...rows.map(d => drawn(findingRow, d))])
      : el("div", {class:"empty"}, el("strong", {text: !lint.read ? "Reading the findings…" : "No findings"}), "What the maintenance lint's last run of each repo found shows here, with what can be done about it."));
    pickDetail(at);
  }
  function goRecord(repo, id){ state.section = "backlog"; state.sfilter = "current"; state.repo = ""; $("#repo").value = ""; openRecord(canonRepo(repo) || String(repo || ""), id); }
  // One record check's action, run in the finding's detail pane against the owner routes the record page uses: the record is
  // read for its fields and version; an edit is pinned to that version, and Unblock and Retire (whose routes take none)
  // read the record again first and refuse when its version moved.
  function findingAct(d, id, f){
    const act = FINDING_ACTS[d.check], repo = canonRepo(d.repo) || String(d.repo || "");
    const path = "/records/" + seg(repo) + "/" + seg(id);
    const box = el("div", {class:"pk", id: "fa-" + d.id + "-" + id}, el("h2", {text: act + " " + id}));
    const st = el("span", {class:"status", role:"status", text:"Reading…"});
    const say = (cls, t) => { st.className = cls; st.textContent = t; };
    box.append(st);
    (async () => {
      let rec;
      try { rec = await hub.call("GET", path); } catch (e) { say("status err", "Cannot read " + id + ": " + why(e)); return; }
      if (rec.where !== "open") { say("status", id + " is " + rec.where + (rec.removed ? " (" + rec.removed.how + ")" : "") + ": there is nothing to change here."); return; }
      const go = el("button", {class: act === "Retire" ? "danger" : "primary", type:"button", text: act === "Retire" ? "Retire " + id : "Save"});
      const touched = () => { f.edits++; };
      const same = async () => { const now = await hub.call("GET", path); if (now.version !== rec.version) throw new Error(id + " changed since it was read here (version " + rec.version + " to " + now.version + "). Close and open this again."); };
      const field = (k) => rec.fields.filter(x => x[0] === k).map(x => x[1]);
      let inputs, send;
      if (act === "Set priority") {
        const pr = el("input", {type:"text", "aria-label":"Priority", id: box.id + "-priority", oninput: touched}); pr.value = field("priority")[0] || "";
        inputs = [pr];
        send = async () => { const v = pr.value.trim(); if (!v) throw new Error("Give a priority."); if (v === (field("priority")[0] || "")) return null;
          return write(path + "/edit", { version: rec.version, changes: { priority: [v] } }); };
      } else if (act === "Edit scope") {
        const sc = el("textarea", {"aria-label":"Scope: one path per line", id: box.id + "-scope", oninput: touched}); sc.value = field("scope").join("\n");
        inputs = [sc];
        send = async () => { const v = sc.value.split("\n").map(s => s.trim()).filter(Boolean); if (!v.length) throw new Error("Give at least one path.");
          if (JSON.stringify(v) === JSON.stringify(field("scope"))) return null;
          return write(path + "/edit", { version: rec.version, changes: { scope: v } }); };
      } else if (act === "Unblock") {
        const members = rec.blockers.map(b => b.value);
        if (!members.length) { say("status", id + " is not blocked."); return; }
        const on = el("select", {"aria-label":"Blocker to clear", id: box.id + "-on", onchange: touched}, ...members.map(m => el("option", {value: m, text: m})));
        const named = d.target.trim().split(/\s+/)[1];                 // a dead-blocker finding names the member: "<id> <member>"
        if (members.includes(named)) on.value = named;
        const reason = el("input", {type:"text", placeholder:"Why it is clear", "aria-label":"Why it is clear", id: box.id + "-reason", oninput: touched});
        inputs = [members.length > 1 ? on : null, reason];
        send = async () => { await same(); return write(path + "/unblock", { ...(members.length > 1 ? { on: on.value } : {}), ...(reason.value.trim() ? { reason: reason.value.trim() } : {}) }); };
      } else {
        const why_ = el("input", {type:"text", placeholder:"Why retire it", "aria-label":"Why retire it", id: box.id + "-why", oninput: () => { touched(); check(); }});
        const typed = el("input", {type:"text", placeholder:"Type " + id + " to confirm", "aria-label":"Type the id to confirm", id: box.id + "-confirm", oninput: () => { touched(); check(); }});
        const check = () => { go.disabled = !(why_.value.trim() && typed.value.trim() === id); };
        go.disabled = true; inputs = [why_, typed];
        send = async () => { await same(); return write(path + "/delete", { why: why_.value.trim(), confirm: typed.value.trim() }); };
      }
      go.addEventListener("click", async () => {
        if (go.disabled) return;
        go.disabled = true; say("status", "Saving…");
        let out;
        try { out = await send(); } catch (e) { say("status err", "Not done: " + why(e)); go.disabled = false; return; }
        if (out === null) { say("status", "Nothing changed."); go.disabled = false; return; }
        say("status", act + " done on " + id + ".");
        lint.said.set(d.id, { text: act + " done on " + id + "." });
        try { await readFindings(); } catch (e) {}
        lintRedraw();
      });
      st.textContent = "";
      box.append(...inputs.filter(Boolean), el("div", {class:"act"}, go, st));
    })();
    return box;
  }
  function findingCard(d){
    const told = lint.said.get(d.id);
    const say = told ? el("p", {class:"status", role:"status", id: "f-" + d.id + "-status", text: told.text}) : null;
    const facts = [el("div", {class:"meta"}, ...findingChips(d), el("span", {class:"id", text: String(d.id)}), d.status == null && d.age != null ? el("span", {text: ageText(d.age)}) : null),
      el("h2", {text: d.target || "(no target)"}), el("p", {class:"ctx", text: String(d.text || "")}), d.fix ? el("p", {class:"ctx", text: "Fix: " + d.fix}) : null];
    if (d.status != null)
      return el("article", {class:"q", id: "finding-" + d.id}, ...facts, d.note ? el("p", {class:"ctx", text: "Note: " + d.note}) : null,
        el("p", {class:"status", text: (MARKED[d.status] || String(d.status)) + (d.marked_at ? " " + when(d.marked_at) : "") + (d.via ? " via " + d.via : "") + "."}), say);
    const shape = JSON.stringify([d.repo, d.check, d.target, d.text, d.fix, d.age, d.new]);
    const old = lint.forms.get(d.id);
    if (old && (old.edits || old.saving || (old.shape === shape && old.ready === ready))) { if (!old.saving) old.btns.forEach(b => { b.disabled = !ready; }); return old.node; }
    const f = { shape, ready, edits: 0, saving: false }; lint.forms.set(d.id, f);
    const st = el("span", {class:"status", role:"status", id: "f-" + d.id + "-status", text: told ? told.text : ""});
    const dismiss = el("button", {class:"link", type:"button", text:"Dismiss", disabled: !ready});
    f.btns = [dismiss];
    const busy = on => { f.saving = on; f.btns.forEach(b => { b.disabled = on || !ready; }); };
    const tell = (cls, t) => { st.className = cls; st.textContent = t; };
    dismiss.addEventListener("click", async () => {
      if (!ready || f.saving) return;
      busy(true); tell("status", "Dismissing…");
      await markIt("dismissed", "Dismissed.", e => "Not dismissed: " + why(e) + ".");
    });
    async function markIt(status, ok, bad){
      try { await hub.post("/finding_marks", { fingerprint: d.id, status }); }
      catch (e) { busy(false); tell("status err", bad(e)); return; }
      busy(false); tell("status", ok);
      lint.said.set(d.id, { text: ok });
      f.reading = true;
      try { await readFindings(); } finally { f.reading = false; }
      // The form goes once the list read shows the finding marked (a read that failed keeps it).
      if (lint.forms.get(d.id) !== f || lint.items.some(x => x.fingerprint === d.id)) return lintRedraw();
      lint.forms.delete(d.id);
      lintRedraw();
    }
    // The record check's action runs here, in a panel under its button; "Open the record" is the way to its page.
    const panels = el("div", {class:"pmf"});
    const recs = findingRecords(d).map(id => {
      const b = el("button", {class:"link", type:"button", text: FINDING_ACTS[d.check] + " " + id, "aria-label": FINDING_ACTS[d.check] + " " + id});
      let panel = null;
      b.addEventListener("click", () => {
        f.edits++;                                  // an open panel keeps this card through a redraw
        if (panel) { panel.hidden = !panel.hidden; return; }
        panel = findingAct(d, id, f); panels.append(panel);
      });
      return [b, el("button", {class:"link", type:"button", text:"Open " + id, "aria-label":"Open the record " + id, onclick: () => goRecord(d.repo, id)})];
    }).flat();
    f.st = st;
    f.node = el("article", {class:"q", id: "finding-" + d.id}, ...facts, recs.length ? el("div", {class:"act"}, ...recs) : null, recs.length ? panels : null,
      el("div", {class:"act"}, dismiss, st));
    return f.node;
  }

