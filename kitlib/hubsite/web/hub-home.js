  const sleep = ms => new Promise(done => setTimeout(done, ms));
  // ---- Home: "Today <date>", the machine strip, then what waits on the owner in three groups. The first row is open in
  // the detail pane (a wide screen; none on a phone), as in the other views. Decisions are the open questions, Approvals
  // the pending ones, and Hand steps the open to-dos.
  function homeGroups(){
    const key = n => n.at ? String(n.at) : "￿";
    const sorted = list => list.sort((a, b) => (b.urgent ? 1 : 0) - (a.urgent ? 1 : 0) || key(a).localeCompare(key(b))).map(n => n.pair);
    return [
      ["Decisions", sorted(state.docs.filter(d => d.status === "open").map(d => ({ at: d.asked_at, urgent: !!d.urgent, pair: ["q", d] })))],
      ["Approvals", sorted(state.approvals.map(d => ({ at: d.created_at, urgent: true, pair: ["approval", d] })))],
      ["Hand steps", sorted(state.todos.filter(t => t.status !== "done").map(t => ({ at: t.added_at, urgent: !!t.urgent, pair: ["todo", t] })))]
    ].filter(g => g[1].length);
  }
  const HOME_ROW = { q: questionRow, approval: approvalRow, todo: todoRow };
  // The machine lock, read from the owner routes GET /lock/view and GET /lock/wait (the lock's own two reads).
  // One watcher serves Home's machine line, the Schedule view and the Schedule count: it runs from the page's
  // start, stops while the tab is hidden and reads again when it is shown. A failed read keeps the last good view and
  // says so; with none, it says why. writer and writes are what the route said of this login (the Schedule's gates).
  const mach = { view: null, rev: null, err: "", on: false, writer: null, writes: { lock: false, strong: false, why: "" } };
  function takeMachine(j){
    if (!j || typeof j !== "object" || !j.view || typeof j.view !== "object") throw new Error("the hub server sent no lock view");
    mach.view = j.view; mach.rev = j.lock_revision; mach.err = ""; mach.writer = j.writer || null;
    mach.writes = j.writes && typeof j.writes === "object" ? j.writes : { lock: false, strong: false, why: "" };
  }
  const lockCall = (path, ms) => hub.call("GET", "/lock/" + path, null, ms);
  // Callers waiting for the tab to be shown again; one listener frees them all.
  const showing = [];
  document.addEventListener("visibilitychange", () => { if (!document.hidden) for (const f of showing.splice(0)) f(); });
  const shown = () => new Promise(done => showing.push(done));
  // What a lock change redraws: Home and the Schedule view draw from it; any other view only has its count moved.
  function lockMoved(){ if (state.section === "home" || state.section === "schedule") render(); else schCounts(); }
  // A wait that timed out with nothing changed redraws nothing: a redraw rebuilds the cards, and the focus would
  // have to be found again every 30 s.
  async function machineWatch(){
    if (mach.on) return;
    mach.on = true;
    try {
      let again = true, fails = 0;
      for (;;) {
        if (document.hidden) { await shown(); again = true; }
        const before = machineText();
        try {
          const j = await (again ? lockCall("view") : lockCall("wait?since=" + encodeURIComponent(String(mach.rev)) + "&timeout=30", 90000));
          takeMachine(j);
          again = false; fails = 0;
          if (j.changed === true || machineText() !== before) lockMoved();
        } catch (e) {
          fails++; again = true;
          mach.err = e && e.unpaired ? "this browser is not paired with the hub" : (e && e.message) || "no reason given";
          if (machineText() !== before) lockMoved();
          await sleep(hubRetryMs(fails, e && e.retryAfter, e && e.unpaired));
        }
      }
    } finally { mach.on = false; }
  }
  function machineText(){
    const v = mach.view, bad = mach.err ? "The machine lock could not be read (" + mach.err + ")." : "";
    if (!v) return bad || "Reading the machine lock…";
    const head = v.cores && v.cores.head ? String(v.cores.head) : "";
    const run = (Array.isArray(v.strip) ? v.strip : []).map(it => String(it && it.text || "")).filter(Boolean);
    const warn = Array.isArray(v.warnings) ? v.warnings.length : 0;
    return ["Machine", head, run.length ? "running: " + run.slice(0, 3).join("; ") + (run.length > 3 ? "; and " + (run.length - 3) + " more" : "") : "nothing running",
      warn ? warn + (warn === 1 ? " warning" : " warnings") : ""].filter(Boolean).join(" · ") + "." + (bad ? " Out of date: " + bad : "");
  }
  // The machine strip: the Schedule view's slot boxes and the summary line, all one link to the Schedule view.
  function machineLine(){
    const v = mach.view, bad = mach.err ? "The machine lock could not be read (" + mach.err + ")." : "";
    const cores = (v && v.cores) || {};
    const link = el("a", {href:"#schedule", onclick: e => { if (e && e.preventDefault) e.preventDefault(); pickSection("schedule"); }},
      v ? [schBoxes(cores.cpu, "home-cpu"), schBoxes(cores.gpu, "home-gpu")] : null, el("span", {text: machineText()}));
    return el("div", {class: !v ? (bad ? "gone" : "status") : bad ? "gone" : "status machine", id:"machine", role:"status"}, link);
  }
  function renderHome(){
    const groups = ready ? homeGroups() : [];
    const at = settle(groups.flatMap(g => g[1]));
    show([], el("h1", {id:"home-title", class:"home-title", text: "Today " + schDay(schNow())}), machineLine(),
      groups.length ? groups.flatMap(([title, rows]) => [el("h3", {class:"sch-group", text: title + " (" + rows.length + ")"}), ...rows.map(r => drawn(HOME_ROW[r[0]], r[1]))])
        : el("div", {class:"empty"}, el("strong", {text: ready ? "Nothing waits on you" : NOT_READY}), ready ? "Open questions, approvals, hand steps and the agents' recent replies appear here." : NOT_READY_WHY));
    pickDetail(at);
  }

