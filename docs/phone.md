# Send Subhi to a call from your phone

The Mac runs Subhi and must be awake and online. Your phone reaches it through Tailscale, a private network between your own devices. Nothing is opened to the internet.

Not tried on a real phone yet (25 December 2026). Names of buttons may differ slightly.

## 1. Once, on the Mac

1. Start the service and leave it running:

   ```bash
   .venv/bin/python server.py
   ```

2. Install [Tailscale](https://tailscale.com/docs/install/mac) (the "Standalone" version it recommends) and sign in.
3. Share the service with your own devices. The first time, it sends you to a page to turn on HTTPS:

   ```bash
   tailscale serve --bg http://127.0.0.1:8787
   ```

   If `tailscale` isn't found, use `/Applications/Tailscale.app/Contents/MacOS/Tailscale` instead.

4. See your address, which looks like `https://your-mac.something.ts.net`:

   ```bash
   tailscale serve status
   ```

Don't use `tailscale funnel`: that would put Subhi on the public internet. To stop sharing: `tailscale serve reset`.

## 2. Once, on the phone

Install Tailscale and sign in to the same account.

The phone needs Subhi's token. This copies it without showing it:

```bash
grep '^SUBHI_TOKEN=' .env | cut -d= -f2 | tr -d '\n' | pbcopy
```

On an iPhone with the same Apple account, you can paste it straight away. Treat it like a password: whoever has it can put Subhi in a call and spend your credit.

### iPhone: a "Send Subhi" shortcut

In the Shortcuts app, make a new shortcut:

1. In its details, turn on **Show in Share Sheet**, and let it receive **URLs** and **Text**.
2. **Get Contents of URL**: your address followed by `/repos`. Under *Show More*, add a header `Authorization` with the value `Bearer ` and then your token.
3. **Get Dictionary Value**: `repos`.
4. **Choose from List**.
5. **Get Contents of URL**: your address followed by `/call`. Method `POST`, the same header, request body **JSON** with two text fields: `meet` set to *Shortcut Input*, and `repo` set to *Chosen Item*.
6. **Get Dictionary Value**: `message`.
7. **Show Notification** with that value.

Then, in Meet: share the joining info, and pick *Send Subhi*.

### Android

Any app that can send a web request from the share menu works. Send the same `POST` as below.

## 3. Before a call

Add Subhi's Google account to the calendar event. Google says invited, signed-in guests can join without asking, so you should not have to admit it. That is written for Workspace and not yet tested on a personal account.

## The same thing from a terminal

```bash
curl -s http://127.0.0.1:8787/call \
  -H "Authorization: Bearer $(grep '^SUBHI_TOKEN=' .env | cut -d= -f2)" \
  -d '{"meet": "https://meet.google.com/abc-defg-hij", "repo": "traceweave"}'
```

`GET /call` shows how it is going, `PATCH /call` with `{"repo": "..."}` changes the repo, and `DELETE /call` makes Subhi leave. `repo` can also be a link to a public repo.
