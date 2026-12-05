  // The sidebar and the phone's tab bar pick a section the same way.
  function pickSection(s){
    state.sel = null;
    state.section = s === "questions" && (state.section === "questions" || state.section === "inbox") ? state.section : s === "questions" ? state.inboxtab : s;
    try { localStorage.setItem("oq.section", state.section); } catch(e){}
    render();
    const r = state.sel && document.getElementById("row-" + state.sel.id); if (r && r.scrollIntoView) r.scrollIntoView({block: "nearest"});
  }
  $("#sections").addEventListener("click", e => { const b = e.target.closest(".sec"); if (b && b.dataset.s) pickSection(b.dataset.s); });
  $("#tabbar").addEventListener("click", e => { const b = e.target.closest(".tb"); if (b && b.dataset.s) pickSection(b.dataset.s); });
  // J and K move the focus to the next and the previous card of the list. Never while the owner types in a
  // field, with a modifier held, or while the reader is open.
  const FIELD = "input, textarea, select, [contenteditable]:not([contenteditable=false])";
  const inField = n => !!n && typeof n.closest === "function" && (!!n.closest(FIELD) || n.isContentEditable === true);
  document.addEventListener("keydown", e => {
    const k = e.key === "j" || e.key === "J" ? 1 : e.key === "k" || e.key === "K" ? -1 : 0;
    if (!k || e.ctrlKey || e.metaKey || e.altKey || e.defaultPrevented || !$("#reader").hidden) return;
    if (inField(e.target) || inField(document.activeElement)) return;
    const cards = [...document.querySelectorAll("#list article")].filter(c => !c.parentNode.closest("#list article"));
    if (!cards.length) return;
    const at = cards.findIndex(c => c === document.activeElement || c.contains(document.activeElement));
    const n = cards[at < 0 ? 0 : Math.max(0, Math.min(cards.length - 1, at + k))];
    e.preventDefault();
    if (n.getAttribute("tabindex") == null) n.tabIndex = -1;    // a row already in the Tab order stays in it
    n.focus();
    if (n.scrollIntoView) n.scrollIntoView({block: "nearest"});
  });
  // The number keys and Enter act on the open question in the detail pane (its card gave its fieldset pick and send).
  // 1 to 9 pick the option of that number (the one after the last is Something else); Enter sends the answer when the
  // Send button is enabled. Never while the owner types in a text field, a select or a note, with a modifier held, on a
  // button or link (Enter there is theirs), or while the reader is open. A radio (where a click leaves the focus) is
  // not a field for these keys.
  document.addEventListener("keydown", e => {
    const n = /^[1-9]$/.test(e.key) ? +e.key : 0, enter = e.key === "Enter";
    if ((!n && !enter) || e.ctrlKey || e.metaKey || e.altKey || e.defaultPrevented || !$("#reader").hidden) return;
    const fs = $("#pane-detail fieldset");
    if (!fs || !fs.pick) return;
    const radio = t => !!t && typeof t.getAttribute === "function" && t.tagName === "INPUT" && t.getAttribute("type") === "radio";
    for (const t of [e.target, document.activeElement]) if (inField(t) && !radio(t)) return;
    if (enter && ((e.target && typeof e.target.closest === "function" && e.target.closest("button, a, summary")) || fs.send.disabled)) return;
    if (enter) { e.preventDefault(); fs.go(); }
    else if (fs.pick(n)) e.preventDefault();
  });
  $("#qtabs").addEventListener("click", e => {
    const t = e.target.closest(".tab"); if (!t) return;
    state.sel = null; state.section = state.inboxtab = t.dataset.qt; try { localStorage.setItem("oq.section", state.section); } catch(err){}
    render();
  });
  $("#ftabs").addEventListener("click", e => {
    const t = e.target.closest(".tab"); if (!t) return;
    state.infotab = t.dataset.nf; try { localStorage.setItem("oq.infotab", state.infotab); } catch(err){}
    render();
  });
  $("#itabs").addEventListener("click", e => {
    const t = e.target.closest(".tab"); if (!t) return;
    state.ifilter = t.dataset.if; render();
  });
  $("#atabs").addEventListener("click", e => {
    const t = e.target.closest(".tab"); if (!t) return;
    state.afilter = t.dataset.af; state.sel = null; render();
  });
  $("#ttabs").addEventListener("click", e => {
    const t = e.target.closest(".tab"); if (!t) return;
    state.tfilter = t.dataset.tf; render();
  });
  const addT = $("#add-title"), addD = $("#add-detail"), addB = $("#add-btn"), addS = $("#add-status");
  addT.addEventListener("input", () => { addB.disabled = !addT.value.trim(); });
  $("#addform").addEventListener("submit", async e => {
    e.preventDefault();
    const title = addT.value.trim(); if (!title) return;
    addB.disabled = true; addS.className = "status"; addS.textContent = "Adding…";
    try {
      await write("/todos", { title, detail: addD.value.trim(), urgent: $("#add-urgent").checked });      // the server writes from, status and the time
      addT.value = ""; addD.value = ""; $("#add-urgent").checked = false; addS.textContent = "Added";
    } catch (err) {
      addS.className = "status err"; addS.textContent = "Not added: " + why(err) + ". Try again."; addB.disabled = false;
    }
  });
  $("#stabs").addEventListener("click", e => {
    const t = e.target.closest(".tab"); if (!t) return;
    state.sfilter = t.dataset.sf; state.rec = null; try { localStorage.setItem("oq.sfilter", state.sfilter); } catch(err){}
    render();
  });
  $("#brepo").addEventListener("change", e => { state.brepo = e.target.value; try { localStorage.setItem("oq.brepo", state.brepo); } catch(err){} render(); });
  // New story opens a blank record page for the backlog picked at the top (the first one under All).
  $("#rec-new").addEventListener("click", () => { const r = state.brepo || knownRepos()[0]; if (r) openRecord(r, null); });
  $("#repo").addEventListener("change", e => { state.repo = e.target.value; render(); });

  // Loading. One snapshot fills every list. Then one long-poll at a time waits for the next change and the
  // snapshot is read again. A failure is said at the top, in its own words: an unpaired browser is told how to
  // pair and reads again only every HUB_UNPAIRED_MS (a refusal at a server restart heals by itself), a busy
  // server is given the wait it asked for, and anything else is tried again after hubRetryMs.
  let rev = 0, lastKey = "", lastCheap = "", fails = 0, lastSnap = null;
  function loadSay(text){ const b = $("#loaderr"); b.textContent = text; b.hidden = !text; }
  // The server's own word that hub code newer than it has landed: its restart text (the owner's step), shown until it restarts.
  function codeSay(code){ const b = $("#codeerr"), t = code && code.stale === true && typeof code.restart === "string" ? code.restart : ""; b.textContent = t; b.hidden = !t; }
  const typing = () => { const a = document.activeElement; return !!a && a !== document.body && a.matches("input:not([type=checkbox]):not([type=radio]), textarea"); };
  // quiet: the wait timed out, so no write moved the store's documents. Only what moves with no write is read (the
  // bare snapshot: the git-backed views and the status), over the documents last read, when its revision is still the
  // one they were read at; another revision reads the whole snapshot.
  async function refresh(quiet){
    let snap = null;
    if (quiet && lastSnap) {
      const b = await hub.bare();
      if (b && b.revision === lastSnap.revision) snap = { ...b, collections: lastSnap.collections };
    }
    if (!snap) snap = await hub.snapshot();
    const next = hubState(snap);
    if (ready && next.revision < rev) return;         // an older answer that arrived late
    lastSnap = snap;
    codeSay(next.code);
    // The same revision and the same of everything a revision does not cover (the git-backed views: backlogs, usage,
    // agents, repos, notices, what is stale, partial or unavailable) is the page already drawn: only what moves on every
    // read is brought up to date, without the whole-snapshot comparison and the redraw. The lists of the store's own
    // documents are what a revision covers, so they are left out of this cheaper key.
    const untimedRows = rows => rows.map(r => ({ ...r, posted_at: null }));
    const cheap = JSON.stringify([next.revision, next.gone, next.partial, next.stale, next.strong, next.repos, untimedRows(next.backlog), untimedRows(next.completed), next.usage.map(u => ({ ...u, measured_at: null })), next.agents, next.skills, next.notices]);
    if (ready && next.revision === rev && cheap === lastCheap) {
      for (const k of ["seen", "push", "watcher"]) state[k] = next[k];
      lastRead = Date.now(); seenLine();
      return;
    }
    lastCheap = cheap;
    rev = next.revision;
    const first = !ready; ready = true; lastRead = Date.now();
    for (const k of ["docs", "inbox", "todos", "stories", "repos", "backlog", "completed", "parked", "usage", "agents", "skills", "skilledits", "landings", "notices", "pages", "gone", "partial", "stale", "push", "watcher", "approvals", "decided", "strong"]) state[k] = next[k];
    // An edit outlasts its item: one that is gone, or no longer the owner's to edit, keeps its card (loseEdit).
    for (const id of [...state.todoEdit.keys()]) if (!state.todos.some(t => t.id === id && t.from === "you")) loseEdit(state.todoEdit, id);
    // What the lists show, without what moves on every read (the revision, and the time of each read or fetch
    // of a backlog or of the usage): when only those moved and the owner is typing, the lists are left alone.
    const untimed = rows => rows.map(r => ({ ...r, posted_at: null }));
    const unsince = Object.fromEntries(Object.entries(next.stale).map(([v, rows]) => [v, rows.map(o => ({ ...o, since: null }))]));
    const key = JSON.stringify({ ...next, revision: 0, seen: null, push: null, watcher: null, stale: unsince, usage: next.usage.map(u => ({ ...u, measured_at: null })), backlog: untimed(next.backlog), completed: untimed(next.completed), parked: untimed(next.parked) });
    const same = key === lastKey; lastKey = key;
    if (!same) factsCache.clear();
    // A list that cannot be drawn: the counts drawn before it stay, the page is left as ready as it was before
    // this read (not ready on a first read, so its controls stay hidden and the next snapshot is drawn whatever
    // its revision), the next read draws again, and the error goes up to be said at the top.
    try { if (first || !same || !typing()) render(); else seenLine(); }
    catch (e) {
      lastKey = ""; lastCheap = "";
      if (first) { ready = false; try { render(); } catch (e2) {} }
      throw e;
    }
  }
  // The nudge: the tab shown again, the browser back online, or the page restored from the browser's back-forward
  // cache ends what the watch loop is waiting on (its long-poll or its sleep after a failure), and the snapshot is read
  // at once. A phone that slept may hold a long-poll on a connection that is gone, and a run of failures while the tab
  // was hidden may have it sleeping for a minute: either way the owner, back on the page, would see old lists.
  // A tab hidden holds no long-poll: hiding it ends the wait too (away), and the loop waits for the tab to be shown
  // again. Each wait holds one of the few connections a browser keeps to the hub, so several hidden tabs would stall
  // the owner's writes behind them. A page opened in a tab that was never shown still reads once and waits.
  // Shown again, the loop reads once: both visibilitychange listeners run before it resumes, so this poke only
  // ends the wait it already left.
  let nudge = null, away = false;
  const poke = () => { if (nudge) nudge.abort(); };
  document.addEventListener("visibilitychange", () => { away = document.hidden; poke(); });
  window.addEventListener("online", poke);
  window.addEventListener("pageshow", e => { if (e && e.persisted) poke(); });
  const nap = (ms, stop) => new Promise(done => { if (stop.aborted) { done(); return; } const t = setTimeout(done, ms); stop.addEventListener("abort", () => { clearTimeout(t); done(); }); });
  async function watch(){
    // After a failure the lists are read again before waiting: what was missed is shown, and the notice at
    // the top goes as soon as the server answers, not when the next change comes.
    let again = true;
    for (;;) {
      if (away) { await shown(); again = true; }
      const stop = nudge = new AbortController();
      let read = false;                                // the snapshot read just before this wait answered
      try {
        if (again) { await refresh(); again = false; loadSay(""); countFindings(); }    // fails is kept: only a wait that answers ends the run of failures
        read = true;
        const was = rev;                                // before the wait: a refresh by a write of this page during it must not hide the change
        const w = await hub.wait(rev, stop.signal);
        if (w.reset) rev = 0;                           // the server's history does not reach back to rev: take whatever it holds now
        await refresh(w.timed_out === true && !w.reset);   // a timeout reads the bare snapshot, not the documents
        if (w.reset || rev !== was || Date.now() - countedAt >= FINDINGS_EVERY) countFindings();   // a timeout inside the interval reads no /findings
        fails = 0; loadSay("");
      } catch (e) {
        // A nudge ended the wait: read again at once, with no failure counted and nothing said.
        if (stop.signal.aborted && e && e.code === "network") { again = true; continue; }
        const old = ready ? " The lists may be out of date." : "";
        fails++; again = true;
        const signin = !!e && e.code === "signin";
        const ms = hubNextMs(fails, e && e.retryAfter, e && (e.unpaired || signin), read), msg = (e && e.message) || "no reason given";
        loadSay(e && e.unpaired ? "This browser is not paired with the hub (yet, or any more: it was unpaired, or its session ran out). " + PAIR_HOW + " This page reads the hub server again every " + Math.round(ms / 1000) + " s, and carries on by itself once it is paired." + old
          : signin ? "The tunnel's sign-in has run out or was refused: reload this page to sign in again. Until then this page tries again every " + Math.round(ms / 1000) + " s." + old
          : e && e.status === 429 ? "The hub server is busy and asked this page to wait. Reading again in " + Math.round(ms / 1000) + " s." + old
          : e && e.code === "network" ? "Cannot reach the hub server (" + msg + ")." + old + " Trying again."
          : e && e.status ? "The hub server refused the read (" + msg + ")." + old + " Trying again."
          : "This page could not show what the hub server sent (" + msg + ")." + old + " Trying again.");
        await nap(ms, stop.signal);
      }
    }
  }
  render();
  watch();
  machineWatch().catch(() => {});
