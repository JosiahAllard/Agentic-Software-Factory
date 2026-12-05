  // ---- List and detail. A question, a to-do or an approval is one short row in the list; the card the row opens (the
  // same card, with the same ids and the same requests) is in the detail pane. state.sel is the one open: null until
  // the owner picks, then {kind, id}; false once the owner closed the detail. With nothing picked the first row opens
  // on a wide screen, and on a phone none does (the detail would take the list's place).
  const phone = () => typeof matchMedia === "function" && !!matchMedia("(max-width: 760px)").matches;
  function pickRow(kind, id){
    state.sel = { kind, id }; render();
    const c = $("#pane-detail article"); if (c) { c.tabIndex = -1; c.focus(); }
  }
  function closeDetail(id){
    state.sel = false; render();
    const r = document.getElementById("row-" + id); if (r) r.focus();
  }
  // The row itself opens its card: a click anywhere on it (but on a link or a control inside it), or Enter or Space
  // with the focus on it. It is in the Tab order and named after its item (its id and its title for a screen reader).
  const ROW_CONTROL = "a, button, input, select, textarea, label, summary";
  function rowCard(kind, d, chips, since, label){
    const on = !!state.sel && state.sel.kind === kind && state.sel.id === d.id, open = () => pickRow(kind, d.id);
    const title = d.title ? String(d.title) : "(untitled)";
    const row = el("article", {class: "q row" + (d.urgent || (kind === "approval" && d.status === "pending") ? " urgent" : ""), id: "row-" + d.id, tabindex: "0", role: "button",
        "aria-label": (label || d.id) + ": " + title, "aria-current": on ? "true" : null},
      el("div", {class:"meta"}, ...chips, el("span", {class:"id", text: String(label || d.id)}), since ? el("span", {text: since}) : null),
      el("h2", {text: title}));
    row.addEventListener("click", e => { const c = e.target && e.target.closest ? e.target.closest(ROW_CONTROL) : null; if (c && c !== row && row.contains(c)) return; open(); });
    row.addEventListener("keydown", e => { if ((e.key === "Enter" || e.key === " ") && e.target === row) { e.preventDefault(); open(); } });
    return row;
  }
  const approvalRow = d => rowCard("approval", d, [el("span", {class:"chip need", text: d.kind === "op" ? "Run approval" : "Approval"}), d.status !== "pending" ? el("span", {class:"chip " + (d.status === "denied" || d.status === "expired" ? "" : "ok"), text: APPROVAL_SAID[d.status] || String(d.status)}) : null],
    d.status !== "pending" && d.decided_at ? "decided " + when(d.decided_at) : d.created_at ? "asked " + when(d.created_at) : "");
  const questionRow = d => rowCard("q", d, [d.urgent ? el("span", {class:"chip urgent st-urgent", text:"Urgent"}) : null, d.repo ? el("span", {class:"chip", text: String(d.repo)}) : null,
    d.status !== "open" ? el("span", {class:"chip " + (d.status === "logged" || d.status === "done" ? "ok" : ""), text: d.status === "answered" ? "Submitted" : String(d.status)}) : null], d.asked_at ? "asked " + when(d.asked_at) : "");
  const todoRow = t => rowCard("todo", t, [t.urgent ? el("span", {class:"chip urgent st-urgent", text:"Urgent"}) : null, t.repo ? el("span", {class:"chip", text: String(t.repo)}) : null,
    t.status === "done" ? el("span", {class:"chip ok st-done", text:"Done"}) : null, t.from === "you" && state.todoEdit.has(t.id) ? el("span", {class:"chip need", text:"Editing"}) : null], t.added_at ? "added " + when(t.added_at) : "");
  // Settles what is open among the rows the view offers ([kind, item] pairs, in list order), before the rows are drawn
  // so the open one is marked; pickDetail then puts its card in the detail pane under a button that closes it.
  // With nothing picked (a section just shown), a to-do the owner is editing opens before the first row, so the edit
  // itself is in sight and not only its row's Editing chip.
  const editingRow = ([k, d]) => {
    const ed = k === "todo" && d.from === "you" ? state.todoEdit.get(d.id) : k === "skill" ? state.skEdit.get(d.id) : null;
    return !!ed && !ed.gone;
  };
  function settle(offered){
    const s = state.sel;
    let at = s ? offered.find(([k, d]) => k === s.kind && d.id === s.id) : null;
    if (!at && s !== false) at = offered.find(editingRow) || null;
    if (!at && s !== false && !phone()) at = offered[0] || null;
    state.sel = at ? { kind: at[0], id: at[1].id } : s === false ? false : null;
    return at;
  }
  // The detail pane holds one view, built once: what it shows is brought into it in place, so the pane keeps its scroll
  // and the close button its focus across redraws. `notes` go above the card.
  let openId = null;
  const dclose = el("button", {class:"link", type:"button", id:"detail-close", text:"Back to the list", onclick: () => closeDetail(openId)});
  const dview = el("div", {class:"dview"}), dlinks = el("div", {class:"links"}, dclose);
  function pickDetail(at, notes){
    if (!at) return;
    const [kind, d, extra] = at;
    openId = d.id;
    const make = { approval: approvalCard, todo: todoCard, schedule: scheduleCard, finding: findingCard, item: b => itemCard(b, false), parked: b => itemCard(b, true), done: doneCard, doc: docCard, usage: usageCard, agent: agentCard, skill: skillCard }[kind] || card;
    const c = drawn(make, d, extra);
    c.tabIndex = -1;
    place(dview, [dlinks, ...(notes || []), c]);
    detailKids = [dview];
  }

  // ---- Automatic tasks: when each of the kit's automatic tasks runs for a repo (docs/action-hub.md, api.py "Schedules").
  // The schedules are not in the snapshot: GET /schedules reads them, with when the tick that starts them was last seen,
  // each time the section is shown and after each save. POST /schedules, the owner's route, sets one; the server checks
  // it (a repo needs exactly one checkout in the machine config's launcher.repos), its refusal is shown in its own
  // words, and what it takes it answers with the first run, worked out on the server.
  const TASKS = [["maint-lint", "Maintenance lint"], ["worktree-sweep", "Worktree sweep"], ["agent-temp-sweep", "Agent temp sweep"]];
  const WEEK = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];
  const taskName = t => (TASKS.find(x => x[0] === t) || [t, String(t)])[1];
  // forms: the open form of each schedule by id ({node, save, st, version, dirty, ready, saving, until, edits}), kept
  // across redraws once the owner touched it. said: what the last save of a schedule answered, by id, as {text, version}:
  // shown only on a form drawn at that version, so a form drawn later from a newer one does not show an old answer.
  // Every step after an await (a save's post, the read after it, the read after a refusal) changes a form, drops it or
  // moves the selection only when nothing changed meanwhile: the form is still the one drawn, its edits count is the
  // one read before the await, no save of it is in flight, and the owner is still on it.
  // reading: the read in flight. A read asked for meanwhile is not dropped: it makes that read go round once more, and
  // the caller waits for the round, so what it then sees was read after it asked (a save's own row and first run).
  // carry: what the owner picked on a new form that was refused because the schedule exists, by that schedule's id; its
  // form is drawn with it, unsaved, so one Save sets it.
  // The promise a caller waits on is the read alone: the redraw after it is its own step, so a redraw that throws
  // never turns a save that succeeded into one said to have failed.
  const sched = { items: [], tick: null, err: "", read: false, busy: false, again: false, reading: null, forms: new Map(), said: new Map(), carry: new Map() };
  function readSchedules(){
    if (sched.reading) { sched.again = true; return sched.reading; }
    sched.busy = true;
    sched.reading = (async () => {
      try {
        do {
          sched.again = false;
          try {
            const j = await hub.call("GET", "/schedules");
            sched.items = Array.isArray(j.items) ? j.items.filter(x => x && typeof x === "object" && x.id != null) : [];
            sched.tick = j.tick && typeof j.tick === "object" ? j.tick : null; sched.err = "";
          } catch (e) { sched.err = (e && e.message) || "no reason given"; }
        } while (sched.again);
      } finally { sched.busy = false; sched.read = true; sched.reading = null; }
    })();
    const read = sched.reading;
    read.then(schedRedraw);
    return read;
  }
  function schedRedraw(){
    try { if (state.section === "autotasks") render(); }
    catch (e) { loadSay("This page could not show the schedules it read (" + ((e && e.message) || "no reason given") + "). Open the section again to redraw it."); }
  }
  const tickMinutes = () => sched.tick && Number(sched.tick.every_s) > 0 ? Math.round(Number(sched.tick.every_s) / 60) : 15;
  // first_run is the hub machine's local time with no zone (api.py _first_run), so it is shown as it is, and said so;
  // the task starts at the first tick at or after it.
  const firstRunText = fr => "Saved. First run: the first tick at or after " + when(fr) + " (the hub machine's time), up to about " +
    tickMinutes() + " min later.";
  function tickText(t){
    if (!t) return "";
    const every = Number(t.every_s) > 0 ? " every " + Math.round(Number(t.every_s) / 60) + " min" : "";
    if (t.running) return "The tick that starts these tasks was last seen " + when(t.last) + "; it runs" + every + ".";
    return "Tick not running / not registered: " + (t.last ? "it was last seen " + when(t.last) : "it has never been seen on this machine") +
      ". No automatic task starts until it runs again: the machine-setup extra kit-automatic-tasks runs it" + every + ".";
  }
  const cadenceText = s => s.cadence === "off" ? "Off" : s.cadence === "weekly" ? (Array.isArray(s.days) ? s.days.join(", ") : "Weekly") + " at " + s.at : s.cadence === "daily" ? "Daily at " + s.at : String(s.cadence || "?");
  // The two sweeps the PC sets (machine setup registers them as Windows tasks): shown read-only, with a lock.
  const PC_TASKS = ["worktree-sweep", "agent-temp-sweep"];
  const lockIcon = () => el("span", {class: "lock", title: "Set on the PC", "aria-label": "Set on the PC", role: "img", text: "🔒"});
  // last_run, last_outcome and next_due are the server's (api.py schedules_list); next_due is the hub machine's local time.
  const lastRunText = s => s.last_run ? when(s.last_run) : s.last_outcome === "failed" ? "failed, the tick could not start it" : s.last_outcome === "skipped" ? "skipped, the tick passed it over" : "never";
  const nextDueText = s => s.cadence === "off" ? "not scheduled (off)" : s.next_due ? when(s.next_due) + " (the hub machine's time)" : "not known";
  // One short line per schedule (next run in the owner's local time, then the last result); the schedule as the server
  // holds it, raw, is under a Details fold.
  const scheduleRow = s => {
    const pc = PC_TASKS.includes(s.task);
    const next = s.cadence === "off" ? "off" : s.next_due ? when(s.next_due) : "not known";
    const row = rowCard("schedule", { ...s, title: taskName(s.task) + " for " + String(s.repo || "?") },
      [pc ? lockIcon() : null, el("span", {class: "chip" + (s.cadence === "off" ? "" : " ok"), text: cadenceText(s)}),
       s.last_outcome === "failed" ? el("span", {class: "chip need st-failed", text: "failed"}) : null], s.set_at ? "set " + when(s.set_at) : "");
    row.append(el("p", {class: "sch-line sch-sum", text: "Next: " + next + " · Last: " + lastRunText(s)}),
      el("details", {class: "sch-raw"}, el("summary", {text: "Details"}), el("pre", {class: "diff", text: JSON.stringify(s, null, 2)})));
    return row;
  };
  // A sweep the hub holds no schedule for: a plain row, no times (the hub cannot know the PC's).
  const pcStaticRow = t => el("article", {class: "q row pc", id: "row-pc-" + t},
    el("div", {class: "meta"}, lockIcon(), el("span", {class: "chip", text: "Set on the PC"})),
    el("h2", {text: taskName(t)}),
    el("p", {class: "sch-line", text: "Registered with Windows by machine setup. The hub holds no schedule for it, so it shows no times."}));
  function renderAutotasks(){
    if (!sched.read && !sched.busy) readSchedules();
    const t = sched.tick;
    const head = [
      sched.err ? el("p", {class:"gone", role:"status", text: "The schedules could not be read: " + sched.err}) : null,
      el("p", {class: t && !t.running ? "gone" : "status", role:"status", id:"tick-line", text: tickText(t)}),
      el("div", {class:"act"}, el("button", {class:"primary", type:"button", id:"sched-new", text:"New schedule", disabled: !ready, onclick: () => pickRow("schedule", "new")}))];
    const mine = sched.items.filter(s => !PC_TASKS.includes(s.task)), pc = sched.items.filter(s => PC_TASKS.includes(s.task));
    const offered = [...mine, ...pc].map(s => ["schedule", s]);
    if (state.sel && state.sel.kind === "schedule" && state.sel.id === "new") offered.push(["schedule", { id: "new" }]);
    const at = settle(offered);
    show([], head, el("h3", {class: "sch-group", text: "Schedules"}), mine.length ? mine.map(s => drawn(scheduleRow, s))
      : el("div", {class:"empty"}, el("strong", {text: !sched.read ? "Reading the schedules…" : "No automatic tasks scheduled"}), "Each schedule runs one of the kit's tasks for one repo, daily or on the days you pick."),
      sched.read ? [el("h3", {class: "sch-group", text: "Set on the PC"}), ...pc.map(s => drawn(scheduleRow, s)),
        ...PC_TASKS.filter(t => !pc.some(s => s.task === t)).map(pcStaticRow)] : null);
    pickDetail(at);
  }
  // Last run and next due, from the schedule as the server holds it (not the form's unsaved edits).
  function schedFacts(d){
    const last = el("p", {class: "sch-line", id: "s-" + d.id + "-last"}), next = el("p", {class: "sch-line", id: "s-" + d.id + "-next"});
    const paint = s => { last.textContent = "Last run: " + lastRunText(s); next.textContent = "Next due: " + nextDueText(s); };
    paint(d);
    return { nodes: [last, next], paint };
  }
  // A schedule the PC sets: read-only, nothing to save.
  function pcScheduleCard(d){
    const facts = schedFacts(d);
    return el("article", {class: "q sched pc", id: "sched-" + d.id},
      el("div", {class: "meta"}, lockIcon(), el("span", {class: "id", text: String(d.id)}), d.set_at ? el("span", {text: "set " + when(d.set_at) + (d.via ? " via " + d.via : "")}) : null),
      el("h2", {text: taskName(d.task) + " for " + String(d.repo || "?")}),
      el("p", {class: "sch-line", text: "Set on the PC: machine setup registers this task with Windows, so it is shown here and cannot be changed here."}),
      el("p", {class: "sch-line", text: "Schedule: " + cadenceText(d)}), ...facts.nodes);
  }
  // A schedule's form. Task and repo name the schedule, so they are picked only for a new one.
  function scheduleCard(d){
    // A form drawn before the snapshot came (GET /schedules can answer first) has no repos and a disabled Save, so it is
    // drawn again once the page is ready, unless the owner already touched it; a kept form's Save follows `ready`.
    // until: the version a save of this form wrote. The form is kept until the list read holds that version, so a
    // redraw before the read after the save lands shows what was saved, not the row as it stood before.
    const isNew = d.id === "new";
    if (!isNew && PC_TASKS.includes(d.task)) return pcScheduleCard(d);
    const told = sched.said.get(d.id);
    if (told && told.version != null && d.version != null && Number(d.version) !== told.version) sched.said.delete(d.id);
    let old = sched.forms.get(d.id);
    if (old && old.until != null && !old.saving && Number(d.version) >= old.until) { sched.forms.delete(d.id); old = null; }
    if (old && (old.dirty || (old.version === d.version && old.ready === ready))) {
      if (!old.saving) old.save.disabled = !ready;
      if (old.paint && !isNew) old.paint(d);
      return old.node;
    }
    // what the owner picked on a new form refused because this schedule exists: drawn here, unsaved, at this version
    const carried = sched.carry.get(d.id); sched.carry.delete(d.id);
    const v0 = carried || d;
    const f = { version: d.version, dirty: !!carried, ready, saving: false, until: null, edits: 0 }; sched.forms.set(d.id, f);
    const touch = () => { f.dirty = true; f.until = null; f.edits++; };
    // nothing changed on this form since `edits` was read: still the form drawn, not touched, no save of it in flight
    const still = edits => sched.forms.get(d.id) === f && f.edits === edits && !f.saving;
    // the owner is still on this form: the section shown and this schedule picked
    const onIt = () => state.section === "autotasks" && !!state.sel && state.sel.kind === "schedule" && String(state.sel.id) === String(d.id);
    const pick = (label, opts, v) => { const s = el("select", {"aria-label": label, id: "s-" + d.id + "-" + label.toLowerCase().replace(/ /g, "-"), onchange: touch}, opts.map(([val, txt]) => el("option", {value: val, text: txt}))); s.value = v; return s; };
    const repos = knownRepos();
    // A new schedule is for a task the owner sets; the two sweeps are set on the PC and are not offered here.
    const task = isNew ? pick("Task", TASKS.filter(([t]) => !PC_TASKS.includes(t)), "maint-lint") : null, repo = isNew ? pick("Repo", repos.map(r => [r, r]), repos[0] || "") : null;
    // How often: a segmented control (radio buttons), `cadence` is what it holds. Days: one chip per day, aria-pressed.
    let cadence = ["off", "daily", "weekly"].includes(v0.cadence) ? v0.cadence : "daily";
    const segs = [["off", "Off"], ["daily", "Daily"], ["weekly", "Weekly"]].map(([v, t]) => [v, el("button", {type:"button", role:"radio", id: "s-" + d.id + "-how-often-" + v, text: t, onclick: () => setCadence(v, true)})]);
    const cad = el("div", {class:"segc", role:"radiogroup", "aria-label":"How often", id: "s-" + d.id + "-how-often"}, segs.map(([, b]) => b));
    const at = el("input", {type:"time", id: "s-" + d.id + "-at", "aria-label":"At", oninput: touch, onchange: touch}); at.value = v0.at || "03:00";
    const chips = WEEK.map(w => { const b = el("button", {type:"button", class:"daychip", id: "s-" + d.id + "-" + w, "aria-pressed": Array.isArray(v0.days) && v0.days.includes(w) ? "true" : "false", text: w}); b.addEventListener("click", () => { b.setAttribute("aria-pressed", b.getAttribute("aria-pressed") === "true" ? "false" : "true"); touch(); }); return [w, b]; });
    const pickedDays = () => chips.filter(([, b]) => b.getAttribute("aria-pressed") === "true").map(([w]) => w);
    const days = el("fieldset", {class:"days", hidden: cadence !== "weekly"}, el("legend", {text:"Days"}), chips.map(([, b]) => b));
    function setCadence(v, user){
      cadence = v; days.hidden = v !== "weekly";
      segs.forEach(([x, b]) => b.setAttribute("aria-checked", x === v ? "true" : "false"));
      if (user) touch();
    }
    setCadence(cadence, false);
    const st = el("span", {class:"status", role:"status", id: "s-" + d.id + "-status", text: (sched.said.get(d.id) || {}).text || ""}); f.st = st;
    const save = el("button", {class:"primary", type:"button", text:"Save", disabled: !ready}); f.save = save;
    save.addEventListener("click", async () => {
      if (!ready || f.saving) return;
      const body = { task: isNew ? task.value : d.task, repo: isNew ? repo.value : d.repo, cadence, at: at.value };
      if (cadence === "weekly") body.days = pickedDays();
      f.dirty = true; f.saving = true; save.disabled = true; st.className = "status"; st.textContent = "Saving…";
      const sent = f.edits;
      let r;
      try { r = await hub.post("/schedules", { ...body, ...(isNew ? {} : pinAt(f.version)) }); }
      catch (err) { f.saving = false; save.disabled = !ready; await refused(err, body); return; }
      // Saved. Only the post decides that: the read and the redraw after it never turn it into "Not saved".
      const id = r && r.id != null ? String(r.id) : d.id, v = r && Number(r.version) > 0 ? Number(r.version) : null;
      const said = r && r.first_run ? firstRunText(r.first_run) : "Saved. It is off, so it does not run.";
      sched.said.delete(d.id); sched.said.set(id, { text: said, version: v });
      st.className = "status"; st.textContent = said;
      f.saving = false; save.disabled = !ready;
      // The server is at v now, so the next Save is pinned to it; the form is let go once the list holds v only when
      // what it shows is what was saved: an edit made while the post was out keeps it.
      if (v != null) { f.version = v; if (f.edits === sent) f.until = v; }
      await readSchedules();
      const now = sched.items.find(x => String(x.id) === id);
      if (now && (v == null || Number(now.version) >= v) && still(sent) && (v == null || f.until === v)) {
        const mine = onIt();
        sched.forms.delete(d.id); if (id !== d.id) sched.forms.delete(id);
        if (mine) state.sel = { kind: "schedule", id };
        schedRedraw();
      }
    });
    // A refused save keeps what was picked. A conflict reads the list again, so the next Save is made on what the
    // server holds now; for a new form it means the task and repo already have a schedule (the refusal names its id),
    // and that one is opened with what was picked on it, unsaved, unless the owner has unsaved changes there already.
    // The form is not let go by a later read either: until is what a save that wrote answered, and this one did not.
    // An existing schedule changed by another writer: the next Save is pinned to the server's version only with what
    // that version holds on the line, so the Save that then writes over it is one made knowing what it replaces.
    async function refused(err, body){
      f.until = null;
      st.className = "status err"; st.textContent = "Not saved: " + why(err) + ". What you picked is kept.";
      if (err.status !== 409) return;
      await readSchedules();
      if (!isNew) {
        const cur = sched.items.find(x => String(x.id) === String(d.id));
        if (cur && cur.version !== f.version) {
          st.textContent = "Not saved: " + why(err) + ". It was changed meanwhile: it is now " + cadenceText(cur) +
            (cur.set_at ? ", set " + when(cur.set_at) + (cur.via ? " via " + cur.via : "") : "") +
            ". What you picked is kept; Save sets it over that.";
          f.version = cur.version;
        }
        return;
      }
      // A new form the owner changed the task or repo of meanwhile, or that is gone or saving again: the refusal no
      // longer says anything about it, so it is left as it is.
      if (sched.forms.get(d.id) !== f || f.saving || task.value !== body.task || repo.value !== body.repo) return;
      const named = err.id || "", lower = s => String(s == null ? "" : s).toLowerCase();
      const cur = (named && sched.items.find(x => String(x.id) === named))
        || sched.items.find(x => x.task === body.task && lower(x.repo) === lower(body.repo));
      if (!cur) {
        st.textContent = "Not saved: " + taskName(body.task) + " already has a schedule for " + body.repo + (named ? " (" + named + ")" : "") +
          ", but the list read now does not show it. What you picked is kept; open the section again to see it.";
        return;
      }
      const cid = String(cur.id), have = sched.forms.get(cid), keep = !!(have && (have.dirty || have.saving));
      // the owner moved on meanwhile (another schedule, another section): nothing is opened under them, the form stays
      if (!onIt()) {
        st.textContent = "Not saved: " + taskName(body.task) + " already has a schedule for " + String(cur.repo || body.repo) + " (" + cid +
          "): open it to change it. What you picked is kept.";
        return;
      }
      const line = keep ? "This task and repo already has a schedule: it is open here, with the changes you had not saved on it. Save sets them."
        : "This task and repo already has a schedule: it is open here, with what you picked, not saved yet. Save sets it.";
      // carried from the controls as they are now, so an edit made while the list was read goes with it
      const picked = { cadence, at: at.value, days: cadence === "weekly" ? pickedDays() : [] };
      if (keep) { have.st.className = "status"; have.st.textContent = line; }
      else { sched.forms.delete(cid); sched.carry.set(cid, picked); }
      sched.said.set(cid, { text: line, version: Number(cur.version) > 0 ? Number(cur.version) : null });
      sched.forms.delete(d.id);
      state.sel = { kind: "schedule", id: cid };
      schedRedraw();
    }
    const fld = (label, c) => el("label", {class:"fld", for: c.id}, label, c);
    const facts = isNew ? null : schedFacts(d);
    if (facts) f.paint = facts.paint;
    f.node = el("article", {class:"q sched", id: "sched-" + d.id},
      el("div", {class:"meta"}, el("span", {class:"id", text: isNew ? "New schedule" : String(d.id)}), d.set_at ? el("span", {text: "set " + when(d.set_at) + (d.via ? " via " + d.via : "")}) : null),
      el("h2", {text: isNew ? "A new automatic task" : taskName(d.task) + " for " + String(d.repo || "?")}),
      isNew ? fld("Task", task) : null, isNew ? fld("Repo", repo) : null,
      el("div", {class:"fld"}, el("span", {text:"How often"}), cad), days, fld("At (24-hour)", at),
      ...(facts ? facts.nodes : []),
      el("div", {class:"act"}, save, st));
    return f.node;
  }

