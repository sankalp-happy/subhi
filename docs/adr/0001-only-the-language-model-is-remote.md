# Only the language model is remote

Jarvis joins Google Meet through a browser we run ourselves, transcribes with macOS's on-device speech recognition and speaks with a voice generated on the Mac. Only the language model is an outside API (OpenRouter). We want to own the call without a meeting-bot vendor, and a 16 GB Mac can hear and speak quickly but cannot also run a good language model fast enough to start speaking within about one second.

## Considered Options

- **Hosted meeting bot (Recall.ai)**: handles joining, audio and speaker names, but makes the core of the project a paid vendor.
- **Language model on the Mac**: on 2026-12-24 a 2B Gemma model took 0.9 to 2.0 s to finish its first sentence, before any speech processing. Published sub-second setups used 64 GB or more.
- **Groq for transcription**: takes uploaded clips rather than a live stream, and its published limits (about 100 requests a day) do not cover listening to a whole call.

## Consequences

- We carry the risk of Meet's bot screening. Jarvis joins openly under its own name and account and is admitted by the Host; we do not disguise it.
- No call audio leaves the Mac, but transcript text does go to OpenRouter with each Address.
- Jarvis only runs on a recent macOS.
