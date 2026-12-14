  const $ = s => document.querySelector(s);
  const state = { docs: [], inbox: [], ifilter: "unread", todos: [], stories: [], backlog: [], completed: [], period: 7, bprio: new Set(["1", "2", "3"]), bstat: new Set(["open", "blocked", "parked", "pulled"]), bq: "", idq: "", usage: [], agents: [], skills: [], skilledits: [], landings: [], lf: { repo: "", result: "", range: "", from: "", to: "" }, skEdit: new Map(), notices: [], parked: [], gone: {}, partial: {}, repos: [], brepo: "", sfilter: "current", rec: null, infotab: "usage", inboxtab: "questions", afilter: "waiting", lintOpen: null, approvals: [], decided: [], strong: false, pages: [], todoEdit: new Map(), stale: {}, section: "questions", filter: "open", tfilter: "open", repo: "", editing: new Set(), sel: null,
    // The Schedule view: its tab, the History filters, the Week grid's pick and shift, the reserve note and the run asked once.
    sch: { tab: "now", repo: "", kind: "", result: "", histOpen: false, shift: 0, pick: null, note: "", confirm: null, stats: null, days: 7, statsRev: null, statsWhy: "", status: "", bad: false, busy: false,
      // The open forms, each holding what is typed so a redraw never loses it: New hold, a hold's Edit (by its id), the games list, the division.
      hold: null, edit: null, games: null, div: null } };
  // The address's hash names a section (and, for some, the tab inside it): what each route sets in state. The
  // page opens on the route it is given, Back and Forward return to the section before, and a hash it does not
  // know leaves the page where it is.
  const ROUTES = { "#home": {section:"home"}, "#questions": {section:"questions"}, "#inbox": {section:"inbox"}, "#todo": {section:"todo"}, "#approvals": {section:"approvals"}, "#more": {section:"more"}, "#schedule": {section:"schedule"},
    "#backlog": {section:"backlog"}, "#stories": {section:"backlog"}, "#parked": {section:"backlog", sfilter:"parked"},
    "#docs": {section:"docs"}, "#autotasks": {section:"autotasks"}, "#findings": {section:"findings"}, "#info": {section:"info"}, "#usage": {section:"info", infotab:"usage"}, "#agents": {section:"agents"}, "#skills": {section:"skills"}, "#settings": {section:"settings"}, "#reviewers": {section:"reviewers"}, "#landings": {section:"landings"}, "#notices": {section:"info", infotab:"notices"} };
  const route = h => Object.prototype.hasOwnProperty.call(ROUTES, h) ? ROUTES[h] : null;
  try { const it = localStorage.getItem("oq.infotab"); if (it === "usage" || it === "notices") state.infotab = it; } catch(e){}
  Object.assign(state, route(location.hash));
  // #doc=<id> asks for a document's reader (a link in a question's text opens the hub there in a new tab): kept until
  // the lists are read, then opened if that document is listed (render) and dropped either way.
  const docHash = h => { const m = /^#doc=(.+)$/.exec(h); try { return m ? decodeURIComponent(m[1]) : null; } catch (e) { return null; } };
  let wantDoc = docHash(location.hash);
  // ready: the server has answered once, so the lists are real and the owner's controls are shown.
  let ready = false, lastRead = 0;

  // The one transport: every call the page makes to the hub server goes through this object, so another
  // transport (the same four methods) can replace it. The session cookie the pairing link set is the page's
  // only credential; the browser adds Origin to a write. A refusal is an Error with status, code, field and
  // retryAfter (seconds, when the server named one). A call that got no answer at all has status 0 and code
  // "network": so has an answer that said yes and whose body was cut off or timed out. unpaired is true when
  // the server no longer knows this browser: a 403 that names the field `role` (what the server answers a
  // call with no session, a read or a write), any other 403 on a read, or a 401. A 403 on a write that names
  // another field (the Origin rule) is a plain refusal, shown in the server's words, and so is a 403 that names
  // the field `access`: the tunnel listener's refusal of a Cloudflare Access token, which pairing cannot mend.
  // said is the server's own message, kept when the error's message is the pairing line: the decide route's 403
  // for a session that is not strong names the field `role` too, and its card shows the server's words.
  const PAIR_HOW = "On the PC, in the kit folder, run `python tools/hub.py open` and open the link it prints.";
  const PAIR_AGAIN = "this browser is not paired with the hub (yet, or any more: it was unpaired, or its session ran out). " + PAIR_HOW;
  const noAnswer = () => { const err = new Error("the hub server did not answer"); err.status = 0; err.code = "network"; err.field = ""; err.retryAfter = 0; err.unpaired = false; return err; };
  // The hub's routes never redirect, so a redirect is the tunnel's sign-in (Cloudflare Access) sending this page to
  // its login: only a reload of the page signs in again. It is fetched with redirect "manual", so it is told apart from
  // a call that got no answer (a redirect to the login's own site would fail as a network error).
  const SIGNIN_AGAIN = "the tunnel's sign-in has run out or was refused: reload this page to sign in again";
  const signIn = () => { const err = noAnswer(); err.message = SIGNIN_AGAIN; err.code = "signin"; return err; };
  const hub = {
    base: "/api/v1",
    // stop, when given, is a signal that ends the call early too (the watch loop's nudge); it fails as no answer.
    async call(method, path, body, ms, stop){
      // A controller and a timer end a call that says nothing; older browsers have no timeout signal of their own.
      const ac = new AbortController(), timer = setTimeout(() => ac.abort(), ms || 30000);
      if (stop) { if (stop.aborted) ac.abort(); else stop.addEventListener("abort", () => ac.abort()); }
      const init = { method, credentials: "same-origin", cache: "no-store", redirect: "manual", headers: { Accept: "application/json", "X-Hub-Via": "web" }, signal: ac.signal };
      if (method !== "GET") { init.headers["Content-Type"] = "application/json"; init.body = JSON.stringify(body || {}); }
      let r, j = null;
      try {
        r = await fetch(this.base + path, init);
        if (r.type === "opaqueredirect") throw signIn();
        try { j = await r.json(); } catch (e) {}
      } catch (e) { throw e && e.code === "signin" ? e : noAnswer(); }
      finally { clearTimeout(timer); }
      if (r.ok && !j) throw noAnswer();
      if (r.ok && j.ok !== false) return j;
      const er = (j && j.error) || {};
      const unpaired = r.status === 401 || (r.status === 403 && er.field !== "access" && (method === "GET" || er.field === "role"));
      const err = new Error(unpaired ? PAIR_AGAIN : er.message || "the hub server answered " + r.status);
      err.status = r.status; err.code = er.code || ""; err.field = er.field || ""; err.retryAfter = Number(r.headers.get("Retry-After")) || 0; err.unpaired = unpaired; err.said = er.message || "";
      err.id = er.id != null ? String(er.id) : "";                // a refusal that names its document (a schedule's 409)
      throw err;
    },
    snapshot(){ return this.call("GET", "/snapshot"); },
    // The snapshot less its documents (api.snapshot, bare): what can move with no write, read after a wait that timed out.
    bare(){ return this.call("GET", "/snapshot?bare=1"); },
    // The server answers a wait within about 55 s; the page gives up on one that says nothing for 90 s.
    wait(since, stop){ return this.call("GET", "/wait?since=" + encodeURIComponent(String(since)), null, 90000, stop); },
    post(path, body){ return this.call("POST", path, body); }
  };
  const seg = id => encodeURIComponent(String(id));
  // One write, then the lists are read again, so the page shows what the server holds and not a guess.
  async function write(path, body){
    const r = await hub.post(path, body);
    const m = /^\/records\/([^/]+)\/([^/]+)/.exec(path);                 // the record's facts are read again at the next draw
    if (m) { try { factsCache.delete(decodeURIComponent(m[1]) + ":" + decodeURIComponent(m[2])); } catch (e) { factsCache.clear(); } }
    await refresh().catch(() => {}); return r;
  }
  // A write the owner repeats at once (a tick, a flag, a read mark): the caller has already painted the new state, the
  // POST goes out without waiting for the lists to be read again (the watch loop reconciles), and a failure of any kind
  // (a 409 too) puts the old paint back through `undo` and says "Not saved" in `say`, so a real failure stays in sight.
  // Two of them can be in flight at once; each undoes only its own paint, and the read after a failure shows what the
  // server holds. The returned promise ends when the POST has answered.
  function writeQuick(path, body, undo, say, saved){
    return hub.post(path, body).then(() => { if (saved) saved(); refresh().catch(() => {}); }, e => {
      undo(); say.className = "status err"; say.textContent = "Not saved: " + why(e) + ".";
      refresh().catch(() => {});
    });
  }
  const why = e => (e && e.message) || "the hub server refused the write";
  const NOT_READY = "Waiting for the hub server", NOT_READY_WHY = "Nothing has been read from the hub server yet. The line at the top says why when it cannot be reached.";

  try { const f = localStorage.getItem("oq.filter"); if (f) state.filter = f; const sct = localStorage.getItem("oq.section"); if (sct && !["#home", "#inbox", "#todo", "#questions", "#backlog", "#stories", "#usage", "#info", "#agents", "#skills", "#parked", "#docs", "#autotasks", "#findings", "#approvals", "#more", "#schedule", "#settings", "#reviewers"].includes(location.hash)) { state.section = {stories: "backlog", parked: "backlog", usage: "info", pages: "docs", topm: "home"}[sct] || sct; if (sct === "parked") state.sfilter = "parked"; } const sf = localStorage.getItem("oq.sfilter"); if (["current", "parked", "done"].includes(sf) && location.hash !== "#parked") state.sfilter = sf; state.brepo = localStorage.getItem("oq.brepo") || ""; const pd = +localStorage.getItem("oq.period"); if ([1, 7, 30, 90].includes(pd)) state.period = pd; for (const [k, v] of [["bprio", "oq.bprio"], ["bstat", "oq.bstat"]]) { const x = JSON.parse(localStorage.getItem(v) || "null"); if (Array.isArray(x)) state[k] = new Set(x.map(String)); } } catch(e){}
  // An answer's draft is kept in the browser's storage and in the page itself, so it survives a redraw
  // where the browser gives the page no storage.
  const draftKey = id => "oq.draft." + id, drafts = new Map();
  const readDraft = id => { if (drafts.has(id)) return drafts.get(id); try { return JSON.parse(localStorage.getItem(draftKey(id)) || "null"); } catch(e){ return null; } };
  const saveDraft = (id, d) => { drafts.set(id, d); try { localStorage.setItem(draftKey(id), JSON.stringify(d)); } catch(e){} };
  const clearDraft = id => { drafts.delete(id); try { localStorage.removeItem(draftKey(id)); } catch(e){} };
  // What a card has to say that must outlast a redraw (its question changed on the server), by id.
  const said = new Map();
  // Two things a card may know that the lists do not yet, each held by id with the question as the page
  // held it then (asIs): an answer that was sent and not read back (sent), and a refusal for a changed
  // question that could not be read again (unread). Each ends once the lists hold the question otherwise.
  // reading: the sent answers whose read-back is still out, so their card says sent, not that the read failed.
  const sent = new Map(), unread = new Map(), reading = new Set();
  const asIs = d => JSON.stringify([d.version, d.status, d.answer || null]);
  const CHANGED = "Not sent: this question changed on the hub server while you were answering. Your draft is kept; check it against the question as it is now, then send again.";
  const CHANGED_UNREAD = "Not sent: this question changed on the hub server and could not be read again, so this card still shows it as it was. Your draft is kept; send again once the page has read the hub server.";
  const SENT_UNREAD = "Your answer was sent. The hub server could not be read again, so this card still shows the question as it was before your answer; it shows the answer once the server is read.";
  const SENT_READING = "Your answer was sent. Reading it back from the hub server…";

  function el(tag, attrs, ...kids){
    const n = document.createElement(tag);
    for (const [k,v] of Object.entries(attrs||{})) {
      if (v == null || v === false) continue;
      if (k === "class") n.className = v; else if (k === "text") n.textContent = v;
      else if (k.startsWith("on")) n.addEventListener(k.slice(2), v); else n.setAttribute(k, v === true ? "" : v);
    }
    for (const c of kids.flat()) if (c != null) n.append(c);
    return n;
  }
  // The key hint under an open question: what the keys do (the keydown handler near the J/K one); n is how many number keys pick.
  const keyHint = n => { const k = t => el("kbd", {text: t}); return [k("J"), " ", k("K"), " move · ", k(n > 1 ? "1-" + n : "1"), " pick · ", k("Enter"), " submit"]; };
  const when = iso => { if (!iso) return ""; const d = new Date(iso); return isNaN(d) ? String(iso) : d.toLocaleString([], {month:"short", day:"numeric", hour:"2-digit", minute:"2-digit"}); };

  // A view the server could not give: its reason is shown where the view would be, as text.
  const goneNote = (...views) => views.flatMap(v => [
    ...(state.gone[v] ? [el("p", {class:"gone", role:"status", text: "The " + v + " view is unavailable: " + state.gone[v]})] : []),
    ...(state.partial[v] || []).map(t => el("p", {class:"gone", role:"status", text: "Part of the " + v + " view could not be read (" + t + ")."})),
    // A repository whose last read failed still shows the items of its last good read: said here, above them.
    // since is the time the server last fetched the repository, which is not the time of that read.
    ...(state.stale[v] || []).map(o => el("p", {class:"gone", role:"status", text: "Out of date: the " + o.repo + " part of the " + v + " view could not be read again" + (o.reason ? " (" + o.reason + ")" : "") + ". Its items are those of an earlier read" + (o.since ? "; the hub server last fetched that repository " + when(o.since) : "") + "."}))]);
  // The list is brought to `kids` in place: a node that stays is not taken out and put back, so a card
  // being edited keeps its fields, its focus and its caret while the cards around it are redrawn.
  function place(parent, kids){
    const keep = new Set(kids);
    for (const c of [...parent.childNodes]) if (!keep.has(c)) c.remove();
    kids.forEach((k, i) => { if (parent.childNodes[i] !== k) parent.insertBefore(k, parent.childNodes[i] || null); });
  }
  function show(views, ...kids){ place($("#list"), [...goneNote(...views), ...kids.flat().filter(k => k != null)]); }
  // One card: a document the card cannot draw (a store file written by hand, with a part of the wrong shape)
  // becomes a plain card that says so, and every other card is still drawn.
  // The rows of the agents and backlog tables are not drawn through it: a row is one text per cell, which
  // reads no part of a part, and a card cannot stand in a table.
  function drawn(make, d, ...more){
    try { return make(d, ...more); }
    catch (e) {
      return el("article", {class:"q"}, el("div", {class:"meta"}, el("span", {class:"id", text: d && d.id != null ? String(d.id) : "?"})),
        el("p", {class:"gone", role:"status", text: "This item cannot be shown: what the hub server holds for it is not in the expected shape. The rest of the page is not affected."}));
    }
  }

  // What the server last said of its reads, session watch and push, as information only: nothing here is a control.
  const seenLine = () => { $("#readseen").textContent = ready && lastRead ? "Read from the hub server " + when(new Date(lastRead).toISOString()) + "." : ""; $("#watchseen").textContent = ready ? watcherText(state.watcher) : ""; $("#pushseen").textContent = ready ? pushText(state.push) : ""; };
  // A redraw gives the focus and the caret back to a field it rebuilt (a question's note, found by its id)
  // or moved.
  function render(){
    const a = document.activeElement, id = a && a.id, caret = a && typeof a.selectionStart === "number" ? [a.selectionStart, a.selectionEnd] : null;
    draw();
    const b = a && a !== document.body ? (a.isConnected ? a : id ? document.getElementById(id) : null) : null;
    if (b && b !== document.activeElement) { b.focus(); if (caret) try { b.setSelectionRange(caret[0], caret[1]); } catch (e) {} }
    syncRoute();
    if (wantDoc !== null && ready) { const id = wantDoc; wantDoc = null; if (state.pages.some(x => x.id === id)) openDoc(id); }
  }
  // The route of what is shown. The first draw only corrects the address (no history entry); each later change
  // of section or tab adds one, so Back returns to it. A redraw that changes nothing adds nothing.
  const sameRoute = h => { const r = route(h); return !!r && Object.keys(r).every(k => state[k] === r[k]) && !(r.section === "backlog" && h !== "#parked" && state.sfilter === "parked"); };
  const routeOf = () => state.section === "backlog" ? (state.sfilter === "parked" ? "#parked" : "#backlog") : state.section === "info" ? "#" + state.infotab : "#" + state.section;
  let routed = false;
  function syncRoute(){
    const first = !routed; routed = true;
    if (sameRoute(location.hash)) return;
    try { history[first ? "replaceState" : "pushState"](null, "", routeOf()); } catch (e) {}
  }
  // Back, Forward or a typed hash: show the route the address now names.
  function goRoute(){
    if (!$("#reader").hidden) return;                // the reader holds the page: the address is not followed under it
    const wd = docHash(location.hash); if (wd !== null) { wantDoc = wd; try { history.replaceState(null, "", routeOf()); } catch (e) {} render(); return; }
    const r = route(location.hash); if (!r || sameRoute(location.hash)) return;
    if (r.sfilter && r.sfilter !== state.sfilter) state.rec = null;
    if (r.section === "backlog" && location.hash !== "#parked" && state.sfilter === "parked") { state.sfilter = "current"; state.rec = null; }
    Object.assign(state, r);
    render();
  }
  window.addEventListener("popstate", goRoute);
  window.addEventListener("hashchange", goRoute);
  // The detail pane: what the view being drawn opened (pickDetail), put there once, in place.
  let detailKids = [], drewSection = null;
  // The sections whose views open a card in the detail pane (the views that call pickDetail), and the pane's empty state.
  const hasDetail = sc => ["home", "questions", "todo", "approvals", "agents", "skills", "docs", "autotasks", "findings"].includes(sc)
    || (sc === "info" && state.infotab !== "notices") || (sc === "backlog" && !state.rec);
  const dempty = el("div", {class:"empty", id:"detail-empty"}, el("strong", {text:"Nothing selected"}), "A row's detail opens here once the list has one.");
  function draw(){
    detailKids = [];
    seenLine();
    if (state.section === "more" && !phone()) state.section = "home";     // More is the phone's list of the rest: a wide window opens Home instead
    const sc = state.section, q = sc === "questions";
    if (sc === "autotasks" && drewSection !== "autotasks") sched.read = false;     // the schedules are read again each time the section is shown
    if (sc === "findings" && drewSection !== "findings") lint.read = false;        // and so are the findings
    if (sc === "settings" && drewSection !== "settings") sets.read = false;        // and the settings
    if (sc === "reviewers" && drewSection !== "reviewers") revs.read = false;      // and the demo reviewers
    if (sc === "landings" && drewSection !== "landings") state.lf = lfNew();     // the Landings filters start fresh each visit
    drewSection = sc;
    const inb = q || sc === "inbox";
    // The phone's More tab holds every section the other four tabs do not.
    const onBar = ["home", "questions", "inbox", "approvals", "schedule"].includes(sc);
    document.querySelectorAll(".sec, .tb").forEach(b => { if (b.dataset.s) b.setAttribute("aria-selected", String(b.dataset.s === "questions" ? inb : b.dataset.s === "more" ? !onBar : b.dataset.s === sc)); });
    document.querySelectorAll("#qtabs .tab").forEach(t => t.setAttribute("aria-selected", String(t.dataset.qt === sc)));
    $("#qbar").hidden = !inb; if (inb) state.inboxtab = sc;
    const oq = state.docs.filter(d => d.status === "open"), ot = state.todos.filter(t => t.status !== "done");
    const ui = state.inbox.filter(m => !m.read);
    const na = state.approvals.length;     // approvals have their own section and count: a pending one is always hot
    $("#n-qq").textContent = oq.length; $("#n-qq").classList.toggle("hot", oq.some(d => d.urgent));
    $("#n-q").textContent = oq.length + ui.length; $("#n-q").classList.toggle("hot", oq.some(d => d.urgent) || ui.length > 0);
    $("#n-ap").textContent = na; $("#n-ap").classList.toggle("hot", na > 0);
    $("#n-awaiting").textContent = na; $("#n-adecided").textContent = state.decided.length;
    $("#n-f").textContent = state.lintOpen === null ? "–" : state.lintOpen; $("#n-f").classList.toggle("hot", state.lintOpen > 0);
    $("#n-t").textContent = ot.length; $("#n-t").classList.toggle("hot", ot.some(t => t.urgent));
    const os = state.stories.filter(st => ACTIVE.includes(st.status));
    $("#n-s").textContent = os.length; $("#n-s").classList.toggle("hot", os.some(st => st.status === "questions"));
    const ua = state.usage.filter(u => u.account);
    const top = usagePeak(ua), peak = top.pct;
    $("#n-u").textContent = usageChip(top); $("#n-u").classList.toggle("hot", peak >= 90);
    $("#n-a").textContent = state.agents.length;
    $("#n-sk").textContent = state.skills.length;
    const runs = openRuns(state.notices).length; $("#n-n").textContent = runs; $("#n-n").classList.toggle("hot", runs > 0);
    $("#n-i").textContent = ui.length; $("#n-i").classList.toggle("hot", ui.length > 0);
    // Parked lives under Backlog: its count is on its tab, and on the Backlog section itself while something is parked.
    $("#n-p").textContent = state.parked.length; $("#n-p").classList.toggle("hot", state.parked.length > 0);
    $("#n-sp").textContent = state.parked.length + " parked"; $("#n-sp").hidden = !state.parked.length;
    $("#repo").hidden = sc === "home" || sc === "landings" || sc === "info" || sc === "agents" || sc === "skills" || sc === "backlog" || sc === "autotasks" || sc === "findings" || sc === "approvals" || sc === "more" || sc === "schedule" || sc === "settings" || sc === "reviewers";
    $("#n-d").textContent = state.pages.length;
    $("#n-l").textContent = state.landings.length;
    schCounts();
    // The phone's tab bar shows the sidebar's counts: each copies the one it names.
    document.querySelectorAll("#tabbar [data-of]").forEach(n => { const o = document.getElementById(n.dataset.of); n.textContent = o.textContent; n.className = o.className; });
    $("#idq").hidden = !(q || sc === "todo" || sc === "docs");
    $("#tabs").hidden = !q; $("#itabs").hidden = sc !== "inbox"; $("#atabs").hidden = sc !== "approvals"; $("#ttabs").hidden = sc !== "todo"; $("#stabs").hidden = $("#brepo").hidden = sc !== "backlog"; $("#ftabs").hidden = sc !== "info"; $("#sctabs").hidden = sc !== "schedule";
    $("#addform").hidden = sc !== "todo" || !ready;
    $("#rec-new").hidden = sc !== "backlog" || !ready;
    sc === "home" ? renderHome() : q ? renderQuestions() : sc === "inbox" ? renderInbox() : sc === "todo" ? renderTodos() : sc === "approvals" ? renderApprovals() : sc === "more" ? renderMore() : sc === "schedule" ? renderSchedule() : sc === "info" ? renderInfo() : sc === "agents" ? renderAgents() : sc === "skills" ? renderSkills() : sc === "settings" ? renderSettings() : sc === "reviewers" ? renderReviewers() : sc === "docs" ? renderDocs() : sc === "landings" ? renderLandings() : sc === "autotasks" ? renderAutotasks() : sc === "findings" ? renderFindings() : renderBacklog();
    // A section with a detail pane keeps its frame when nothing is open (an emptied list too), so the layout never jumps.
    // A phone shows the pane in the list's place, so there it stays hidden until a row opens.
    if (!detailKids.length && hasDetail(sc) && !phone()) detailKids = [dempty];
    place($("#pane-detail"), detailKids); $("#pane-detail").hidden = !detailKids.length;
    attachSweep();      // hub-cards.js: the object URL of each attachment this draw did not show is revoked
  }

