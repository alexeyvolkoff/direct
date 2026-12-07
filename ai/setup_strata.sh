#!/usr/bin/env bash
# ==============================================================================
# Direct AI Node — Strata MoE Engine Setup & Hookup Script
# ==============================================================================
# Installs Niko1221/Strata (MIT) and/or wires a Direct AI Node (`config.ini`)
# to use Strata (or any OpenAI-compatible `/v1/chat/completions` server) as a
# full drop-in replacement for Ollama or alongside Ollama.
#
# Usage examples:
#   # 1) Wire Direct to an already-running Strata server on 127.0.0.1:8080:
#   ./setup_strata.sh --existing-strata
#
#   # 2) Install Strata binary + configure Direct in pure Strata mode:
#   ./setup_strata.sh --data-dir /mnt/models/strata --idle-unload 120
#
#   # 3) Hybrid mode (auto-use Strata when running, fall back to Ollama):
#   ./setup_strata.sh --existing-strata --backend auto --keep-ollama-models
# ==============================================================================

set -euo pipefail

RED='\033[0;31m'
GREEN='\033[0;32m'
BLUE='\033[0;34m'
YELLOW='\033[1;33m'
NC='\033[0m'

log_info()    { echo -e "${BLUE}[INFO]${NC} $1"; }
log_success() { echo -e "${GREEN}[OK]${NC} $1"; }
log_warn()    { echo -e "${YELLOW}[WARN]${NC} $1"; }
log_error()   { echo -e "${RED}[ERROR]${NC} $1" >&2; }

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

EXISTING_STRATA=0
BACKEND="strata"
STRATA_URL="http://127.0.0.1:8080"
STRATA_API_KEY=""
CONFIG_PATH=""
DATA_DIR="${STRATA_DATA_DIR:-$HOME/.local/share/strata}"
PORT="8080"
FAMILY="qwen"
MODEL_SPEC=""
IDLE_UNLOAD="120"
KEEP_OLLAMA_MODELS=0
WRITE_SERVICE=0

usage() {
    cat <<EOF
Direct AI Node — Strata Setup & Hookup Script

Options:
  --existing-strata          Skip installing Strata; connect Direct to an already-running server
  --backend <mode>           LLM_BACKEND value: strata | auto | openai (default: strata)
  --url <url>                Strata/OpenAI base URL (default: http://127.0.0.1:8080)
  --port <port>              Port for Strata service (default: 8080; updates --url if default)
  --api-key <key>            Optional Bearer API key if Strata requires authentication
  --config <path>            Path to Direct AI config.ini (auto-detected if omitted)
  --data-dir <dir>           Directory for Strata models & cache (default: \$HOME/.local/share/strata)
  --family <name>            Model family for generated systemd unit (default: qwen)
  --model <spec>             Optional Strata model/tier spec for generated systemd unit
  --idle-unload <sec>        Idle VRAM unload timeout in seconds for ComfyUI/voice coexistence (default: 120)
  --keep-ollama-models       Do not overwrite DEFAULT_MODEL/WORK_MODEL/FUN_MODEL/VISION_MODEL in config.ini
  --write-service            Install /etc/systemd/system/direct-strata.service (requires root)
  -h, --help                 Show this help message
EOF
}

URL_EXPLICIT=0
while [ $# -gt 0 ]; do
    case "$1" in
        --existing-strata) EXISTING_STRATA=1; shift ;;
        --backend) BACKEND="$(echo "$2" | tr '[:upper:]' '[:lower:]')"; shift 2 ;;
        --url) STRATA_URL="$2"; URL_EXPLICIT=1; shift 2 ;;
        --port) PORT="$2"; shift 2 ;;
        --api-key) STRATA_API_KEY="$2"; shift 2 ;;
        --config) CONFIG_PATH="$2"; shift 2 ;;
        --data-dir) DATA_DIR="$2"; shift 2 ;;
        --family) FAMILY="$2"; shift 2 ;;
        --model) MODEL_SPEC="$2"; shift 2 ;;
        --idle-unload) IDLE_UNLOAD="$2"; shift 2 ;;
        --keep-ollama-models) KEEP_OLLAMA_MODELS=1; shift ;;
        --write-service) WRITE_SERVICE=1; shift ;;
        -h|--help) usage; exit 0 ;;
        *) log_error "Unknown option: $1"; usage; exit 1 ;;
    esac
done

if [ "$URL_EXPLICIT" -eq 0 ] && [ "$PORT" != "8080" ]; then
    STRATA_URL="http://127.0.0.1:${PORT}"
fi

if [[ "$BACKEND" != "strata" && "$BACKEND" != "auto" && "$BACKEND" != "openai" ]]; then
    log_error "Invalid --backend '$BACKEND'. Expected: strata, auto, or openai."
    exit 1
fi

# 1. Locate Direct AI config.ini
if [ -z "$CONFIG_PATH" ]; then
    for candidate in \
        "$SCRIPT_DIR/config.ini" \
        "/opt/direct/ai/config.ini" \
        "/opt/onmychat/config.ini"; do
        if [ -f "$candidate" ]; then
            CONFIG_PATH="$candidate"
            break
        fi
    done
fi

if [ -z "$CONFIG_PATH" ]; then
    CONFIG_PATH="$SCRIPT_DIR/config.ini"
    if [ -f "$SCRIPT_DIR/config.example.ini" ]; then
        log_info "Creating $CONFIG_PATH from config.example.ini..."
        cp "$SCRIPT_DIR/config.example.ini" "$CONFIG_PATH"
    else
        log_warn "No config.ini found; creating minimal $CONFIG_PATH"
        printf "[settings]\n" > "$CONFIG_PATH"
    fi
fi

# 2. Install Strata binary unless --existing-strata was specified
STRATA_BIN="$(command -v strata || true)"
if [ -z "$STRATA_BIN" ] && [ -x "$HOME/.local/bin/strata" ]; then
    STRATA_BIN="$HOME/.local/bin/strata"
fi

if [ "$EXISTING_STRATA" -eq 0 ]; then
    if [ -n "$STRATA_BIN" ]; then
        log_success "Strata is already installed at: $STRATA_BIN"
    else
        log_info "Installing Strata via official release installer (Niko1221/Strata)..."
        TMP_INSTALLER="$(mktemp /tmp/strata-install.XXXXXX.sh)"
        trap 'rm -f "$TMP_INSTALLER"' EXIT
        curl -fsSL --connect-timeout 15 --max-time 120 \
            "https://github.com/Niko1221/Strata/releases/latest/download/install.sh" \
            -o "$TMP_INSTALLER"
        sh "$TMP_INSTALLER"
        STRATA_BIN="$(command -v strata || true)"
        if [ -z "$STRATA_BIN" ] && [ -x "$HOME/.local/bin/strata" ]; then
            STRATA_BIN="$HOME/.local/bin/strata"
        fi
        if [ -n "$STRATA_BIN" ]; then
            log_success "Strata installed at: $STRATA_BIN"
        else
            log_warn "Strata installer finished, but 'strata' is not yet on PATH. Add \$HOME/.local/bin to PATH."
            STRATA_BIN="$HOME/.local/bin/strata"
        fi
    fi

    mkdir -p "$DATA_DIR"
    if [ -x "$STRATA_BIN" ] && [ -n "$IDLE_UNLOAD" ] && [ "$IDLE_UNLOAD" != "0" ]; then
        log_info "Configuring Strata idle VRAM unload (${IDLE_UNLOAD}s) for ComfyUI/voice coexistence..."
        "$STRATA_BIN" launch --set "idle-unload=${IDLE_UNLOAD}" --show-defaults >/dev/null 2>&1 || \
            log_warn "Could not set idle-unload default automatically (set manually with: strata launch --set idle-unload=${IDLE_UNLOAD})."
    fi
fi

# 3. Update Direct config.ini safely using Python (preserves comments & formatting)
log_info "Updating Direct AI configuration: $CONFIG_PATH"
python3 - "$CONFIG_PATH" "$BACKEND" "$STRATA_URL" "$STRATA_API_KEY" "$KEEP_OLLAMA_MODELS" <<'PYEOF'
import re
import sys
from pathlib import Path

cfg_path = Path(sys.argv[1])
backend = sys.argv[2]
strata_url = sys.argv[3].rstrip("/")
api_key = sys.argv[4]
keep_models = sys.argv[5] == "1"

text = cfg_path.read_text(encoding="utf-8") if cfg_path.exists() else "[settings]\n"
if "[settings]" not in text:
    text = "[settings]\n" + text

updates = {
    "LLM_BACKEND": backend,
    "STRATA_URL": strata_url,
    "STRATA_API_KEY": api_key,
}
if not keep_models and backend == "strata":
    updates.update({
        "DEFAULT_MODEL": "strata",
        "WORK_MODEL": "strata",
        "FUN_MODEL": "strata",
        "VISION_MODEL": "strata",
    })

lines = text.splitlines()
found = set()
out_lines = []
in_settings = False
inserted_missing = False

def emit_missing(target_list):
    missing = [k for k in updates if k not in found]
    if missing:
        target_list.append("")
        target_list.append("# Added by setup_strata.sh")
        for k in missing:
            target_list.append(f"{k} = {updates[k]}")

for line in lines:
    sec_m = re.match(r"^\s*\[([^\]]+)\]\s*$", line)
    if sec_m:
        if in_settings and not inserted_missing:
            emit_missing(out_lines)
            inserted_missing = True
        in_settings = sec_m.group(1).strip().lower() == "settings"
        out_lines.append(line)
        continue

    if in_settings:
        m = re.match(r"^\s*([A-Za-z0-9_]+)\s*=", line)
        if m and m.group(1) in updates:
            key = m.group(1)
            out_lines.append(f"{key} = {updates[key]}")
            found.add(key)
            continue
    out_lines.append(line)

if in_settings and not inserted_missing:
    emit_missing(out_lines)

cfg_path.write_text("\n".join(out_lines) + "\n", encoding="utf-8")
PYEOF
log_success "Updated $CONFIG_PATH (LLM_BACKEND=$BACKEND, STRATA_URL=$STRATA_URL)"

# 4. Probe live Strata endpoint if reachable
AUTH_ARGS=()
if [ -n "$STRATA_API_KEY" ]; then
    AUTH_ARGS=(-H "Authorization: Bearer ${STRATA_API_KEY}")
else
    AUTH_ARGS=(-H "Authorization: Bearer no-key-required")
fi

if MODELS_JSON="$(curl -fsS --connect-timeout 2 --max-time 4 "${AUTH_ARGS[@]}" "${STRATA_URL%/}/v1/models" 2>/dev/null)"; then
    log_success "Strata endpoint reachable at ${STRATA_URL%/}/v1/models"
    echo "$MODELS_JSON" | python3 -c '
import json, sys
try:
    d = json.load(sys.stdin)
    ids = [m.get("id") for m in (d.get("data") or []) if isinstance(m, dict) and m.get("id")]
    if ids:
        print("  Loaded models: " + ", ".join(ids))
except Exception:
    pass
' || true
else
    log_warn "No Strata server is currently listening on ${STRATA_URL}."
fi

# 5. Generate systemd unit (optional install when --write-service & root)
LAUNCH_ARGS="--family ${FAMILY} --port ${PORT} --access local --no-api-key --no-tui --yes --data-dir ${DATA_DIR}"
if [ -n "$MODEL_SPEC" ]; then
    LAUNCH_ARGS="--family ${FAMILY} --model ${MODEL_SPEC} --port ${PORT} --access local --no-api-key --no-tui --yes --data-dir ${DATA_DIR}"
fi
RUN_USER="${SUDO_USER:-$USER}"
UNIT_CONTENT="[Unit]
Description=Direct Strata Local MoE Inference Server
After=network-online.target

[Service]
Type=simple
User=${RUN_USER}
Environment=HOME=$(eval echo "~$RUN_USER")
ExecStart=${STRATA_BIN:-/usr/local/bin/strata} launch ${LAUNCH_ARGS}
Restart=on-failure
RestartSec=5

[Install]
WantedBy=multi-user.target
"

if [ "$WRITE_SERVICE" -eq 1 ]; then
    if [ "$EUID" -ne 0 ]; then
        log_error "--write-service requires root privileges (run with sudo)."
        exit 1
    fi
    printf "%s" "$UNIT_CONTENT" > /etc/systemd/system/direct-strata.service
    systemctl daemon-reload
    log_success "Installed /etc/systemd/system/direct-strata.service"
    log_info "Enable and start after selecting/downloading your model:"
    echo "  sudo systemctl enable --now direct-strata"
elif [ "$EXISTING_STRATA" -eq 0 ]; then
    echo ""
    log_info "Quickstart — launch Strata interactively (picks the best MoE model for your GPU):"
    echo "  ${STRATA_BIN:-strata} launch --port ${PORT} --access local --no-api-key --data-dir ${DATA_DIR}"
    echo ""
    log_info "Or save this headless systemd unit to /etc/systemd/system/direct-strata.service:"
    echo "------------------------------------------------------------------------------"
    printf "%s" "$UNIT_CONTENT"
    echo "------------------------------------------------------------------------------"
fi

echo ""
log_success "Strata integration configured! Verify Direct backend status with:"
echo "  curl -s http://127.0.0.1:4000/api/llm/status"
