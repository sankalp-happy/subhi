# Jarvis runs on the Host's Mac and is called by a request

One authenticated request, with a Meet link and a repo, brings Jarvis into a call. The service runs on the Host's own Mac, listens only on localhost, and is reached from the Host's other devices over a private network (Tailscale). We chose this over a cloud VM because speech recognition and the voice are Mac-only, the measured speed and the Google session already work there, and call audio never leaves the machine.

## Considered Options

- **Linux VM**: works with the Mac off, but needs a new transcriber and voice, sends call audio to outside services or needs a GPU, and Google may refuse its sign-in. The request would stay the same, so this can still change later.
- **Rented Mac**: keeps the speech parts, but costs about $100 a month or more.

## Consequences

- The Mac must be awake and online.
- There is one Google profile, so one call at a time.
- Jarvis has no written notes any more. It knows a repo only by looking in it, so any git repo can be the Subject Project.
- A repo from a link is untrusted: it is read, never run, never followed outside its own folder, and deleted after the call.
