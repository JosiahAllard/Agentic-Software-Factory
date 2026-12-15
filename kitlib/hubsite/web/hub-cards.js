  // ---- A pending approval (docs/hub-approvals.md "approvals/A-NNN"): the change an agent asks to make, as the diff the
  // server stored, or for kind "op" the one run of a delegated operation it asks for: the operation, what it does and the
  // exact line it runs, `run D-nnn` and then one NAME=VALUE a line, with no base commit and no diff (docs/delegations.md
  // "Hub approvals"); its `what` is the agent's note, which no signature covers, and is labelled so; an onboarding request
  // names the launcher.repos entry it adds above its diff, and a change of the PM repository's policy file what it widens
  // (`widens`, the server's lines from the signed content); and the owner's Approve
  // and Deny. They are usable only in a strong session (snapshot `strong`); the decide route checks that itself, and its
  // refusal is shown in the server's words.
  function approvalCard(d){
    const status = el("span", {class:"status", role:"status", text: state.strong ? "" : "Approve and Deny need a strong session: log in through Cloudflare Access and open its pairing link in this browser."});
    const op = d.kind === "op";
    const diff = (Array.isArray(d.diff) ? d.diff : []).map(l => String(l).replace(/\r?\n$/, "")).join("\n");
    const words = typeof d.line === "string" && d.line ? d.line.split(" ") : [];
    // an onboarding request's launcher.repos entry, which its approval adds before the change is applied (signed)
    const onboard = d.onboard && typeof d.onboard === "object" ? d.onboard : null;
    const widens = Array.isArray(d.widens) ? d.widens.map(String) : [];
    const body = op
      ? [el("div", {class:"refs", text: "runs " + String(d.op || "?")}),
         d.what ? el("p", {class:"ctx", text: "The agent's note, not signed: " + String(d.what)}) : null,
         el("div", {class:"cmd"}, el("pre", {class:"diff", text: words.length ? [words.slice(0, 2).join(" "), ...words.slice(2)].join("\n") : "(no line stored)"}))]
      : [el("div", {class:"refs", text: "on " + String(d.head || "?") + (d.branch ? ", committed on branch " + String(d.branch) : "")}),
         onboard ? el("p", {class:"ctx", text: "Adds launcher.repos " + String(onboard.name) + " = " + String(onboard.path)}) : null,
         ...widens.map(line => el("p", {class:"ctx", text: line})),
         el("div", {class:"cmd"}, el("pre", {class:"diff", text: diff || "(no diff stored)"}))];
    const decide = decision => async () => {
      for (const b of btns) b.disabled = true;
      try { await write("/approvals/" + seg(d.id) + "/decide", { decision, if_version: d.version }); }
      catch (e) { status.className = "status err"; status.textContent = "Not decided: " + (e.status === 403 && e.said ? e.said : why(e)) + "."; for (const b of btns) b.disabled = false; }
    };
    const btns = [el("button", {class:"primary", type:"button", text:"Approve", disabled: !state.strong, onclick: decide("approve")}),
                  el("button", {class:"link", type:"button", text:"Deny", disabled: !state.strong, onclick: decide("deny")})];
    const pending = d.status === "pending";
    return el("article", {class: pending ? "q urgent" : "q", id: "approval-" + d.id},
      el("div", {class:"meta"}, el("span", {class:"chip need", text: op ? "Run approval" : "Approval"}), el("span", {class:"id", text: d.id}),
        d.repo ? el("span", {class:"chip", text: op && d.repo === "*" ? "any repository" : String(d.repo)}) : null, d.created_at ? el("span", {text: "asked " + when(d.created_at)}) : null),
      el("h2", {text: d.title ? String(d.title) : "(untitled)"}),
      d.reason ? el("p", {class:"ctx", text: String(d.reason)}) : null,
      attachBlock(d),
      ...body,
      pending ? el("div", {class:"act"}, ...btns, status)
        : el("p", {class:"status", role:"status", text: (APPROVAL_SAID[d.status] || String(d.status || "Decided")) + (d.decided_at ? " " + when(d.decided_at) : "") + "."}));
  }

  // A question the owner has answered takes a new answer: one waiting for its asker, and one the hub filed into its record,
  // read by its asker or not (the server files the new answer again, and reopens one the hub marked done).
  const reanswerable = d => d.status === "answered" || d.status === "filed" || hubDone(d);
  // Who reads a filed answer: the session that asked it; with none named, nobody (it stays on the owner's hub).
  const filedFor = d => typeof d.from === "string" && d.from && d.from !== "you" ? d.from : "";
  function card(d){
    const opts = Array.isArray(d.options) ? d.options : [];
    const rec = Number.isInteger(d.recommended) ? d.recommended : 0;
    if (sent.has(d.id) && sent.get(d.id) !== asIs(d)) sent.delete(d.id);
    // The lists now hold the changed question: the refusal's line is the one about the question as it is now.
    if (unread.has(d.id) && unread.get(d.id) !== asIs(d)) { unread.delete(d.id); if (said.has(d.id)) said.set(d.id, CHANGED); }
    const editable = !sent.has(d.id) && (d.status === "open" || (reanswerable(d) && state.editing.has(d.id)));
    const head = el("div", {class:"meta"},
      d.urgent ? el("span", {class:"chip urgent st-urgent", text:"Urgent"}) : null,
      el("span", {class:"id", text: d.id}),
      d.repo ? el("span", {class:"chip", text: d.repo}) : null,
      !qBound(d) && typeof d.class === "string" && d.class ? el("span", {class:"chip", text: "class: " + d.class}) : null,
      d.from ? el("span", {text: "from " + d.from}) : null,
      d.story ? el("button", {class:"link", type:"button", text: "story: " + (state.stories.find(x => x.id === d.story)?.title || d.story), onclick: () => goStory(d.story)}) : null,
      d.asked_at ? el("span", {text: "asked " + when(d.asked_at)}) : null,
      pmQBucket(d) === "other" ? el("span", {class:"chip need", text: "status: " + String(d.status)}) : null
    );
    const parts = [head, el("h2", {text: d.title || "(untitled)"})];
    if (d.context) parts.push(el("p", {class:"ctx"}, ...linkText(d.context, d.repo)));
    parts.push(attachBlock(d));
    const replies = inboxFor(d.id);
    if (replies.length) parts.push(el("div", {class:"links"}, el("button", {class:"link", type:"button", text: (replies.some(m => !m.read) ? "New answer" : "The answer") + (replies.length > 1 ? "s (" + replies.length + ")" : "") + " in the Inbox", onclick: () => goInbox(d.id)})));
    parts.push(refsLine(d.refs, "Refs: ", ", "));

    if (editable) {
      const draft = readDraft(d.id) || (d.answer ? {choice: d.answer.choice, note: d.answer.note || "", standing: !!d.standing} : {choice: null, note: ""});
      const name = "q-" + d.id;
      const fs = el("fieldset", {}, el("legend", {text: "Options for " + d.id}));
      const radios = [];
      opts.forEach((o, i) => {
        const input = el("input", {type:"radio", name, value: String(i), id: name + "-" + i, checked: draft.choice === i});
        radios.push(input);
        input.addEventListener("change", () => { draft.choice = i; saveDraft(d.id, draft); btn.disabled = false; });
        fs.append(el("label", {class:"opt", for: name + "-" + i}, input,
          el("span", {class:"ol"}, ...(o.label ? linkText(o.label, d.repo) : ["Option " + (i+1)]), i === rec ? el("span", {class:"chip rec", text:"Recommended"}) : null),
          o.description ? el("span", {class:"od"}, ...linkText(o.description, d.repo)) : null));
      });
      const otherIn = el("input", {type:"radio", name, value:"other", id: name + "-other", checked: draft.choice === "other"});
      otherIn.addEventListener("change", () => { draft.choice = "other"; saveDraft(d.id, draft); btn.disabled = !draft.note.trim(); });
      fs.append(el("label", {class:"opt", for: name + "-other"}, otherIn, el("span", {class:"ol", text:"Something else"}), el("span", {class:"od", text:"Write your answer in the note below."})));
      const note = el("textarea", {id: name + "-note", placeholder: "Note for its asker, sent with your answer (optional; required for Something else)"});
      note.value = draft.note || "";
      note.addEventListener("input", () => { draft.note = note.value; saveDraft(d.id, draft); if (draft.choice === "other") btn.disabled = !note.value.trim(); });
      // A bound question's box: the answer is also a standing rule, which its asker logs in the rulebook.
      const keep = qBound(d) ? el("input", {type:"checkbox", id: name + "-standing", checked: draft.standing === true}) : null;
      if (keep) keep.addEventListener("change", () => { draft.standing = keep.checked; saveDraft(d.id, draft); });
      const status = el("span", {class: "status" + (said.has(d.id) ? " err" : ""), role:"status", text: said.get(d.id) || ""});
      const btn = el("button", {class:"primary", type:"button", text: reanswerable(d) ? "Save new answer" : "Send answer"});
      btn.disabled = draft.choice == null || (draft.choice === "other" && !draft.note.trim());
      const send = async () => {
        btn.disabled = true; said.delete(d.id); unread.delete(d.id); status.className = "status"; status.textContent = "Sending…";
        try {
          // The choice is the option's place in the list, or "other" with a note; the server writes the label and the time.
          await hub.post("/questions/" + seg(d.id) + "/answer", { ...answerBody(d, draft), ...pin(d) });
          // Sent: the card says so at once and offers no second send (which the server would refuse), and the lists
          // are read again behind it, as writeQuick does. The read draws the answer; if the lists cannot be read the
          // card is still the question from before the answer, and says the answer was sent.
          clearDraft(d.id); state.editing.delete(d.id); sent.set(d.id, asIs(d)); reading.add(d.id); render();
          refresh().then(() => { reading.delete(d.id); if (sent.delete(d.id)) render(); },     // drawn by the read, or as read
            () => { reading.delete(d.id); render(); });
        } catch (e) {
          // The question changed meanwhile: the lists are read again, so the card is the question as it is now
          // (and names its new version on the next send), with the draft still in it. If they cannot be read,
          // the card is still the old question and its line says so, until a later read brings the new one.
          if (e.status === 409) { said.set(d.id, CHANGED); await refresh().catch(() => { unread.set(d.id, asIs(d)); said.set(d.id, CHANGED_UNREAD); }); render(); return; }
          status.className = "status err";
          status.textContent = "Not sent: " + why(e) + ". Your draft is kept; try again.";
          btn.disabled = false;
        }
      };
      btn.addEventListener("click", send);
      // The number keys (see the keydown handler): key n picks option n, the key after the last option is Something else.
      // The same pick as a click on the radio; the keys also send through this card's own button.
      const picks = [...radios, otherIn].slice(0, 9);
      fs.pick = n => {
        const r = picks[n - 1]; if (!r) return false;
        for (const x of picks) x.checked = x === r;
        draft.choice = r === otherIn ? "other" : n - 1; saveDraft(d.id, draft);
        btn.disabled = draft.choice === "other" && !draft.note.trim();
        r.focus(); return true;
      };
      fs.send = btn; fs.go = send;
      const acts = el("div", {class:"act"}, btn, status);
      acts.append(el("span", {class:"keys", text: ""}, ...keyHint(picks.length)));
      if (reanswerable(d)) acts.append(el("button", {class:"link", type:"button", text:"Cancel", onclick: () => { state.editing.delete(d.id); clearDraft(d.id); said.delete(d.id); unread.delete(d.id); render(); }}));
      // An open question the owner does not mean to answer is withdrawn: it leaves the hub.
      else acts.append(delButton("/questions/" + seg(d.id) + "/delete", status, d.version, "Withdraw", "withdrawn"));
      parts.push(fs, note);
      if (keep) parts.push(el("label", {class:"opt", for: name + "-standing"}, keep, el("span", {class:"ol", text:"Make this a standing rule"}), el("span", {class:"od", text:"Its asker logs it in the rulebook, so the same question is not asked again."})));
      parts.push(acts);
    } else if (sent.has(d.id)) {
      parts.push(el("p", {class:"gone", role:"status", text: reading.has(d.id) ? SENT_READING : SENT_UNREAD}));
    } else if (d.answer) {
      const a = d.answer;
      const pick = a.choice === "other" ? "Something else" : (a.label || opts[a.choice]?.label || "—");
      parts.push(el("div", {class:"ans"},
        el("div", {}, el("b", {text: "Your answer: "}), pick, a.choice === rec ? " (the recommendation)" : ""),
        a.note ? el("div", {text: a.note}) : null,
        el("div", {class:"status", text: (a.at ? "Submitted " + when(a.at) : "") + (d.status === "logged" ? " · logged" : hubDone(d) ? " · filed in " + (d.record && typeof d.record.id === "string" ? d.record.id : "its record") + " · done by the hub once " + (filedFor(d) || "its asker") + " had it" : d.status === "done" ? " · done, no ruling needed" : d.status === "filed" ? " · filed in " + (d.record && typeof d.record.id === "string" ? d.record.id : "its record") + (filedFor(d) ? " · waiting for " + filedFor(d) + " to read it" : " · no asker: it stays here") : qBound(d) ? " · waiting to be filed in " + (typeof d.record.id === "string" ? d.record.id : "its record") : " · waiting for its asker to log it") + (qBound(d) && d.standing ? " · a standing rule, for its asker to log" : "")})
      ));
      if (canPromote(d)) {
        // A filed answer made a standing rule afterwards: the answer route with standing and no choice.
        const st = el("span", {class:"status", role:"status"});
        const go = el("button", {class:"link", type:"button", text:"Make it a standing rule"});
        go.addEventListener("click", async () => {
          go.disabled = true; st.className = "status"; st.textContent = "Sending…";
          try { await hub.post("/questions/" + seg(d.id) + "/answer", { standing: true, ...pin(d) }); await refresh().catch(() => {}); render(); }
          catch (e) { st.className = "status err"; st.textContent = "Not sent: " + why(e) + "."; go.disabled = false; }
        });
        parts.push(el("div", {class:"act"}, go, st));
      }
      if (reanswerable(d)) parts.push(el("div", {class:"act"}, el("button", {class:"link", type:"button", text:"Change answer", onclick: () => { state.editing.add(d.id); render(); }})));
    } else if (d.status === "done" && d.done_by === "hub-ended") {
      // The hub closed it because its record ended: nothing waits on an answer, so none is asked for.
      parts.push(el("div", {class:"ans"}, el("div", {class:"status", text: (d.done_why || "its record ended") + ", no answer needed"})));
    }
    return el("article", {class: "q " + d.status + (d.urgent ? " urgent" : ""), id: "q-" + d.id}, ...parts);
  }


  // ---- Attachments (docs/hub-records.md "Attachments"): the files a question, to-do or approval carries, shown by kind.
  // An image is fetched once and kept as an object URL by blob id, so a redraw loads nothing again (the answers are
  // no-store); a text is fetched only when its details is opened; a PDF is a plain link to the read route with download,
  // never fetched on a draw (the same-origin navigation carries the session cookie). A blob the hub does not have (items
  // sync, files do not) shows its name with "not on this machine". draw() (hub-core.js) calls attachSweep after each draw,
  // which revokes the object URL of every blob that draw did not show.
  const attachUrls = new Map();       // blob id -> {url}, {gone: true} after a 404, or {busy: promise} while it loads
  const attachTexts = new Map();      // blob id -> a promise of its text (null after a 404)
  const attachOpen = new Set();       // the text attachments the owner opened: open again after a redraw
  const attachUsed = new Set();       // the blob ids the draw now running showed
  const ATTACH_GONE = "not on this machine";
  const attachHref = id => hub.base + "/attachments?id=" + encodeURIComponent(id);
  const attachSize = n => !Number.isFinite(n) ? "" : n < 1024 ? n + " B" : n < 1048576 ? Math.round(n / 1024) + " KB" : (n / 1048576).toFixed(1) + " MB";
  // The blob's answer, or null when the hub has no such file; any other refusal throws.
  async function attachFetch(id){
    const r = await fetch(attachHref(id), {credentials: "same-origin", cache: "no-store", redirect: "manual"});
    if (r.status === 404) return null;
    if (!r.ok) throw new Error("the hub server answered " + r.status);
    return r;
  }
  const attachGone = a => el("p", {class:"att gone", text: a.name + ": " + ATTACH_GONE});
  function attachImage(a){
    const img = el("img", {alt: a.name});
    const link = el("a", {target: "_blank", rel: "noopener", title: "Open " + a.name + " full size"}, img);
    const box = el("figure", {class:"att att-img"}, link, el("figcaption", {text: a.name + " · " + attachSize(a.bytes)}));
    const show = got => { if (!got) return; if (got.gone) box.replaceChildren(attachGone(a)); else { img.src = got.url; link.href = got.url; } };
    let held = attachUrls.get(a.id);
    if (!held) {
      held = {busy: attachFetch(a.id).then(async r => r ? {url: URL.createObjectURL(await r.blob())} : {gone: true})
        .then(got => { attachUrls.set(a.id, got); return got; }, () => { attachUrls.delete(a.id); return null; })};
      attachUrls.set(a.id, held);
    }
    if (held.busy) held.busy.then(show); else show(held);
    return box;
  }
  function attachText(a){
    const pre = el("pre", {class:"att-text"});
    const det = el("details", {class:"att", open: attachOpen.has(a.id)}, el("summary", {text: a.name + " · " + attachSize(a.bytes)}), pre);
    const fill = () => {
      if (!attachTexts.has(a.id)) attachTexts.set(a.id, attachFetch(a.id).then(r => r ? r.text() : null).catch(e => { attachTexts.delete(a.id); throw e; }));
      if (!pre.textContent) pre.textContent = "Loading…";
      attachTexts.get(a.id).then(t => { if (t === null) det.replaceWith(attachGone(a)); else pre.textContent = t; },
                                 e => { pre.textContent = "Not loaded: " + why(e) + "."; });
    };
    det.addEventListener("toggle", () => { if (det.open) { attachOpen.add(a.id); fill(); } else attachOpen.delete(a.id); });
    if (det.open) fill();
    return det;
  }
  const attachPdf = a => el("p", {class:"att att-file"}, el("a", {href: attachHref(a.id), download: a.name, text: a.name}), " · PDF, " + attachSize(a.bytes));
  // The attachments block of item d, or null when it has none.
  function attachBlock(d){
    const list = (Array.isArray(d.attachments) ? d.attachments : []).filter(a => a && typeof a.id === "string" && typeof a.name === "string");
    if (!list.length) return null;
    return el("div", {class:"atts"}, ...list.map(a => {
      attachUsed.add(a.id);
      return a.type === "image" ? attachImage(a) : a.type === "text" ? attachText(a) : attachPdf(a);
    }));
  }
  // After a draw: the object URL and the text of every blob it did not show are dropped (one still loading is kept).
  function attachSweep(){
    for (const [id, held] of attachUrls) if (!attachUsed.has(id) && !held.busy) { if (held.url) URL.revokeObjectURL(held.url); attachUrls.delete(id); }
    for (const id of [...attachTexts.keys()]) if (!attachUsed.has(id)) attachTexts.delete(id);
    attachUsed.clear();
  }
