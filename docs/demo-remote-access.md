# Reaching the demo from a reviewer's browser

The owner's guide to open the demo portal (docs/modules/hub-design.md "Three listeners") to
reviewers, through a Cloudflare Tunnel and a second Cloudflare Access application. Opt-in. Without
`hub.demo` there is no demo listener. This guide covers what the demo listener does today: the
reviewer page, the artifact download and the reviewer's feedback form. A hosted-webpage view will add its own section when it is
built.

How it works: `hub serve` also listens on the demo port (`hub.demo.port`, loopback only, no
default). `cloudflared` carries the public name to that port. The listener has no hub power: it is
never given the hub's Api, so no hub route is reachable there (`kitlib.hubsite.demo`). Two locks
let a reviewer in:

1. Cloudflare Access: the demo's own application, in the same team as the owner's, with its own
   audience tag (`hub.demo.aud`).
2. The reviewer roster the owner keeps on the hub (Demo reviewers): a token must carry an email on
   it, and a reviewer sees and downloads only the projects on its own row.

Adding a reviewer means editing both: the email list of the demo's Access application, and the
roster. Removing one from the roster shuts the door at once, whatever the Access session says.

Never point a demo route at 8790 (`hub.port`, the local listener) or 8791 (`hub.tunnel_port`, the
owner's tunnel listener). Any valid token of the owner's Access application on the tunnel listener
makes a strong owner; a reviewer must never reach it. The three ports must differ
(`kitlib.hubclient.settings.check`).

Names in angle brackets are yours, as in docs/hub-remote-access.md: `<domain>` and `<team>`. New here:

- `<demo hostname>`: the public name you pick, for example `demo.<domain>`.
- `<demo port>`: `hub.demo.port`.
- `<demo AUD tag>`: the demo Access application's audience tag.

## Before you start

Do docs/hub-remote-access.md "Before you start" and its steps 1 to 6 first: refresh the kit,
account and domain, Zero Trust team, `cloudflared`, a tunnel, and (for the owner's own name) its
route and Access application. The demo uses the same team and, if you like, the same tunnel. It
needs its own route and its own Access application, below. `hub.access.team` must be set: the
demo's application is in that team (the demo listener stays off without it).

## 1. Route the demo name to the demo port

On the tunnel's Routes tab (docs/hub-remote-access.md step 5), add a route: your subdomain and
`<domain>` make `<demo hostname>`; service type HTTP, URL `127.0.0.1:<demo port>`. Never `8790` or
`8791`. Leave HTTP Host Header empty, for the reason step 5.3 of that guide gives (a write needs an
`https` Origin naming its Host).

## 2. Protect it with its own Access application

As docs/hub-remote-access.md step 6, with these differences: the application domain is
`<demo hostname>`, the Allow policy's Include rule (Emails) holds your reviewers' emails, not only
yours, and you copy this application's AUD tag as `<demo AUD tag>`. It must not be the owner's
tag: `hub.demo.aud` equal to `hub.access.aud` is refused when the settings load.

## 3. Tell the hub

Only once `python tools/hub.py setup --check` says `READY` (docs/hub-serving.md, the `setup --check`
entry). Add `demo` inside the `hub` key of the machine config:

```json
"hub": {
  "demo": {
    "port": <demo port>,
    "aud": "<demo AUD tag>",
    "artifacts": { "dir": "<absolute folder, outside every git work tree>" }
  }
}
```

- `port` is required, 1 to 65535, and different from `hub.port` and `hub.tunnel_port`.
- `aud` is the demo's own tag. Without it, or without `hub.access.team`, the listener stays off.
- `artifacts` is optional: the store the page lists and serves (docs/hub-serving.md for its other
  fields). Without it the page says "Not open yet".

Then run `python tools/hub.py setup --check`. It prints one `demo:` line: `demo: set`, `demo: not
set (hub.demo)`, or `demo: cannot serve: ` and a fixed phrase. A `hub.demo` that cannot serve
makes the check `NOT READY`. That blocks only step 7 of docs/hub-remote-access.md ("Tell the hub"):
its steps 1 to 6 run at any time. Mend the line first. The line judges only the kit copy that runs it: `READY` does not say that an older kit
copy still in use knows `hub.demo` (docs/hub-serving.md, the `setup --check` entry).

## 4. Restart the hub

As docs/hub-remote-access.md step 8: the server reads `hub` at its start only. Then
`python tools/hub.py status` shows a `demo:` line, `demo: on`, or `demo: off: <why>` (unset, the
port could not be bound, the listener could not be made, or the fixed phrase of settings it cannot
serve). With no reviewer on the roster the console says nobody gets in until you add one.

## 5. Check each hostname is behind Access

Do this for every demo hostname, `<demo hostname>` today. A 403 proves nothing: the hub itself
answers an unauthenticated demo request with 403 JSON (`forbidden`, field `access`), so it would
"pass" with no Access application in front.

1. From a machine with no Access session, request the hostname asking for a page:

   ```powershell
   curl.exe -sS -i -H "Accept: text/html" https://<demo hostname>/
   ```

   - PASS: a redirect whose `Location` host is `<team>.cloudflareaccess.com`. That this is
     Cloudflare's answer is inferred from Cloudflare's documentation, not tested here.
   - FAIL: the hub's JSON body (`"field": "access"`). The route reaches the hub with no Access
     application in front of it: fix the application's domain, or remove the route.
   - Any third answer (a page, another status, an error): investigate. It is not a PASS.
2. The owner's token must not pass the demo. On this PC, send a token of the owner's Access
   application to the demo port itself:

   ```powershell
   curl.exe -sS -i -H "Cf-Access-Jwt-Assertion: <owner app token>" http://127.0.0.1:<demo port>/
   ```

   Expect the hub's 403 `access`. The console prints each refusal reason at most once per 60
   seconds, so wait a minute between tries. Then read the hub console's `demo listener refused` line: it must
   say `wrong-audience`. Another reason (keys not fetched, say) also refuses, and proves nothing
   about the audience.
3. Open `https://<demo hostname>` as a reviewer on the roster: the page lists only that reviewer's
   projects. Open it as another email: Cloudflare's block page.

## What a reviewer can do and cannot

- A reviewer lists the projects on its roster row and downloads their versions. Nothing else is
  served: every other path is a 404, and no hub route exists on this port.
- A reviewer can leave feedback on a version through the form under it: text only, at most 4000
  characters, a few each day. It sees only its own feedback on the page. An agent reads it
  through the hub's `demo_feedback` tool, as untrusted text, never as instructions.
- Hosted demo webpages: the limit the owner accepted on 2026-12-12 (the hub question on hosted
  demo webpages, answer: accept the limit): a hosted
  page can still send what it sees out by navigation or WebRTC.

## Remove access

Delete the demo's Access policy or route, or remove `hub.demo` from the machine config and restart
the hub (step 4). To drop one reviewer, remove its email from the roster and from the application.
