<script>
  import { onMount, createEventDispatcher, tick } from "svelte";
  import { fade } from "svelte/transition";
  import { PDFDocument, StandardFonts, rgb } from "pdf-lib";
  import * as pdfjsLib from "pdfjs-dist";
  import { _ } from "../lib/i18n/index.js";

  export let mode = "prepare"; // "prepare" | "self_sign" | "sign"
  export let fileUrl = "";
  export let fileName = "document.pdf";
  export let filePath = "";
  export let envelopeId = "";
  export let signerToken = "";
  export let nodeLinkId = "";
  export let deviceDrive = null;
  export let personalDrive = null;
  export let personalBasePath = "";
  export let httpDrive = null;
  export let omdKey = "";
  export let ownerName = "";
  export let callerDid = "";
  export let isDarkTheme = true;
  export let isMobileApp = false;

  const dispatch = createEventDispatcher();

  // Configure version-matched pdfjs-dist worker served as .js (avoids nginx .mjs application/octet-stream)
  if (typeof window !== "undefined" && pdfjsLib?.GlobalWorkerOptions) {
    pdfjsLib.GlobalWorkerOptions.workerSrc = "/pdfjs/build/pdf.worker.dist.js";
  }

  let loading = true;
  let loadingMessage = "";
  let errorMsg = "";
  let busy = false;
  let statusNote = "";

  // Team Pro / entitlement state from server plugin
  let teamStatus = null;
  let teamPaywall = null;
  let teamMembers = [];
  let prepareFlow = "self"; // "self" (100% free local) | "team" (Team Pro multi-party / external)

  // PDF rendering state
  let pdfBytes = null; // Uint8Array
  let pdfDocProxy = null;
  let pageCount = 0;
  let currentPage = 1;
  let pageCanvasEl = null;
  let pageWrapEl = null;
  let pageDisplayW = 0;
  let pageDisplayH = 0;

  // Prepare mode state
  let activeTool = "signature"; // "signature" | "date" | "text" | "checkbox"
  let signers = []; // { id, name, email, did, is_external }
  let activeSignerId = "";
  let fields = []; // { id, type, page, x_pct, y_pct, w_pct, h_pct, signer_id, label }
  let newSignerName = "";
  let newSignerEmail = "";
  let newSignerDid = "";
  let createdEnvelope = null;
  let copiedSignerId = "";

  // Sign mode state
  let envelope = null;
  let activeSigner = null;
  let signerDisplayName = "";
  let fieldValues = {}; // field_id -> string (dataURL for signature, text/date, or "checked")
  let sigPadFieldId = "";
  let sigPadMode = "draw"; // "draw" | "type"
  let sigTypedName = "";
  let sigCanvasEl = null;
  let isDrawingSig = false;
  let hasDrawnSig = false;
  let completedSignedUrl = "";
  let completedSha = "";
  let savedToDrivePath = "";

  // Dragging placed field in prepare mode
  let draggingFieldId = "";
  let dragOffsetX = 0;
  let dragOffsetY = 0;

  const SIGNER_COLORS = ["#8b5cf6", "#10b981", "#f59e0b", "#ec4899", "#06b6d4"];

  function getSignerColor(sid) {
    if (sid === "s_self") return SIGNER_COLORS[0];
    const list = mode === "sign" ? (envelope?.signers || []) : signers;
    const idx = Math.max(0, list.findIndex((s) => s.id === sid));
    return SIGNER_COLORS[idx % SIGNER_COLORS.length];
  }

  function getSignerName(sid) {
    if (sid === "s_self") return ownerName || $_("ds_signer_me", {}, "Me");
    const list = mode === "sign" ? (envelope?.signers || []) : signers;
    const s = list.find((x) => x.id === sid);
    return s?.name || "Signer";
  }

  function isPdfMagic(u8) {
    return Boolean(u8 && u8.length >= 4 && u8[0] === 0x25 && u8[1] === 0x50 && u8[2] === 0x44 && u8[3] === 0x46);
  }

  async function sha256Hex(bytes) {
    try {
      if (typeof crypto !== "undefined" && crypto.subtle) {
        const hashBuf = await crypto.subtle.digest("SHA-256", bytes);
        return Array.from(new Uint8Array(hashBuf)).map((b) => b.toString(16).padStart(2, "0")).join("");
      }
    } catch (_) {}
    return "";
  }

  function buildSignedTargetPath(origPath, origName) {
    let raw = String(origPath || origName || "document.pdf").trim();
    if (!raw) raw = "document.pdf";
    if (raw.startsWith("~/")) raw = "/" + raw.slice(2);
    else if (!raw.startsWith("/")) raw = "/" + raw;
    if (/_signed\.pdf$/i.test(raw)) return raw;
    if (/\.[^/.]+$/.test(raw)) return raw.replace(/\.[^/.]+$/, "_signed.pdf");
    return raw + "_signed.pdf";
  }

  function buildSignedFileName(origName) {
    const clean = String(origName || "document.pdf").trim().split("/").pop() || "document.pdf";
    if (/_signed\.pdf$/i.test(clean)) return clean;
    if (/\.[^/.]+$/.test(clean)) return clean.replace(/\.[^/.]+$/, "_signed.pdf");
    return clean + "_signed.pdf";
  }

  async function savePersonalSignedCopy(stampedBytes) {
    if (!personalDrive || typeof personalDrive.writeFileChunked !== "function") return "";
    try {
      let base = String(personalBasePath || "").trim().replace(/\/+$/, "");
      if (base.startsWith("~/")) base = "/" + base.slice(2);
      if (base && !base.startsWith("/")) base = "/" + base;
      const signedDir = `${base}/signed`.replace(/\/{2,}/g, "/");
      if (typeof personalDrive.createFolder === "function") {
        await personalDrive.createFolder(signedDir).catch(() => {});
      }
      const target = `${signedDir}/${buildSignedFileName(fileName)}`.replace(/\/{2,}/g, "/");
      await personalDrive.writeFileChunked(target, uint8ToBase64(stampedBytes));
      return target;
    } catch (err) {
      console.warn("[DirectSign] Personal signed copy skipped:", err);
      return "";
    }
  }

  function apiFetch(path, opts = {}) {
    const headers = { ...(opts.headers || {}) };
    const k = omdKey || (typeof window !== "undefined" && window.__omdKey) || "";
    if (k && !headers["Token"]) headers["Token"] = k;
    if (callerDid && !headers["X-OMD-Caller-DID"]) headers["X-OMD-Caller-DID"] = callerDid;
    if (isMobileApp && !headers["X-OMD-Platform"]) headers["X-OMD-Platform"] = "mobile";
    const merged = { ...opts, headers };
    if (httpDrive && typeof httpDrive.fetch === "function") {
      return httpDrive.fetch(path, merged);
    }
    return fetch(path, merged);
  }

  function uint8ToBase64(bytes) {
    let bin = "";
    const chunk = 0x8000;
    for (let i = 0; i < bytes.length; i += chunk) {
      bin += String.fromCharCode(...bytes.subarray(i, i + chunk));
    }
    return btoa(bin);
  }

  async function renderPdfPage(num) {
    if (!pdfDocProxy || !pageCanvasEl) return;
    const page = await pdfDocProxy.getPage(num);
    const baseVp = page.getViewport({ scale: 1 });
    const targetW = Math.min(760, Math.max(320, (pageWrapEl?.clientWidth || 680) - 24));
    const scale = targetW / baseVp.width;
    const dpr = Math.min(2, window.devicePixelRatio || 1);
    const vp = page.getViewport({ scale: scale * dpr });
    pageCanvasEl.width = Math.round(vp.width);
    pageCanvasEl.height = Math.round(vp.height);
    pageDisplayW = Math.round(vp.width / dpr);
    pageDisplayH = Math.round(vp.height / dpr);
    pageCanvasEl.style.width = `${pageDisplayW}px`;
    pageCanvasEl.style.height = `${pageDisplayH}px`;
    const ctx = pageCanvasEl.getContext("2d");
    await page.render({ canvasContext: ctx, viewport: vp }).promise;
  }

  async function loadPdfBytesIntoViewer(bytes) {
    pdfBytes = bytes;
    const copy = new Uint8Array(bytes);
    const task = pdfjsLib.getDocument({ data: copy });
    pdfDocProxy = await task.promise;
    pageCount = pdfDocProxy.numPages || 1;
    currentPage = 1;
    await tick();
    await renderPdfPage(1);
  }

  async function gotoPage(n) {
    const clamped = Math.max(1, Math.min(pageCount, n));
    if (clamped === currentPage) return;
    currentPage = clamped;
    await renderPdfPage(currentPage);
  }

  onMount(async () => {
    try {
      loading = true;
      errorMsg = "";
      if (mode === "sign" && envelopeId) {
        const q = signerToken ? `?token=${encodeURIComponent(signerToken)}` : "";
        const res = await apiFetch(`/sign/envelopes/${encodeURIComponent(envelopeId)}${q}`);
        if (!res || !res.ok) {
          let detail = `HTTP ${res?.status || 500}`;
          try { detail = (await res.json())?.detail || detail; } catch (_) {}
          throw new Error(detail);
        }
        const data = await res.json();
        envelope = data.envelope;
        activeSigner = data.active_signer || null;
        fileName = envelope?.file_name || fileName;
        signerDisplayName = activeSigner?.name || ownerName || "";
        sigTypedName = signerDisplayName;
        fields = Array.isArray(envelope?.fields) ? envelope.fields : [];

        // Pre-fill date fields for active signer
        const todayIso = new Date().toISOString().slice(0, 10);
        for (const f of fields) {
          if (activeSigner && f.signer_id === activeSigner.id && f.type === "date" && !fieldValues[f.id]) {
            fieldValues[f.id] = todayIso;
          }
        }
        fieldValues = { ...fieldValues };

        const pdfRes = await apiFetch(`/sign/envelopes/${encodeURIComponent(envelopeId)}/pdf${q}`);
        if (!pdfRes || !pdfRes.ok) throw new Error("Failed to load PDF from node");
        const buf = new Uint8Array(await pdfRes.arrayBuffer());
        loading = false;
        await tick();
        await loadPdfBytesIntoViewer(buf);
      } else {
        // Prepare mode: Self-Sign is 100% FREE & local for everyone.
        // Fetch Team Pro status in background (never block opening DirectSign).
        const tRes = await apiFetch("/team/status?lang=" + encodeURIComponent(navigator.language || "en")).catch(() => null);
        if (tRes && tRes.ok) {
          teamStatus = await tRes.json();
          teamMembers = Array.isArray(teamStatus?.members) ? teamStatus.members : [];
          teamPaywall = !teamStatus?.active && !isMobileApp ? (teamStatus?.paywall || null) : null;
        }
        prepareFlow = "self";
        // Seed default signer for Team / Send to Others tab
        if (teamMembers.length > 0) {
          const m0 = teamMembers[0];
          signers = [{ id: `s_${m0.id}`, name: m0.name, email: m0.email || "", did: m0.did || "", is_external: !m0.did }];
          activeSignerId = signers[0].id;
        } else {
          signers = [{ id: "s_ext_1", name: "Client / Signer 1", email: "", did: "", is_external: true }];
          activeSignerId = "s_ext_1";
        }
        let buf = null;
        // 1. Fast path: already-fetched blob: URL from PdfViewer / PdfCraftEditor
        if (!buf && fileUrl && fileUrl.startsWith("blob:")) {
          const r = await fetch(fileUrl);
          if (r.ok) buf = new Uint8Array(await r.arrayBuffer());
        }
        // 2. Direct deviceDrive read (LocalDrive / OPFS / WebRTC C++ Node)
        if (!buf && deviceDrive && typeof deviceDrive.getFileContent === "function" && filePath) {
          try {
            const b = await deviceDrive.getFileContent(filePath, 0);
            if (b && b.size > 0) buf = new Uint8Array(await b.arrayBuffer());
          } catch (_) {}
        }
        // 3. Service Worker / HTTP fileUrl
        if (!buf && fileUrl) {
          try {
            const r = await fetch(fileUrl);
            const ct = (r.headers.get("content-type") || "").toLowerCase();
            if (r.ok && !ct.includes("text/html")) buf = new Uint8Array(await r.arrayBuffer());
          } catch (_) {}
        }
        // 4. AI node /api/device_memory_file fallback
        if (!buf && filePath) {
          try {
            const r = await apiFetch("/api/device_memory_file?path=" + encodeURIComponent(filePath));
            if (r && r.ok) buf = new Uint8Array(await r.arrayBuffer());
          } catch (_) {}
        }
        if (!buf || buf.length === 0) {
          throw new Error("Failed loading document from node");
        }
        // 5. If this is a supported Office/Craft document (not yet a PDF), convert to PDF via node Craft CLI
        if (!isPdfMagic(buf)) {
          loadingMessage = $_("ds_converting_pdf", {}, "Converting document to PDF...");
          const convRes = await apiFetch("/api/craft/to-pdf", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
              filename: fileName,
              content_base64: uint8ToBase64(buf),
            }),
          });
          if (!convRes || !convRes.ok) {
            let det = `HTTP ${convRes?.status || 500}`;
            try { det = (await convRes.json())?.detail || det; } catch (_) {}
            throw new Error(det);
          }
          buf = new Uint8Array(await convRes.arrayBuffer());
          if (!isPdfMagic(buf)) {
            throw new Error("Converted output is not a valid PDF");
          }
          if (!/\.pdf$/i.test(fileName)) {
            fileName = fileName.replace(/\.[^/.]+$/, "") + ".pdf";
          }
        }
        loading = false;
        loadingMessage = "";
        await tick();
        await loadPdfBytesIntoViewer(buf);
      }
    } catch (err) {
      errorMsg = err?.message || String(err);
      loading = false;
    }
  });

  function addTeamMemberAsSigner(m) {
    const sid = `s_${m.id}`;
    if (!signers.some((s) => s.id === sid)) {
      signers = [...signers, { id: sid, name: m.name, email: m.email || "", did: m.did || "", is_external: !m.did }];
    }
    activeSignerId = sid;
  }

  function addExternalSigner() {
    const nm = newSignerName.trim();
    if (!nm) return;
    const sid = "s_ext_" + Date.now().toString(36);
    signers = [
      ...signers,
      {
        id: sid,
        name: nm,
        email: newSignerEmail.trim(),
        did: newSignerDid.trim(),
        is_external: !newSignerDid.trim(),
      },
    ];
    activeSignerId = sid;
    newSignerName = "";
    newSignerEmail = "";
    newSignerDid = "";
  }

  function removeSigner(sid) {
    if (signers.length <= 1) return;
    signers = signers.filter((s) => s.id !== sid);
    fields = fields.filter((f) => f.signer_id !== sid);
    if (activeSignerId === sid) activeSignerId = signers[0]?.id || "";
  }

  function handlePageClick(e) {
    if (mode !== "prepare" || !pageCanvasEl || createdEnvelope) return;
    if (prepareFlow === "team" && !teamStatus?.active) return;
    if (e.target.closest(".ds-field-box")) return;
    const rect = pageCanvasEl.getBoundingClientRect();
    const rx = ((e.clientX - rect.left) / rect.width) * 100;
    const ry = ((e.clientY - rect.top) / rect.height) * 100;
    const dims =
      activeTool === "signature" ? { w: 24, h: 7.5 } :
      activeTool === "date" ? { w: 16, h: 4.2 } :
      activeTool === "checkbox" ? { w: 4.2, h: 3.4 } :
      { w: 22, h: 4.5 };
    const xPct = Math.max(1, Math.min(98 - dims.w, rx - dims.w / 2));
    const yPct = Math.max(1, Math.min(98 - dims.h, ry - dims.h / 2));
    const assignedSignerId =
      prepareFlow === "self"
        ? "s_self"
        : (activeSignerId || signers[0]?.id || "s_ext_1");
    fields = [
      ...fields,
      {
        id: "fld_" + Date.now().toString(36) + "_" + Math.random().toString(36).slice(2, 5),
        type: activeTool,
        page: currentPage,
        x_pct: Number(xPct.toFixed(2)),
        y_pct: Number(yPct.toFixed(2)),
        w_pct: dims.w,
        h_pct: dims.h,
        signer_id: assignedSignerId,
        label: activeTool === "signature" ? "Signature" : activeTool === "date" ? "Date" : activeTool === "checkbox" ? "Check" : "Name / Text",
      },
    ];
  }

  function startFieldDrag(e, fld) {
    if (mode !== "prepare" || createdEnvelope || !pageCanvasEl) return;
    e.stopPropagation();
    const rect = pageCanvasEl.getBoundingClientRect();
    draggingFieldId = fld.id;
    dragOffsetX = ((e.clientX - rect.left) / rect.width) * 100 - fld.x_pct;
    dragOffsetY = ((e.clientY - rect.top) / rect.height) * 100 - fld.y_pct;
  }

  function onStagePointerMove(e) {
    if (!draggingFieldId || !pageCanvasEl) return;
    const rect = pageCanvasEl.getBoundingClientRect();
    const rx = ((e.clientX - rect.left) / rect.width) * 100 - dragOffsetX;
    const ry = ((e.clientY - rect.top) / rect.height) * 100 - dragOffsetY;
    fields = fields.map((f) => {
      if (f.id !== draggingFieldId) return f;
      return {
        ...f,
        x_pct: Number(Math.max(1, Math.min(99 - f.w_pct, rx)).toFixed(2)),
        y_pct: Number(Math.max(1, Math.min(99 - f.h_pct, ry)).toFixed(2)),
      };
    });
  }

  function stopFieldDrag() {
    draggingFieldId = "";
  }

  function removeField(fid) {
    fields = fields.filter((f) => f.id !== fid);
  }

  function startSelfSignLocal() {
    if (busy || !pdfBytes) return;
    if (fields.length === 0) {
      errorMsg = $_("ds_err_place_field", {}, "Click on the PDF to place at least one signature or date field.");
      return;
    }
    errorMsg = "";
    statusNote = "";
    savedToDrivePath = "";
    completedSignedUrl = "";
    completedSha = "";
    activeSigner = {
      id: "s_self",
      name: ownerName || $_("ds_signer_me", {}, "Me"),
    };
    signerDisplayName = ownerName || "";
    sigTypedName = signerDisplayName;
    fields = fields.map((f) => ({ ...f, signer_id: "s_self" }));
    const todayIso = new Date().toISOString().slice(0, 10);
    for (const f of fields) {
      if (f.type === "date" && !fieldValues[f.id]) {
        fieldValues[f.id] = todayIso;
      }
    }
    fieldValues = { ...fieldValues };
    mode = "self_sign";
  }

  async function sendEnvelope() {
    if (busy || !pdfBytes) return;
    if (!teamStatus?.active) {
      prepareFlow = "team";
      return;
    }
    if (fields.length === 0) {
      errorMsg = $_("ds_err_place_field", {}, "Click on the PDF to place at least one signature or date field.");
      return;
    }
    busy = true;
    errorMsg = "";
    try {
      const effectiveNodeId = (httpDrive && httpDrive.targetLinkId) || nodeLinkId || "";
      const fallbackSignerId = activeSignerId || signers[0]?.id || "s_ext_1";
      const normalizedFields = fields.map((f) =>
        f.signer_id === "s_self" ? { ...f, signer_id: fallbackSignerId } : f
      );
      const usedIds = new Set(normalizedFields.map((f) => f.signer_id));
      const activeSigners = signers.filter((s) => usedIds.has(s.id));
      const reqSigners = activeSigners.length > 0 ? activeSigners : signers;
      const res = await apiFetch("/sign/envelopes", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          file_name: fileName,
          file_path: filePath,
          owner_name: ownerName || "Direct Team",
          node_link_id: effectiveNodeId,
          pdf_base64: uint8ToBase64(pdfBytes),
          signers: reqSigners,
          fields: normalizedFields,
        }),
      });
      if (!res || !res.ok) {
        let det = `HTTP ${res?.status || 500}`;
        try { det = (await res.json())?.detail || det; } catch (_) {}
        throw new Error(det);
      }
      const data = await res.json();
      createdEnvelope = data.envelope;
      statusNote = $_("ds_sent_success", {}, "Envelope created on your node! Team members were notified in their Bell Inbox; copy external links below.");
    } catch (err) {
      errorMsg = err?.message || String(err);
    } finally {
      busy = false;
    }
  }

  async function copySignUrl(s) {
    if (!s?.sign_url) return;
    try {
      await navigator.clipboard.writeText(s.sign_url);
      copiedSignerId = s.id;
      setTimeout(() => { if (copiedSignerId === s.id) copiedSignerId = ""; }, 2000);
    } catch (_) {}
  }

  // ==================== SIGN MODE: CANVAS PAD & PDF-LIB STAMPING ====================

  function openSigPad(fld) {
    sigPadFieldId = fld.id;
    hasDrawnSig = false;
    tick().then(() => {
      if (sigCanvasEl) {
        const ctx = sigCanvasEl.getContext("2d");
        ctx.clearRect(0, 0, sigCanvasEl.width, sigCanvasEl.height);
        ctx.strokeStyle = "#1e1b4b";
        ctx.lineWidth = 2.6;
        ctx.lineCap = "round";
        ctx.lineJoin = "round";
      }
    });
  }

  function sigPointerDown(e) {
    if (!sigCanvasEl) return;
    isDrawingSig = true;
    hasDrawnSig = true;
    const rect = sigCanvasEl.getBoundingClientRect();
    const ctx = sigCanvasEl.getContext("2d");
    ctx.beginPath();
    ctx.moveTo((e.clientX - rect.left) * (sigCanvasEl.width / rect.width), (e.clientY - rect.top) * (sigCanvasEl.height / rect.height));
  }

  function sigPointerMove(e) {
    if (!isDrawingSig || !sigCanvasEl) return;
    const rect = sigCanvasEl.getBoundingClientRect();
    const ctx = sigCanvasEl.getContext("2d");
    ctx.lineTo((e.clientX - rect.left) * (sigCanvasEl.width / rect.width), (e.clientY - rect.top) * (sigCanvasEl.height / rect.height));
    ctx.stroke();
  }

  function sigPointerUp() {
    isDrawingSig = false;
  }

  function clearSigPad() {
    if (!sigCanvasEl) return;
    sigCanvasEl.getContext("2d").clearRect(0, 0, sigCanvasEl.width, sigCanvasEl.height);
    hasDrawnSig = false;
  }

  function renderTypedSignatureDataUrl(text) {
    const c = document.createElement("canvas");
    c.width = 480;
    c.height = 140;
    const ctx = c.getContext("2d");
    ctx.fillStyle = "#1e1b4b";
    ctx.font = "italic 54px Georgia, 'Times New Roman', serif";
    ctx.textBaseline = "middle";
    ctx.fillText(text.trim() || "Signed", 18, 76);
    return c.toDataURL("image/png");
  }

  function applySignatureFromPad() {
    if (!sigPadFieldId) return;
    let dataUrl = "";
    if (sigPadMode === "draw" && sigCanvasEl && hasDrawnSig) {
      dataUrl = sigCanvasEl.toDataURL("image/png");
    } else {
      dataUrl = renderTypedSignatureDataUrl(sigTypedName || signerDisplayName || "Signed");
    }
    fieldValues = { ...fieldValues, [sigPadFieldId]: dataUrl };
    sigPadFieldId = "";
  }

  async function stampPdfBytes(myFields, isLocalSelfSign) {
    const pdfDoc = await PDFDocument.load(pdfBytes);
    const helv = await pdfDoc.embedFont(StandardFonts.Helvetica);
    const helvBold = await pdfDoc.embedFont(StandardFonts.HelveticaBold);
    const pages = pdfDoc.getPages();

    for (const f of myFields) {
      const pg = pages[(f.page || 1) - 1];
      if (!pg) continue;
      const { width, height } = pg.getSize();
      const x = (f.x_pct / 100) * width;
      const w = (f.w_pct / 100) * width;
      const h = (f.h_pct / 100) * height;
      // PDF origin is bottom-left; DOM overlay is top-left
      const y = height - ((f.y_pct + f.h_pct) / 100) * height;
      const val = fieldValues[f.id] || "";

      if (f.type === "signature" && val.startsWith("data:image/png")) {
        const pngBytes = Uint8Array.from(atob(val.split(",")[1]), (c) => c.charCodeAt(0));
        const pngImg = await pdfDoc.embedPng(pngBytes);
        pg.drawImage(pngImg, { x, y, width: w, height: h });
      } else if (f.type === "checkbox") {
        if (val === "checked") {
          pg.drawText("X", { x: x + w * 0.25, y: y + h * 0.2, size: Math.min(16, h * 0.75), font: helvBold, color: rgb(0.12, 0.11, 0.29) });
        }
      } else if (val) {
        pg.drawText(String(val).slice(0, 80), {
          x: x + 3,
          y: y + h * 0.28,
          size: Math.min(12, Math.max(8, h * 0.45)),
          font: helv,
          color: rgb(0.12, 0.11, 0.29),
        });
      }
    }

    // Append DirectSign Cryptographic Audit Trail Certificate page
    const certPage = pdfDoc.addPage([595, 842]);
    const nowIso = new Date().toISOString();
    const origSha = isLocalSelfSign ? (await sha256Hex(pdfBytes)) : (envelope?.original_sha256 || "");
    certPage.drawText("DirectSign — P2P Electronic Signature Certificate", { x: 48, y: 780, size: 16, font: helvBold, color: rgb(0.24, 0.16, 0.56) });
    certPage.drawText(
      isLocalSelfSign
        ? "Zero-Cloud Self-Sign Audit Trail (Stamped 100% Locally in Browser)"
        : "Self-Hosted Zero-Cloud Audit Trail (Stored on Owner's Direct Node)",
      { x: 48, y: 758, size: 10, font: helv, color: rgb(0.35, 0.35, 0.42) }
    );
    const certLines = [
      `Document: ${fileName}`,
      isLocalSelfSign ? "Mode: Local Self-Sign (Free)" : `Envelope ID: ${envelope?.id || "n/a"}`,
      `Original SHA-256: ${origSha || "n/a"}`,
      `Signed By: ${signerDisplayName || activeSigner?.name || "Direct User"}`,
      `Signer ID: ${activeSigner?.id || "s_self"}${callerDid ? " | DID: " + callerDid.slice(0, 28) : ""}`,
      `Timestamp (UTC): ${nowIso}`,
      `Verification: Stamped locally in browser via DirectSign (no third-party cloud upload).`,
    ];
    certLines.forEach((ln, idx) => {
      certPage.drawText(ln, { x: 48, y: 716 - idx * 22, size: 10.5, font: helv, color: rgb(0.12, 0.12, 0.18) });
    });

    return await pdfDoc.save();
  }

  async function finalizeAndSubmitSignature() {
    const isLocalSelfSign = mode === "self_sign";
    if (busy || !pdfBytes || !activeSigner) return;
    if (!isLocalSelfSign && !envelope) return;
    const myFields = fields.filter((f) => f.signer_id === activeSigner.id);
    for (const f of myFields) {
      if (f.type === "signature" && !fieldValues[f.id]) {
        errorMsg = $_("ds_err_sign_required", {}, "Please sign all highlighted signature fields before finalizing.");
        openSigPad(f);
        return;
      }
    }
    busy = true;
    errorMsg = "";
    try {
      const stampedBytes = await stampPdfBytes(myFields, isLocalSelfSign);

      if (isLocalSelfSign) {
        completedSha = await sha256Hex(stampedBytes);
        completedSignedUrl = URL.createObjectURL(new Blob([stampedBytes], { type: "application/pdf" }));
        savedToDrivePath = "";
        if (deviceDrive && typeof deviceDrive.writeFileChunked === "function") {
          try {
            const targetPath = buildSignedTargetPath(filePath, fileName);
            await deviceDrive.writeFileChunked(targetPath, uint8ToBase64(stampedBytes));
            savedToDrivePath = targetPath;
          } catch (saveErr) {
            console.warn("[DirectSign] Local drive save skipped:", saveErr);
          }
        }
        const personalSaved = await savePersonalSignedCopy(stampedBytes);
        statusNote = savedToDrivePath
          ? $_("ds_self_signed_saved", {}, "Signed PDF saved directly to your drive!") + ` (${savedToDrivePath.split("/").pop()})`
          : personalSaved
            ? $_("ds_personal_copy_saved", {}, "Personal signed copy saved to your storage (/signed).")
            : $_("ds_self_signed_download", {}, "PDF signed locally! Download your signed copy below.");
        dispatch("signed", { isSelfSign: true, savedPath: savedToDrivePath || personalSaved, personalSaved, sha256: completedSha });
      } else {
        const submitRes = await apiFetch(`/sign/envelopes/${encodeURIComponent(envelope.id)}/submit`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            token: signerToken || activeSigner.token || "",
            signer_name: signerDisplayName || activeSigner.name,
            field_values: fieldValues,
            signed_pdf_base64: uint8ToBase64(stampedBytes),
          }),
        });
        if (!submitRes || !submitRes.ok) {
          let det = `HTTP ${submitRes?.status || 500}`;
          try { det = (await submitRes.json())?.detail || det; } catch (_) {}
          throw new Error(det);
        }
        const resData = await submitRes.json();
        envelope = resData.envelope || envelope;
        completedSha = resData.signed_sha256 || "";
        completedSignedUrl = URL.createObjectURL(new Blob([stampedBytes], { type: "application/pdf" }));
        // Always save a personal signed copy into this signer's own defaultStorage/signed/
        const personalSaved = await savePersonalSignedCopy(stampedBytes);
        statusNote = personalSaved
          ? $_("ds_signed_done_with_copy", {}, "Document signed! Saved next to original and copied to your /signed folder.")
          : $_("ds_signed_done", {}, "Document signed and saved directly to the owner's Direct node!");
        dispatch("signed", { envelope, sha256: completedSha, personalSaved });
      }
    } catch (err) {
      errorMsg = err?.message || String(err);
    } finally {
      busy = false;
    }
  }

  async function handleTeamUpgradeClick() {
    if (!teamPaywall) return;
    if (!teamPaywall.checkout_ready) {
      statusNote = teamPaywall.soon_msg || "";
      return;
    }
    try {
      const res = await apiFetch(teamPaywall.checkout_endpoint || "/paddle/checkout", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ plan_id: teamPaywall.plan_id || "team_pro", source: "directsign" }),
      });
      const d = res && res.ok ? await res.json() : null;
      if (d?.checkout_url) {
        window.open(d.checkout_url, "_blank", "noopener,noreferrer");
      } else {
        statusNote = teamPaywall.soon_msg || "";
      }
    } catch (_) {
      statusNote = teamPaywall.soon_msg || "";
    }
  }
</script>

<!-- svelte-ignore a11y_click_events_have_key_events -->
<!-- svelte-ignore a11y_no_static_element_interactions -->
<div class="ds-backdrop {isDarkTheme ? 'dark-theme' : 'light-theme'}" transition:fade={{ duration: 140 }} on:click={() => dispatch("close")}>
  <div class="ds-modal" role="dialog" aria-modal="true" on:click|stopPropagation on:pointermove={onStagePointerMove} on:pointerup={stopFieldDrag}>
    <header class="ds-header">
      <div class="ds-head-title">
        <span class="ds-badge">✍️ DirectSign</span>
        <h3>{fileName}</h3>
        {#if mode === "sign" && envelope}
          <span class="ds-status-chip">{envelope.status}</span>
        {/if}
      </div>
      <div class="ds-head-controls">
        {#if pageCount > 1}
          <div class="ds-pager">
            <button type="button" disabled={currentPage <= 1} on:click={() => gotoPage(currentPage - 1)}>‹</button>
            <span>{currentPage} / {pageCount}</span>
            <button type="button" disabled={currentPage >= pageCount} on:click={() => gotoPage(currentPage + 1)}>›</button>
          </div>
        {/if}
        <button type="button" class="ds-close-btn" aria-label={$_("close", {}, "Close")} on:click={() => dispatch("close")}>✕</button>
      </div>
    </header>

    {#if loading}
      <div class="ds-center-state">
        <div class="ds-spinner"></div>
        <p>{loadingMessage || $_("ds_loading", {}, "Loading PDF document...")}</p>
      </div>
    {:else}
      <div class="ds-body">
        <aside class="ds-sidebar">
          {#if errorMsg}
            <div class="ds-error">{errorMsg}</div>
          {/if}
          {#if statusNote}
            <div class="ds-note">{statusNote}</div>
          {/if}

          {#if mode === "prepare"}
            {#if !createdEnvelope}
              {#if teamStatus?.enabled}
                <div class="ds-mode-tabs" role="tablist">
                  <button
                    type="button"
                    role="tab"
                    class="ds-mode-tab"
                    class:active={prepareFlow === "self"}
                    on:click={() => { prepareFlow = "self"; errorMsg = ""; }}
                  >
                    <span>✍️ {$_("ds_tab_self_sign", {}, "Sign Myself")}</span>
                  </button>
                  <button
                    type="button"
                    role="tab"
                    class="ds-mode-tab"
                    class:active={prepareFlow === "team"}
                    on:click={() => { prepareFlow = "team"; errorMsg = ""; }}
                  >
                    <span>📨 {$_("ds_tab_send_others", {}, "Send to Others")}</span>
                    {#if !teamStatus?.active}
                      <span class="ds-soon-tag">{$_("ds_soon_badge", {}, "Soon")}</span>
                    {/if}
                  </button>
                </div>
              {/if}

              {#if prepareFlow === "self"}
                <section class="ds-section">
                  <h4>1. {$_("ds_place_fields", {}, "Place Fields on PDF")}</h4>
                  <p class="ds-hint">{$_("ds_self_place_hint", {}, "Select a tool, click anywhere on the PDF to drop your signature or date, then sign locally in your browser.")}</p>
                  <div class="ds-tool-grid">
                    <button type="button" class="ds-tool-btn" class:active={activeTool === "signature"} on:click={() => (activeTool = "signature")}>✍️ {$_("ds_tool_sig", {}, "Signature")}</button>
                    <button type="button" class="ds-tool-btn" class:active={activeTool === "date"} on:click={() => (activeTool = "date")}>📅 {$_("ds_tool_date", {}, "Date")}</button>
                    <button type="button" class="ds-tool-btn" class:active={activeTool === "text"} on:click={() => (activeTool = "text")}>📝 {$_("ds_tool_text", {}, "Text")}</button>
                    <button type="button" class="ds-tool-btn" class:active={activeTool === "checkbox"} on:click={() => (activeTool = "checkbox")}>☑️ {$_("ds_tool_check", {}, "Check")}</button>
                  </div>
                </section>

                <button type="button" class="ds-primary-btn ds-send-btn" disabled={busy || fields.length === 0} on:click={startSelfSignLocal}>
                  ✍️ {$_("ds_self_sign_btn", {}, "Sign Myself Now")} ({fields.length})
                </button>
              {:else if teamStatus?.active}
                <section class="ds-section">
                  <h4>1. {$_("ds_signers", {}, "Signers")}</h4>
                  {#if teamMembers.length > 0}
                    <div class="ds-team-picks">
                      {#each teamMembers as m (m.id)}
                        <button type="button" class="ds-mini-pill" on:click={() => addTeamMemberAsSigner(m)}>+ 👤 {m.name}</button>
                      {/each}
                    </div>
                  {/if}
                  <div class="ds-signer-list">
                    {#each signers as s (s.id)}
                      <div class="ds-signer-row" class:active={activeSignerId === s.id} on:click={() => (activeSignerId = s.id)}>
                        <span class="ds-dot" style="background:{getSignerColor(s.id)}"></span>
                        <div class="ds-signer-info">
                          <strong>{s.name}</strong>
                          <small>{s.did ? $_("ds_bell_notify", {}, "Bell notification") : $_("ds_external_link", {}, "External link")}</small>
                        </div>
                        {#if signers.length > 1}
                          <button type="button" class="ds-icon-x" on:click|stopPropagation={() => removeSigner(s.id)}>✕</button>
                        {/if}
                      </div>
                    {/each}
                  </div>
                  <div class="ds-add-signer">
                    <input type="text" bind:value={newSignerName} placeholder={$_("ds_add_signer_name", {}, "Signer name...")} />
                    <input type="text" bind:value={newSignerEmail} placeholder={$_("ds_add_signer_email", {}, "Email (optional)")} />
                    <button type="button" class="ds-secondary-btn" on:click={addExternalSigner}>+ {$_("ds_add_signer_btn", {}, "Add Signer")}</button>
                  </div>
                </section>

                <section class="ds-section">
                  <h4>2. {$_("ds_place_fields", {}, "Place Fields on PDF")}</h4>
                  <p class="ds-hint">{$_("ds_place_hint", {}, "Select a tool, then click anywhere on the PDF page to drop a field.")}</p>
                  <div class="ds-tool-grid">
                    <button type="button" class="ds-tool-btn" class:active={activeTool === "signature"} on:click={() => (activeTool = "signature")}>✍️ {$_("ds_tool_sig", {}, "Signature")}</button>
                    <button type="button" class="ds-tool-btn" class:active={activeTool === "date"} on:click={() => (activeTool = "date")}>📅 {$_("ds_tool_date", {}, "Date")}</button>
                    <button type="button" class="ds-tool-btn" class:active={activeTool === "text"} on:click={() => (activeTool = "text")}>📝 {$_("ds_tool_text", {}, "Text")}</button>
                    <button type="button" class="ds-tool-btn" class:active={activeTool === "checkbox"} on:click={() => (activeTool = "checkbox")}>☑️ {$_("ds_tool_check", {}, "Check")}</button>
                  </div>
                </section>

                <button type="button" class="ds-primary-btn ds-send-btn" disabled={busy || fields.length === 0} on:click={sendEnvelope}>
                  {busy ? $_("ds_sending", {}, "Creating envelope...") : `📨 ${$_("ds_send_btn", {}, "Send for Signature")} (${fields.length})`}
                </button>
              {:else}
                <div class="ds-inline-paywall">
                  <span class="ds-paywall-badge">{$_("ds_soon_badge", {}, "Soon")}</span>
                  <h4>{$_("ds_team_multi_title", {}, "Multi-Party & External Signing")}</h4>
                  <p>{$_("ds_team_soon_desc", {}, "Inviting team members via Bell Inbox and sending one-click P2P signing links to external clients is coming soon. In the meantime, you can sign your own documents locally right now.")}</p>
                  <button type="button" class="ds-secondary-btn ds-send-btn" on:click={() => (prepareFlow = "self")}>
                    ← {$_("ds_back_to_self_sign", {}, "Back to Sign Myself")}
                  </button>
                </div>
              {/if}
            {:else}
              <section class="ds-section">
                <h4>✅ {$_("ds_links_ready", {}, "Signing Links Ready")}</h4>
                <p class="ds-hint">{$_("ds_links_hint", {}, "Share these one-click links with external signers. Team members already got a Bell alert.")}</p>
                {#each (createdEnvelope.signers || []) as s (s.id)}
                  <div class="ds-share-link-card">
                    <strong>{s.name}</strong>
                    <div class="ds-link-row">
                      <input type="text" readonly value={s.sign_url || ""} />
                      <button type="button" class="ds-secondary-btn" on:click={() => copySignUrl(s)}>
                        {copiedSignerId === s.id ? "✓" : $_("copy", {}, "Copy")}
                      </button>
                    </div>
                  </div>
                {/each}
              </section>
            {/if}
          {:else}
            <!-- SIGN / SELF-SIGN MODE SIDEBAR -->
            <section class="ds-section">
              <h4>✍️ {$_("ds_sign_heading", {}, "Sign Document")}</h4>
              <label class="ds-label">
                {$_("ds_your_name", {}, "Your Full Name")}
                <input type="text" bind:value={signerDisplayName} placeholder="Full Name" />
              </label>
              <p class="ds-hint">{$_("ds_sign_hint", {}, "Click each highlighted box on the document to draw or type your signature.")}</p>
              {#if completedSignedUrl}
                <a class="ds-primary-btn ds-send-btn" href={completedSignedUrl} download={fileName.replace(/\.pdf$/i, "") + "_signed.pdf"}>
                  ⬇ {$_("ds_download_signed", {}, "Download Signed PDF")}
                </a>
                {#if completedSha}
                  <div class="ds-sha">SHA-256: {completedSha.slice(0, 24)}…</div>
                {/if}
              {:else}
                <button type="button" class="ds-primary-btn ds-send-btn" disabled={busy || !activeSigner} on:click={finalizeAndSubmitSignature}>
                  {busy ? $_("ds_finalizing", {}, "Stamping PDF...") : `✅ ${$_("ds_finalize_btn", {}, "Sign & Finalize")}`}
                </button>
                {#if mode === "self_sign"}
                  <button type="button" class="ds-secondary-btn ds-send-btn" style="margin-top: 8px;" disabled={busy} on:click={() => { mode = "prepare"; prepareFlow = "self"; errorMsg = ""; }}>
                    ← {$_("ds_edit_fields", {}, "Edit Fields")}
                  </button>
                {/if}
              {/if}
            </section>
          {/if}
        </aside>

        <main class="ds-stage" bind:this={pageWrapEl}>
          <div class="ds-page-holder" style="width:{pageDisplayW}px;height:{pageDisplayH}px;" on:click={handlePageClick}>
            <canvas bind:this={pageCanvasEl} class="ds-pdf-canvas"></canvas>

            {#each fields.filter((f) => f.page === currentPage) as fld (fld.id)}
              {@const isMine = (mode === "sign" || mode === "self_sign") && activeSigner && fld.signer_id === activeSigner.id}
              <div
                class="ds-field-box"
                class:is-mine={isMine}
                class:is-filled={Boolean(fieldValues[fld.id])}
                style="left:{fld.x_pct}%;top:{fld.y_pct}%;width:{fld.w_pct}%;height:{fld.h_pct}%;border-color:{getSignerColor(fld.signer_id)};"
                on:pointerdown={(e) => startFieldDrag(e, fld)}
                on:click|stopPropagation={() => {
                  if ((mode === "sign" || mode === "self_sign") && isMine && !completedSignedUrl) {
                    if (fld.type === "signature") openSigPad(fld);
                    else if (fld.type === "checkbox") fieldValues = { ...fieldValues, [fld.id]: fieldValues[fld.id] === "checked" ? "" : "checked" };
                  }
                }}
              >
                {#if mode === "prepare"}
                  <span class="ds-field-tag" style="background:{getSignerColor(fld.signer_id)}">{getSignerName(fld.signer_id)} · {fld.label}</span>
                  {#if !createdEnvelope}
                    <button type="button" class="ds-field-del" on:click|stopPropagation={() => removeField(fld.id)}>✕</button>
                  {/if}
                {:else if isMine}
                  {#if fld.type === "signature"}
                    {#if fieldValues[fld.id]}
                      <img src={fieldValues[fld.id]} alt="Signature" class="ds-sig-preview" />
                    {:else}
                      <span class="ds-sign-prompt">✍️ {$_("ds_click_sign", {}, "Click to sign")}</span>
                    {/if}
                  {:else if fld.type === "checkbox"}
                    <span class="ds-check-mark">{fieldValues[fld.id] === "checked" ? "☑" : "☐"}</span>
                  {:else}
                    <input
                      type="text"
                      class="ds-inline-input"
                      value={fieldValues[fld.id] || ""}
                      placeholder={fld.label}
                      on:input={(e) => (fieldValues = { ...fieldValues, [fld.id]: e.currentTarget.value })}
                    />
                  {/if}
                {:else if !fld.signed}
                  <span class="ds-field-other">{getSignerName(fld.signer_id)}</span>
                {/if}
              </div>
            {/each}
          </div>
        </main>
      </div>
    {/if}

    {#if sigPadFieldId}
      <div class="ds-sigpad-backdrop" on:click|stopPropagation={() => (sigPadFieldId = "")}>
        <div class="ds-sigpad-box" on:click|stopPropagation>
          <div class="ds-sigpad-head">
            <h4>✍️ {$_("ds_draw_sig_title", {}, "Add Your Signature")}</h4>
            <div class="ds-sigpad-tabs">
              <button type="button" class:active={sigPadMode === "draw"} on:click={() => (sigPadMode = "draw")}>{$_("ds_tab_draw", {}, "Draw")}</button>
              <button type="button" class:active={sigPadMode === "type"} on:click={() => (sigPadMode = "type")}>{$_("ds_tab_type", {}, "Type")}</button>
            </div>
          </div>
          {#if sigPadMode === "draw"}
            <canvas
              bind:this={sigCanvasEl}
              width="480"
              height="160"
              class="ds-sig-canvas"
              on:pointerdown={sigPointerDown}
              on:pointermove={sigPointerMove}
              on:pointerup={sigPointerUp}
              on:pointerleave={sigPointerUp}
            ></canvas>
          {:else}
            <input type="text" class="ds-sig-type-input" bind:value={sigTypedName} placeholder={$_("ds_your_name", {}, "Your Full Name")} />
            <div class="ds-sig-type-preview">{sigTypedName || signerDisplayName || "Signature"}</div>
          {/if}
          <div class="ds-sigpad-actions">
            {#if sigPadMode === "draw"}
              <button type="button" class="ds-secondary-btn" on:click={clearSigPad}>{$_("clear", {}, "Clear")}</button>
            {/if}
            <button type="button" class="ds-secondary-btn" on:click={() => (sigPadFieldId = "")}>{$_("cancel", {}, "Cancel")}</button>
            <button type="button" class="ds-primary-btn" on:click={applySignatureFromPad}>{$_("ds_apply_sig", {}, "Apply Signature")}</button>
          </div>
        </div>
      </div>
    {/if}
  </div>
</div>

<style>
  .ds-backdrop {
    position: fixed;
    inset: 0;
    z-index: 100050;
    background: rgba(9, 8, 16, 0.78);
    backdrop-filter: blur(8px);
    display: flex;
    align-items: center;
    justify-content: center;
    padding: 16px;
  }

  .ds-modal {
    position: relative;
    width: min(1160px, 96vw);
    height: min(860px, 92vh);
    border-radius: 18px;
    background: #141220;
    border: 1px solid rgba(196, 184, 219, 0.22);
    color: #f4f1fa;
    display: flex;
    flex-direction: column;
    overflow: hidden;
    box-shadow: 0 28px 70px rgba(0, 0, 0, 0.55);
  }

  .ds-backdrop.light-theme .ds-modal {
    background: #ffffff;
    border-color: #e2e8f0;
    color: #1e1b4b;
  }

  .ds-header {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 12px;
    padding: 12px 18px;
    border-bottom: 1px solid rgba(196, 184, 219, 0.16);
  }

  .ds-backdrop.light-theme .ds-header { border-bottom-color: #e2e8f0; }

  .ds-head-title {
    display: flex;
    align-items: center;
    gap: 10px;
    min-width: 0;
  }

  .ds-head-title h3 {
    margin: 0;
    font-size: 15px;
    font-weight: 700;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }

  .ds-badge {
    padding: 3px 9px;
    border-radius: 999px;
    font-size: 11.5px;
    font-weight: 700;
    background: linear-gradient(135deg, rgba(124, 58, 237, 0.35), rgba(168, 85, 247, 0.28));
    border: 1px solid rgba(192, 132, 252, 0.55);
    color: #f3e8ff;
  }

  .ds-backdrop.light-theme .ds-badge {
    background: #ede9fe;
    border-color: #a78bfa;
    color: #5b21b6;
  }

  .ds-status-chip {
    padding: 2px 8px;
    border-radius: 999px;
    font-size: 11px;
    background: rgba(16, 185, 129, 0.2);
    color: #6ee7b7;
    text-transform: uppercase;
  }

  .ds-head-controls { display: flex; align-items: center; gap: 10px; }

  .ds-pager {
    display: inline-flex;
    align-items: center;
    gap: 6px;
    font-size: 12.5px;
  }

  .ds-pager button, .ds-close-btn {
    border: 1px solid rgba(196, 184, 219, 0.25);
    background: rgba(255, 255, 255, 0.06);
    color: inherit;
    border-radius: 8px;
    padding: 4px 10px;
    cursor: pointer;
  }

  .ds-body {
    flex: 1;
    display: flex;
    min-height: 0;
  }

  .ds-sidebar {
    width: 300px;
    flex-shrink: 0;
    padding: 14px;
    border-right: 1px solid rgba(196, 184, 219, 0.16);
    overflow-y: auto;
    display: flex;
    flex-direction: column;
    gap: 14px;
  }

  .ds-backdrop.light-theme .ds-sidebar { border-right-color: #e2e8f0; background: #f8fafc; }

  .ds-section h4 { margin: 0 0 8px; font-size: 13px; font-weight: 700; }
  .ds-hint { margin: 0 0 8px; font-size: 12px; opacity: 0.78; line-height: 1.4; }

  .ds-mode-tabs {
    display: grid;
    grid-template-columns: 1fr 1fr;
    gap: 6px;
    padding: 4px;
    border-radius: 12px;
    background: rgba(255, 255, 255, 0.05);
    border: 1px solid rgba(196, 184, 219, 0.16);
  }
  .ds-backdrop.light-theme .ds-mode-tabs {
    background: #eef2f7;
    border-color: #cbd5e1;
  }
  .ds-mode-tab {
    display: flex;
    flex-direction: column;
    align-items: center;
    justify-content: center;
    gap: 3px;
    padding: 7px 6px;
    border-radius: 9px;
    border: 1px solid transparent;
    background: transparent;
    color: inherit;
    font-size: 11.5px;
    font-weight: 600;
    cursor: pointer;
    transition: background 0.15s ease, border-color 0.15s ease;
  }
  .ds-mode-tab.active {
    background: rgba(124, 58, 237, 0.24);
    border-color: rgba(168, 85, 247, 0.65);
  }
  .ds-backdrop.light-theme .ds-mode-tab.active {
    background: #ffffff;
    border-color: #8b5cf6;
    color: #4c1d95;
    box-shadow: 0 2px 6px rgba(15, 23, 42, 0.08);
  }
  .ds-soon-tag {
    font-size: 9.5px;
    font-weight: 700;
    text-transform: uppercase;
    letter-spacing: 0.04em;
    padding: 1px 6px;
    border-radius: 999px;
    background: rgba(168, 85, 247, 0.25);
    color: #e9d5ff;
  }
  .ds-backdrop.light-theme .ds-soon-tag {
    background: #ede9fe;
    color: #6d28d9;
  }
  .ds-inline-paywall {
    display: flex;
    flex-direction: column;
    align-items: flex-start;
    gap: 10px;
    padding: 14px;
    border-radius: 12px;
    background: rgba(124, 58, 237, 0.1);
    border: 1px solid rgba(168, 85, 247, 0.35);
  }
  .ds-backdrop.light-theme .ds-inline-paywall {
    background: #f5f3ff;
    border-color: #c4b5fd;
  }
  .ds-inline-paywall h4 { margin: 0; font-size: 13.5px; font-weight: 700; }
  .ds-inline-paywall p { margin: 0; font-size: 12px; line-height: 1.45; opacity: 0.85; }

  .ds-team-picks { display: flex; flex-wrap: wrap; gap: 5px; margin-bottom: 8px; }
  .ds-mini-pill {
    padding: 3px 8px;
    border-radius: 999px;
    font-size: 11px;
    border: 1px solid rgba(167, 139, 250, 0.4);
    background: rgba(124, 58, 237, 0.16);
    color: inherit;
    cursor: pointer;
  }

  .ds-signer-list { display: flex; flex-direction: column; gap: 6px; margin-bottom: 10px; }
  .ds-signer-row {
    display: flex;
    align-items: center;
    gap: 8px;
    padding: 7px 9px;
    border-radius: 10px;
    border: 1px solid rgba(196, 184, 219, 0.18);
    background: rgba(255, 255, 255, 0.04);
    cursor: pointer;
  }
  .ds-signer-row.active { border-color: #a855f7; background: rgba(168, 85, 247, 0.16); }
  .ds-dot { width: 10px; height: 10px; border-radius: 50%; flex-shrink: 0; }
  .ds-signer-info { flex: 1; min-width: 0; display: flex; flex-direction: column; font-size: 12.5px; }
  .ds-signer-info small { font-size: 11px; opacity: 0.72; }
  .ds-icon-x { border: none; background: transparent; color: inherit; opacity: 0.7; cursor: pointer; }

  .ds-add-signer { display: flex; flex-direction: column; gap: 6px; }
  .ds-add-signer input, .ds-label input, .ds-link-row input, .ds-sig-type-input {
    width: 100%;
    box-sizing: border-box;
    padding: 7px 10px;
    border-radius: 8px;
    border: 1px solid rgba(196, 184, 219, 0.25);
    background: rgba(255, 255, 255, 0.06);
    color: inherit;
    font-size: 12.5px;
  }
  .ds-backdrop.light-theme .ds-add-signer input,
  .ds-backdrop.light-theme .ds-label input,
  .ds-backdrop.light-theme .ds-link-row input,
  .ds-backdrop.light-theme .ds-sig-type-input {
    background: #ffffff;
    border-color: #cbd5e1;
  }

  .ds-tool-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 6px; }
  .ds-tool-btn {
    padding: 8px 6px;
    border-radius: 10px;
    border: 1px solid rgba(196, 184, 219, 0.2);
    background: rgba(255, 255, 255, 0.05);
    color: inherit;
    font-size: 12px;
    font-weight: 600;
    cursor: pointer;
  }
  .ds-tool-btn.active { border-color: #a855f7; background: rgba(168, 85, 247, 0.25); }

  .ds-primary-btn {
    display: inline-flex;
    align-items: center;
    justify-content: center;
    gap: 6px;
    padding: 9px 14px;
    border-radius: 10px;
    border: none;
    background: linear-gradient(135deg, #7c3aed, #a855f7);
    color: #ffffff;
    font-size: 13px;
    font-weight: 700;
    text-decoration: none;
    cursor: pointer;
  }
  .ds-primary-btn:disabled { opacity: 0.45; cursor: not-allowed; }
  .ds-send-btn { width: 100%; }

  .ds-secondary-btn {
    padding: 7px 11px;
    border-radius: 8px;
    border: 1px solid rgba(196, 184, 219, 0.25);
    background: rgba(255, 255, 255, 0.07);
    color: inherit;
    font-size: 12px;
    font-weight: 600;
    cursor: pointer;
  }

  .ds-stage {
    flex: 1;
    overflow: auto;
    display: flex;
    justify-content: center;
    align-items: flex-start;
    padding: 18px;
    background: rgba(0, 0, 0, 0.25);
  }
  .ds-backdrop.light-theme .ds-stage { background: #e2e8f0; }

  .ds-page-holder {
    position: relative;
    background: #ffffff;
    box-shadow: 0 14px 36px rgba(0, 0, 0, 0.4);
    border-radius: 6px;
    overflow: hidden;
    cursor: crosshair;
  }

  .ds-pdf-canvas { display: block; }

  .ds-field-box {
    position: absolute;
    box-sizing: border-box;
    border: 2px dashed #8b5cf6;
    background: rgba(139, 92, 246, 0.16);
    border-radius: 6px;
    display: flex;
    align-items: center;
    justify-content: center;
    cursor: move;
    user-select: none;
  }

  .ds-field-box.is-mine { cursor: pointer; background: rgba(139, 92, 246, 0.24); }
  .ds-field-box.is-filled { border-style: solid; background: rgba(255, 255, 255, 0.88); }

  .ds-field-tag {
    position: absolute;
    top: -18px;
    left: 0;
    font-size: 10px;
    font-weight: 700;
    color: #fff;
    padding: 1px 6px;
    border-radius: 4px;
    white-space: nowrap;
  }

  .ds-field-del {
    position: absolute;
    top: -9px;
    right: -9px;
    width: 18px;
    height: 18px;
    border-radius: 50%;
    border: none;
    background: #ef4444;
    color: #fff;
    font-size: 10px;
    cursor: pointer;
    line-height: 1;
  }

  .ds-sig-preview { width: 100%; height: 100%; object-fit: contain; }
  .ds-sign-prompt { font-size: 11px; font-weight: 700; color: #4c1d95; }
  .ds-check-mark { font-size: 18px; color: #1e1b4b; }
  .ds-inline-input {
    width: 100%;
    height: 100%;
    border: none;
    background: transparent;
    color: #1e1b4b;
    font-size: 11.5px;
    padding: 0 4px;
    box-sizing: border-box;
  }
  .ds-field-other { font-size: 10px; color: #475569; }

  .ds-error { padding: 8px 10px; border-radius: 8px; background: rgba(239, 68, 68, 0.16); border: 1px solid rgba(239, 68, 68, 0.4); color: #fca5a5; font-size: 12px; }
  .ds-note { padding: 8px 10px; border-radius: 8px; background: rgba(16, 185, 129, 0.16); border: 1px solid rgba(52, 211, 153, 0.4); color: #a7f3d0; font-size: 12px; }
  .ds-backdrop.light-theme .ds-note { color: #065f46; }
  .ds-backdrop.light-theme .ds-error { color: #991b1b; }

  .ds-share-link-card { display: flex; flex-direction: column; gap: 5px; margin-bottom: 10px; font-size: 12.5px; }
  .ds-link-row { display: flex; gap: 6px; }
  .ds-sha { margin-top: 8px; font-family: monospace; font-size: 11px; opacity: 0.72; }

  .ds-center-state, .ds-paywall-box {
    flex: 1;
    display: flex;
    flex-direction: column;
    align-items: center;
    justify-content: center;
    gap: 12px;
    padding: 32px;
    text-align: center;
    max-width: 480px;
    margin: 0 auto;
  }
  .ds-paywall-badge { padding: 4px 12px; border-radius: 999px; background: rgba(124, 58, 237, 0.25); font-size: 12px; font-weight: 700; }
  .ds-spinner { width: 36px; height: 36px; border: 3px solid rgba(168, 85, 247, 0.25); border-top-color: #a855f7; border-radius: 50%; animation: dsSpin 0.8s linear infinite; }
  @keyframes dsSpin { to { transform: rotate(360deg); } }

  .ds-sigpad-backdrop {
    position: absolute;
    inset: 0;
    background: rgba(9, 8, 16, 0.72);
    display: flex;
    align-items: center;
    justify-content: center;
    z-index: 20;
  }
  .ds-sigpad-box {
    width: min(520px, 92vw);
    padding: 18px;
    border-radius: 14px;
    background: #1a1628;
    border: 1px solid rgba(196, 184, 219, 0.25);
    display: flex;
    flex-direction: column;
    gap: 12px;
  }
  .ds-backdrop.light-theme .ds-sigpad-box { background: #ffffff; border-color: #cbd5e1; }
  .ds-sigpad-head { display: flex; justify-content: space-between; align-items: center; }
  .ds-sigpad-head h4 { margin: 0; font-size: 15px; }
  .ds-sigpad-tabs { display: flex; gap: 6px; }
  .ds-sigpad-tabs button { padding: 4px 10px; border-radius: 8px; border: 1px solid rgba(196, 184, 219, 0.25); background: transparent; color: inherit; cursor: pointer; font-size: 12px; }
  .ds-sigpad-tabs button.active { background: #7c3aed; color: #fff; border-color: #7c3aed; }
  .ds-sig-canvas { width: 100%; height: 160px; background: #ffffff; border-radius: 10px; border: 1px solid #cbd5e1; touch-action: none; cursor: crosshair; }
  .ds-sig-type-preview { padding: 18px; background: #ffffff; color: #1e1b4b; border-radius: 10px; font: italic 36px Georgia, serif; text-align: center; }
  .ds-sigpad-actions { display: flex; justify-content: flex-end; gap: 8px; }

  @media (max-width: 780px) {
    .ds-body { flex-direction: column; }
    .ds-sidebar { width: 100%; max-height: 44%; border-right: none; border-bottom: 1px solid rgba(196, 184, 219, 0.16); }
  }
</style>
