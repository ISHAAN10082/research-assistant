# iPhone Shortcuts for Jarvis

## Prerequisites
1. Install **Tailscale** on both Mac and iPhone (App Store)
2. Note your Mac's Tailscale hostname: `Settings → Tailscale → [device name]`
   e.g. `macbook.tail12345.ts.net`
3. Replace `YOUR_MAC_TAILSCALE_HOST` below with your actual hostname.

---

## Shortcut 1: "Hey Jarvis" (Voice Query)

Create in **Shortcuts app → New Shortcut**:

```
Name: Hey Jarvis
Icon: microphone

Steps:
1. [Record Audio]
   • Stop Recording: After pause (2 seconds)

2. [If] Network → Wi-Fi or Cellular → Connected to Tailscale
   [Then]
   3a. [Get Contents of URL]
       • URL: http://YOUR_MAC_TAILSCALE_HOST:8765/transcribe
       • Method: POST
       • Request Body: Form
       • Key: audio    Value: [Recorded Audio]
       → Save as "transcription"

   3b. [Get Contents of URL]
       • URL: http://YOUR_MAC_TAILSCALE_HOST:8765/query
       • Method: POST
       • Request Body: Form
       • Key: text    Value: [transcription → text]
       → Save as "response"

   3c. [Speak Text] → [response → response]

   [Otherwise]
   4a. [Get Contents of URL]  ← Direct to Groq Whisper
       • URL: https://api.groq.com/openai/v1/audio/transcriptions
       • Method: POST
       • Headers: Authorization: Bearer YOUR_GROQ_KEY
       • Body: [Recorded Audio] with model=whisper-large-v3-turbo
       → Save as "transcription"

   4b. [Get Contents of URL]  ← Direct to Cerebras
       • URL: https://api.cerebras.ai/v1/chat/completions
       • Method: POST
       • Headers: Authorization: Bearer YOUR_CEREBRAS_KEY
       • Body: JSON {"model":"qwen-3-235b","messages":[{"role":"user","content":[transcription]}]}
       → Save as "response"

   4c. [Speak Text] → [response → choices → 0 → message → content]

Trigger:
  • Siri: "Hey Siri, Hey Jarvis"
  • Or assign to Back Tap (Settings → Accessibility → Touch → Back Tap)
```

---

## Shortcut 2: "Jarvis Scan" (Camera → KB)

```
Name: Jarvis Scan
Icon: camera

Steps:
1. [Take Photo]
   • Camera: Back
   • Show Camera Preview: On

2. [Encode Media] → Base64
   → Save as "photo_b64"

3. [Get Contents of URL]
   • URL: http://YOUR_MAC_TAILSCALE_HOST:8765/scan
   • Method: POST
   • Request Body: Form
   • Key: image    Value: [Photo]
   → Save as "scan_result"

4. [Speak Text]: "Scanned and saved to Obsidian"

Trigger:
  • Siri: "Hey Siri, Jarvis scan this"
  • Or Add to Home Screen
  • Or Action Button (iPhone 15 Pro+)
```

---

## Shortcut 3: "Jarvis Ingest PDF" (Share Sheet)

```
Name: Ingest to Jarvis
Icon: arrow.down.doc

Enable: Show in Share Sheet

Steps:
1. [Receive] PDF from Share Sheet
   → Save as "pdf_file"

2. [Get Contents of URL]
   • URL: http://YOUR_MAC_TAILSCALE_HOST:8765/ingest
   • Method: POST
   • Request Body: Form
   • Key: file    Value: [pdf_file]

3. [Speak Text]: "PDF added to Jarvis knowledge base"
```

---

## Tips

- **Back Tap**: Settings → Accessibility → Touch → Back Tap → Double Tap → "Hey Jarvis"
- **Always-on earbuds**: With OnePlus Earbuds 3 touch hold → assign Shortcut via Accessibility
- **Focus modes**: Add shortcuts to Home Screen in Focus mode layouts
- **Widgets**: Add Shortcuts widget to Home Screen for one-tap access

---

## Tailscale Quick Setup

```bash
# Mac
brew install tailscale
sudo tailscale up

# Check your Mac's Tailscale IP/hostname
tailscale status
```

Then install Tailscale on iPhone from App Store, sign in with same account.
Your devices will find each other automatically across any network.
