#!/usr/bin/env bash
# ==============================================================================
# Direct Sovereign Personal AI Node — 1-Click Pay-As-You-Go Vast.ai Provisioning
# ==============================================================================
# Turns any affordable 12-24 GB Vast.ai GPU (vastai/comfy base image) into a
# complete, private, sovereign Direct Personal AI & Creative Cloud Node:
#   1. ComfyUI + StrataRing (Krea 2 BF16 / MiniMax H3 Video+Audio on 12-16 GB GPU)
#   2. Ollama local LLM engine (persistent in /workspace/direct/ollama_models)
#   3. Direct AI Backend (onmychat :4000 — Chat, ChromaDB RAG, Voice, MCP, Studio)
#   4. Personal Sovereign GunDB Hub (:8765 — persistent in /workspace/direct/gun_radata)
#   5. Direct P2P Node (onmydisk — persistent LinkID in /workspace/direct/onmydisk_config)
#   6. Pay-As-You-Go Idle Auto-Sleep Watchdog (stops GPU automatically when idle)
#
# Usage in Vast.ai Template -> Environment Variables:
#   PROVISIONING_SCRIPT=https://raw.githubusercontent.com/alexeyvolkoff/direct/main/ai/deploy/vast/provision_sovereign_node.sh
#   DIRECT_NODE_NAME=My-Direct-Node
#   STRATARING_PRESET=krea2            # krea2 | zimage | minimax_h3 | all | none
#   DIRECT_OLLAMA_MODELS=qwen3:8b      # comma-separated models to preload into Ollama
#   ENABLE_PERSONAL_HUB=1              # 1 = run private GunDB relay on :8765
#   IDLE_SLEEP_MINUTES=20              # auto-sleep after N idle minutes (requires VAST_API_KEY)
#   VAST_API_KEY=                      # optional: user's Vast.ai API key for auto-sleep
#
# Recommended Vast.ai filter:
#   gpu_ram>=12 cpu_ram>=48 disk_space>=100 pcie_bw>=10
#   (For MiniMax H3 BF16 video: cpu_ram>=64 disk_space>=140)
# ==============================================================================

set -euo pipefail

WORKSPACE="${WORKSPACE:-/workspace}"
DIRECT_ROOT="${WORKSPACE}/direct"
DIRECT_REPO_DIR="${DIRECT_ROOT}/repo"
DIRECT_VENV="${DIRECT_ROOT}/venv"
DIRECT_STORAGE="${DIRECT_ROOT}/storage"
OMD_PERSIST="${DIRECT_ROOT}/onmydisk_config"
OLLAMA_MODELS_DIR="${DIRECT_ROOT}/ollama_models"
GUN_RADATA_DIR="${DIRECT_ROOT}/gun_radata"
CHROMA_DIR="${DIRECT_ROOT}/chroma_db"

DIRECT_REPO_URL="${DIRECT_REPO_URL:-https://github.com/alexeyvolkoff/direct.git}"
DIRECT_BRANCH="${DIRECT_BRANCH:-main}"
STRATARING_REPO="${STRATARING_REPO:-https://github.com/alexeyvolkoff/ComfyUI-StrataRing.git}"
STRATARING_PRESET="${STRATARING_PRESET:-krea2}"
STRATARING_UPDATE_COMFY="${STRATARING_UPDATE_COMFY:-1}"
DIRECT_NODE_NAME="${DIRECT_NODE_NAME:-My-Direct-Node}"
DIRECT_OLLAMA_MODELS="${DIRECT_OLLAMA_MODELS:-qwen3:8b}"
WORK_MODEL="${WORK_MODEL:-qwen3:8b}"
FUN_MODEL="${FUN_MODEL:-${WORK_MODEL}}"
ENABLE_PERSONAL_HUB="${ENABLE_PERSONAL_HUB:-1}"
ENABLE_POLYSTRATA="${ENABLE_POLYSTRATA:-0}"
IDLE_SLEEP_MINUTES="${IDLE_SLEEP_MINUTES:-20}"
DIRECT_AI_PORT="${DIRECT_AI_PORT:-4000}"
COMFY_PORT="${COMFY_PORT:-18188}"
GUN_HUB_PORT="${GUN_HUB_PORT:-8765}"

mkdir -p "${DIRECT_ROOT}" "${DIRECT_STORAGE}/generated" "${DIRECT_STORAGE}/avatars" \
         "${DIRECT_STORAGE}/Data" "${DIRECT_STORAGE}/Knowledge" \
         "${OMD_PERSIST}" "${OLLAMA_MODELS_DIR}" "${GUN_RADATA_DIR}" "${CHROMA_DIR}"

if [ -d "${WORKSPACE}/ComfyUI" ]; then
    COMFY_DIR="${WORKSPACE}/ComfyUI"
elif [ -d "/opt/ComfyUI" ]; then
    COMFY_DIR="/opt/ComfyUI"
else
    COMFY_DIR="${WORKSPACE}/ComfyUI"
fi

if [ -x "/venv/main/bin/python" ]; then
    COMFY_PY="/venv/main/bin/python"
    COMFY_PIP="/venv/main/bin/pip"
elif [ -x "/opt/environments/python/comfyui/bin/python" ]; then
    COMFY_PY="/opt/environments/python/comfyui/bin/python"
    COMFY_PIP="/opt/environments/python/comfyui/bin/pip"
else
    COMFY_PY="$(command -v python3)"
    COMFY_PIP="${COMFY_PY} -m pip"
fi

echo "======================================================================"
echo "  Direct Sovereign Personal AI Node (Pay-As-You-Go Vast.ai)"
echo "  Node Name      : ${DIRECT_NODE_NAME}"
echo "  Studio Preset  : ${STRATARING_PRESET}"
echo "  Ollama Models  : ${DIRECT_OLLAMA_MODELS}"
echo "  Personal Hub   : ${ENABLE_PERSONAL_HUB} (port ${GUN_HUB_PORT})"
echo "  Auto-Sleep     : ${IDLE_SLEEP_MINUTES} min idle"
echo "======================================================================"

if command -v nvidia-smi >/dev/null 2>&1; then
    nvidia-smi --query-gpu=name,memory.total,pcie.link.gen.current,pcie.link.width.current --format=csv,noheader || true
fi
RAM_GB="$(awk '/MemTotal/ {printf "%.0f", $2/1024/1024}' /proc/meminfo 2>/dev/null || echo 0)"
echo "[DirectSovereign] Host System RAM: ${RAM_GB} GB"

# ------------------------------------------------------------------------------
# 1. System packages (idempotent; fast on wake)
# ------------------------------------------------------------------------------
export DEBIAN_FRONTEND=noninteractive
NEED_APT=()
command -v curl >/dev/null 2>&1 || NEED_APT+=(curl)
command -v wget >/dev/null 2>&1 || NEED_APT+=(wget)
command -v ffmpeg >/dev/null 2>&1 || NEED_APT+=(ffmpeg)
command -v pdftotext >/dev/null 2>&1 || NEED_APT+=(poppler-utils)
command -v pandoc >/dev/null 2>&1 || NEED_APT+=(pandoc)
if [ "${#NEED_APT[@]}" -gt 0 ]; then
    apt-get update -qq || true
    apt-get install -y -qq --no-install-recommends "${NEED_APT[@]}" || true
fi

# ------------------------------------------------------------------------------
# 2. Direct Repository (persisted on /workspace/direct/repo)
# ------------------------------------------------------------------------------
if [ -d "${DIRECT_REPO_DIR}/.git" ]; then
    echo "[DirectSovereign] Direct repo already present on /workspace (fast resume)."
    git -C "${DIRECT_REPO_DIR}" pull --ff-only 2>/dev/null || true
else
    echo "[DirectSovereign] Cloning Direct repository (${DIRECT_BRANCH})..."
    git clone --depth 1 -b "${DIRECT_BRANCH}" "${DIRECT_REPO_URL}" "${DIRECT_REPO_DIR}"
fi

# ------------------------------------------------------------------------------
# 3. Ollama Local LLM Server (models persisted in /workspace/direct/ollama_models)
# ------------------------------------------------------------------------------
if ! command -v ollama >/dev/null 2>&1; then
    echo "[DirectSovereign] Installing Ollama..."
    curl -fsSL https://ollama.com/install.sh | sh
fi

export OLLAMA_MODELS="${OLLAMA_MODELS_DIR}"
export OLLAMA_KEEP_ALIVE="${OLLAMA_KEEP_ALIVE:-5m}"
export OLLAMA_HOST="127.0.0.1:11434"

pkill -f "ollama serve" 2>/dev/null || true
nohup env OLLAMA_MODELS="${OLLAMA_MODELS_DIR}" OLLAMA_KEEP_ALIVE="${OLLAMA_KEEP_ALIVE}" OLLAMA_HOST="127.0.0.1:11434" \
    ollama serve >> /var/log/direct-ollama.log 2>&1 &

# Wait briefly for Ollama API, then pull requested models in background
(
    for _ in $(seq 1 20); do
        if curl -sf http://127.0.0.1:11434/api/tags >/dev/null 2>&1; then
            break
        fi
        sleep 1
    done
    IFS=',' read -ra _MODELS <<< "${DIRECT_OLLAMA_MODELS}"
    for m in "${_MODELS[@]}"; do
        m="$(echo "${m}" | xargs)"
        [ -z "${m}" ] && continue
        if ! ollama list 2>/dev/null | awk '{print $1}' | grep -Fxq "${m}"; then
            echo "[DirectSovereign] Pulling Ollama model '${m}' in background..." | tee -a /var/log/direct-ollama-pull.log
            OLLAMA_MODELS="${OLLAMA_MODELS_DIR}" ollama pull "${m}" >> /var/log/direct-ollama-pull.log 2>&1 || true
        fi
    done
) &

# ------------------------------------------------------------------------------
# 3b. Optional PolyStrata MoE Engine (26B-95B MoE on 12-16 GB GPU, one-line installer)
# ------------------------------------------------------------------------------
if [ "${ENABLE_POLYSTRATA}" = "1" ]; then
    POLY_DIR="${DIRECT_ROOT}/polystrata"
    if [ ! -x "${POLY_DIR}/bin/polystrata" ] && ! command -v polystrata >/dev/null 2>&1; then
        echo "[DirectSovereign] Installing PolyStrata self-contained bundle into ${POLY_DIR}..."
        POLYSTRATA_INSTALL_DIR="${POLY_DIR}" POLYSTRATA_BIN_DIR="${POLY_DIR}/bin" \
            curl -fsSL https://github.com/simplexai-labs/PolyStrata/releases/latest/download/polystrata-install.sh | sh || true
    fi
    ln -sf "${POLY_DIR}/bin/polystrata" /usr/local/bin/polystrata 2>/dev/null || true
    echo "[DirectSovereign] PolyStrata ready in ${POLY_DIR} (run 'polystrata' in terminal to pick & serve MoE models on :8080)."
fi

# ------------------------------------------------------------------------------
# 4. ComfyUI + StrataRing (BF16 Krea 2 / MiniMax H3 on 12-16 GB GPUs)
# ------------------------------------------------------------------------------
if [ ! -d "${COMFY_DIR}" ]; then
    git clone --depth 1 https://github.com/comfyanonymous/ComfyUI.git "${COMFY_DIR}"
    ${COMFY_PIP} install --no-cache-dir -q -r "${COMFY_DIR}/requirements.txt" || true
elif [ "${STRATARING_UPDATE_COMFY}" = "1" ] && [ -d "${COMFY_DIR}/.git" ] && [ ! -f "${DIRECT_ROOT}/.comfy_initialized" ]; then
    echo "[DirectSovereign] Updating ComfyUI to latest master (first boot)..."
    git -C "${COMFY_DIR}" fetch --depth 1 origin master || true
    git -C "${COMFY_DIR}" reset --hard origin/master || true
    ${COMFY_PIP} install --no-cache-dir -q -r "${COMFY_DIR}/requirements.txt" || true
    touch "${DIRECT_ROOT}/.comfy_initialized"
fi

NODE_DIR="${COMFY_DIR}/custom_nodes/ComfyUI-StrataRing"
mkdir -p "${COMFY_DIR}/custom_nodes"
if [ -d "${NODE_DIR}/.git" ]; then
    git -C "${NODE_DIR}" pull --ff-only 2>/dev/null || true
else
    git clone --depth 1 "${STRATARING_REPO}" "${NODE_DIR}"
    ${COMFY_PIP} install --no-cache-dir -q "huggingface_hub[hf_transfer]" hf_transfer comfy-kitchen || true
fi

mkdir -p "${COMFY_DIR}/user/default/workflows"
cp -f "${NODE_DIR}"/workflows/*.json "${COMFY_DIR}/user/default/workflows/" 2>/dev/null || true

if [ "${STRATARING_PRESET}" != "none" ] && [ "${STRATARING_PRESET}" != "off" ]; then
    echo "[DirectSovereign] Syncing StrataRing preset '${STRATARING_PRESET}' in background..."
    (
        export HF_HUB_ENABLE_HF_TRANSFER=1
        "${COMFY_PY}" "${NODE_DIR}/deploy/download_models.py" \
            --models-dir "${COMFY_DIR}/models" \
            --preset "${STRATARING_PRESET}" >> "${WORKSPACE}/strataring-download.log" 2>&1 || true
    ) &
fi

# ------------------------------------------------------------------------------
# 5. Direct AI Backend (onmychat :4000, persistent venv on /workspace/direct/venv)
# ------------------------------------------------------------------------------
if [ ! -x "${DIRECT_VENV}/bin/uvicorn" ]; then
    echo "[DirectSovereign] Building persistent Direct AI venv in ${DIRECT_VENV} (CPU-only torch for fast boot)..."
    python3 -m venv "${DIRECT_VENV}"
    "${DIRECT_VENV}/bin/pip" install --upgrade -q pip wheel setuptools uv
    # Pre-install lightweight CPU PyTorch (~180 MB vs 3.5 GB CUDA) since Direct AI only uses CPU embeddings
    # while ComfyUI & Ollama own GPU CUDA. Cuts first boot by ~4 minutes and saves ~5 GB disk.
    "${DIRECT_VENV}/bin/uv" pip install --python "${DIRECT_VENV}/bin/python" --no-cache \
        --index-url https://download.pytorch.org/whl/cpu torch || \
        "${DIRECT_VENV}/bin/pip" install --no-cache-dir -q --index-url https://download.pytorch.org/whl/cpu torch || true
    "${DIRECT_VENV}/bin/uv" pip install --python "${DIRECT_VENV}/bin/python" --no-cache \
        -r "${DIRECT_REPO_DIR}/ai/requirements.txt" || \
        "${DIRECT_VENV}/bin/pip" install --no-cache-dir -q -r "${DIRECT_REPO_DIR}/ai/requirements.txt"
fi

AI_DIR="${DIRECT_REPO_DIR}/ai"
cat > "${AI_DIR}/config.ini" <<EOF
[SETTINGS]
LLM_BACKEND = ${LLM_BACKEND:-ollama}
OLLAMA_URL = http://127.0.0.1:11434
STRATA_URL = http://127.0.0.1:8080
DEFAULT_MODEL = ${WORK_MODEL}
WORK_MODEL = ${WORK_MODEL}
FUN_MODEL = ${FUN_MODEL}
COMFY_API_URL = http://127.0.0.1:${COMFY_PORT}
COMFY_OUTPUT_DIR = ${COMFY_DIR}/output
WORKFLOW_PATH = ${AI_DIR}/flow.json
AVATAR_DIR = ${DIRECT_STORAGE}/avatars
APP_ROOT_DIR = ${DIRECT_STORAGE}
CHROMA_DB_DIR = ${CHROMA_DIR}
GATEWAY_URL = https://disk.direct
AI_PROVIDER = ${AI_PROVIDER:-local}
KREA_BACKEND = local
HISTORY_LIMIT = 20
SUMMARY_THRESHOLD = 20
EOF

pkill -f "uvicorn api:app.*--port ${DIRECT_AI_PORT}" 2>/dev/null || true
cat > /usr/local/bin/run-direct-ai.sh <<EOF
#!/usr/bin/env bash
cd "${AI_DIR}"
while true; do
    "${DIRECT_VENV}/bin/python" -m uvicorn api:app --host 127.0.0.1 --port "${DIRECT_AI_PORT}" >> /var/log/direct-ai.log 2>&1
    sleep 2
done
EOF
chmod +x /usr/local/bin/run-direct-ai.sh
nohup /usr/local/bin/run-direct-ai.sh >/dev/null 2>&1 &

# ------------------------------------------------------------------------------
# 6. Optional Personal Sovereign GunDB Hub (:8765, persisted in /workspace)
# ------------------------------------------------------------------------------
if [ "${ENABLE_PERSONAL_HUB}" = "1" ]; then
    if ! command -v node >/dev/null 2>&1; then
        echo "[DirectSovereign] Installing Node.js 22 for Personal GunDB Hub..."
        curl -fsSL https://deb.nodesource.com/setup_22.x | bash - >/dev/null 2>&1 || true
        apt-get install -y -qq nodejs || true
    fi
    HUB_DIR="${DIRECT_REPO_DIR}/services/gun-hub"
    if command -v node >/dev/null 2>&1 && [ -d "${HUB_DIR}" ]; then
        if [ ! -d "${HUB_DIR}/node_modules" ]; then
            (cd "${HUB_DIR}" && npm install --omit=dev --silent) || true
        fi
        pkill -f "node ${HUB_DIR}/hub.js" 2>/dev/null || true
        cat > /usr/local/bin/run-direct-hub.sh <<EOF
#!/usr/bin/env bash
cd "${HUB_DIR}"
while true; do
    PORT="${GUN_HUB_PORT}" REPO_PATH="${GUN_RADATA_DIR}" GUN_PEERS="" \
        node "${HUB_DIR}/hub.js" >> /var/log/direct-gun-hub.log 2>&1
    sleep 2
done
EOF
        chmod +x /usr/local/bin/run-direct-hub.sh
        nohup /usr/local/bin/run-direct-hub.sh >/dev/null 2>&1 &
        echo "[DirectSovereign] Personal GunDB Hub started on :${GUN_HUB_PORT} (data: ${GUN_RADATA_DIR})"
    fi
fi

# ------------------------------------------------------------------------------
# 7. Headless Direct P2P Node (onmydisk — persistent LinkID in /workspace)
# ------------------------------------------------------------------------------
if ! command -v onmydisk >/dev/null 2>&1; then
    echo "[DirectSovereign] Installing Direct P2P Node (onmydisk-connector)..."
    wget -q -O /tmp/onmydisk-connector-amd64.deb \
        "https://forge.disk.direct/repo/OnMyDisk/Connector/onmydisk-connector-amd64.deb"
    apt-get install -y -qq --no-install-recommends /tmp/onmydisk-connector-amd64.deb || \
        (dpkg -i /tmp/onmydisk-connector-amd64.deb && apt-get install -f -y -qq --no-install-recommends)
    rm -f /tmp/onmydisk-connector-amd64.deb
fi

if [ ! -L /etc/onmydisk ]; then
    if [ -d /etc/onmydisk ]; then
        cp -rn /etc/onmydisk/. "${OMD_PERSIST}/" 2>/dev/null || true
        rm -rf /etc/onmydisk
    fi
    ln -s "${OMD_PERSIST}" /etc/onmydisk
fi

python3 - <<PY
import configparser, os, pathlib

conf_path = pathlib.Path("/etc/onmydisk/onmydisk.conf")
cp = configparser.ConfigParser(interpolation=None)
cp.optionxform = str
if conf_path.exists():
    cp.read(conf_path)

cp.setdefault("General", {})
cp["General"]["AiServer"] = "http://127.0.0.1:${DIRECT_AI_PORT}"

cp.setdefault("Network", {})
cp["Network"]["host"] = "disk.direct"
cp["Network"]["port"] = "9020"
cp["Network"]["connect"] = "true"
cp["Network"]["CA"] = "ssl/rootCA.crt"
cp["Network"]["Cert"] = "ssl/user.crt"
cp["Network"]["pKey"] = "ssl/user.key"
cp["Network"]["pKeyPass"] = "'onmydisk'"
cp["Network"]["TreatSslErrorsAsWarnings"] = "true"

cp.setdefault("Settings", {})
cp["Settings"]["server"] = "disk.direct"
cp["Settings"]["port"] = "9020"
cp["Settings"]["GuestPairing"] = "true"
cp["Settings"]["hostname"] = os.environ.get("DIRECT_NODE_NAME", "My-Direct-Node")
cp["Settings"]["localAI"] = "true"
cp["Settings"]["aiBase"] = "http://127.0.0.1:${DIRECT_AI_PORT}"
cp["Settings"]["aiProvider"] = "local"
cp["Settings"]["localSearch"] = "false"
cp["Settings"]["updateSamba"] = "false"
cp["Settings"]["sitesEnabled"] = "false"
cp["Settings"]["automount"] = "false"
cp["Settings"]["autoreindex"] = "false"

cp.setdefault("Shares", {})
cp["Shares"]["Data"] = "${DIRECT_STORAGE}/Data"
cp["Shares"]["Knowledge"] = "${DIRECT_STORAGE}/Knowledge"
cp["Shares"]["Studio"] = "${DIRECT_STORAGE}"
cp["Shares"]["ComfyOutput"] = "${COMFY_DIR}/output"

with conf_path.open("w") as f:
    cp.write(f, space_around_delimiters=False)
PY

pkill -f "/usr/bin/onmydisk" 2>/dev/null || true
cat > /usr/local/bin/run-direct-node.sh <<'EOF'
#!/usr/bin/env bash
while true; do
    /usr/bin/onmydisk >> /var/log/onmydisk-sovereign.log 2>&1
    sleep 2
done
EOF
chmod +x /usr/local/bin/run-direct-node.sh
nohup /usr/local/bin/run-direct-node.sh >/dev/null 2>&1 &

LINK_ID=""
for _ in $(seq 1 25); do
    if [ -s /etc/onmydisk/device.id ]; then
        LINK_ID="$(tr -d '[:space:]' < /etc/onmydisk/device.id)"
        [ -n "${LINK_ID}" ] && break
    fi
    sleep 1
done

# ------------------------------------------------------------------------------
# 8. Pay-As-You-Go Idle Auto-Sleep Watchdog + Supervisord Wake Persistence
# ------------------------------------------------------------------------------
cat > /usr/local/bin/run-direct-ollama.sh <<EOF
#!/usr/bin/env bash
export OLLAMA_MODELS="${OLLAMA_MODELS_DIR}"
export OLLAMA_KEEP_ALIVE="${OLLAMA_KEEP_ALIVE}"
export OLLAMA_HOST="127.0.0.1:11434"
exec ollama serve
EOF
cat > /usr/local/bin/run-direct-watchdog.sh <<EOF
#!/usr/bin/env bash
export WORKSPACE="${WORKSPACE}"
export IDLE_SLEEP_MINUTES="${IDLE_SLEEP_MINUTES}"
export COMFY_PORT="${COMFY_PORT}"
exec python3 "${DIRECT_REPO_DIR}/ai/deploy/vast/idle_watchdog.py"
EOF
chmod +x /usr/local/bin/run-direct-ollama.sh /usr/local/bin/run-direct-watchdog.sh

# Register all Direct services with Vast.ai's supervisord so waking a stopped pod
# automatically restarts Ollama, Direct AI, Personal GunDB Hub, onmydisk (same LinkID),
# and the idle watchdog in ~15 seconds without re-running provisioning.
if [ -d /etc/supervisor/conf.d ]; then
    cat > /etc/supervisor/conf.d/direct-sovereign.conf <<EOF
[program:direct-ollama]
command=/usr/local/bin/run-direct-ollama.sh
autostart=true
autorestart=true
stdout_logfile=/var/log/direct-ollama.log
stderr_logfile=/var/log/direct-ollama.log

[program:direct-ai]
command=${DIRECT_VENV}/bin/python -m uvicorn api:app --host 127.0.0.1 --port ${DIRECT_AI_PORT}
directory=${AI_DIR}
autostart=true
autorestart=true
stdout_logfile=/var/log/direct-ai.log
stderr_logfile=/var/log/direct-ai.log

[program:direct-onmydisk]
command=/usr/bin/onmydisk
autostart=true
autorestart=true
stdout_logfile=/var/log/onmydisk-sovereign.log
stderr_logfile=/var/log/onmydisk-sovereign.log

[program:direct-idle-watchdog]
command=/usr/local/bin/run-direct-watchdog.sh
autostart=true
autorestart=true
stdout_logfile=/var/log/direct-idle-watchdog.log
stderr_logfile=/var/log/direct-idle-watchdog.log
EOF
    if [ "${ENABLE_PERSONAL_HUB}" = "1" ] && [ -d "${DIRECT_REPO_DIR}/services/gun-hub" ]; then
        cat >> /etc/supervisor/conf.d/direct-sovereign.conf <<EOF

[program:direct-gun-hub]
command=/usr/bin/env PORT=${GUN_HUB_PORT} REPO_PATH=${GUN_RADATA_DIR} GUN_PEERS= node ${DIRECT_REPO_DIR}/services/gun-hub/hub.js
directory=${DIRECT_REPO_DIR}/services/gun-hub
autostart=true
autorestart=true
stdout_logfile=/var/log/direct-gun-hub.log
stderr_logfile=/var/log/direct-gun-hub.log
EOF
    fi
    echo "[DirectSovereign] Installed /etc/supervisor/conf.d/direct-sovereign.conf for instant Wake-from-Sleep."
fi

pkill -f "idle_watchdog.py" 2>/dev/null || true
nohup env \
    WORKSPACE="${WORKSPACE}" \
    IDLE_SLEEP_MINUTES="${IDLE_SLEEP_MINUTES}" \
    COMFY_PORT="${COMFY_PORT}" \
    VAST_API_KEY="${VAST_API_KEY:-}" \
    CONTAINER_ID="${CONTAINER_ID:-${VAST_CONTAINERID:-}}" \
    python3 "${DIRECT_REPO_DIR}/ai/deploy/vast/idle_watchdog.py" \
    >> /var/log/direct-idle-watchdog.log 2>&1 &

# ------------------------------------------------------------------------------
# 9. Print Ready Summary & Save to /workspace/DIRECT_NODE_INFO.txt
# ------------------------------------------------------------------------------
{
    echo "LINK_ID=${LINK_ID:-pending}"
    echo "AI_CHAT_URL=https://ai-agent.direct/?ai_node=${LINK_ID:-pending}"
    echo "STUDIO_URL=https://imagine.direct/?ai_node=${LINK_ID:-pending}"
    echo "DISK_URL=https://disk.direct/"
    echo "PERSONAL_HUB_PORT=${GUN_HUB_PORT}"
    echo "IDLE_SLEEP_MINUTES=${IDLE_SLEEP_MINUTES}"
    echo "INSTANCE_ID=${CONTAINER_ID:-${VAST_CONTAINERID:-unknown}}"
} > "${WORKSPACE}/DIRECT_NODE_INFO.txt"

echo ""
echo "======================================================================"
echo "  Direct Sovereign Personal AI Node READY!"
echo "  Direct LinkID    : ${LINK_ID:-check /var/log/onmydisk-sovereign.log}"
echo "  1-Click AI Chat  : https://ai-agent.direct/?ai_node=${LINK_ID:-<LinkID>}"
echo "  1-Click Studio   : https://imagine.direct/?ai_node=${LINK_ID:-<LinkID>}"
echo "  Personal Gun Hub : port ${GUN_HUB_PORT} (enabled=${ENABLE_PERSONAL_HUB})"
echo "  Auto-Sleep       : ${IDLE_SLEEP_MINUTES} min idle (set VAST_API_KEY env var)"
echo "  Saved info       : ${WORKSPACE}/DIRECT_NODE_INFO.txt"
echo "======================================================================"
echo ""
