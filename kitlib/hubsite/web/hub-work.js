  // An edit names the version it was made on, so the server refuses it when the item changed meanwhile.
  const pinAt = v => Number.isInteger(v) ? { if_version: v } : {};
  const pin = d => pinAt(d.version);
  // An open edit is {node, version, note, theirs, acts}: the card's node is built once and shown again on
  // every redraw, so what the owner typed is never rebuilt from the server's values, and version is the one
  // a Save will name. note, theirs and acts are parts of the card: a notice above the fields, what the
  // server holds now below them, and the row of buttons.
  const editParts = ed => {
    ed.note = el("p", {class:"gone", role:"status", hidden: true}); ed.theirs = el("div", {hidden: true}); ed.acts = el("div", {class:"act"});
  };
  // An edit whose item is gone (sent, deleted or handed on meanwhile, in another tab or by an agent) keeps
  // its card: the fields stay as the owner left them, a notice says so, and the only button takes the card away.
  const LOST = "This item is gone; your text is below, copy it. Dismiss removes this card and the text in it.";
  function loseEdit(map, id){
    const ed = map.get(id);
    if (!ed || ed.gone) return;
    if (!ed.node) { map.delete(id); return; }           // never drawn, so nothing was typed in it
    ed.gone = true; ed.node.id = "lost-" + ed.node.id;   // the item may still have a card of its own (a sent item)
    ed.note.textContent = LOST; ed.note.hidden = false; ed.theirs.replaceChildren(); ed.theirs.hidden = true;
    ed.acts.replaceChildren(el("button", {class:"link", type:"button", text:"Dismiss", onclick: () => { map.delete(id); render(); }}));
    // A lost to-do's tick box: a new one with no id (a to-do still on the page may carry that id) that says why it is off.
    const box = ed.node.querySelector("input.chk");
    if (box) { box.parentNode.insertBefore(el("input", {type:"checkbox", class:"chk", checked: box.checked, disabled: true, "aria-label":"This to-do is gone"}), box); box.remove(); }
  }
  const lostCards = map => [...map.values()].filter(ed => ed.gone).map(ed => ed.node);
  // What to say when a Save was refused. A 409 means the item changed meanwhile: the lists are read again,
  // the edit takes the item's new version, so the next Save is made on what the server holds now, and
  // `theirs(cur)` gives what the server holds now as nodes, shown under the fields.
  async function refused(err, ed, find, theirs){
    if (err.status !== 409) return "Not saved: " + why(err) + ". Your text is kept.";
    let unread = false;
    await refresh().catch(() => { unread = true; });
    const cur = find();
    if (ed.gone || (!cur && !unread)) return "Not saved: this item is no longer on the hub server. Your text is kept.";   // a lost card says it in its notice
    // The lists could not be read again, so what the page holds is from before the change: it is neither shown as the server's nor saved on.
    if (unread) return "Not saved: this item changed on the hub server and could not be read again. Your text is kept; press Save again.";
    ed.version = cur.version;
    ed.theirs.replaceChildren(el("div", {class:"ans"}, el("b", {text: "The hub server now holds:"}), theirs(cur))); ed.theirs.hidden = false;
    return "Not saved: this item changed on the hub server while you were editing. Your text is kept; press Save again to put it in place of what the server holds now.";
  }
  // A delete asks twice: the first press arms the button, the second sends. `label` names it (Withdraw for a question).
  // It is pinned to the version the card shows (`v`), so an item changed since it was drawn is refused, not removed unseen.
  function delButton(path, st, v, label = "Delete", done = "deleted"){
    const del = el("button", {class:"link danger", type:"button", text: label});
    const step = twoStep(() => { del.textContent = "Confirm " + label.toLowerCase(); }, () => { del.textContent = label; }, async () => {
      del.disabled = true;
      try { await write(path, pinAt(v)); }
      catch (err) { del.disabled = false; step.reset(); st.className = "status err"; st.textContent = "Not " + done + ": " + why(err) + "."; }
    });
    del.addEventListener("click", step.press);
    return del;
  }
  // Two presses for an action that cannot be taken back (a delete, a to-do's done): the first calls `arm`, the second
  // `send`; `reset` calls `disarm` and puts it back to the first.
  function twoStep(arm, disarm, send){
    let armed = false;
    return {
      press(){ if (!armed) { armed = true; arm(); return; } send(); },
      reset(){ if (armed) { armed = false; disarm(); } },
      isArmed: () => armed
    };
  }
  function renderTodos(){
    fillRepos(state.todos);
    const open = state.todos.filter(t => t.status !== "done"), done = state.todos.filter(t => t.status === "done");
    $("#n-topen").textContent = open.length; $("#n-tdone").textContent = done.length;
    // Done by anything (the CLI too): a note draft typed here is stale, so it must not come back on a reopen.
    if (ready) done.forEach(t => clearDraft(t.id));
    document.querySelectorAll("#ttabs .tab").forEach(t => t.setAttribute("aria-selected", String(t.dataset.tf === state.tfilter)));
    // A to-do with an open edit stays in the list whatever the tab or the repository filter, so what was
    // typed in it is never out of sight without a word (it may be ticked done elsewhere meanwhile).
    const editing = t => { const ed = t.from === "you" ? state.todoEdit.get(t.id) : null; return !!ed && !ed.gone; };
    let rows = state.todos.filter(t => editing(t) || ((t.status === "done") === (state.tfilter === "done") && inR(t) && inId(t)));
    rows.sort((a,b) => (b.urgent ? 1 : 0) - (a.urgent ? 1 : 0) || (state.tfilter === "done" ? String(b.done_at||"").localeCompare(String(a.done_at||"")) : String(a.added_at||"").localeCompare(String(b.added_at||""))));
    // The card of an edit whose to-do is gone stays at the top of both tabs: its to-do has no tab any more.
    const lost = lostCards(state.todoEdit);
    if (!rows.length && !lost.length) {
      const m = state.tfilter === "done" ? ["Nothing ticked off yet", "Items you mark done move here, and whoever added them follows up on them."] : ["Nothing to do", "Steps only you can do (commands to run, settings to change, files to delete) appear here, each with its exact command."];
      if (ready && state.idq.trim()) { m[0] = "No match for \"" + state.idq.trim() + "\""; m[1] = "Clear the id box to see every to-do in this tab."; }
      show([], el("div", {class:"empty"}, el("strong", {text: ready ? m[0] : NOT_READY}), ready ? m[1] : NOT_READY_WHY));
      return;
    }
    const at = settle(rows.map(t => ["todo", t]));
    show([], lost, rows.map(t => drawn(todoRow, t)));
    // On a phone an open detail takes the list's place, and with it the cards of lost edits: the detail says they are there.
    pickDetail(at, at && lost.length && phone() ? [el("p", {class:"gone", role:"status", id:"lost-note", text: (lost.length === 1 ? "An edit of a to-do that is gone is" : lost.length + " edits of to-dos that are gone are") + " in the list, with your text. Back to the list to copy it."})] : []);
  }

  // View-only helpers for a to-do card. Steps ticked on this page (key "T-1#0"); not stored anywhere.
  const stepTicks = new Set();
  // A command as shown: split after each ";" outside quotes, one part a line. Only the display; Copy sends the command as it is.
  function cmdShown(c){
    let out = "", q = "";
    for (let i = 0; i < c.length; i++) {
      const ch = c[i]; out += ch;
      if (q) { if (ch === q) q = ""; else if (ch === "\\" && q === '"' && i + 1 < c.length) out += c[++i]; }
      else if (ch === '"' || ch === "'") q = ch;
      else if (ch === ";" && c[i + 1] === " ") { out += "\n"; i++; }
    }
    return out;
  }
  // The detail as short paragraphs and bullet lists: a line starting "- ", "* " or "1." is a bullet, other text a paragraph
  // of at most two sentences.
  function detailParts(detail){
    const out = []; let ul = null;
    for (const raw of String(detail || "").split("\n")) {
      const line = raw.trim();
      if (!line) { ul = null; continue; }
      const m = /^(?:[-*\u2022]|\d+[.)])\s+(.*)$/.exec(line);
      if (m) { if (!ul) { ul = el("ul", {}); out.push(ul); } ul.append(el("li", {text: m[1]})); continue; }
      ul = null;
      const sent = line.split(/(?<=[.!?])\s+(?=[A-Z0-9`"'(])/);
      for (let i = 0; i < sent.length; i += 2) out.push(el("p", {class:"ctx", text: sent.slice(i, i + 2).join(" ")}));
    }
    return out;
  }
  // A to-do the owner wrote (from "you") is the owner's to mark urgent, edit and delete; an agent's open one the owner
  // can delete, never edit; anyone's can be ticked.
  function todoCard(t){
    const isDone = t.status === "done", mine = t.from === "you";
    const ed = mine ? state.todoEdit.get(t.id) : null;
    if (ed && !ed.gone) return ed.node || (ed.node = todoEditCard(t, ed));
    const box = el("input", {type:"checkbox", class:"chk", id:"t-" + t.id, checked: isDone, "aria-label": isDone ? "Mark not done" : "Mark done"});
    const status = el("span", {class:"status", role:"status"});
    // Ticking an open to-do only arms it (a done ends the record's hold and tells the asker, so one stray click must
    // change nothing); "Confirm done" sends. The box, its label and Space all fire change, so every route arms.
    const confirmRow = el("div", {class:"act", hidden: true}, el("button", {class:"link danger", type:"button", text:"Confirm done", onclick: () => step.press()}));
    const step = twoStep(() => { confirmRow.hidden = false; status.className = "status"; status.textContent = "Not marked done yet."; },
                         () => { confirmRow.hidden = true; status.textContent = ""; },
                         () => { step.reset(); sendDone(true); });
    const sendDone = on => {
      const card = box.parentNode;
      const paint = v => { box.checked = v; if (card) card.classList.toggle("done", v); };
      // The optional note typed before the tick goes with it; its draft is kept like an answer's (readDraft), so it
      // survives a redraw and the tunnel sign-in redirect, and is dropped once the hub has the done mark.
      const note = on && noteIn ? noteIn.value.trim() : "";
      paint(on); status.className = "status"; status.textContent = "";
      writeQuick("/todos/" + seg(t.id) + "/done", note ? { done: on, note } : { done: on }, () => { paint(!on); step.reset(); }, status, () => { if (note) clearDraft(t.id); });
    };
    // The box stays live while the write and the reload run: an untick goes out at once (see writeQuick). It is the box
    // that decides, not the status this card was drawn with: a tick only arms (so a card older than the hub's state
    // cannot send a done that rewrites the note and the time), an untick of an armed box takes it back, any other
    // untick reopens.
    box.addEventListener("change", () => {
      if (box.checked) { if (!step.isArmed()) step.press(); return; }
      if (step.isArmed()) { step.reset(); return; }
      sendDone(false);
    });
    const noteIn = !isDone ? el("textarea", {id: "tn-" + t.id, rows: "2","aria-label": "Note for " + t.id + " (optional)", placeholder: "Note (optional): sent with the done mark"}) : null;
    if (noteIn) {
      const kept = readDraft(t.id);
      if (kept && typeof kept.note === "string") noteIn.value = kept.note;
      noteIn.addEventListener("input", () => { if (noteIn.value) saveDraft(t.id, { note: noteIn.value }); else clearDraft(t.id); });
    }
    const body = el("div", {class:"body"},
      el("div", {class:"meta"}, t.urgent ? el("span", {class:"chip urgent st-urgent", text:"Urgent"}) : null, el("span", {class:"id", text: t.id}), t.repo ? el("span", {class:"chip", text: t.repo}) : null, t.from ? el("span", {text: "from " + t.from}) : null, t.added_at ? el("span", {text: "added " + when(t.added_at)}) : null, isDone && t.done_at ? el("span", {class:"chip ok st-done", text: "done " + when(t.done_at)}) : null));
    body.append(el("h2", {}, el("label", {for: "t-" + t.id, text: t.title || "(untitled)"})));
    { const d = detailParts(t.detail); if (d.length) body.append(el("div", {class:"detail"}, ...d)); }
    { const atts = attachBlock(t); if (atts) body.append(atts); }
    if (noteIn) body.append(el("div", {class:"note"}, noteIn), confirmRow);
    else if (typeof t.done_note === "string" && t.done_note) body.append(el("div", {class:"detail"}, el("strong", {text:"Your note: "}), el("span", {text: t.done_note})));
    const cmds = pmCommands(t);
    if (cmds.length) {
      const list = el("ol", {class:"steps"});
      cmds.forEach((c, i) => {
        const pre = el("pre", {}, el("code", {text: cmdShown(c)}));
        const btn = el("button", {class:"copy", type:"button", text:"Copy", "aria-label":"Copy step " + (i + 1)});
        btn.addEventListener("click", () => {
          const ok = () => { btn.textContent = "Copied"; setTimeout(() => btn.textContent = "Copy", 1500); };
          const sel = () => { const r = document.createRange(); r.selectNodeContents(pre); const w = getSelection(); w.removeAllRanges(); w.addRange(r); btn.textContent = "Selected"; };
          try { navigator.clipboard.writeText(c).then(ok, sel); } catch(e){ sel(); }
        });
        // Ticking a step is view state only: kept for this page load, never sent to the hub server.
        const key = t.id + "#" + i, on = stepTicks.has(key);
        const tick = el("input", {type:"checkbox", class:"stepchk", checked: on, "aria-label":"Step " + (i + 1) + " done"});
        const li = el("li", {class: on ? "done" : ""}, tick, el("div", {class:"cmd"}, pre, btn));
        tick.addEventListener("change", () => { if (tick.checked) stepTicks.add(key); else stepTicks.delete(key); li.classList.toggle("done", tick.checked); });
        list.append(li);
      });
      body.append(list);
    }
    { const refs = refsLine(t.refs, "Refs: ", ", "); if (refs) body.append(refs); }
    if (mine) {
      const urg = el("button", {class:"link", type:"button", text: t.urgent ? "Not urgent" : "Mark urgent"});
      // Painted at once. The button stays disabled once sent: the edit is pinned to this card's version, so a second click
      // before the redraw would be refused (409) on its own. It is live again only if the write failed (the undo), and a
      // saved write redraws the card with the new version.
      let flag = !!t.urgent;
      urg.addEventListener("click", () => {
        const on = !flag, card = urg.closest("article");
        const paint = v => { flag = v; urg.textContent = v ? "Not urgent" : "Mark urgent"; if (card) card.classList.toggle("urgent", v); };
        paint(on); urg.disabled = true; status.className = "status"; status.textContent = "";
        writeQuick("/todos/" + seg(t.id) + "/edit", { urgent: on, ...pin(t) }, () => { paint(!on); urg.disabled = false; }, status);
      });
      body.append(el("div", {class:"act"}, urg, el("button", {class:"link", type:"button", text:"Edit", onclick: () => { state.todoEdit.set(t.id, { version: t.version }); render(); }}), delButton("/todos/" + seg(t.id) + "/delete", status, t.version)));
    } else if (t.status === "open") {
      body.append(el("div", {class:"act"}, delButton("/todos/" + seg(t.id) + "/delete", status, t.version)));
    }
    body.append(status);
    return el("article", {class: "t" + (isDone ? " done" : "") + (t.urgent ? " urgent" : ""), id: "todo-" + t.id}, box, body);
  }
  // The card of the owner's own to-do being edited, built once for the edit `ed`. Its tick box waits for
  // Save or Cancel, so a tick cannot redraw the card away from under the edit.
  function todoEditCard(t, ed){
    const isDone = t.status === "done", status = el("span", {class:"status", role:"status"});
    const ti = el("input", {type:"text", "aria-label":"Title", maxlength:"200"}); ti.value = t.title || "";
    const de = el("textarea", {"aria-label":"Details", placeholder:"Details (optional)"}); de.value = t.detail || "";
    const ur = el("input", {type:"checkbox"}); ur.checked = !!t.urgent;
    const save = el("button", {class:"primary", type:"button", text:"Save"});
    save.addEventListener("click", async () => {
      if (!ti.value.trim()) { status.className = "status err"; status.textContent = "The title cannot be empty."; return; }
      save.disabled = true; status.className = "status"; status.textContent = "Saving…";
      try { await hub.post("/todos/" + seg(t.id) + "/edit", { title: ti.value.trim(), detail: de.value.trim(), urgent: ur.checked, ...pinAt(ed.version) }); state.todoEdit.delete(t.id); await refresh().catch(() => {}); render(); }
      catch (e) {
        const msg = await refused(e, ed, () => state.todos.find(y => y.id === t.id && y.from === "you"), cur => [el("p", {class:"reply", text: cur.title || "(untitled)"}), cur.detail ? el("p", {class:"reply", text: cur.detail}) : null]);
        status.className = "status err"; status.textContent = msg; save.disabled = false;
      }
    });
    editParts(ed);
    ed.acts.append(el("label", {class:"urg"}, ur, " Urgent"), save, el("button", {class:"link", type:"button", text:"Cancel", onclick: () => { state.todoEdit.delete(t.id); render(); }}), status);
    return el("article", {class: "t" + (isDone ? " done" : "") + (t.urgent ? " urgent" : ""), id: "todo-" + t.id},
      el("input", {type:"checkbox", class:"chk", id:"t-" + t.id, checked: isDone, disabled: true, "aria-label": "Save or cancel the edit before ticking this"}),
      el("div", {class:"body"}, el("div", {class:"meta"}, el("span", {class:"id", text: t.id})), ed.note, ti, de, ed.theirs, ed.acts));
  }

  const ACTIVE = ["submitted", "review", "questions"];
  const STEPS = [["submitted","Submitted"], ["review","Coordinator review"], ["questions","Needs you"], ["added","In backlog"]];
  const storyQs = id => state.docs.filter(d => d.story === id);

  function goQuestion(qid){
    const d = state.docs.find(x => x.id === qid);
    state.section = "questions"; if (d) state.filter = pmQBucket(d); state.repo = ""; $("#repo").value = ""; state.sel = { kind: "q", id: qid };
    render();
    const n = document.getElementById("q-" + qid); if (n) n.scrollIntoView({block:"start"});
  }
  // A story's card is on Current backlog (its in-progress cards above the table, filed ones below).
  function goStory(sid){
    state.section = "backlog"; state.sfilter = "current"; state.rec = null; state.repo = ""; $("#repo").value = "";
    render();
    const n = document.getElementById("story-" + sid); if (n) n.scrollIntoView({block:"start"});
  }

  // Backlog: Open (with the owner's story cards), Parked, Completed, and the record page a row or New story opens.
  // repo "all" is a scope (an item for every repo), never a menu choice: it shows under every repo.
  // Every repo menu lists the same items, only the real repos (repos/). An old tag maps to the repo
  // whose repos/ doc lists it in `aliases` (none by default); a tag that names no repo (machine)
  // maps to "" and shows only under All.
  function canonRepo(r){ const k = String(r || "").toLowerCase();
    const named = d => String(d.name || d.id);
    const hit = state.repos.find(d => named(d).toLowerCase() === k)
      || state.repos.find(d => Array.isArray(d.aliases) && d.aliases.some(a => String(a).toLowerCase() === k));
    return hit ? named(hit) : ""; }
  const forRepo = (x, r) => !r || String(x.repo || "").toLowerCase() === "all" || canonRepo(x.repo).toLowerCase() === r.toLowerCase();
  const inB = x => forRepo(x, state.brepo);
  // Every repo the machine config knows (repos/), one per name whatever its case; the rows' own tags add no items, so every menu matches.
  function knownRepos(){
    const seen = new Map();
    for (const r of state.repos.map(d => d.name || d.id)) if (r && String(r).toLowerCase() !== "all" && !seen.has(String(r).toLowerCase())) seen.set(String(r).toLowerCase(), String(r));
    return [...seen.values()].sort((a,b) => a.localeCompare(b, [], {sensitivity: "base"}));
  }
  // A view's menu lists only the repos with items in that view (rows), plus the one chosen, so the filter never strands the owner.
  function activeRepos(rows, chosen){
    const has = new Set(rows.map(x => canonRepo(x.repo).toLowerCase()).filter(Boolean)), c = String(chosen || "").toLowerCase();
    return knownRepos().filter(r => has.has(r.toLowerCase()) || r.toLowerCase() === c);
  }
  function fillBrepo(){
    const sel = $("#brepo"), want = ["", ...activeRepos([...state.backlog, ...state.completed], state.brepo)];
    if ([...sel.options].map(o=>o.value).join("|") !== want.join("|")) sel.replaceChildren(...want.map(r => el("option", {value:r, text: r || "All backlogs"})));
    const hit = want.find(r => r && r.toLowerCase() === state.brepo.toLowerCase());
    state.brepo = hit || ""; sel.value = state.brepo;
  }
  function renderBacklog(){
    fillBrepo();
    $("#n-bcur").textContent = state.backlog.length;
    document.querySelectorAll("#stabs .tab").forEach(t => t.setAttribute("aria-selected", String(t.dataset.sf === state.sfilter)));
    if (state.rec) return show([], recView);
    state.sfilter === "parked" ? renderParked() : state.sfilter === "done" ? renderCompleted() : renderCurrent();
  }
  // The backlog and completed views are the server's, one entry per repository (hubState flattens them).
  const prioOf = b => { const n = parseInt(b.priority, 10); return isNaN(n) ? 9 : n; };
  const pkey = b => { const n = parseInt(b.priority, 10); return isNaN(n) ? "-" : String(n); };
  const PRIOS = [["1", "P1"], ["2", "P2"], ["3", "P3"], ["4", "P4"], ["5", "P5"], ["-", "Unpriced"]];
  const STATS = ["open", "blocked", "parked", "pulled"];
  const bsearch = el("input", {type: "search", placeholder: "Search titles and ids", "aria-label": "Search the backlog"});
  const bprioRow = el("div", {class: "row", role: "group", "aria-label": "Priority"}), bstatRow = el("div", {class: "row", role: "group", "aria-label": "Status"});
  const bfil = el("div", {class: "bfil"}, bprioRow, bstatRow, bsearch), bout = el("div"), bnotes = el("div");
  function bchips(row, label, opts, set, key, counts){
    row.replaceChildren(el("span", {class: "lbl", text: label}), ...opts.map(([v, t]) => el("button", {type: "button", class: "fchip", "aria-pressed": String(set.has(v)),
      onclick: () => { set.has(v) ? set.delete(v) : set.add(v); try { localStorage.setItem(key, JSON.stringify([...set])); } catch(e){} render(); }},
      t, el("span", {class: "c", text: String(counts[v] || 0)}))));
  }
  bsearch.addEventListener("input", () => { state.bq = bsearch.value; render(); });
  // A view the server last read more than 3 days ago says since when.
  const staleNote = rows => { const f = pmFresh(rows, Date.now()); return f.kind === "stale" ? " Last read " + when(f.since) + ", more than 3 days ago." : ""; };
  // The owner's stories, on Current backlog: those in progress above the table, those filed or closed below it.
  const bstories = el("div", {}), bfiled = el("div", {});
  function fillStories(){
    const mine = state.stories.filter(inB), active = mine.filter(st => ACTIVE.includes(st.status)), closed = mine.filter(st => !ACTIVE.includes(st.status));
    const need = st => st.status === "questions" ? 1 : 0;
    active.sort((a,b) => (b.urgent ? 1 : 0) - (a.urgent ? 1 : 0) || need(b) - need(a) || String(a.submitted_at||"").localeCompare(String(b.submitted_at||"")));
    closed.sort((a,b) => String(b.added_at||b.closed_at||"").localeCompare(String(a.added_at||a.closed_at||"")));
    bstories.replaceChildren(...(active.length ? [el("h3", {class:"blk", text: "In progress"}), ...active.map(st => drawn(storyCard, st))] : []));
    bfiled.replaceChildren(...(closed.length ? [el("h3", {class:"blk", text: "Filed or closed"}), ...closed.map(st => drawn(storyCard, st))] : []));
  }
  function renderCurrent(){
    fillStories();
    if (!state.backlog.length) { show(["backlog"], bstories, state.gone.backlog ? null : el("div", {class:"empty"}, el("strong", {text: ready ? "Nothing open" : NOT_READY}), ready ? "No repository's backlog has an open record, or no repository is configured on the hub server." : NOT_READY_WHY), bfiled); return; }
    // The filter row stays in place between renders (the search box keeps its focus); only the notes and stories around it are redrawn.
    const list = $("#list");
    bnotes.replaceChildren(...goneNote("backlog"));
    if (list.firstChild !== bnotes || list.childNodes.length !== 5) list.replaceChildren(bnotes, bstories, bfil, bout, bfiled);
    if (bsearch.value !== state.bq) bsearch.value = state.bq;
    pickDetail(fillCurrent());
  }
  // One short row per open item under its priority's heading; the detail beside it has the item's fields and the three
  // buttons that open its record page. Returns what the detail shows.
  const itemRow = (b, kind) => rowCard(kind, b, [el("span", {class:"chip", text: String(b.repo || "")}), STATS.includes(b.status) && b.status !== "open" ? el("span", {class:"chip need", text: b.status}) : null],
    kind === "parked" ? (b.parked_at ? "parked " + when(b.parked_at) : "parked, time unknown") : b.posted_at ? "read " + when(b.posted_at) : "", b.item || b.id);
  function fillCurrent(){
    const q = state.bq.trim().toLowerCase();
    const mine = state.backlog.filter(b => inB(b) && (!q || (String(b.title || "") + " " + String(b.item || b.id)).toLowerCase().includes(q)));
    const st = b => STATS.includes(b.status) ? b.status : "open";
    const count = (rows, f) => rows.reduce((m, b) => (m[f(b)] = (m[f(b)] || 0) + 1, m), {});
    bchips(bprioRow, "Priority", PRIOS, state.bprio, "oq.bprio", count(mine.filter(b => state.bstat.has(st(b))), pkey));
    bchips(bstatRow, "Status", STATS.map(v => [v, v[0].toUpperCase() + v.slice(1)]), state.bstat, "oq.bstat", count(mine.filter(b => state.bprio.has(pkey(b))), st));
    const rows = mine.filter(b => state.bprio.has(pkey(b)) && state.bstat.has(st(b))).sort((a,b) => prioOf(a) - prioOf(b) || String(a.item || a.id).localeCompare(String(b.item || b.id)));
    const at = settle(rows.map(b => ["item", b]));
    if (!rows.length) { bout.replaceChildren(el("div", {class:"empty"}, el("strong", {text: state.backlog.some(inB) ? "Nothing matches these filters" : "Nothing open in this backlog"}), state.backlog.some(inB) ? "Turn on more priorities or statuses, or clear the search." : "Pick another backlog at the top, or All backlogs.")); return null; }
    const posted = rows.map(b => b.posted_at).filter(Boolean).sort().pop();
    bout.replaceChildren(el("p", {class:"unote", text: rows.length + " of " + state.backlog.filter(inB).length + " open items, priority 1 first" + (posted ? "; read " + when(posted) : "") + "." + staleNote(state.backlog)}),
      ...PRIOS.flatMap(([k, t]) => { const rs = rows.filter(b => pkey(b) === k); return rs.length ? [el("h3", {class:"blk", text: t + " · " + rs.length}), ...rs.map(b => drawn(x => itemRow(x, "item"), b))] : []; }));
    return at;
  }
  function renderCompleted(){
    const sel = el("select", {"aria-label": "Period"}, ...[1, 7, 30, 90].map(d => el("option", {value: String(d), text: d === 1 ? "1 day" : d + " days"})));
    sel.value = String(state.period);
    sel.addEventListener("change", e => { state.period = +e.target.value; try { localStorage.setItem("oq.period", String(state.period)); } catch(err){} render(); });
    const head = el("div", {class:"period"}, el("span", {text: "Completed in the last"}), sel);
    const since = Date.now() - state.period * 86400000;
    const rows = state.completed.filter(c => inB(c) && c.done_at && new Date(c.done_at) >= since).sort((a,b) => String(b.done_at).localeCompare(String(a.done_at)));
    if (!state.completed.length) { show(["completed"], head, state.gone.completed ? null : el("div", {class:"empty"}, el("strong", {text: ready ? "Nothing completed" : NOT_READY}), ready ? "No repository's backlog has a closed record the server gives, or no repository is configured on the hub server." : NOT_READY_WHY)); return; }
    if (!rows.length) { show(["completed"], head, el("div", {class:"empty"}, el("strong", {text: "Nothing completed in that period"}), state.period < 90 ? "Pick a longer period." : "Pick another backlog at the top, or All backlogs.")); return; }
    const held = Math.min(...state.completed.map(c => c.days).filter(n => typeof n === "number"));
    const sn = staleNote(state.completed) + (held < state.period ? " The hub server holds the last " + held + " days of completed work." : "");
    const at = settle(rows.map(c => ["done", c]));
    show(["completed"], head, ...(sn ? [el("p", {class:"unote", text: sn.trim()})] : []), rows.map(c => drawn(x => rowCard("done", x, [el("span", {class:"chip", text: String(x.repo || "")})], "done " + when(x.done_at), x.item || x.id), c)));
    pickDetail(at);
  }

  // The effort, scope and body of a record are not in the backlog view: the detail asks for the record (GET /records, the
  // route the record page uses) when it opens, and fills its Effort, Scope and Body in; a failed read says so. The
  // backlog view shortens a long title (kitlib.hubbacklog TITLE_MAX); the record's own summary, when it is not the
  // `shown` title, is put first as Full title, so no title is cut off with no way to read the rest.
  // The read is kept per repo:id (the draw runs on every keystroke in the search box). It is read again when the page's own
  // write to that record drops it (write), when a snapshot read changed what the page shows (refresh clears it; the snapshot
  // does not carry effort, scope or body), or after FACTS_TTL. So an edit made outside this page shows after at most
  // FACTS_TTL. A failed read is not kept.
  const factsCache = new Map(), FACTS_TTL = 60000;
  function recordRead(repo, id){
    const k = repo + ":" + id, hit = factsCache.get(k);
    if (hit && Date.now() - hit.at < FACTS_TTL) return hit.read;
    const read = hub.call("GET", "/records/" + seg(repo) + "/" + seg(id));
    factsCache.set(k, { at: Date.now(), read });
    read.catch(() => { if (factsCache.get(k) && factsCache.get(k).read === read) factsCache.delete(k); });
    return read;
  }
  function recordFacts(repo, id, shown){
    const box = el("div", {class:"rfacts", id: "rf-" + id}, el("p", {class:"status", role:"status", text:"Reading the record…"}));
    (async () => {
      let kids;
      try {
        const d = await recordRead(repo, id);
        const fields = Array.isArray(d.fields) ? d.fields : [];
        const effort = fields.filter(f => f[0] === "effort").map(f => f[1]).join(", ");
        const scope = fields.filter(f => f[0] === "scope").map(f => f[1]).filter(Boolean);
        const full = fields.filter(f => f[0] === "summary").map(f => String(f[1] || "")).join(" ").trim();
        kids = [full && full !== String(shown || "") ? el("p", {class:"kv full"}, el("b", {text:"Full title: "}), full) : null,
                el("p", {class:"kv"}, el("b", {text:"Effort: "}), effort || "none"),
                el("div", {class:"kv"}, el("b", {text:"Scope: "}), scope.length ? el("ul", {class:"scope"}, ...scope.map(x => el("li", {text: String(x)}))) : "none"),
                el("div", {class:"kv"}, el("b", {text:"Body: "}), d.body && String(d.body).trim() ? el("pre", {class:"ctx rbody", text: String(d.body).replace(/\s+$/, "")}) : "none")];
      } catch (e) { kids = [el("p", {class:"status err", role:"status", text:"Cannot read the record: " + why(e)})]; }
      box.replaceChildren(...kids.filter(Boolean));
    })();
    return box;
  }
  // The detail of a completed row: what the server's completed view gives, and a button to its record.
  function doneCard(c){
    const id = c.item || c.id;
    return el("article", {class:"q", id: "done-" + c.id},
      el("div", {class:"meta"}, el("span", {class:"id", text: id}), el("span", {class:"chip ok st-done", text:"Done"}), el("span", {class:"chip", text: String(c.repo || "")}), c.done_at ? el("span", {text: "done " + when(c.done_at)}) : null),
      el("h2", {text: c.title || "(untitled)"}), recordFacts(c.repo, id, c.title),
      el("div", {class:"act"}, el("button", {class:"primary", type:"button", text:"Open the record", onclick: () => openRecord(c.repo, id)})));
  }
  // The detail of a backlog row (open or parked): its fields from the server's backlog view, and the three buttons that
  // open its record page: Edit fields and Edit body with that editor open, Retire with the record page's delete form open.
  function itemCard(b, parked){
    const id = b.item || b.id, age = ageOf(b.parked_at), q = b.q ? state.docs.find(d => d.id === b.q) : null;
    const kv = (k, v) => v == null || v === "" ? null : el("p", {class:"kv"}, el("b", {text: k + ": "}), String(v));
    return el("article", {class: "q" + (parked ? " pk" : ""), id: (parked ? "pk-" : "item-") + b.id},
      el("div", {class:"meta"}, el("span", {class:"id", text: id}), el("span", {class:"chip", text: String(b.repo || "")}),
        parked ? (age ? el("span", {class:"age" + (b.old ? " old" : ""), title: "Parked " + when(b.parked_at) + (PARKED_FROM[b.parked_at_from] || ""), text: age}) : el("span", {class:"age", text:"parked, time unknown"})) : null),
      el("h2", {text: b.title || "(untitled)"}),
      kv("Priority", b.priority == null ? "none" : b.priority), kv("Status", b.status), kv("Branch", b.branch), kv("Session", b.session), recordFacts(b.repo, id, b.title),
      b.q ? el("div", {class:"links"}, q ? el("button", {class:"link", type:"button", text: q.id + ": " + (q.title || ""), onclick: () => goQuestion(q.id)}) : el("span", {class:"refs", text: b.q})) : parked ? el("div", {class:"refs", text:"No question linked"}) : null,
      el("div", {class:"act"},
        el("button", {class:"primary", type:"button", text:"Edit fields", onclick: () => openRecord(b.repo, id, "fields")}),
        el("button", {class:"link", type:"button", text:"Edit body", onclick: () => openRecord(b.repo, id, "body")}),
        el("button", {class:"link danger", type:"button", text:"Retire", onclick: () => openRecord(b.repo, id, "retire")})));
  }

  function storyCard(st){
    const live = ACTIVE.includes(st.status);
    const stat = {
      submitted: el("span", {class:"chip", text:"Submitted"}),
      review: el("span", {class:"chip", text:"In review"}),
      questions: el("span", {class:"chip need", text:"Needs you"}),
      added: el("span", {class:"chip ok", text: st.backlog_id ? "Added as " + st.backlog_id : "Added"}),
      declined: el("span", {class:"chip", text:"Not added"}),
      withdrawn: el("span", {class:"chip", text:"Withdrawn"})
    }[st.status] || el("span", {class:"chip", text: st.status || "?"});
    const parts = [el("div", {class:"meta"},
      st.urgent && live ? el("span", {class:"chip urgent st-urgent", text:"Urgent"}) : null,
      el("span", {class:"id", text: st.id}),
      st.repo ? el("span", {class:"chip", text: st.repo}) : null, stat,
      st.submitted_at ? el("span", {text: "submitted " + when(st.submitted_at)}) : null,
      st.added_at ? el("span", {text: "added " + when(st.added_at)}) : null),
      el("h2", {text: st.title || "(untitled)"})];
    if (st.story) parts.push(el("p", {class:"ctx", text: st.story}));
    const idx = STEPS.findIndex(x => x[0] === st.status);
    if (idx >= 0) parts.push(el("div", {class:"flow", "aria-label":"Progress"}, ...STEPS.map((x, i) => el("span", {class: i === idx ? "on" : i < idx ? "past" : "", text: x[1]}))));
    const who = st.reviewer || (st.repo ? "the " + st.repo + " coordinator" : "the coordinator");
    const line = {
      submitted: "Waiting for " + who + " to take it up.",
      review: "With " + who + " for review.",
      questions: "Follow-up questions from " + who + " are waiting in Questions.",
      added: "Filed in the " + (st.repo || "") + " backlog" + (st.backlog_id ? " as " + st.backlog_id : "") + ".",
      declined: "Not added" + (st.closed_note ? ": " + st.closed_note : "."),
      withdrawn: "You withdrew this story."
    }[st.status];
    if (line) parts.push(el("div", {class:"status", text: line}));
    if (st.review_note) parts.push(el("div", {class:"ans"}, el("div", {}, el("b", {text: "Coordinator: "}), st.review_note)));
    const qs = storyQs(st.id);
    if (qs.length) parts.push(el("div", {class:"links"}, el("span", {class:"status", text:"Follow-ups:"}),
      ...qs.map(d => el("button", {class:"link", type:"button", text: d.id + (d.status === "open" ? " (answer)" : d.status === "answered" ? " (submitted)" : d.status === "done" ? " (done)" : " (logged)"), onclick: () => goQuestion(d.id)}))));
    if (st.status === "submitted") {
      const status = el("span", {class:"status", role:"status"});
      const w = el("button", {class:"link", type:"button", text:"Withdraw"});
      w.addEventListener("click", async () => {
        w.disabled = true;
        try { await write("/stories/" + seg(st.id) + "/withdraw", {}); }
        catch (e) { status.className = "status err"; status.textContent = "Not saved: " + why(e) + "."; w.disabled = false; }
      });
      parts.push(el("div", {class:"act"}, w, status));
    }
    return el("article", {class: "q" + (live ? "" : " logged") + (st.urgent && live ? " urgent" : ""), id: "story-" + st.id}, ...parts);
  }

