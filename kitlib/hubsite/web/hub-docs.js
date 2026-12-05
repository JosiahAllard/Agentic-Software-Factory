  // Docs: the agents' documents (pages/<id>), listed as text like every other card. A body (page_html/<id>) is
  // agent-written html, read from the server (GET /api/v1/pages/<id>) when it is opened: it is shown only in the
  // reader's one frame, made below with a sandbox that grants nothing (no scripts, no forms, no same-origin, no
  // navigation of the page) and a policy in front of the body that blocks its own loads (inline styles and data:
  // images and media only). A clicked link still navigates the frame itself, outside this policy (the sandbox still holds
  // there); docs/action-hub.md says what that leaves open.
  const DOC_CSP = "<meta http-equiv=\"Content-Security-Policy\" content=\"default-src 'none'; style-src 'unsafe-inline'; img-src data:; media-src data:; form-action 'none'; base-uri 'none'\">";
  // A srcdoc document's base URL is the hub page's, so a bare href="#x" is a link to the hub page plus #x: the
  // frame navigated away instead of scrolling (and :target never matched). Spelled about:srcdoc#x it is the
  // frame's own address, so the browser scrolls and sets :target. The sandbox and the policy are untouched.
  const docFragments = html => html.replace(/(<(?:a|area)\b[^<>]*?\shref\s*=\s*["'])#/gi, "$1about:srcdoc#");
  // Text that names a document, as nodes: an http(s) URL is a link, and so is a word that is a listed document's id
  // (to the hub at #doc=<id>); both open in a new tab. Every other piece, and any URL of another scheme, is a text
  // node. A link is made only with el(), from the parsed URL's own href or the encoded id: never from markup.
  // A repo file path is a link to the repository's own host (never to the hub, which serves no file by path) when
  // the repo's entry holds a web address (web, branch, top: the names at its root on the main branch) and the path
  // has a known extension, no empty, . or .. part, and a first part that is one of those names; else it is text.
  const PATH_EXT = /\.(?:md|py|json|html|css|js|txt|yml|yaml|toml|ps1|sh)$/i;
  function repoEntry(repo){
    const k = String(repo || "").toLowerCase(); if (!k) return null;
    const named = d => String(d.name || d.id).toLowerCase();
    const hit = state.repos.find(d => named(d) === k) || state.repos.find(d => Array.isArray(d.aliases) && d.aliases.some(a => String(a).toLowerCase() === k));
    return hit && typeof hit.web === "string" && typeof hit.branch === "string" && Array.isArray(hit.top) ? hit : null;
  }
  // The address of path in ent, or null; the web address must still parse as a secure web address of no other scheme.
  function repoHref(ent, path){
    const parts = path.split("/");
    if (!PATH_EXT.test(path) || parts.length < 2 || parts.some(p => !p || p === "." || p === "..") || !ent.top.includes(parts[0])) return null;
    try { const u = new URL(ent.web); if (u.protocol !== "http" + "s:" || u.username || u.password || u.search || u.hash) return null; }
    catch (e) { return null; }
    const enc = a => a.split("/").map(encodeURIComponent).join("/");
    return ent.web.replace(/\/+$/, "") + "/blob/" + enc(ent.branch) + "/" + enc(path);
  }
  function linkText(text, repo){
    const s = String(text == null ? "" : text), ids = new Set(state.pages.map(p => p.id)), out = [], ent = repoEntry(repo);
    let last = 0, m;
    const WEB = "http";   // in parts: the page text holds no literal web address (PageTextTest)
    const re = /https?:\/\/[^\s<>"'`]+|[A-Za-z0-9._-]+(?:\/[A-Za-z0-9._-]+)+|[A-Za-z0-9][A-Za-z0-9._-]*/g;
    const link = (href, label) => el("a", {href, target:"_blank", rel:"noopener noreferrer", text: label});
    while ((m = re.exec(s))) {
      let tok = m[0].replace(/[.,;:!?)\]]+$/, ""), node = null;
      if (/^https?:/i.test(tok)) { try { const u = new URL(tok); if (u.protocol === WEB + ":" || u.protocol === WEB + "s:") node = link(u.href, tok); } catch (e) {} }
      else if (ids.has(tok)) node = link("#doc=" + encodeURIComponent(tok), tok);
      else if (ent && tok.includes("/") && repoHref(ent, tok)) node = link(repoHref(ent, tok), tok);
      // Linked only as a whole word: not inside a path (kitlib/design), a name or a longer token.
      const before = s[m.index - 1], after = s[m.index + tok.length];
      if (node && !/^https?:/i.test(tok) && !((before === undefined || /[\s(\["'`<,;:]/.test(before)) && (after === undefined || /[\s)\]"'`>,;:!?.]/.test(after)))) node = null;
      if (!node) continue;
      if (m.index > last) out.push(s.slice(last, m.index));
      out.push(node); last = m.index + tok.length; re.lastIndex = last;
    }
    if (last < s.length) out.push(s.slice(last));
    return out;
  }
  // A card's refs, kept as keptRefs keeps them: a ref that is a listed document's id is a button that opens it
  // in the reader, and any other ref is text. lead goes before them and sep between them.
  function refsLine(refs, lead, sep){
    const kept = keptRefs(refs); if (!kept.length) return null;
    const ids = new Set(state.pages.map(p => p.id)), kids = lead ? [lead] : [];
    const open = r => { const b = el("button", {class:"link", type:"button", text: r, title: "Read document " + r}); b.addEventListener("click", () => openDoc(r, b)); return b; };
    kept.forEach((r, i) => { if (i) kids.push(sep); kids.push(ids.has(r) ? open(r) : r); });
    return el("div", {class:"refs"}, ...kids);
  }
  // docOpen is the id in the reader, docFrom the button that opened it (the focus goes back to it), and docAsk
  // counts the reads, so a body that arrives after its reader was closed or opened on another is dropped.
  let docOpen = null, docFrom = null, docAsk = 0;
  function renderDocs(){
    fillRepos(state.pages);
    const rows = state.pages.filter(p => inR(p) && inId(p));
    if (!rows.length) {
      const msg = ["No documents yet", "An agent's document (a plan, research, a visual choice) shows here once an agent publishes it (hub.py pages publish, or the hub_page_publish tool)."];
      if (ready && (state.idq.trim() || state.repo) && state.pages.length) { msg[0] = state.idq.trim() ? "No match for \"" + state.idq.trim() + "\"" : "No documents for this repo"; msg[1] = "Clear the id box or pick All repos to see every document."; }
      show([], el("div", {class:"empty"}, el("strong", {text: ready ? msg[0] : NOT_READY}), ready ? msg[1] : NOT_READY_WHY));
      return;
    }
    // The tree is built from the rows the repo menu and the search box leave, so its counts are those of what they find.
    docUiLoad();
    const tree = docTree(rows), searching = !!state.idq.trim();
    if (!docNodeIn(tree, docUi.node)) docUi.node = [];
    const nodeRows = rows.filter(p => docInNode(p, docUi.node));
    // This week and Earlier, by the document's last change (updated_at, else at); one with no time stated is Earlier.
    const week = Date.now() - 7 * 86400000, recent = p => { const t = new Date(p.updated_at || p.at); return !isNaN(t) && t >= week; };
    const groups = [["This week", nodeRows.filter(recent)], ["Earlier", nodeRows.filter(p => !recent(p))]].filter(g => g[1].length);
    const at = settle(groups.flatMap(g => g[1].map(p => ["doc", p])));
    const bytes = nodeRows.reduce((n, p) => n + (p.bytes || 0), 0), known = nodeRows.some(p => p.bytes != null);
    const head = el("div", {class:"dochead"}, el("strong", {text: docNodeLabel(docUi.node)}),
      el("span", {class:"muted", text: nodeRows.length + (nodeRows.length === 1 ? " doc" : " docs") + (known ? " · " + docSize(bytes) : "")}));
    show([], docNav(tree, searching), head, docMap(tree, nodeRows, docUi.node), groups.flatMap(([t, rs]) => [el("h3", {class:"blk", text: t + " · " + rs.length}), ...rs.map(p => drawn(docRow, p))]));
    pickDetail(at);
  }
  // The Docs tree: All documents > repo > kind, a count on each node. A node is [] (all), [repo], [repo, kind] (kind ""
  // is Unsorted: a card with no kind) or [""] (Unsorted: a card with no repo). The selected node and the open repos are
  // kept in localStorage; a search shows every repo open, so no hit is hidden under a closed one.
  const docUi = { node: [], open: new Set(), loaded: false };
  const KIND_CHIP = { audit: "warn", plan: "accent", design: "rec", research: "ok", lint: "muted", other: "muted" };
  const docKind = p => p.kind.trim().toLowerCase();
  const kindName = k => k ? k[0].toUpperCase() + k.slice(1) : "Unsorted";
  const kindChip = k => el("span", {class: "chip k-" + (Object.hasOwn(KIND_CHIP, k) ? KIND_CHIP[k] : "muted"), text: kindName(k)});
  const docSize = b => b < 1024 ? b + " B" : b < 1048576 ? Math.round(b / 1024) + " KB" : (b / 1048576).toFixed(1) + " MB";
  function docUiLoad(){
    if (docUi.loaded) return;
    docUi.loaded = true;
    try {
      const n = JSON.parse(localStorage.getItem("oq.docnode") || "null"), o = JSON.parse(localStorage.getItem("oq.docopen") || "null");
      if (Array.isArray(n) && n.length <= 2 && n.every(x => typeof x === "string")) docUi.node = n;
      if (Array.isArray(o)) docUi.open = new Set(o.filter(x => typeof x === "string"));
    } catch(e){}
  }
  function docUiSave(){
    try { localStorage.setItem("oq.docnode", JSON.stringify(docUi.node)); localStorage.setItem("oq.docopen", JSON.stringify([...docUi.open])); } catch(e){}
  }
  const docInNode = (p, n) => !n.length || (n[0] === "" ? !p.repo.trim() : p.repo === n[0] && (n.length < 2 || docKind(p) === n[1]));
  // {loose, repos: [{repo, n, kinds: [[kind, n]]}]}: repos by name, kinds by name with Unsorted last.
  function docTree(rows){
    const by = new Map();
    let loose = 0;
    for (const p of rows) {
      if (!p.repo.trim()) { loose++; continue; }
      if (!by.has(p.repo)) by.set(p.repo, { repo: p.repo, n: 0, kinds: new Map() });
      const r = by.get(p.repo), k = docKind(p);
      r.n++; r.kinds.set(k, (r.kinds.get(k) || 0) + 1);
    }
    const order = ([a], [b]) => (a === "") - (b === "") || a.localeCompare(b);
    return { loose, total: rows.length, repos: [...by.values()].sort((a, b) => a.repo.localeCompare(b.repo)).map(r => ({ ...r, kinds: [...r.kinds].sort(order) })) };
  }
  function docNodeIn(t, n){
    if (!n.length) return true;
    if (n[0] === "") return n.length === 1 && t.loose > 0;
    const r = t.repos.find(x => x.repo === n[0]);
    return !!r && (n.length === 1 || r.kinds.some(k => k[0] === n[1]));
  }
  const docNodeLabel = n => !n.length ? "All documents" : n[0] === "" ? "Unsorted" : n.length === 1 ? n[0] : n[0] + " / " + kindName(n[1]);
  // Select a node (from the tree or from a cell of the cluster map): the same state, saved, and drawn again.
  function docPick(n){ docUi.node = n; if (n.length && n[0] !== "") docUi.open.add(n[0]); docUiSave(); render(); }
  // The cluster map: a treemap of the selected node's children (repos under All, kinds under a repo, months under a
  // kind), each cell sized by its documents and coloured by its kind (a repo by its largest kind). A repo or kind cell
  // selects that node, as a click in the tree does; a month cell is only a picture. Cells are placed by percent in a
  // box, so the map scales with the pane; it is one img for a reader (the tree is the keyboard path).
  function docCells(t, rows, node){
    const tone = k => Object.hasOwn(KIND_CHIP, k) ? KIND_CHIP[k] : "muted";
    const big = kinds => tone([...kinds].sort((a, b) => b[1] - a[1])[0][0]);
    const month = p => { const d = new Date(p.updated_at || p.at); return isNaN(d) ? "Undated" : d.toISOString().slice(0, 7); };
    let cs;
    if (!node.length) {
      cs = t.repos.map(r => ({ label: r.repo, n: r.n, tone: big(r.kinds), go: [r.repo] }));
      if (t.loose) cs.push({ label: "Unsorted", n: t.loose, tone: "muted", go: [""], last: true });
    } else if (node.length === 1 && node[0] !== "") {
      cs = t.repos.find(r => r.repo === node[0]).kinds.map(([k, n]) => ({ label: kindName(k), n, tone: tone(k), go: [node[0], k], last: k === "" }));
    } else {
      const by = new Map(), k = node[1];
      for (const p of rows) by.set(month(p), (by.get(month(p)) || 0) + 1);
      cs = [...by].map(([label, n]) => ({ label, n, tone: node.length > 1 ? tone(k) : tone(docKind(rows.find(p => month(p) === label))) }));
      cs.sort((a, b) => b.label.localeCompare(a.label));
      return cs;
    }
    return cs.sort((a, b) => b.n - a.n || (a.last || false) - (b.last || false) || a.label.localeCompare(b.label));
  }
  // Slice and dice: split the sorted cells into two halves of about equal weight, across the longer side, and recurse.
  function docLayout(cs, x, y, w, h, out){
    if (cs.length === 1) { out.push([cs[0], x, y, w, h]); return out; }
    const sum = a => a.reduce((s, c) => s + c.n, 0), half = sum(cs) / 2;
    let i = 1, acc = cs[0].n;
    while (i < cs.length - 1 && acc + cs[i].n / 2 < half) acc += cs[i++].n;
    const a = cs.slice(0, i), b = cs.slice(i), f = acc / sum(cs);
    if (w >= h) { docLayout(a, x, y, w * f, h, out); docLayout(b, x + w * f, y, w * (1 - f), h, out); }
    else { docLayout(a, x, y, w, h * f, out); docLayout(b, x, y + h * f, w, h * (1 - f), out); }
    return out;
  }
  function docMap(t, rows, node){
    const cs = docCells(t, rows, node), pct = v => (Math.round(v * 100) / 100) + "%";
    const kids = docLayout(cs, 0, 0, 100, 100, []).map(([c, x, y, w, h]) => {
      const title = c.label + " · " + c.n + (c.n === 1 ? " doc" : " docs");
      // A cell too short for the count under the label (it is cut off at the cell's edge) is one line, "label · n". The
      // map is about 175 px high (16:7) and, on a phone (hub.css, max 700 px), about 270 px (4:3); two lines need about 43 px.
      const inner = h < (window.innerWidth <= 700 ? 16 : 26) ? [el("span", {class:"cl", text: c.label + " · " + c.n})] : [el("span", {class:"cl", text: c.label}), el("span", {class:"n", text: String(c.n)})];
      const at = {class: "cell k-" + c.tone, title};
      const cell = c.go ? el("button", {...at, type: "button", tabindex: "-1", onclick: () => docPick(c.go)}, ...inner) : el("span", at, ...inner);
      Object.assign(cell.style, {left: pct(x), top: pct(y), width: pct(w), height: pct(h)});    // set on the node: the page allows no style attribute
      return cell;
    });
    return el("div", {class:"cmap", role:"img", "aria-label": "Cluster map of " + docNodeLabel(node) + ": " + cs.map(c => c.label + " " + c.n).join(", ")}, ...kids);
  }
  function docNav(t, searching){
    let i = 0;
    const same = n => JSON.stringify(n) === JSON.stringify(docUi.node);
    const pick = docPick;
    const node = (n, label, count, cls) => el("button", {class: "tn " + cls + (same(n) ? " on" : ""), type: "button", id: "dn-" + i++, "aria-current": same(n) ? "true" : null, onclick: () => pick(n)},
      el("span", {text: label}), el("span", {class:"n", text: String(count)}));
    const kids = [node([], "All documents", t.total, "l0")];
    for (const r of t.repos) {
      const open = searching || docUi.open.has(r.repo);
      const flip = () => { if (docUi.open.has(r.repo)) docUi.open.delete(r.repo); else docUi.open.add(r.repo); docUiSave(); render(); };
      kids.push(el("div", {class:"tr"},
        el("button", {class:"tt", type: "button", id: "dn-" + i++, "aria-expanded": open ? "true" : "false", "aria-label": (open ? "Collapse " : "Expand ") + r.repo, text: open ? "▾" : "▸", onclick: flip}),
        node([r.repo], r.repo, r.n, "l0")));
      if (open) for (const [k, n] of r.kinds) kids.push(node([r.repo, k], kindName(k), n, "l1"));
    }
    if (t.loose) kids.push(node([""], "Unsorted", t.loose, "l0"));
    const legend = el("div", {class:"legend", "aria-label": "Kinds"}, ...Object.keys(KIND_CHIP).map(kindChip));
    return el("div", {class:"docnav"}, el("nav", {class:"doctree", "aria-label": "Documents by repo and kind"}, ...kids), legend);
  }
  const docRow = p => {
    const row = rowCard("doc", p, [p.kind.trim() ? kindChip(docKind(p)) : null, p.repo ? el("span", {class:"chip", text: String(p.repo)}) : null, p.from ? el("span", {class:"chip", text: "from " + p.from}) : null,
      p.bytes != null ? el("span", {text: docSize(p.bytes)}) : null], p.updated_at || p.at ? when(p.updated_at || p.at) : "");
    if (p.summary) row.append(el("p", {class:"dsum", text: p.summary}));
    return row;
  };
  // The detail of a document: its summary is the excerpt (the body is read only by Read full screen), its refs, and the
  // buttons.
  function docCard(p){
    const head = el("div", {class:"meta"},
      el("span", {class:"id", text: p.id}),
      p.kind.trim() ? kindChip(docKind(p)) : null,
      p.repo ? el("span", {class:"chip", text: p.repo}) : null,
      p.folder ? el("span", {class:"mono", text: p.folder}) : null,
      p.from ? el("span", {text: "from " + p.from}) : null,
      p.updated_at || p.at ? el("span", {text: when(p.updated_at || p.at)}) : null);
    const parts = [head, el("h2", {text: p.title || "(untitled)"})];
    if (p.summary) parts.push(el("p", {class:"ctx", text: p.summary}));
    parts.push(refsLine(p.refs, "Refs: ", ", "));
    // Delete is the owner's (the server takes it from the owner only), asks twice and is pinned to the card's version.
    const st = el("span", {class:"status", role:"status"});
    parts.push(el("div", {class:"act"},
      el("button", {class:"primary", type:"button", id: "dr-" + p.id, text: "Read full screen", onclick: () => openDoc(p.id)}),
      delButton("/pages/" + seg(p.id) + "/delete", st, p.version), st));
    return el("article", {class:"q", id: "doc-" + p.id}, ...parts);
  }
  const readerSays = (text, bad) => $("#reader-body").replaceChildren(el("p", {class: bad ? "status err" : "status", role:"status", text}));
  async function openDoc(id, from){
    const p = state.pages.find(x => x.id === id), title = (p && p.title) || id, ask = ++docAsk;
    $("#reader-title").textContent = title;
    readerSays("Reading the document from the hub server…");
    $(".wrap").inert = true;
    document.body.classList.add("reading");
    $("#reader").hidden = false;
    docOpen = id; docFrom = from || null;
    $("#reader-close").focus();
    let r;
    try { r = await hub.call("GET", "/pages/" + seg(id)); }
    catch (err) {
      if (ask === docAsk) readerSays(err.status === 404 ? "This document has no body on the hub server." : "Not read: " + why(err) + ".", true);
      return;
    }
    if (ask !== docAsk) return;
    if (typeof r.html !== "string") { readerSays("This document has no body on the hub server.", true); return; }
    const frame = el("iframe", {class:"docframe", sandbox: "", title: "Document: " + title});
    frame.srcdoc = DOC_CSP + docFragments(r.html);
    $("#reader-body").replaceChildren(frame);
  }
  function closeDoc(){
    docAsk++;
    $("#reader").hidden = true;
    $("#reader-body").replaceChildren();
    $(".wrap").inert = false;
    document.body.classList.remove("reading");
    const back = docFrom && docFrom.isConnected ? docFrom : docOpen != null ? document.getElementById("dr-" + docOpen) : null;
    docOpen = null; docFrom = null;
    if (back) back.focus();
  }
  $("#reader-close").addEventListener("click", closeDoc);
  $("#reader").addEventListener("keydown", e => { if (e.key === "Escape") { e.preventDefault(); closeDoc(); } });

  $("#tabs").addEventListener("click", e => {
    const t = e.target.closest(".tab"); if (!t) return;
    state.filter = t.dataset.f; try { localStorage.setItem("oq.filter", state.filter); } catch(e){}
    render();
  });
