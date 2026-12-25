# Send Jarvis to a call from your phone

The Mac runs Jarvis and must be awake and online. Your phone reaches it through Tailscale, a private network between your own devices. Nothing is opened to the internet.

Not tried on a real phone yet (25 December 2026). Names of buttons may differ slightly.

## 1. Once, on the Mac

1. Start Jarvis and leave it running: `./jarvis`
2. Install [Tailscale](https://tailscale.com/docs/install/mac) (the "Standalone" version it recommends) and sign in.
3. Share Jarvis with your own devices. The first time, this sends you to a page to turn on HTTPS:

   ```bash
   tailscale serve --bg http://127.0.0.1:8787
   ```

   If `tailscale` isn't found, use `/Applications/Tailscale.app/Contents/MacOS/Tailscale` instead.

4. See your address, which looks like `https://your-mac.something.ts.net`: `./jarvis check`

Don't use `tailscale funnel`: that would put Jarvis on the public internet. To stop sharing: `tailscale serve reset`.

## 2. Once, on the phone

1. Install Tailscale and sign in to the same account.
2. Open your address in the browser, and add the page to the home screen (on an iPhone: Share, then **Add to Home Screen**). Open it from there: it is called Jarvis and opens like an app.
3. On the Mac's page, press **Add a device**, and type the code it shows into the app on the phone. It works once, for 10 minutes. An iPhone probably keeps the app and the browser apart, so pair the one you will use.

If the Mac sleeps or Jarvis restarts, leave the page open: it says so, and carries on by itself once Jarvis is back.

A paired phone can put Jarvis in a call, read what it hears and spend your credit. If you lose the phone, remove it from Tailscale, delete the `SUBHI_TOKEN` line in `.env` and start Jarvis again: every device then has to be paired again.

### Straight from Meet's share button (iPhone, optional)

A shortcut can fill in the link for you. In the Shortcuts app, make one with **Show in Share Sheet** turned on that receives **URLs** and **Text**, and give it two actions:

1. **URL Encode**: *Shortcut Input*.
2. **Open URLs**: your address followed by `/?meet=` and then *URL Encoded Text*.

Then, in Meet: share the joining info, pick the shortcut, and press **Send Jarvis**. The shortcut opens the browser, not the app, so pair the browser too, with a second code.

## 3. Before a call

Add Jarvis's Google account to the calendar event. Google says invited, signed-in guests can join without asking, so you should not have to admit it. That is written for Workspace and not yet tested on a personal account.
