# ==============================================================================
# Direct Studio (imagine.direct) + ComfyUI-StrataRing Cloud Container (Tier B)
# Runs ComfyUI + StrataRing BF16 (:8188) alongside a headless Direct P2P AI Node
# (onmydisk WebRTC + Direct AI API :4000) so users can open their rented GPU
# straight from https://imagine.direct/?ai_node=<LinkID> with zero port setup.
# Strictly SFW open-weight setup; models are fetched at runtime via STRATARING_PRESET.
# ==============================================================================
FROM ghcr.io/alexeyvolkoff/comfyui-strataring:latest

ENV DEBIAN_FRONTEND=noninteractive \
    PYTHONUNBUFFERED=1 \
    DIRECT_AI_DIR=/opt/direct-ai \
    DIRECT_AI_VENV=/opt/direct-ai-venv \
    DIRECT_AI_PORT=4000 \
    COMFY_PORT=8188 \
    STRATARING_PRESET=krea2 \
    STRATARING_BG_DOWNLOAD=1

# Install Direct P2P Node (onmydisk-connector) + lightweight headless runtime deps
RUN apt-get update && apt-get install -y --no-install-recommends \
        wget ca-certificates poppler-utils pandoc libtag1v5 \
    && wget -q -O /tmp/onmydisk-connector-amd64.deb \
        "https://forge.disk.direct/repo/OnMyDisk/Connector/onmydisk-connector-amd64.deb" \
    && (apt-get install -y --no-install-recommends /tmp/onmydisk-connector-amd64.deb || \
        (dpkg -i /tmp/onmydisk-connector-amd64.deb && apt-get install -f -y --no-install-recommends)) \
    && rm -f /tmp/onmydisk-connector-amd64.deb \
    && rm -rf /var/lib/apt/lists/*

# Isolated venv for Direct AI API so ComfyUI's /opt/venv stays untouched
RUN python3 -m venv "${DIRECT_AI_VENV}" && \
    "${DIRECT_AI_VENV}/bin/pip" install --upgrade pip wheel setuptools

COPY ai/requirements.txt "${DIRECT_AI_DIR}/requirements.txt"
RUN "${DIRECT_AI_VENV}/bin/pip" install --no-cache-dir -r "${DIRECT_AI_DIR}/requirements.txt"

# Copy Direct AI backend (strictly core open-source files, no local user data/secrets)
COPY ai/*.py ai/*.json ai/config.example.ini "${DIRECT_AI_DIR}/"
COPY ai/prompts "${DIRECT_AI_DIR}/prompts"
COPY ai/deploy/cloud/start_direct_studio.sh "${DIRECT_AI_DIR}/start_direct_studio.sh"
RUN chmod +x "${DIRECT_AI_DIR}/start_direct_studio.sh"

EXPOSE 8188 8080
WORKDIR /opt/ComfyUI

ENTRYPOINT ["/opt/direct-ai/start_direct_studio.sh"]
