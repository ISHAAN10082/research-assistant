# Running Jarvis

## Prerequisites

- macOS with Python 3.11+ (virtual env at `~/.jarvis/venv`)
- API keys set in `~/.jarvis/.env`
- Dependencies installed (`pip install -r requirements.txt`)

Run setup once if you haven't already:
```bash
bash setup.sh
```

---

## Starting Jarvis

From the `jarvis/` directory, activate the venv first:
```bash
source ~/.jarvis/venv/bin/activate
```

### Text-only mode (recommended)
No microphone or speaker required — use the web UI at `http://localhost:8765`.
```bash
python main.py --no-voice
```

### Full voice mode
Requires a microphone. Uses Silero VAD → Groq Whisper → Kokoro TTS.
```bash
python main.py
```

### Push-to-talk voice mode
Hold a key to speak instead of always-listening.
```bash
python main.py --ptt
```

### Offline mode (no internet)
Forces Ollama Qwen2.5-1.5B. Requires Ollama running: `ollama serve`
```bash
python main.py --no-voice --offline
```

### Headless (no macOS menu bar)
Useful for SSH sessions or servers.
```bash
python main.py --no-voice --no-bar
```

### Custom port
```bash
python main.py --no-voice --port 9000
```

---

## Web UI

Open `http://localhost:8765` in your browser after starting.

From iPhone over Tailscale: `http://<tailscale-ip>:8765`

---

## Ingesting Documents

Ingest a folder of PDFs/Markdown files into the knowledge base:
```bash
# On startup
python main.py --no-voice --ingest /path/to/papers

# Standalone (without starting the full assistant)
python pipeline/ingest_pdfs.py /path/to/papers
```

---

## Optional: MLX local inference (Apple Silicon, 2x faster than Ollama)

In a separate terminal, start the MLX server:
```bash
mlx_lm.server --model mlx-community/Phi-4-4bit --port 8001
```
Jarvis will automatically use it as the local fallback.

---

## Optional: SearXNG self-hosted search

```bash
docker run -d --name searxng --restart unless-stopped -p 8080:8080 searxng/searxng:latest
```
Required for deep research web queries. Set `SEARXNG_URL=http://localhost:8080` in `~/.jarvis/.env`.

---

## Nightly pipeline (runs at 2 AM automatically after setup.sh)

To run it manually:
```bash
python pipeline/nightly.py --run-now
```

---

## Logs

```
~/.jarvis/logs/jarvis.log       — main app log
~/.jarvis/logs/nightly.log      — nightly pipeline log
```

Tail live:
```bash
tail -f ~/.jarvis/logs/jarvis.log
```

---

## API Keys

All keys live in `~/.jarvis/.env`. Required keys:

| Key | Get it at | Free tier |
|-----|-----------|-----------|
| `CEREBRAS_API_KEY` | cloud.cerebras.ai | 1M tokens/day |
| `GROQ_API_KEY` | console.groq.com | ~30K TPM |
| `GEMINI_API_KEY` | aistudio.google.com | 1M TPM |
| `SAMBANOVA_API_KEY` | cloud.sambanova.ai | Free, no card |
| `OPENROUTER_API_KEY` | openrouter.ai | Pay-per-use |
| `TAVILY_API_KEY` | tavily.com | 1K searches/month |
| `DEEPGRAM_API_KEY` | deepgram.com | 45K min/month |
| `UNPAYWALL_EMAIL` | Any email address | Free |
| `OBSIDIAN_VAULT` | Path to your vault | — |

Optional keys (Jarvis works without them, sources degrade gracefully):
`CORE_API_KEY`, `NASA_ADS_KEY`, `BIOONTOLOGY_KEY`, `WOLFRAM_APP_ID`, `GITHUB_TOKEN`
