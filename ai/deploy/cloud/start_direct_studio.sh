#!/usr/bin/env bash
# ==============================================================================
# Direct Studio (imagine.direct) + ComfyUI-StrataRing Cloud Entrypoint
# Starts:
#   1. ComfyUI + StrataRing BF16 (:8188) + STRATARING_PRESET model sync
#   2. Direct AI API (uvicorn :4000) bridged to local ComfyUI (:8188)
#   3. Headless Direct P2P Node (onmydisk) -> prints LinkID & imagine.direct URL
# ==============================================================================
set -euo pipefail

COMFY_DIR="${COMFY_DIR:-/opt/ComfyUI}"
COMFY_PORT="${COMFY_PORT:-8188}"
DIRECT_AI_DIR="${DIRECT_AI_DIR:-/opt/direct-ai}"
DIRECT_AI_VENV="${DIRECT_AI_VENV:-/opt/direct-ai-venv}"
DIRECT_AI_PORT="${DIRECT_AI_PORT:-4000}"
WORKSPACE="${WORKSPACE:-/workspace}"
STRATARING_PRESET="${STRATARING_PRESET:-krea2}"
STRATARING_BG_DOWNLOAD="${STRATARING_BG_DOWNLOAD:-1}"
NODE_NAME="${DIRECT_NODE_NAME:-Cloud-GPU-Studio}"
NODE_DIR="${COMFY_DIR}/custom_nodes/ComfyUI-StrataRing"

echo "======================================================================"
echo "  imagine.direct Cloud Studio + ComfyUI-StrataRing"
echo "  Preset        : ${STRATARING_PRESET}"
echo "  ComfyUI port  : ${COMFY_PORT}"
echo "  Direct AI API : 127.0.0.1:${DIRECT_AI_PORT}"
echo "======================================================================"

if command -v nvidia-smi >/dev/null 2>&1; then
    nvidia-smi --query-gpu=name,memory.total,pcie.link.gen.current,pcie.link.width.current --format=csv,noheader || true
fi

# 1. Persistent workspace layout (RunPod / Vast.ai /workspace)
STORAGE_ROOT="${WORKSPACE}/direct_studio"
OMD_PERSIST="${WORKSPACE}/onmydisk_config"
if [ -d "${WORKSPACE}" ] && [ -w "${WORKSPACE}" ]; then
    mkdir -p "${WORKSPACE}/models" "${WORKSPACE}/output" "${WORKSPACE}/input" \
             "${WORKSPACE}/workflows" "${STORAGE_ROOT}/generated" "${OMD_PERSIST}"
    for sub in diffusion_models text_encoders vae loras checkpoints; do
        mkdir -p "${WORKSPACE}/models/${sub}"
    done
    for dir in models output input; do
        if [ ! -L "${COMFY_DIR}/${dir}" ]; then
            if [ -d "${COMFY_DIR}/${dir}" ]; then
                cp -rn "${COMFY_DIR}/${dir}/." "${WORKSPACE}/${dir}/" 2>/dev/null || true
                rm -rf "${COMFY_DIR}/${dir}"
            fi
            ln -s "${WORKSPACE}/${dir}" "${COMFY_DIR}/${dir}"
        fi
    done
    mkdir -p "${COMFY_DIR}/user/default"
    if [ ! -L "${COMFY_DIR}/user/default/workflows" ]; then
        cp -rn "${NODE_DIR}"/workflows/*.json "${WORKSPACE}/workflows/" 2>/dev/null || true
        rm -rf "${COMFY_DIR}/user/default/workflows"
        ln -s "${WORKSPACE}/workflows" "${COMFY_DIR}/user/default/workflows"
    fi
else
    STORAGE_ROOT="/tmp/direct_studio"
    OMD_PERSIST="/tmp/onmydisk_config"
    mkdir -p "${STORAGE_ROOT}/generated" "${OMD_PERSIST}"
fi

# 2. Download official SFW BF16 weights for selected preset
if [ "${STRATARING_PRESET}" != "none" ] && [ "${STRATARING_PRESET}" != "off" ]; then
    LOG_FILE="${WORKSPACE}/strataring-download.log"
    [ -w "${WORKSPACE}" ] || LOG_FILE="/tmp/strataring-download.log"
    if [ "${STRATARING_BG_DOWNLOAD}" = "1" ]; then
        echo "[DirectCloud] Syncing SFW preset '${STRATARING_PRESET}' in background -> ${LOG_FILE}"
        (python3 "${NODE_DIR}/deploy/download_models.py" --models-dir "${COMFY_DIR}/models" --preset "${STRATARING_PRESET}" 2>&1 | tee -a "${LOG_FILE}") &
    else
        python3 "${NODE_DIR}/deploy/download_models.py" --models-dir "${COMFY_DIR}/models" --preset "${STRATARING_PRESET}"
    fi
fi

# 3. Configure headless Direct AI backend (strictly SFW local ComfyUI bridge)
cat > "${DIRECT_AI_DIR}/config.ini" <<EOF
[SETTINGS]
LLM_BACKEND = ${LLM_BACKEND:-auto}
STRATA_URL = ${STRATA_URL:-http://127.0.0.1:8080}
OLLAMA_URL = ${OLLAMA_URL:-http://127.0.0.1:11434}
DEFAULT_MODEL = ${DEFAULT_MODEL:-gemma4:latest}
WORK_MODEL = ${WORK_MODEL:-gemma4:latest}
FUN_MODEL = ${FUN_MODEL:-gemma4:latest}
COMFY_API_URL = http://127.0.0.1:${COMFY_PORT}
COMFY_OUTPUT_DIR = ${COMFY_DIR}/output
WORKFLOW_PATH = ${DIRECT_AI_DIR}/flow.json
AVATAR_DIR = ${STORAGE_ROOT}/avatars
APP_ROOT_DIR = ${STORAGE_ROOT}
GATEWAY_URL = https://disk.direct
AI_PROVIDER = ${AI_PROVIDER:-local}
KREA_BACKEND = local
HISTORY_LIMIT = 20
SUMMARY_THRESHOLD = 20
EOF

mkdir -p "${STORAGE_ROOT}/avatars"

# 4. Configure & launch headless Direct P2P Node (onmydisk)
mkdir -p /etc/onmydisk
if [ -f "${OMD_PERSIST}/onmydisk.conf" ]; then
    cp -ru "${OMD_PERSIST}"/* /etc/onmydisk/ 2>/dev/null || true
fi
if [ ! -f /etc/onmydisk/onmydisk.conf ]; then
    cat > /etc/onmydisk/onmydisk.conf <<EOF
[General]
server=disk.direct
name=${NODE_NAME}
updateSamba=false
sitesEnabled=false
guestPairing=true
aiServiceUrl=http://127.0.0.1:${DIRECT_AI_PORT}

[Shares]
Studio=${STORAGE_ROOT}
ComfyOutput=${COMFY_DIR}/output
EOF
fi

if command -v onmydisk >/dev/null 2>&1; then
    echo "[DirectCloud] Starting headless Direct P2P Node..."
    /usr/bin/onmydisk > /tmp/onmydisk.log 2>&1 &
    # Wait briefly for LinkID generation & persist config to /workspace
    (
        for _ in $(seq 1 20); do
            LINK_ID="$(grep -Eo 'Link ID:[[:space:]]*[a-f0-9]+' /tmp/onmydisk.log 2>/dev/null | head -n1 | awk '{print $NF}' || true)"
            if [ -n "${LINK_ID}" ]; then
                cp -ru /etc/onmydisk/* "${OMD_PERSIST}/" 2>/dev/null || true
                echo ""
                echo "======================================================================"
                echo "  imagine.direct Cloud Studio Ready!"
                echo "  Direct LinkID : ${LINK_ID}"
                echo "  1-Click Open  : https://imagine.direct/?ai_node=${LINK_ID}"
                echo "  Raw ComfyUI   : http://<pod-ip>:${COMFY_PORT}"
                echo "======================================================================"
                echo ""
                break
            fi
            sleep 1
        done
    ) &
fi

# 5. Launch Direct AI API (:4000) in background
echo "[DirectCloud] Starting Direct AI API on 127.0.0.1:${DIRECT_AI_PORT}..."
(
    cd "${DIRECT_AI_DIR}"
    exec "${DIRECT_AI_VENV}/bin/python" -m uvicorn api:app --host 127.0.0.1 --port "${DIRECT_AI_PORT}"
) > /tmp/direct-ai.log 2>&1 &

# 6. Launch ComfyUI + StrataRing in foreground
cd "${COMFY_DIR}"
exec python3 main.py --listen 0.0.0.0 --port "${COMFY_PORT}" ${COMFY_EXTRA_ARGS:-}
