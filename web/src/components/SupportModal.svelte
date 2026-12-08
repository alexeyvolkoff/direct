<script>
  import { tick } from "svelte";
  import { marked } from "marked";
  import { _ } from "../lib/i18n/index.js";
  import {
    supportModalOpen,
    supportModalInitialCategory,
    supportModalInitialTab,
    closeSupportModal,
    DISCORD_INVITE_URL,
  } from "../lib/support-store.js";

  export let fetchFn = null;
  export let omdKey = "";
  export let callerDid = "";
  export let userName = "";
  export let isDarkTheme = true;

  let activeTab = "chat"; // 'chat' | 'tickets'
  let category = "question"; // 'bug' | 'question' | 'feature'
  let messages = []; // ephemeral: resets whenever modal closes
  let inputText = "";
  let sending = false;
  let recommendTicket = false;
  let hasAssistantReply = false;
  let submittingTicket = false;
  let submittedTicket = null;
  let errorMsg = "";

  let myTickets = [];
  let loadingTickets = false;

  let chatScrollEl = null;

  $: if ($supportModalOpen) {
    category = $supportModalInitialCategory || "question";
    activeTab = $supportModalInitialTab || "chat";
    if (activeTab === "tickets") {
      loadMyTickets();
    }
  }

  function resetEphemeralState() {
    messages = [];
    inputText = "";
    sending = false;
    recommendTicket = false;
    hasAssistantReply = false;
    submittingTicket = false;
    submittedTicket = null;
    errorMsg = "";
  }

  function handleClose() {
    resetEphemeralState();
    closeSupportModal();
  }

  function renderMd(raw) {
    if (!raw) return "";
    try {
      return marked.parse(String(raw), { breaks: true, gfm: true });
    } catch (_) {
      return String(raw).replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/\n/g, "<br>");
    }
  }

  async function doFetch(path, opts = {}) {
    const headers = Object.assign({}, opts.headers || {});
    if (callerDid && !headers["X-OMD-DID"]) headers["X-OMD-DID"] = callerDid;
    if (userName && !headers["X-OMD-User"]) headers["X-OMD-User"] = userName;
    if (typeof fetchFn === "function") {
      return fetchFn(path, Object.assign({}, opts, { headers }));
    }
    return window.fetch(path, Object.assign({}, opts, { headers }));
  }

  async function scrollBottom() {
    await tick();
    if (chatScrollEl) {
      chatScrollEl.scrollTop = chatScrollEl.scrollHeight;
    }
  }

  async function sendMessage() {
    const text = (inputText || "").trim();
    if (!text || sending) return;
    errorMsg = "";
    submittedTicket = null;
    const history = messages.map((m) => ({ role: m.role, content: m.content }));
    messages = [...messages, { role: "user", content: text }];
    inputText = "";
    sending = true;
    await scrollBottom();

    try {
      const res = await doFetch("/support/chat", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          category,
          message: text,
          history,
          omd_key: omdKey || "",
        }),
      });
      if (!res || !res.ok) {
        const err = await res?.json?.().catch(() => ({}));
        throw new Error(err?.detail || `HTTP ${res?.status || "error"}`);
      }
      const data = await res.json();
      const reply = (data.reply || "").trim();
      messages = [
        ...messages,
        {
          role: "assistant",
          content: reply || $_("support_fallback_reply", {}, "Could not generate an answer. You can submit a support ticket below."),
          sources: Array.isArray(data.sources) ? data.sources : [],
          recommendTicket: !!data.recommend_ticket,
        },
      ];
      hasAssistantReply = true;
      recommendTicket = !!data.recommend_ticket;
    } catch (e) {
      errorMsg = e?.message || String(e);
      hasAssistantReply = true;
      recommendTicket = true;
    } finally {
      sending = false;
      await scrollBottom();
    }
  }

  async function applySupportTicket() {
    if (submittingTicket || submittedTicket) return;
    submittingTicket = true;
    errorMsg = "";
    try {
      const userMsgs = messages.filter((m) => m.role === "user").map((m) => m.content);
      const subject = (userMsgs[0] || inputText || `${category} ticket`).split("\n")[0].slice(0, 120);
      const description = userMsgs.join("\n\n") || (inputText || "").trim();
      const res = await doFetch("/support/tickets", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          category,
          source: "support_chat",
          subject,
          description,
          transcript: messages.map((m) => ({ role: m.role, content: m.content })),
          report_context: {
            app_url: typeof window !== "undefined" ? window.location.href : "",
            user_agent: typeof navigator !== "undefined" ? navigator.userAgent : "",
          },
          user_name: userName || "",
          omd_key: omdKey || "",
          did: callerDid || "",
        }),
      });
      if (!res || !res.ok) {
        const err = await res?.json?.().catch(() => ({}));
        throw new Error(err?.detail || `HTTP ${res?.status || "error"}`);
      }
      const data = await res.json();
      submittedTicket = data.ticket || { id: "submitted" };
      await scrollBottom();
    } catch (e) {
      errorMsg = e?.message || String(e);
    } finally {
      submittingTicket = false;
    }
  }

  async function loadMyTickets() {
    loadingTickets = true;
    try {
      const qs = new URLSearchParams();
      if (omdKey) qs.set("omd_key", omdKey);
      if (callerDid) qs.set("did", callerDid);
      const res = await doFetch(`/support/tickets/mine${qs.toString() ? "?" + qs.toString() : ""}`);
      if (res && res.ok) {
        const d = await res.json();
        myTickets = Array.isArray(d.tickets) ? d.tickets : [];
      }
    } catch (_) {
      myTickets = [];
    } finally {
      loadingTickets = false;
    }
  }

  function handleKeydown(e) {
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      sendMessage();
    }
  }

  function onGlobalKeydown(e) {
    if ($supportModalOpen && e.key === "Escape") {
      handleClose();
    }
  }

  function statusLabel(st) {
    if (st === "resolved") return $_("support_status_resolved", {}, "Resolved");
    if (st === "in_progress") return $_("support_status_in_progress", {}, "In progress");
    if (st === "closed") return $_("support_status_closed", {}, "Closed");
    return $_("support_status_open", {}, "Open");
  }
</script>

<svelte:window on:keydown={onGlobalKeydown} />

{#if $supportModalOpen}
  <!-- svelte-ignore a11y-click-events-have-key-events -->
  <!-- svelte-ignore a11y-no-static-element-interactions -->
  <div
    class="support-backdrop {isDarkTheme ? 'dark-theme' : 'light-theme'}"
    on:click|self={handleClose}
  >
    <div class="support-modal" role="dialog" aria-modal="true" aria-label={$_("support", {}, "Support")}>
      <div class="support-header">
        <div class="support-title-wrap">
          <span class="support-icon">
            <svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
              <circle cx="12" cy="12" r="10" />
              <path d="M9.09 9a3 3 0 0 1 5.83 1c0 2-3 3-3 3" />
              <line x1="12" y1="17" x2="12.01" y2="17" />
            </svg>
          </span>
          <div>
            <h3>{$_("support_title", {}, "Direct Support")}</h3>
            <p class="support-sub">{$_("support_subtitle", {}, "Ask June using Direct / OMD 3.0 docs or submit a ticket")}</p>
          </div>
        </div>
        <div class="support-head-actions">
          <div class="support-tabs">
            <button
              type="button"
              class="support-tab-btn"
              class:active={activeTab === "chat"}
              on:click={() => { activeTab = "chat"; }}
            >
              {$_("support_tab_chat", {}, "Ask June")}
            </button>
            <button
              type="button"
              class="support-tab-btn"
              class:active={activeTab === "tickets"}
              on:click={() => { activeTab = "tickets"; loadMyTickets(); }}
            >
              {$_("support_tab_tickets", {}, "My Tickets")}
            </button>
          </div>
          <button
            type="button"
            class="support-close-btn"
            title={$_("close", {}, "Close")}
            aria-label={$_("close", {}, "Close")}
            on:click={handleClose}
          >
            <svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="2">
              <line x1="18" y1="6" x2="6" y2="18" />
              <line x1="6" y1="6" x2="18" y2="18" />
            </svg>
          </button>
        </div>
      </div>

      {#if activeTab === "chat"}
        <div class="support-categories">
          <button
            type="button"
            class="cat-pill"
            class:active={category === "question"}
            on:click={() => { category = "question"; }}
          >
            ❓ {$_("support_cat_question", {}, "Question")}
          </button>
          <button
            type="button"
            class="cat-pill"
            class:active={category === "bug"}
            on:click={() => { category = "bug"; }}
          >
            🐛 {$_("support_cat_bug", {}, "Bug report")}
          </button>
          <button
            type="button"
            class="cat-pill"
            class:active={category === "feature"}
            on:click={() => { category = "feature"; }}
          >
            💡 {$_("support_cat_feature", {}, "Feature request")}
          </button>
          <a
            class="discord-chip"
            href={DISCORD_INVITE_URL}
            target="_blank"
            rel="noopener noreferrer"
          >
            {$_("discord", {}, "Discord")} ↗
          </a>
        </div>

        <div class="support-messages" bind:this={chatScrollEl}>
          <div class="sup-msg assistant">
            <div class="sup-msg-role">June · {$_("support", {}, "Support")}</div>
            <div class="sup-msg-body">
              {$_("support_welcome", {}, "Hi! Tell me what you need help with, report a bug, or suggest a feature. I will check the latest Direct / OMD 3.0 documentation and let you know if I can solve it right away or if we should create a support ticket for the team.")}
            </div>
          </div>

          {#each messages as m}
            <div class="sup-msg {m.role}">
              <div class="sup-msg-role">
                {m.role === "assistant" ? "June" : (userName || $_("you", {}, "You"))}
              </div>
              <div class="sup-msg-body">
                {#if m.role === "assistant"}
                  {@html renderMd(m.content)}
                {:else}
                  <div class="sup-plain">{m.content}</div>
                {/if}
              </div>
              {#if m.sources && m.sources.length > 0}
                <div class="sup-sources">
                  {#each m.sources.slice(0, 4) as src}
                    <span class="sup-source-chip">📄 {src.title}</span>
                  {/each}
                </div>
              {/if}
            </div>
          {/each}

          {#if sending}
            <div class="sup-msg assistant">
              <div class="sup-msg-role">June</div>
              <div class="sup-msg-body sup-thinking">
                <span class="sup-dot"></span><span class="sup-dot"></span><span class="sup-dot"></span>
                <span>{$_("support_searching_docs", {}, "Checking Direct docs…")}</span>
              </div>
            </div>
          {/if}

          {#if errorMsg}
            <div class="sup-error">{errorMsg}</div>
          {/if}

          {#if submittedTicket}
            <div class="sup-success-box">
              <div class="sup-success-title">
                ✅ {$_("support_ticket_created", {}, "Support ticket created")} ({submittedTicket.id})
              </div>
              <div class="sup-success-sub">
                {$_("support_ticket_notify_hint", {}, "We received your ticket. When we reply or resolve it, you will get a notification in the bell icon (and Push if enabled).")}
              </div>
            </div>
          {/if}
        </div>

        {#if hasAssistantReply && !submittedTicket}
          <div class="support-decision-bar" class:recommend={recommendTicket}>
            <div class="decision-hint">
              {#if recommendTicket}
                {$_("support_recommend_ticket_hint", {}, "June recommends sending this to the team as a support ticket.")}
              {:else}
                {$_("support_resolved_or_ticket_hint", {}, "Did this answer your question, or would you like to open a support ticket?")}
              {/if}
            </div>
            <div class="decision-actions">
              <button type="button" class="sup-btn ghost" on:click={handleClose}>
                ✓ {$_("support_close_resolved", {}, "Close")}
              </button>
              <button
                type="button"
                class="sup-btn {recommendTicket ? 'primary' : 'secondary'}"
                disabled={submittingTicket}
                on:click={applySupportTicket}
              >
                {submittingTicket
                  ? $_("support_submitting", {}, "Submitting…")
                  : ("🎫 " + $_("support_apply_ticket", {}, "Apply support ticket"))}
              </button>
            </div>
          </div>
        {/if}

        {#if !submittedTicket}
          <div class="support-input-row">
            <textarea
              rows="2"
              bind:value={inputText}
              on:keydown={handleKeydown}
              disabled={sending}
              placeholder={$_("support_input_placeholder", {}, "Describe your issue, question, or feature idea…")}
            ></textarea>
            <button
              type="button"
              class="sup-send-btn"
              disabled={sending || !inputText.trim()}
              on:click={sendMessage}
            >
              {$_("send", {}, "Send")}
            </button>
          </div>
        {:else}
          <div class="support-done-footer">
            <button type="button" class="sup-btn primary" on:click={handleClose}>
              {$_("close", {}, "Close")}
            </button>
          </div>
        {/if}
      {:else}
        <div class="support-tickets-list">
          {#if loadingTickets}
            <div class="sup-empty">{$_("loading", {}, "Loading…")}</div>
          {:else if myTickets.length === 0}
            <div class="sup-empty">{$_("support_no_tickets", {}, "You haven't submitted any support tickets yet.")}</div>
          {:else}
            {#each myTickets as t (t.id)}
              <div class="my-ticket-card">
                <div class="my-ticket-top">
                  <span class="my-ticket-status {t.status}">{statusLabel(t.status)}</span>
                  <span class="my-ticket-cat">{t.category}</span>
                  <span class="my-ticket-id">{t.id}</span>
                </div>
                <div class="my-ticket-subj">{t.subject}</div>
                {#if t.admin_reply}
                  <div class="my-ticket-reply">
                    <div class="my-ticket-reply-label">{$_("support_team_reply", {}, "Team reply")}:</div>
                    <div>{t.admin_reply}</div>
                  </div>
                {/if}
              </div>
            {/each}
          {/if}
        </div>
      {/if}
    </div>
  </div>
{/if}

<style>
  .support-backdrop {
    position: fixed;
    inset: 0;
    z-index: 10040;
    background: rgba(0, 0, 0, 0.58);
    backdrop-filter: blur(4px);
    display: flex;
    align-items: center;
    justify-content: center;
    padding: 16px;
  }

  .support-modal {
    width: min(680px, 100%);
    max-height: min(86vh, 760px);
    display: flex;
    flex-direction: column;
    background: var(--bg-card, #1d262b);
    color: var(--text-primary, #f3f4f6);
    border: 1px solid var(--border-color, #33414a);
    border-radius: 16px;
    box-shadow: 0 22px 60px rgba(0, 0, 0, 0.45);
    overflow: hidden;
  }

  .light-theme .support-modal {
    background: var(--bg-card, #ffffff);
    color: var(--text-primary, #111827);
    border-color: var(--border-color, #e5e7eb);
    box-shadow: 0 20px 50px rgba(15, 23, 42, 0.18);
  }

  .support-header {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 12px;
    padding: 14px 16px;
    border-bottom: 1px solid var(--border-color, rgba(255, 255, 255, 0.1));
    flex-wrap: wrap;
  }

  .support-title-wrap {
    display: flex;
    align-items: center;
    gap: 10px;
    min-width: 0;
  }

  .support-icon {
    width: 34px;
    height: 34px;
    border-radius: 10px;
    background: var(--accent-soft, rgba(168, 85, 247, 0.18));
    color: var(--accent, #a855f7);
    display: inline-flex;
    align-items: center;
    justify-content: center;
    flex-shrink: 0;
  }

  .support-title-wrap h3 {
    margin: 0;
    font-size: 1rem;
    font-weight: 600;
  }

  .support-sub {
    margin: 2px 0 0;
    font-size: 0.78rem;
    color: var(--text-secondary, #9ca3af);
  }

  .support-head-actions {
    display: flex;
    align-items: center;
    gap: 8px;
    margin-left: auto;
  }

  .support-tabs {
    display: inline-flex;
    background: var(--bg-secondary, rgba(255, 255, 255, 0.06));
    padding: 3px;
    border-radius: 9px;
    gap: 2px;
  }

  .support-tab-btn {
    border: none;
    background: transparent;
    color: var(--text-secondary, #9ca3af);
    padding: 5px 10px;
    border-radius: 7px;
    font-size: 0.8rem;
    font-weight: 500;
    cursor: pointer;
  }

  .support-tab-btn.active {
    background: var(--accent-soft, rgba(168, 85, 247, 0.2));
    color: var(--accent, #a855f7);
  }

  .support-close-btn {
    border: none;
    background: transparent;
    color: var(--text-secondary, #9ca3af);
    width: 32px;
    height: 32px;
    border-radius: 8px;
    display: inline-flex;
    align-items: center;
    justify-content: center;
    cursor: pointer;
  }

  .support-close-btn:hover {
    background: var(--bg-card-hover, rgba(255, 255, 255, 0.08));
    color: var(--text-primary);
  }

  .support-categories {
    display: flex;
    align-items: center;
    gap: 6px;
    padding: 10px 16px;
    border-bottom: 1px solid var(--border-color, rgba(255, 255, 255, 0.08));
    flex-wrap: wrap;
  }

  .cat-pill {
    border: 1px solid var(--border-color, rgba(255, 255, 255, 0.14));
    background: transparent;
    color: var(--text-secondary);
    padding: 5px 11px;
    border-radius: 999px;
    font-size: 0.8rem;
    font-weight: 500;
    cursor: pointer;
    transition: all 0.14s;
  }

  .cat-pill:hover {
    background: var(--bg-card-hover, rgba(255, 255, 255, 0.06));
    color: var(--text-primary);
  }

  .cat-pill.active {
    background: var(--accent-soft, rgba(168, 85, 247, 0.18));
    border-color: var(--accent, #a855f7);
    color: var(--accent, #a855f7);
  }

  .discord-chip {
    margin-left: auto;
    font-size: 0.78rem;
    font-weight: 500;
    color: var(--text-secondary);
    text-decoration: none;
    padding: 4px 10px;
    border-radius: 999px;
    border: 1px solid var(--border-color, rgba(255, 255, 255, 0.14));
  }

  .discord-chip:hover {
    color: var(--text-primary);
    background: var(--bg-card-hover, rgba(255, 255, 255, 0.06));
  }

  .support-messages {
    flex: 1;
    overflow-y: auto;
    padding: 14px 16px;
    display: flex;
    flex-direction: column;
    gap: 10px;
    min-height: 220px;
  }

  .sup-msg {
    max-width: 90%;
    padding: 10px 13px;
    border-radius: 12px;
    font-size: 0.88rem;
    line-height: 1.48;
  }

  .sup-msg.assistant {
    align-self: flex-start;
    background: var(--bg-secondary, rgba(255, 255, 255, 0.05));
    border: 1px solid var(--border-color, rgba(255, 255, 255, 0.08));
  }

  .sup-msg.user {
    align-self: flex-end;
    background: var(--accent-soft, rgba(168, 85, 247, 0.18));
    border: 1px solid var(--accent, rgba(168, 85, 247, 0.35));
  }

  .sup-msg-role {
    font-size: 0.72rem;
    font-weight: 600;
    color: var(--text-secondary);
    margin-bottom: 4px;
  }

  .sup-msg-body :global(p) {
    margin: 0 0 6px;
  }

  .sup-msg-body :global(p:last-child) {
    margin-bottom: 0;
  }

  .sup-msg-body :global(ul),
  .sup-msg-body :global(ol) {
    margin: 4px 0 6px 18px;
    padding: 0;
  }

  .sup-plain {
    white-space: pre-wrap;
    word-break: break-word;
  }

  .sup-sources {
    display: flex;
    flex-wrap: wrap;
    gap: 5px;
    margin-top: 8px;
  }

  .sup-source-chip {
    font-size: 0.72rem;
    padding: 2px 8px;
    border-radius: 6px;
    background: var(--bg-card, rgba(0, 0, 0, 0.2));
    border: 1px solid var(--border-color, rgba(255, 255, 255, 0.1));
    color: var(--text-secondary);
  }

  .sup-thinking {
    display: inline-flex;
    align-items: center;
    gap: 6px;
    color: var(--text-secondary);
    font-size: 0.84rem;
  }

  .sup-dot {
    width: 6px;
    height: 6px;
    border-radius: 50%;
    background: var(--accent, #a855f7);
    animation: supPulse 1.2s infinite ease-in-out;
  }

  .sup-dot:nth-child(2) { animation-delay: 0.2s; }
  .sup-dot:nth-child(3) { animation-delay: 0.4s; }

  @keyframes supPulse {
    0%, 80%, 100% { opacity: 0.25; transform: scale(0.8); }
    40% { opacity: 1; transform: scale(1.1); }
  }

  .sup-error {
    padding: 9px 12px;
    border-radius: 10px;
    background: rgba(239, 68, 68, 0.14);
    border: 1px solid rgba(239, 68, 68, 0.35);
    color: #f87171;
    font-size: 0.83rem;
  }

  .sup-success-box {
    padding: 12px 14px;
    border-radius: 12px;
    background: rgba(34, 197, 94, 0.14);
    border: 1px solid rgba(34, 197, 94, 0.36);
  }

  .sup-success-title {
    font-weight: 600;
    font-size: 0.9rem;
    color: #22c55e;
  }

  .light-theme .sup-success-title {
    color: #15803d;
  }

  .sup-success-sub {
    margin-top: 4px;
    font-size: 0.82rem;
    color: var(--text-secondary);
  }

  .support-decision-bar {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 10px;
    padding: 10px 16px;
    border-top: 1px solid var(--border-color, rgba(255, 255, 255, 0.1));
    background: var(--bg-secondary, rgba(255, 255, 255, 0.03));
    flex-wrap: wrap;
  }

  .support-decision-bar.recommend {
    background: var(--accent-soft, rgba(168, 85, 247, 0.12));
  }

  .decision-hint {
    font-size: 0.8rem;
    color: var(--text-secondary);
    flex: 1;
    min-width: 180px;
  }

  .decision-actions {
    display: flex;
    align-items: center;
    gap: 8px;
  }

  .sup-btn {
    border: 1px solid var(--border-color);
    border-radius: 9px;
    padding: 7px 13px;
    font-size: 0.83rem;
    font-weight: 600;
    cursor: pointer;
    transition: all 0.14s;
  }

  .sup-btn.primary {
    background: var(--accent, #a855f7);
    border-color: var(--accent, #a855f7);
    color: #ffffff;
  }

  .sup-btn.secondary {
    background: var(--bg-card-hover, rgba(255, 255, 255, 0.08));
    color: var(--text-primary);
  }

  .sup-btn.ghost {
    background: transparent;
    color: var(--text-secondary);
  }

  .sup-btn:hover:not(:disabled) {
    filter: brightness(1.06);
  }

  .sup-btn:disabled {
    opacity: 0.55;
    cursor: not-allowed;
  }

  .support-input-row {
    display: flex;
    align-items: flex-end;
    gap: 8px;
    padding: 10px 14px 14px;
    border-top: 1px solid var(--border-color, rgba(255, 255, 255, 0.1));
  }

  .support-input-row textarea {
    flex: 1;
    resize: none;
    border-radius: 10px;
    border: 1px solid var(--border-color);
    background: var(--bg-secondary, rgba(255, 255, 255, 0.04));
    color: var(--text-primary);
    padding: 9px 11px;
    font-family: inherit;
    font-size: 0.88rem;
    outline: none;
  }

  .support-input-row textarea:focus {
    border-color: var(--accent);
  }

  .sup-send-btn {
    border: none;
    border-radius: 10px;
    background: var(--accent, #a855f7);
    color: #ffffff;
    padding: 10px 16px;
    font-size: 0.85rem;
    font-weight: 600;
    cursor: pointer;
    flex-shrink: 0;
  }

  .sup-send-btn:disabled {
    opacity: 0.45;
    cursor: not-allowed;
  }

  .support-done-footer {
    display: flex;
    justify-content: flex-end;
    padding: 12px 16px;
    border-top: 1px solid var(--border-color);
  }

  .support-tickets-list {
    flex: 1;
    overflow-y: auto;
    padding: 14px 16px;
    display: flex;
    flex-direction: column;
    gap: 10px;
    min-height: 220px;
  }

  .sup-empty {
    text-align: center;
    padding: 36px 16px;
    color: var(--text-secondary);
    font-size: 0.88rem;
  }

  .my-ticket-card {
    padding: 12px 14px;
    border-radius: 12px;
    background: var(--bg-secondary, rgba(255, 255, 255, 0.04));
    border: 1px solid var(--border-color);
  }

  .my-ticket-top {
    display: flex;
    align-items: center;
    gap: 8px;
    font-size: 0.74rem;
    margin-bottom: 6px;
  }

  .my-ticket-status {
    padding: 2px 8px;
    border-radius: 999px;
    font-weight: 600;
    background: var(--accent-soft);
    color: var(--accent);
  }

  .my-ticket-status.resolved {
    background: rgba(34, 197, 94, 0.16);
    color: #22c55e;
  }

  .my-ticket-cat {
    color: var(--text-secondary);
    text-transform: uppercase;
    font-weight: 600;
  }

  .my-ticket-id {
    margin-left: auto;
    color: var(--text-secondary);
    font-family: monospace;
  }

  .my-ticket-subj {
    font-weight: 600;
    font-size: 0.9rem;
  }

  .my-ticket-reply {
    margin-top: 8px;
    padding: 8px 10px;
    border-radius: 8px;
    background: var(--bg-card, rgba(0, 0, 0, 0.15));
    border: 1px solid var(--border-color);
    font-size: 0.84rem;
    white-space: pre-wrap;
  }

  .my-ticket-reply-label {
    font-size: 0.74rem;
    font-weight: 600;
    color: var(--accent);
    margin-bottom: 3px;
  }
</style>
