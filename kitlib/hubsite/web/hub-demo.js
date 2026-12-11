  // ---- Demo reviewers: the people the demo listener lets in (docs/hub-records.md "Demo reviewers"), each an email
  // the owner adds here, the pseudonym the hub drew for it, and the projects that reviewer may see. The list is not in
  // the snapshot: GET /demo/reviewers (the owner's route) reads it each time the section is shown and after each
  // change. POST /demo/reviewers adds one, POST /demo/reviewers/<name>/projects sets its projects and
  // POST /demo/reviewers/<name>/delete removes it; a refusal (invalid, conflict, not_found, store, unavailable) is said
  // under the control it came from in the server's words, and the section reads again. A reviewer logs in through the
  // demo's own Cloudflare Access application, never the hub's (docs/hub-serving.md "The demo listener").
  // got: GET /demo/reviewers's answer; said: the last change's answer by row id ("add", or a reviewer's name).
  const revs = { got: null, err: "", read: false, busy: false, said: new Map(), email: "", projects: "" };
  // The projects box: names split on commas and spaces, empty ones dropped (the server checks each name).
  const projectList = s => String(s || "").split(/[\s,]+/).filter(Boolean);
  async function readReviewers(){
    if (revs.busy) return;
    revs.busy = true;
    try { revs.got = await hub.call("GET", "/demo/reviewers"); revs.err = ""; }
    catch (e) { revs.got = null; revs.err = (e && e.message) || "no reason given"; }
    finally { revs.busy = false; revs.read = true; }
    if (state.section === "reviewers") render();
  }
  async function changeReviewer(id, path, body, done){
    revs.said.delete(id);
    try { await hub.post(path, body); revs.said.set(id, done); if (id === "add") revs.email = revs.projects = ""; }
    catch (e) { revs.said.set(id, "Not done: " + ((e && e.message) || "no reason given")); }
    await readReviewers();
  }
  const revSaid = id => revs.said.has(id) ? el("p", {class: "status", role: "status", id: "rev-" + id + "-status", text: revs.said.get(id)}) : null;
  function renderReviewers(){
    if (!revs.read && !revs.busy) readReviewers();
    const rows = revs.got && Array.isArray(revs.got.reviewers) ? revs.got.reviewers : [];
    const email = el("input", {type: "email", id: "rev-add-email", "aria-label": "Reviewer's email", placeholder: "email", disabled: !ready,
      oninput: e => { revs.email = e.target.value; }});
    email.value = revs.email;
    const projects = el("input", {type: "text", id: "rev-add-projects", "aria-label": "Projects the reviewer may see", placeholder: "projects, comma-separated", disabled: !ready,
      oninput: e => { revs.projects = e.target.value; }});
    projects.value = revs.projects;
    const add = el("div", {class: "act", id: "rev-add"}, email, projects,
      el("button", {type: "button", id: "rev-add-go", text: "Add", disabled: !ready,
        onclick: () => changeReviewer("add", "/demo/reviewers", {email: email.value.trim(), projects: projectList(projects.value)}, "Added: the reviewer can log in to the demo now.")}));
    const row = r => {
      const name = String(r.name), box = el("input", {type: "text", id: "rev-" + name + "-projects", "aria-label": "Projects " + name + " may see", disabled: !ready});
      box.value = (Array.isArray(r.projects) ? r.projects : []).join(", ");
      return el("div", {class: "setrow", id: "rev-" + name},
        el("strong", {text: name}), el("span", {class: "chip", text: String(r.email || "")}),
        el("div", {class: "act"}, box,
          el("button", {type: "button", id: "rev-" + name + "-save", text: "Save projects", disabled: !ready,
            onclick: () => changeReviewer(name, "/demo/reviewers/" + seg(name) + "/projects", {projects: projectList(box.value)}, "Saved.")}),
          el("button", {type: "button", class: "link", id: "rev-" + name + "-delete", text: "Remove", disabled: !ready,
            onclick: () => changeReviewer(name, "/demo/reviewers/" + seg(name) + "/delete", {}, "Removed: the demo refuses " + name + " from now on.")})),
        revSaid(name));
    };
    show([], el("h3", {class: "sch-group", text: "Demo reviewers"}),
      el("p", {class: "sch-line", text: "Each reviewer logs in to the demo through its own Cloudflare Access application and sees only the projects named here. Agents and logs see the name, never the email."}),
      revs.err ? el("p", {class: "gone", role: "status", id: "rev-error", text: "The reviewer list could not be read: " + revs.err}) : null,
      add, revSaid("add"),
      !revs.got && !revs.err ? el("div", {class: "empty"}, el("strong", {text: "Reading the reviewer list…"}))
        : revs.got && !rows.length ? el("div", {class: "empty", id: "rev-none"}, el("strong", {text: "No reviewer yet: the demo lets nobody in"}))
        : rows.map(row));
  }
