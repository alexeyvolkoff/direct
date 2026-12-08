<script>
  import { createEventDispatcher } from "svelte";
  import { _ } from "../lib/i18n/index.js";

  export let httpDrive = null;
  export let omdKey = "";
  export let callerDid = "";
  export let userName = "";
  export let isDarkTheme = true;
  export let target = null;
  // target: { kind: 'chat_message_report' | 'chat_image_report', messageId, originalPrompt, assistantResponse, imagePrompt, imageTitle, imagePath, model, contentMode, aiProvider, chatId }

  const dispatch = createEventDispatcher();

  let whatWentWrong = "";
  let consentGiven = false;
  let submitting = false;
  let submittedTicketId = "";
  let errorMsg = "";

  function close() {
    dispatch("close");
  }

  function onGlobalKeydown(e) {
    if (target && e.key === "Escape") {
      close();
    }
  }

  async function submitBugReport() {
    if (!consentGiven || submitting) return;
    const desc = (whatWentWrong || "").trim();
    if (!desc) {
      errorMsg = $_("bug_report_desc_required", {}, "Please describe briefly what went wrong.");
      return;
    }
    submitting = true;
    errorMsg = "";
    try {
      const headers = { "Content-Type": "application/json" };
      if (callerDid) headers["X-OMD-DID"] = callerDid;
      if (userName) headers["X-OMD-User"] = userName;

      const isImage = target?.kind === "chat_image_report";
      const subject = desc.split("\n")[0].slice(0, 120);
      const bodyObj = {
        category: "bug",
        source: isImage ? "chat_image_report" : "chat_message_report",
        subject,
        description: desc,
        report_context: {
          original_prompt: (target?.originalPrompt || "").slice(0, 4000),
          assistant_response: (target?.assistantResponse || "").slice(0, 4000),
          image_prompt: (target?.imagePrompt || "").slice(0, 2000),
          image_title: (target?.imageTitle || "").slice(0, 300),
          image_path: (target?.imagePath || "").slice(0, 500),
          model: (target?.model || "").slice(0, 200),
          chat_id: (target?.chatId || "").slice(0, 150),
          message_id: (target?.messageId || "").slice(0, 150),
          content_mode: (target?.contentMode || "").slice(0, 40),
          ai_provider: (target?.aiProvider || "").slice(0, 60),
          consent_given: true,
          consent_at: new Date().toISOString(),
          app_url: typeof window !== "undefined" ? window.location.href : "",
        },
        user_name: userName || "",
        omd_key: omdKey || "",
        did: callerDid || "",
      };

      const fetchImpl = httpDrive && typeof httpDrive.fetch === "function"
        ? (p, o) => httpDrive.fetch(p, o)
        : (p, o) => window.fetch(p, o);

      const res = await fetchImpl("/support/tickets", {
        method: "POST",
        headers,
        body: JSON.stringify(bodyObj),
      });
      if (!res || !res.ok) {
        const err = await res?.json?.().catch(() => ({}));
        throw new Error(err?.detail || `HTTP ${res?.status || "error"}`);
      }
      const data = await res.json();
      submittedTicketId = data?.ticket?.id || "ok";
    } catch (e) {
      errorMsg = e?.message || String(e);
    } finally {
      submitting = false;
    }
  }
</script>

<svelte:window on:keydown={onGlobalKeydown} />

{#if target}
  <!-- svelte-ignore a11y-click-events-have-key-events -->
  <!-- svelte-ignore a11y-no-static-element-interactions -->
  <div class="bug-backdrop {isDarkTheme ? 'dark-theme' : 'light-theme'}" on:click|self={close}>
    <div class="bug-modal" role="dialog" aria-modal="true" aria-label={$_("report_bug", {}, "Report a bug")}>
      <div class="bug-header">
        <div class="bug-title-wrap">
          <span class="bug-icon">
            <svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
              <path d="m8 2 1.88 1.88" />
              <path d="M14.12 3.88 16 2" />
              <path d="M9 7.13v-1a3.003 3.003 0 1 1 6 0v1" />
              <path d="M12 20c-3.3 0-6-2.7-6-6v-3a4 4 0 0 1 4-4h4a4 4 0 0 1 4 4v3c0 3.3-2.7 6-6 6" />
              <path d="M12 20v-9" />
              <path d="M6.53 9C4.6 8.8 3 7.1 3 5" />
              <path d="M6 13H2" />
              <path d="M3 21c0-2.1 1.7-3.9 3.8-4" />
              <path d="M20.97 5c0 2.1-1.6 3.8-3.5 4" />
              <path d="M22 13h-4" />
              <path d="M17.2 17c2.1.1 3.8 1.9 3.8 4" />
            </svg>
          </span>
          <h3>{$_("report_bug", {}, "Report a bug")}</h3>
        </div>
        <button type="button" class="bug-close-btn" title={$_("close", {}, "Close")} aria-label={$_("close", {}, "Close")} on:click={close}>
          <svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="2">
            <line x1="18" y1="6" x2="6" y2="18" />
            <line x1="6" y1="6" x2="18" y2="18" />
          </svg>
        </button>
      </div>

      <div class="bug-body">
        {#if submittedTicketId}
          <div class="bug-success">
            <div class="bug-success-title">
              ✅ {$_("bug_report_sent_title", {}, "Bug report submitted")} ({submittedTicketId})
            </div>
            <p class="bug-success-desc">
              {$_("bug_report_sent_desc", {}, "Thank you! We will investigate and notify you via the notification bell once it is resolved.")}
            </p>
          </div>
        {:else}
          <p class="bug-intro">
            {$_("bug_report_intro", {}, "Help us fix issues like missed RAG search, wrong intent routing, or broken generation.")}
          </p>

          {#if target.originalPrompt || target.imagePrompt}
            <div class="bug-preview-box">
              <div class="bug-preview-label">{$_("bug_report_included_prompt", {}, "Prompt to be shared")}:</div>
              <div class="bug-preview-text">{(target.originalPrompt || target.imagePrompt || "").slice(0, 320)}</div>
            </div>
          {/if}

          <label class="bug-field-label" for="bug-desc-input">
            {$_("bug_report_what_wrong", {}, "What went wrong?")}
          </label>
          <textarea
            id="bug-desc-input"
            rows="4"
            bind:value={whatWentWrong}
            placeholder={$_("bug_report_placeholder", {}, "For example: RAG did not find my indexed document, wrong intent was triggered, image failed to match prompt…")}
          ></textarea>

          <label class="bug-consent-row">
            <input type="checkbox" bind:checked={consentGiven} />
            <span>
              {$_("bug_report_consent", {}, "I agree to share the original prompt, assistant output, and basic technical metadata with the Direct team so they can diagnose and fix this issue.")}
            </span>
          </label>

          {#if errorMsg}
            <div class="bug-error">{errorMsg}</div>
          {/if}
        {/if}
      </div>

      <div class="bug-footer">
        {#if submittedTicketId}
          <button type="button" class="bug-btn primary" on:click={close}>
            {$_("close", {}, "Close")}
          </button>
        {:else}
          <button type="button" class="bug-btn ghost" on:click={close}>
            {$_("cancel", {}, "Cancel")}
          </button>
          <button
            type="button"
            class="bug-btn primary"
            disabled={!consentGiven || !whatWentWrong.trim() || submitting}
            on:click={submitBugReport}
          >
            {submitting ? $_("support_submitting", {}, "Submitting…") : $_("bug_report_submit", {}, "Submit bug report")}
          </button>
        {/if}
      </div>
    </div>
  </div>
{/if}

<style>
  .bug-backdrop {
    position: fixed;
    inset: 0;
    z-index: 10050;
    background: rgba(0, 0, 0, 0.58);
    backdrop-filter: blur(4px);
    display: flex;
    align-items: center;
    justify-content: center;
    padding: 16px;
  }

  .bug-modal {
    width: min(520px, 100%);
    background: var(--bg-card, #1d262b);
    color: var(--text-primary, #f3f4f6);
    border: 1px solid var(--border-color, #33414a);
    border-radius: 16px;
    box-shadow: 0 22px 60px rgba(0, 0, 0, 0.45);
    overflow: hidden;
  }

  .light-theme .bug-modal {
    background: var(--bg-card, #ffffff);
    color: var(--text-primary, #111827);
    border-color: var(--border-color, #e5e7eb);
    box-shadow: 0 18px 46px rgba(15, 23, 42, 0.16);
  }

  .bug-header {
    display: flex;
    align-items: center;
    justify-content: space-between;
    padding: 14px 16px;
    border-bottom: 1px solid var(--border-color);
  }

  .bug-title-wrap {
    display: flex;
    align-items: center;
    gap: 10px;
  }

  .bug-icon {
    width: 32px;
    height: 32px;
    border-radius: 9px;
    background: rgba(245, 158, 11, 0.16);
    color: #f59e0b;
    display: inline-flex;
    align-items: center;
    justify-content: center;
  }

  .bug-title-wrap h3 {
    margin: 0;
    font-size: 0.98rem;
    font-weight: 600;
  }

  .bug-close-btn {
    border: none;
    background: transparent;
    color: var(--text-secondary);
    width: 30px;
    height: 30px;
    border-radius: 8px;
    display: inline-flex;
    align-items: center;
    justify-content: center;
    cursor: pointer;
  }

  .bug-close-btn:hover {
    background: var(--bg-card-hover, rgba(255, 255, 255, 0.08));
    color: var(--text-primary);
  }

  .bug-body {
    padding: 14px 16px;
    display: flex;
    flex-direction: column;
    gap: 10px;
  }

  .bug-intro {
    margin: 0;
    font-size: 0.84rem;
    color: var(--text-secondary);
    line-height: 1.45;
  }

  .bug-preview-box {
    padding: 9px 11px;
    border-radius: 10px;
    background: var(--bg-secondary, rgba(255, 255, 255, 0.04));
    border: 1px solid var(--border-color);
  }

  .bug-preview-label {
    font-size: 0.74rem;
    font-weight: 600;
    color: var(--text-secondary);
    margin-bottom: 4px;
  }

  .bug-preview-text {
    font-size: 0.81rem;
    color: var(--text-primary);
    white-space: pre-wrap;
    word-break: break-word;
    max-height: 84px;
    overflow-y: auto;
  }

  .bug-field-label {
    font-size: 0.82rem;
    font-weight: 600;
  }

  .bug-body textarea {
    width: 100%;
    box-sizing: border-box;
    resize: vertical;
    border-radius: 10px;
    border: 1px solid var(--border-color);
    background: var(--bg-secondary, rgba(255, 255, 255, 0.04));
    color: var(--text-primary);
    padding: 9px 11px;
    font-family: inherit;
    font-size: 0.86rem;
    outline: none;
  }

  .bug-body textarea:focus {
    border-color: var(--accent);
  }

  .bug-consent-row {
    display: flex;
    align-items: flex-start;
    gap: 9px;
    font-size: 0.8rem;
    line-height: 1.4;
    color: var(--text-secondary);
    cursor: pointer;
    padding: 8px 10px;
    border-radius: 10px;
    background: var(--bg-secondary, rgba(255, 255, 255, 0.03));
    border: 1px solid var(--border-color);
  }

  .bug-consent-row input {
    margin-top: 2px;
    flex-shrink: 0;
    accent-color: var(--accent);
  }

  .bug-error {
    padding: 8px 10px;
    border-radius: 9px;
    background: rgba(239, 68, 68, 0.14);
    border: 1px solid rgba(239, 68, 68, 0.35);
    color: #f87171;
    font-size: 0.82rem;
  }

  .bug-success {
    padding: 12px 14px;
    border-radius: 12px;
    background: rgba(34, 197, 94, 0.14);
    border: 1px solid rgba(34, 197, 94, 0.35);
  }

  .bug-success-title {
    font-weight: 600;
    font-size: 0.92rem;
    color: #22c55e;
  }

  .light-theme .bug-success-title {
    color: #15803d;
  }

  .bug-success-desc {
    margin: 5px 0 0;
    font-size: 0.83rem;
    color: var(--text-secondary);
  }

  .bug-footer {
    display: flex;
    justify-content: flex-end;
    gap: 8px;
    padding: 12px 16px;
    border-top: 1px solid var(--border-color);
  }

  .bug-btn {
    border: 1px solid var(--border-color);
    border-radius: 9px;
    padding: 8px 14px;
    font-size: 0.84rem;
    font-weight: 600;
    cursor: pointer;
  }

  .bug-btn.primary {
    background: var(--accent, #a855f7);
    border-color: var(--accent, #a855f7);
    color: #ffffff;
  }

  .bug-btn.ghost {
    background: transparent;
    color: var(--text-secondary);
  }

  .bug-btn:disabled {
    opacity: 0.45;
    cursor: not-allowed;
  }
</style>
