#!/usr/bin/env bash
# ─────────────────────────────────────────────────────────────────────────────
# Jarvis one-command setup
# Run: bash setup.sh
# ─────────────────────────────────────────────────────────────────────────────
set -e
JARVIS_HOME="$HOME/.jarvis"
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
BLUE='\033[0;34m'; GREEN='\033[0;32m'; YELLOW='\033[1;33m'; NC='\033[0m'

info()  { echo -e "${BLUE}[jarvis]${NC} $1"; }
ok()    { echo -e "${GREEN}[ok]${NC} $1"; }
warn()  { echo -e "${YELLOW}[warn]${NC} $1"; }

echo ""
echo "  ╔══════════════════════════════════════╗"
echo "  ║      JARVIS SETUP — M4 AIR           ║"
echo "  ╚══════════════════════════════════════╝"
echo ""

# ── 1. Directories ─────────────────────────────────────────────────────────
info "Creating ~/.jarvis directory structure..."
mkdir -p "$JARVIS_HOME"/{chroma,logs,models,media,cache}
ok "Directories created"

# ── 2. Python environment ──────────────────────────────────────────────────
info "Setting up Python environment..."
if ! command -v python3 &>/dev/null; then
    echo "Python3 not found. Install via: brew install python"; exit 1
fi

VENV="$JARVIS_HOME/venv"
if [ ! -d "$VENV" ]; then
    python3 -m venv "$VENV"
    ok "Virtual environment created at $VENV"
fi
source "$VENV/bin/activate"

info "Installing Python dependencies (this takes ~5 minutes first time)..."
pip install --quiet --upgrade pip
pip install --quiet -r "$SCRIPT_DIR/requirements.txt"
ok "Python dependencies installed"

# ── 3. Ollama (offline fallback model) ────────────────────────────────────
if ! command -v ollama &>/dev/null; then
    warn "Ollama not found. Install: brew install ollama"
    warn "Then run: ollama pull qwen2.5:1.5b"
else
    info "Pulling offline Qwen2.5-1.5B model (1.2GB)..."
    ollama pull qwen2.5:1.5b 2>/dev/null || warn "Ollama pull failed — will retry on first use"
    ok "Offline model ready"
fi

# ── 3b. MLX local inference (Apple Silicon only) ─────────────────────────────
if [[ "$(uname -m)" == "arm64" ]]; then
    info "Apple Silicon detected — checking MLX..."
    if python3 -c "import mlx" 2>/dev/null; then
        ok "MLX already installed"
    else
        info "Installing mlx-lm for 2x faster local inference..."
        pip install --quiet mlx-lm || warn "mlx-lm install failed — Ollama will be used as fallback"
    fi
    info "To run local Phi-4: mlx_lm.server --model mlx-community/Phi-4-4bit --port 8001"
else
    info "Intel Mac/Linux — MLX not applicable, using Ollama"
fi

# ── 4. API key setup ──────────────────────────────────────────────────────
ENV_FILE="$JARVIS_HOME/.env"
if [ ! -f "$ENV_FILE" ]; then
    info "Creating API key template at $ENV_FILE"
    cat > "$ENV_FILE" << 'EOF'
# ── Jarvis API Keys ──────────────────────────────────────────────────────────
# Get Cerebras key: https://cloud.cerebras.ai  (1M tokens/day free)
CEREBRAS_API_KEY=

# Get Groq key: https://console.groq.com  (Whisper + Kimi, free)
GROQ_API_KEY=

# Get SambaNova: https://cloud.sambanova.ai  (Llama 3.3-70B — 100% free, no card needed)
SAMBANOVA_API_KEY=

# Get OpenRouter: https://openrouter.ai  (GLM-5 + fallbacks)
OPENROUTER_API_KEY=

# Get Gemini AI Studio: https://aistudio.google.com  (vision + 1M ctx, free)
GEMINI_API_KEY=

# Get Tavily: https://tavily.com  (1K searches/month free)
TAVILY_API_KEY=

# Get Exa: https://exa.ai  (neural search, free credits)
EXA_API_KEY=

# Get Deepgram: https://deepgram.com  (45K sec/month free)
DEEPGRAM_API_KEY=

# Your email for Unpaywall API (required, free)
UNPAYWALL_EMAIL=your@email.com

# Path to your Obsidian vault (no quotes needed)
OBSIDIAN_VAULT=/Users/$USER/Documents/Obsidian

# SearXNG URL (after: docker run -p 8080:8080 searxng/searxng)
SEARXNG_URL=http://localhost:8080

# ── Extended sources (all optional — Jarvis works without them) ───────────────
# CORE API: https://core.ac.uk/services/api  (291M OA papers)
CORE_API_KEY=

# GitHub token: https://github.com/settings/tokens  (raises limit to 15K req/hr)
GITHUB_TOKEN=

# Wolfram Alpha: https://developer.wolframalpha.com  (2K req/month free)
WOLFRAM_APP_ID=

# FRED (Federal Reserve): https://fred.stlouisfed.org/docs/api/api_key.html
FRED_API_KEY=

# NewsAPI: https://newsapi.org  (100 req/day free)
NEWSAPI_KEY=

# NASA ADS: https://ui.adsabs.harvard.edu/user/settings/token
NASA_ADS_KEY=

# BioPortal: https://bioportal.bioontology.org/accounts/new
BIOONTOLOGY_KEY=

# Libraries.io: https://libraries.io/api  (60 req/min free)
LIBRARIES_IO_KEY=

# NOAA Climate Data Online: https://www.ncdc.noaa.gov/cdo-web/token  (free)
NOAA_CDO_TOKEN=

# Alpha Vantage (free financial data): https://www.alphavantage.co/support/#api-key
ALPHA_VANTAGE_KEY=

# Reddit (no key needed — uses public JSON API)
# Stack Overflow (no key needed — uses public API)
# Hacker News (no key needed — uses Algolia API)
# YouTube Data API v3 (optional): https://console.developers.google.com
# YOUTUBE_API_KEY=
EOF
    echo ""
    echo "  ┌─────────────────────────────────────────────────────┐"
    echo "  │  ACTION REQUIRED: Fill in your API keys             │"
    echo "  │  File: $ENV_FILE"
    echo "  │                                                     │"
    echo "  │  Open all these tabs now (all free):               │"
    echo "  │  • https://cloud.cerebras.ai                       │"
    echo "  │  • https://console.groq.com                        │"
    echo "  │  • https://api.together.xyz                        │"
    echo "  │  • https://openrouter.ai                           │"
    echo "  │  • https://aistudio.google.com                     │"
    echo "  │  • https://tavily.com                              │"
    echo "  │                                                     │"
    echo "  │  Then run: nano $ENV_FILE"
    echo "  │  Then run: bash setup.sh --continue                │"
    echo "  └─────────────────────────────────────────────────────┘"
    echo ""
fi

# ── 5. SearXNG via Docker ─────────────────────────────────────────────────
if command -v docker &>/dev/null; then
    if ! docker ps --format '{{.Names}}' 2>/dev/null | grep -q searxng; then
        info "Starting SearXNG (self-hosted search)..."
        docker run -d \
            --name searxng \
            --restart unless-stopped \
            -p 8080:8080 \
            searxng/searxng:latest 2>/dev/null || warn "SearXNG already running or Docker issue"
        ok "SearXNG running at http://localhost:8080"
    else
        ok "SearXNG already running"
    fi
else
    warn "Docker not found. Install Docker Desktop for self-hosted search."
    warn "Or set SEARXNG_URL to a public SearXNG instance."
fi

# ── 6. Obsidian vault directories ─────────────────────────────────────────
source "$ENV_FILE" 2>/dev/null || true
VAULT="${OBSIDIAN_VAULT:-$HOME/Documents/Obsidian}"
mkdir -p "$VAULT"/Jarvis/{Inbox,Daily,Scans}
ok "Obsidian directories created under $VAULT/Jarvis/"

# ── 7. launchd plist (auto-start) ─────────────────────────────────────────
PLIST="$HOME/Library/LaunchAgents/com.jarvis.app.plist"
cat > "$PLIST" << EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN"
  "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>Label</key>
    <string>com.jarvis.app</string>
    <key>ProgramArguments</key>
    <array>
        <string>$VENV/bin/python</string>
        <string>$SCRIPT_DIR/main.py</string>
    </array>
    <key>RunAtLoad</key>
    <true/>
    <key>KeepAlive</key>
    <true/>
    <key>StandardOutPath</key>
    <string>$JARVIS_HOME/logs/jarvis.log</string>
    <key>StandardErrorPath</key>
    <string>$JARVIS_HOME/logs/jarvis_error.log</string>
    <key>EnvironmentVariables</key>
    <dict>
        <key>PATH</key>
        <string>/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin</string>
        <key>JARVIS_VENV</key>
        <string>$VENV</string>
    </dict>
</dict>
</plist>
EOF
launchctl unload "$PLIST" 2>/dev/null || true
launchctl load "$PLIST"
ok "Jarvis set to auto-start on login"

# ── 8. Nightly wake plist ─────────────────────────────────────────────────
NIGHT_PLIST="$HOME/Library/LaunchAgents/com.jarvis.nightly.plist"
cat > "$NIGHT_PLIST" << EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN"
  "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>Label</key>
    <string>com.jarvis.nightly</string>
    <key>ProgramArguments</key>
    <array>
        <string>$VENV/bin/python</string>
        <string>$SCRIPT_DIR/pipeline/nightly.py</string>
        <string>--run-now</string>
    </array>
    <key>StartCalendarInterval</key>
    <dict>
        <key>Hour</key>
        <integer>2</integer>
        <key>Minute</key>
        <integer>0</integer>
    </dict>
    <key>StandardOutPath</key>
    <string>$JARVIS_HOME/logs/nightly.log</string>
    <key>StandardErrorPath</key>
    <string>$JARVIS_HOME/logs/nightly_error.log</string>
</dict>
</plist>
EOF
launchctl unload "$NIGHT_PLIST" 2>/dev/null || true
launchctl load "$NIGHT_PLIST"
ok "Nightly pipeline scheduled for 2 AM"

# ── 9. Tailscale reminder ─────────────────────────────────────────────────
if ! command -v tailscale &>/dev/null; then
    warn "Tailscale not installed. Run: brew install tailscale && sudo tailscaled &"
    warn "Then: tailscale up   (and install on iPhone from App Store)"
else
    ok "Tailscale detected"
fi

echo ""
echo "  ╔══════════════════════════════════════════════════════════════╗"
echo "  ║  SETUP COMPLETE                                              ║"
echo "  ║                                                              ║"
echo "  ║  1. Fill API keys:   nano ~/.jarvis/.env                    ║"
echo "  ║  2. Activate venv:   source ~/.jarvis/venv/bin/activate     ║"
echo "  ║  3. Start Jarvis:    python jarvis/main.py --no-voice       ║"
echo "  ║  4. Open Web UI:     http://localhost:8765                  ║"
echo "  ║  5. Ingest PDFs:     python jarvis/main.py --ingest /path   ║"
echo "  ║  6. Apple Silicon:   mlx_lm.server --model mlx-community/Phi-4-4bit --port 8001 ║"
echo "  ╚══════════════════════════════════════════════════════════════╝"
echo ""
