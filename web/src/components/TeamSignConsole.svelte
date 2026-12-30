<script>
  import { onMount, createEventDispatcher } from "svelte";
  import { _ } from "../lib/i18n/index.js";
  import { applyTeamStatusSnapshot } from "../lib/team-access.js";

  export let initialTab = "documents"; // "documents" | "team"
  export let httpDrive = null;
  export let omdKey = "";
  export let callerDid = "";
  export let isDarkTheme = true;

  const dispatch = createEventDispatcher();

  let activeTab = initialTab;
  let loading = true;
  let busy = false;
  let errorMsg = "";
  let infoMsg = "";

  let teamStatus = null;
  let envelopes = [];
  let copiedId = "";

  // Team management form states (owner only)
  let newGroupName = "";
  let newMemberName = "";
  let newMemberDid = "";
  let newMemberEmail = "";
  let newMemberRole = "editor";
  let newMemberGroupIds = [];

  // Native confirmation dialog (no browser confirm/alert)
  let confirmState = null; // { title, body, onConfirm }

  $: canManageTeam = Boolean(teamStatus && (teamStatus.is_owner || teamStatus.active));
  $: if (!loading && activeTab === "team" && !canManageTeam) {
    activeTab = "documents";
  }
  $: pendingForMe = envelopes.filter((e) => e?.my_signer && e.my_signer.status !== "signed");
  $: otherEnvelopes = envelopes.filter((e) => !(e?.my_signer && e.my_signer.status !== "signed"));

  function apiFetch(path, opts = {}) {
    const headers = { ...(opts.headers || {}) };
    const k = omdKey || (typeof window !== "undefined" && window.__omdKey) || "";
    if (k && !headers["Token"]) headers["Token"] = k;
    if (callerDid && !headers["X-OMD-Caller-DID"]) headers["X-OMD-Caller-DID"] = callerDid;
    const merged = { ...opts, headers };
    if (httpDrive && typeof httpDrive.fetch === "function") {
      return httpDrive.fetch(path, merged);
    }
    return fetch(path, merged);
  }

  function formatDate(ts) {
    if (!ts) return "";
    try {
      return new Date(Number(ts) * 1000).toLocaleString();
    } catch (_) {
      return "";
    }
  }

  export async function refreshAll() {
    loading = true;
    errorMsg = "";
    try {
      const lang = (typeof navigator !== "undefined" && navigator.language) || "en";
      const [tRes, eRes] = await Promise.all([
        apiFetch(`/team/status?lang=${encodeURIComponent(lang)}`).catch(() => null),
        apiFetch("/sign/envelopes").catch(() => null),
      ]);
      if (tRes && tRes.ok) {
        teamStatus = await tRes.json();
        applyTeamStatusSnapshot(teamStatus);
        if (newMemberGroupIds.length === 0 && teamStatus?.groups?.length > 0) {
          newMemberGroupIds = [teamStatus.groups[0].id];
        }
      }
      if (eRes && eRes.ok) {
        const ed = await eRes.json();
        envelopes = Array.isArray(ed?.envelopes) ? ed.envelopes : [];
      }
    } catch (err) {
      errorMsg = err?.message || String(err);
    } finally {
      loading = false;
    }
  }

  onMount(() => {
    refreshAll();
  });

  async function copyText(text, key) {
    if (!text) return;
    try {
      await navigator.clipboard.writeText(text);
      copiedId = key;
      setTimeout(() => { if (copiedId === key) copiedId = ""; }, 1800);
    } catch (_) {}
  }

  async function downloadEnvelopePdf(env) {
    if (!env?.id || busy) return;
    busy = true;
    errorMsg = "";
    try {
      const tok = env?.my_signer?.token || "";
      const q = tok ? `?token=${encodeURIComponent(tok)}` : "";
      const res = await apiFetch(`/sign/envelopes/${encodeURIComponent(env.id)}/pdf${q}`);
      if (!res || !res.ok) throw new Error(`HTTP ${res?.status || 500}`);
      const blob = await res.blob();
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      const base = String(env.file_name || "document.pdf").replace(/\.pdf$/i, "");
      a.download = env.has_signed_pdf ? `${base}_signed.pdf` : `${base}.pdf`;
      document.body.appendChild(a);
      a.click();
      a.remove();
      setTimeout(() => URL.revokeObjectURL(url), 10000);
    } catch (err) {
      errorMsg = err?.message || String(err);
    } finally {
      busy = false;
    }
  }

  // ==================== OWNER TEAM ACTIONS ====================

  async function createGroup() {
    const nm = newGroupName.trim();
    if (!nm || busy) return;
    busy = true;
    errorMsg = "";
    infoMsg = "";
    try {
      const res = await apiFetch("/team/groups", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ name: nm }),
      });
      const d = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(d.detail || `HTTP ${res.status}`);
      newGroupName = "";
      infoMsg = $_("team_group_created", {}, "Group created.");
      await refreshAll();
    } catch (err) {
      errorMsg = err?.message || String(err);
    } finally {
      busy = false;
    }
  }

  function requestDeleteGroup(grp) {
    confirmState = {
      title: $_("team_delete_group_title", {}, "Delete Group"),
      body: $_("team_delete_group_body", {}, "Remove this group and detach its folder grants?") + ` (${grp.name})`,
      onConfirm: async () => {
        confirmState = null;
        busy = true;
        errorMsg = "";
        try {
          const res = await apiFetch(`/team/groups/${encodeURIComponent(grp.id)}`, { method: "DELETE" });
          const d = await res.json().catch(() => ({}));
          if (!res.ok) throw new Error(d.detail || `HTTP ${res.status}`);
          await refreshAll();
        } catch (err) {
          errorMsg = err?.message || String(err);
        } finally {
          busy = false;
        }
      },
    };
  }

  function toggleNewMemberGroup(gid) {
    if (newMemberGroupIds.includes(gid)) {
      newMemberGroupIds = newMemberGroupIds.filter((x) => x !== gid);
    } else {
      newMemberGroupIds = [...newMemberGroupIds, gid];
    }
  }

  async function addMember() {
    if (busy || (!newMemberName.trim() && !newMemberDid.trim() && !newMemberEmail.trim())) return;
    busy = true;
    errorMsg = "";
    infoMsg = "";
    try {
      const res = await apiFetch("/team/members", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          name: newMemberName.trim(),
          did: newMemberDid.trim(),
          email: newMemberEmail.trim(),
          role: newMemberRole,
          group_ids: newMemberGroupIds,
        }),
      });
      const d = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(d.detail || `HTTP ${res.status}`);
      newMemberName = "";
      newMemberDid = "";
      newMemberEmail = "";
      infoMsg = $_("team_member_added", {}, "Team member added!");
      await refreshAll();
    } catch (err) {
      errorMsg = err?.message || String(err);
    } finally {
      busy = false;
    }
  }

  async function toggleMemberGroup(member, gid) {
    if (busy) return;
    const current = Array.isArray(member.group_ids) ? member.group_ids : [];
    const next = current.includes(gid) ? current.filter((x) => x !== gid) : [...current, gid];
    busy = true;
    errorMsg = "";
    try {
      const res = await apiFetch(`/team/members/${encodeURIComponent(member.id)}`, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ group_ids: next }),
      });
      const d = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(d.detail || `HTTP ${res.status}`);
      await refreshAll();
    } catch (err) {
      errorMsg = err?.message || String(err);
    } finally {
      busy = false;
    }
  }

  function requestRemoveMember(member) {
    confirmState = {
      title: $_("team_remove_member_title", {}, "Remove Member"),
      body: $_("team_remove_member_body", {}, "Remove this member from your team and revoke their personal grants?") + ` (${member.name})`,
      onConfirm: async () => {
        confirmState = null;
        busy = true;
        errorMsg = "";
        try {
          const res = await apiFetch(`/team/members/${encodeURIComponent(member.id)}`, { method: "DELETE" });
          if (!res.ok) throw new Error(`HTTP ${res.status}`);
          await refreshAll();
        } catch (err) {
          errorMsg = err?.message || String(err);
        } finally {
          busy = false;
        }
      },
    };
  }

  function requestRevokeShare(sh) {
    confirmState = {
      title: $_("revoke_share", {}, "Revoke Share"),
      body: $_("team_revoke_share_body", {}, "Revoke team access to this folder?") + ` (${sh.name} · ${sh.target_label})`,
      onConfirm: async () => {
        confirmState = null;
        busy = true;
        errorMsg = "";
        try {
          const res = await apiFetch(`/team/shares/${encodeURIComponent(sh.id)}`, { method: "DELETE" });
          const d = res && res.ok ? await res.json().catch(() => ({})) : {};
          if (d?.removed?.share_id) {
            dispatch("revoke-p2p-share", { shareId: d.removed.share_id, linkId: d.removed.link_id || "" });
          }
          await refreshAll();
        } catch (err) {
          errorMsg = err?.message || String(err);
        } finally {
          busy = false;
        }
      },
    };
  }
</script>

<div class="tsc-shell {isDarkTheme ? 'dark-theme' : 'light-theme'}">
  <header class="tsc-header">
    <div class="tsc-head-left">
      <button type="button" class="tsc-back-btn" on:click={() => dispatch("close")}>
        ← {$_("back", {}, "Back")}
      </button>
      <div class="tsc-tabs" role="tablist">
        <button
          type="button"
          role="tab"
          class="tsc-tab"
          class:active={activeTab === "documents"}
          on:click={() => (activeTab = "documents")}
        >
          ✍️ {$_("sign_console_title", {}, "Documents to Sign")}
          {#if pendingForMe.length > 0}
            <span class="tsc-count-pill">{pendingForMe.length}</span>
          {/if}
        </button>
        {#if canManageTeam}
          <button
            type="button"
            role="tab"
            class="tsc-tab"
            class:active={activeTab === "team"}
            on:click={() => (activeTab = "team")}
          >
            👥 {$_("team_console_title", {}, "Team")}
            <span class="tsc-seat-pill">{teamStatus?.seats_used || 0}/{teamStatus?.max_seats || 5}</span>
          </button>
        {/if}
      </div>
    </div>
    <button type="button" class="tsc-refresh-btn" disabled={loading || busy} on:click={refreshAll}>
      ↻ {$_("refresh", {}, "Refresh")}
    </button>
  </header>

  <main class="tsc-body">
    {#if errorMsg}
      <div class="tsc-alert is-err">{errorMsg}</div>
    {/if}
    {#if infoMsg}
      <div class="tsc-alert is-ok">{infoMsg}</div>
    {/if}

    {#if loading}
      <div class="tsc-empty">
        <div class="tsc-spinner"></div>
        <p>{$_("loading", {}, "Loading...")}</p>
      </div>
    {:else if activeTab === "documents"}
      <!-- ==================== DOCUMENTS TO SIGN (ALL GROUP MEMBERS + OWNER) ==================== -->
      {#if pendingForMe.length > 0}
        <section class="tsc-section">
          <h3>✍️ {$_("sign_console_pending", {}, "Awaiting My Signature")} ({pendingForMe.length})</h3>
          <div class="tsc-grid">
            {#each pendingForMe as env (env.id)}
              <div class="tsc-card is-pending">
                <div class="tsc-card-top">
                  <strong>{env.file_name}</strong>
                  <span class="tsc-status pending">{$_("sign_status_pending", {}, "Action required")}</span>
                </div>
                <div class="tsc-meta">
                  <span>{$_("sign_from_owner", {}, "From")}: {env.owner_name}</span>
                  <span>{formatDate(env.created_at)}</span>
                </div>
                <div class="tsc-actions">
                  <button
                    type="button"
                    class="tsc-primary-btn"
                    on:click={() => dispatch("open-sign", {
                      envelopeId: env.id,
                      signerToken: env.my_signer?.token || "",
                      fileName: env.file_name,
                      nodeLinkId: env.node_link_id || "",
                    })}
                  >
                    ✍️ {$_("sign_now_btn", {}, "Sign Now")}
                  </button>
                </div>
              </div>
            {/each}
          </div>
        </section>
      {/if}

      {#if (teamStatus?.shared_with_me || []).length > 0}
        <section class="tsc-section">
          <h3>📁 {$_("team_shared_folders_with_me", {}, "Team Folders Shared With Me")}</h3>
          <div class="tsc-grid">
            {#each teamStatus.shared_with_me as sh (sh.id)}
              <div class="tsc-card">
                <div class="tsc-card-top">
                  <strong>📁 {sh.name}</strong>
                  <span class="tsc-status {sh.permission === 'write' ? 'completed' : 'sent'}">
                    {sh.permission === "write" ? $_("team_perm_edit", {}, "Edit") : $_("team_perm_read", {}, "Read")}
                  </span>
                </div>
                <div class="tsc-meta"><span>{sh.target_label}</span></div>
                {#if sh.share_url}
                  <div class="tsc-actions">
                    <button
                      type="button"
                      class="tsc-secondary-btn"
                      on:click={() => dispatch("mount-team-share", { shareUrl: sh.share_url, name: sh.name })}
                    >
                      📂 {$_("team_open_shared_folder", {}, "Add & Open Folder")}
                    </button>
                  </div>
                {/if}
              </div>
            {/each}
          </div>
        </section>
      {/if}

      <section class="tsc-section">
        <h3>📄 {$_("sign_console_all_docs", {}, "Signing Documents")} ({otherEnvelopes.length})</h3>
        {#if otherEnvelopes.length === 0 && pendingForMe.length === 0}
          <div class="tsc-empty-card">
            <p>{$_("sign_console_empty", {}, "No documents for signature yet. Right-click any PDF or Office document in Files and choose Sign...")}</p>
          </div>
        {:else}
          <div class="tsc-list">
            {#each otherEnvelopes as env (env.id)}
              <div class="tsc-card">
                <div class="tsc-card-top">
                  <div>
                    <strong>{env.file_name}</strong>
                    {#if env.beside_original_saved}
                      <span class="tsc-inline-tag">📁 {$_("sign_saved_beside", {}, "Saved beside original")}</span>
                    {/if}
                  </div>
                  <span class="tsc-status {env.status}">{env.status}</span>
                </div>
                <div class="tsc-meta">
                  <span>{env.owner_name} · {formatDate(env.updated_at || env.created_at)}</span>
                  {#if env.signed_sha256}
                    <span class="tsc-mono">SHA-256: {env.signed_sha256.slice(0, 16)}…</span>
                  {/if}
                </div>
                <div class="tsc-signers-wrap">
                  {#each (env.signers || []) as s (s.id)}
                    <div class="tsc-signer-chip" class:is-done={s.status === "signed"}>
                      <span>{s.status === "signed" ? "✅" : "⏳"} {s.name}</span>
                      {#if s.status !== "signed" && s.sign_url}
                        <button type="button" class="tsc-mini-copy" on:click={() => copyText(s.sign_url, `${env.id}_${s.id}`)}>
                          {copiedId === `${env.id}_${s.id}` ? "✓" : $_("copy", {}, "Copy")}
                        </button>
                      {/if}
                    </div>
                  {/each}
                </div>
                <div class="tsc-actions">
                  <button type="button" class="tsc-secondary-btn" disabled={busy} on:click={() => downloadEnvelopePdf(env)}>
                    ⬇ {env.has_signed_pdf ? $_("ds_download_signed", {}, "Download Signed PDF") : $_("download", {}, "Download")}
                  </button>
                </div>
              </div>
            {/each}
          </div>
        {/if}
      </section>
    {:else if activeTab === "team" && canManageTeam}
      <!-- ==================== TEAM CONSOLE (OWNER ONLY) ==================== -->
      <section class="tsc-section">
        <h3>🗂️ {$_("team_groups_heading", {}, "Groups")} ({(teamStatus?.groups || []).length})</h3>
        <div class="tsc-group-chips">
          {#each (teamStatus?.groups || []) as grp (grp.id)}
            <div class="tsc-group-pill">
              <span>👥 {grp.name}</span>
              {#if (teamStatus?.groups || []).length > 1}
                <button type="button" class="tsc-x-btn" on:click={() => requestDeleteGroup(grp)}>✕</button>
              {/if}
            </div>
          {/each}
        </div>
        <div class="tsc-inline-form">
          <input type="text" bind:value={newGroupName} placeholder={$_("team_new_group_ph", {}, "New group name (e.g. Accounting)...")} />
          <button type="button" class="tsc-primary-btn" disabled={busy || !newGroupName.trim()} on:click={createGroup}>
            + {$_("team_new_group_btn", {}, "Group")}
          </button>
        </div>
      </section>

      <section class="tsc-section">
        <h3>👥 {$_("team_members_heading", {}, "Team Members")} ({teamStatus?.seats_used || 0}/{teamStatus?.max_seats || 5})</h3>
        <div class="tsc-list">
          {#each (teamStatus?.members || []) as mem (mem.id)}
            <div class="tsc-card">
              <div class="tsc-card-top">
                <div>
                  <strong>👤 {mem.name}</strong>
                  <span class="tsc-inline-tag">{mem.role}</span>
                </div>
                <button type="button" class="tsc-danger-btn" disabled={busy} on:click={() => requestRemoveMember(mem)}>
                  {$_("remove", {}, "Remove")}
                </button>
              </div>
              {#if mem.did || mem.email}
                <div class="tsc-meta">
                  {#if mem.did}<span class="tsc-mono">DID: {mem.did.slice(0, 32)}…</span>{/if}
                  {#if mem.email}<span>{mem.email}</span>{/if}
                </div>
              {/if}
              <div class="tsc-group-assign">
                <span class="tsc-small-label">{$_("team_member_groups_label", {}, "Groups")}:</span>
                {#each (teamStatus?.groups || []) as grp (grp.id)}
                  {@const inGrp = (mem.group_ids || []).includes(grp.id)}
                  <button
                    type="button"
                    class="tsc-toggle-chip"
                    class:active={inGrp}
                    disabled={busy}
                    on:click={() => toggleMemberGroup(mem, grp.id)}
                  >
                    {inGrp ? "✓" : "+"} {grp.name}
                  </button>
                {/each}
              </div>
            </div>
          {/each}
        </div>

        <div class="tsc-add-box">
          <h4>+ {$_("team_add_member_heading", {}, "Add Registered User")}</h4>
          <div class="tsc-form-grid">
            <input type="text" bind:value={newMemberName} placeholder={$_("team_add_name_ph", {}, "Member name...")} />
            <input type="text" bind:value={newMemberDid} placeholder={$_("team_add_did_ph", {}, "Member DID (for Bell alerts)")} />
            <input type="text" bind:value={newMemberEmail} placeholder={$_("ds_add_signer_email", {}, "Email (optional)")} />
            <select bind:value={newMemberRole}>
              <option value="editor">{$_("team_perm_edit", {}, "Edit")}</option>
              <option value="viewer">{$_("team_perm_read", {}, "Read")}</option>
              <option value="admin">Admin</option>
            </select>
          </div>
          {#if (teamStatus?.groups || []).length > 0}
            <div class="tsc-group-assign">
              <span class="tsc-small-label">{$_("team_assign_groups_label", {}, "Assign to groups")}:</span>
              {#each teamStatus.groups as grp (grp.id)}
                {@const sel = newMemberGroupIds.includes(grp.id)}
                <button type="button" class="tsc-toggle-chip" class:active={sel} on:click={() => toggleNewMemberGroup(grp.id)}>
                  {sel ? "✓" : "+"} {grp.name}
                </button>
              {/each}
            </div>
          {/if}
          <button
            type="button"
            class="tsc-primary-btn"
            disabled={busy || (!newMemberName.trim() && !newMemberDid.trim() && !newMemberEmail.trim())}
            on:click={addMember}
          >
            + {$_("team_add_member_btn", {}, "Add")} ({teamStatus?.seats_used || 0}/{teamStatus?.max_seats || 5})
          </button>
        </div>
      </section>

      <section class="tsc-section">
        <h3>📁 {$_("team_shares_heading", {}, "Shared Folders")} ({(teamStatus?.shares || []).length})</h3>
        {#if (teamStatus?.shares || []).length === 0}
          <div class="tsc-empty-card">
            <p>{$_("team_shares_empty", {}, "No shared team folders yet. Right-click any folder in Files → Share Link... → Team & Group Access.")}</p>
          </div>
        {:else}
          <div class="tsc-list">
            {#each teamStatus.shares as sh (sh.id)}
              <div class="tsc-card">
                <div class="tsc-card-top">
                  <div>
                    <strong>📁 {sh.name}</strong>
                    <span class="tsc-inline-tag">{sh.target_type === "group" ? "👥" : "👤"} {sh.target_label}</span>
                    <span class="tsc-status {sh.permission === 'write' ? 'completed' : 'sent'}">
                      {sh.permission === "write" ? $_("team_perm_edit", {}, "Edit") : $_("team_perm_read", {}, "Read")}
                    </span>
                  </div>
                  <div class="tsc-actions">
                    {#if sh.share_url}
                      <button type="button" class="tsc-secondary-btn" on:click={() => copyText(sh.share_url, sh.id)}>
                        {copiedId === sh.id ? "✓" : $_("copy_share_url", {}, "Copy Share Link")}
                      </button>
                    {/if}
                    <button type="button" class="tsc-danger-btn" disabled={busy} on:click={() => requestRevokeShare(sh)}>
                      {$_("revoke_share", {}, "Revoke Share")}
                    </button>
                  </div>
                </div>
                <div class="tsc-meta"><span class="tsc-mono">{sh.path}</span></div>
              </div>
            {/each}
          </div>
        {/if}
      </section>
    {/if}
  </main>

  {#if confirmState}
    <!-- svelte-ignore a11y_click_events_have_key_events -->
    <!-- svelte-ignore a11y_no_static_element_interactions -->
    <div class="tsc-confirm-backdrop" on:click={() => (confirmState = null)}>
      <div class="tsc-confirm-box" on:click|stopPropagation>
        <h4>{confirmState.title}</h4>
        <p>{confirmState.body}</p>
        <div class="tsc-confirm-actions">
          <button type="button" class="tsc-secondary-btn" on:click={() => (confirmState = null)}>{$_("cancel", {}, "Cancel")}</button>
          <button type="button" class="tsc-danger-btn solid" on:click={confirmState.onConfirm}>{$_("confirm", {}, "Confirm")}</button>
        </div>
      </div>
    </div>
  {/if}
</div>

<style>
  .tsc-shell {
    width: 100%;
    height: 100%;
    display: flex;
    flex-direction: column;
    background: #12101b;
    color: #f4f1fa;
  }
  .tsc-shell.light-theme {
    background: #f8fafc;
    color: #1e1b4b;
  }
  .tsc-header {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 12px;
    padding: 12px 20px;
    border-bottom: 1px solid rgba(196, 184, 219, 0.16);
    background: rgba(255, 255, 255, 0.02);
  }
  .tsc-shell.light-theme .tsc-header {
    background: #ffffff;
    border-bottom-color: #e2e8f0;
  }
  .tsc-head-left {
    display: flex;
    align-items: center;
    gap: 12px;
    flex-wrap: wrap;
  }
  .tsc-back-btn, .tsc-refresh-btn {
    padding: 7px 12px;
    border-radius: 9px;
    border: 1px solid rgba(196, 184, 219, 0.24);
    background: rgba(255, 255, 255, 0.05);
    color: inherit;
    font-size: 13px;
    font-weight: 600;
    cursor: pointer;
  }
  .tsc-shell.light-theme .tsc-back-btn,
  .tsc-shell.light-theme .tsc-refresh-btn {
    background: #f1f5f9;
    border-color: #cbd5e1;
  }
  .tsc-tabs {
    display: inline-flex;
    gap: 6px;
  }
  .tsc-tab {
    display: inline-flex;
    align-items: center;
    gap: 7px;
    padding: 7px 14px;
    border-radius: 10px;
    border: 1px solid rgba(196, 184, 219, 0.2);
    background: transparent;
    color: inherit;
    font-size: 13.5px;
    font-weight: 700;
    cursor: pointer;
  }
  .tsc-tab.active {
    background: rgba(124, 58, 237, 0.24);
    border-color: rgba(168, 85, 247, 0.65);
  }
  .tsc-shell.light-theme .tsc-tab.active {
    background: #ede9fe;
    border-color: #8b5cf6;
    color: #4c1d95;
  }
  .tsc-count-pill {
    padding: 1px 7px;
    border-radius: 999px;
    font-size: 11px;
    background: #ef4444;
    color: #ffffff;
  }
  .tsc-seat-pill {
    padding: 1px 7px;
    border-radius: 999px;
    font-size: 11px;
    background: rgba(168, 85, 247, 0.28);
  }
  .tsc-body {
    flex: 1;
    overflow-y: auto;
    padding: 20px;
    max-width: 1040px;
    width: 100%;
    margin: 0 auto;
    box-sizing: border-box;
    display: flex;
    flex-direction: column;
    gap: 22px;
  }
  .tsc-section h3 {
    margin: 0 0 12px;
    font-size: 15px;
    font-weight: 700;
  }
  .tsc-grid {
    display: grid;
    grid-template-columns: repeat(auto-fill, minmax(290px, 1fr));
    gap: 12px;
  }
  .tsc-list {
    display: flex;
    flex-direction: column;
    gap: 10px;
  }
  .tsc-card, .tsc-add-box, .tsc-empty-card {
    padding: 14px 16px;
    border-radius: 14px;
    background: rgba(255, 255, 255, 0.04);
    border: 1px solid rgba(196, 184, 219, 0.16);
    display: flex;
    flex-direction: column;
    gap: 9px;
  }
  .tsc-shell.light-theme .tsc-card,
  .tsc-shell.light-theme .tsc-add-box,
  .tsc-shell.light-theme .tsc-empty-card {
    background: #ffffff;
    border-color: #e2e8f0;
  }
  .tsc-card.is-pending {
    border-color: rgba(168, 85, 247, 0.65);
    background: rgba(124, 58, 237, 0.1);
  }
  .tsc-shell.light-theme .tsc-card.is-pending {
    background: #f5f3ff;
    border-color: #a78bfa;
  }
  .tsc-card-top {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 10px;
    flex-wrap: wrap;
  }
  .tsc-meta {
    display: flex;
    flex-wrap: wrap;
    gap: 12px;
    font-size: 12px;
    opacity: 0.78;
  }
  .tsc-mono { font-family: monospace; font-size: 11.5px; }
  .tsc-status {
    padding: 2px 9px;
    border-radius: 999px;
    font-size: 11px;
    font-weight: 700;
    text-transform: uppercase;
    background: rgba(148, 163, 184, 0.22);
  }
  .tsc-status.completed { background: rgba(16, 185, 129, 0.22); color: #6ee7b7; }
  .tsc-status.pending { background: rgba(245, 158, 11, 0.25); color: #fcd34d; }
  .tsc-shell.light-theme .tsc-status.completed { background: #d1fae5; color: #065f46; }
  .tsc-shell.light-theme .tsc-status.pending { background: #fef3c7; color: #92400e; }
  .tsc-inline-tag {
    margin-left: 8px;
    padding: 2px 8px;
    border-radius: 999px;
    font-size: 11px;
    background: rgba(168, 85, 247, 0.2);
  }
  .tsc-signers-wrap, .tsc-group-chips, .tsc-group-assign, .tsc-actions {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 8px;
  }
  .tsc-signer-chip, .tsc-group-pill {
    display: inline-flex;
    align-items: center;
    gap: 6px;
    padding: 4px 10px;
    border-radius: 999px;
    font-size: 12px;
    background: rgba(255, 255, 255, 0.06);
    border: 1px solid rgba(196, 184, 219, 0.2);
  }
  .tsc-shell.light-theme .tsc-signer-chip,
  .tsc-shell.light-theme .tsc-group-pill {
    background: #f1f5f9;
    border-color: #cbd5e1;
  }
  .tsc-signer-chip.is-done { border-color: rgba(16, 185, 129, 0.5); }
  .tsc-mini-copy, .tsc-x-btn {
    border: none;
    background: rgba(124, 58, 237, 0.28);
    color: inherit;
    border-radius: 6px;
    padding: 2px 7px;
    font-size: 11px;
    cursor: pointer;
  }
  .tsc-small-label { font-size: 12px; opacity: 0.78; }
  .tsc-toggle-chip {
    padding: 4px 10px;
    border-radius: 999px;
    font-size: 12px;
    border: 1px solid rgba(196, 184, 219, 0.25);
    background: transparent;
    color: inherit;
    cursor: pointer;
  }
  .tsc-toggle-chip.active {
    background: rgba(124, 58, 237, 0.28);
    border-color: #a855f7;
    font-weight: 700;
  }
  .tsc-shell.light-theme .tsc-toggle-chip.active {
    background: #ede9fe;
    border-color: #7c3aed;
    color: #4c1d95;
  }
  .tsc-inline-form {
    display: flex;
    gap: 8px;
    margin-top: 10px;
    max-width: 460px;
  }
  .tsc-form-grid {
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(180px, 1fr));
    gap: 8px;
  }
  .tsc-inline-form input, .tsc-form-grid input, .tsc-form-grid select {
    padding: 8px 11px;
    border-radius: 9px;
    border: 1px solid rgba(196, 184, 219, 0.25);
    background: rgba(255, 255, 255, 0.06);
    color: inherit;
    font-size: 13px;
    flex: 1;
  }
  .tsc-form-grid select {
    appearance: none;
    -webkit-appearance: none;
    -moz-appearance: none;
    padding-right: 30px;
    background-repeat: no-repeat;
    background-position: right 10px center;
    background-size: 13px 13px;
    background-image: url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='13' height='13' viewBox='0 0 24 24' fill='none' stroke='%238B80A3' stroke-width='2.5' stroke-linecap='round' stroke-linejoin='round'%3E%3Cpolyline points='6 9 12 15 18 9'%3E%3C/polyline%3E%3C/svg%3E");
    cursor: pointer;
  }
  .tsc-form-grid select option {
    background-color: #1F2430;
    color: #ffffff;
  }
  .tsc-shell.light-theme .tsc-inline-form input,
  .tsc-shell.light-theme .tsc-form-grid input,
  .tsc-shell.light-theme .tsc-form-grid select {
    background-color: #ffffff;
    border-color: #cbd5e1;
    color: #151821;
  }
  .tsc-shell.light-theme .tsc-form-grid select option {
    background-color: #ffffff;
    color: #151821;
  }
  .tsc-add-box h4 { margin: 0 0 4px; font-size: 13.5px; }
  .tsc-primary-btn {
    padding: 8px 14px;
    border-radius: 9px;
    border: none;
    background: linear-gradient(135deg, #7c3aed, #a855f7);
    color: #ffffff;
    font-size: 13px;
    font-weight: 700;
    cursor: pointer;
    align-self: flex-start;
  }
  .tsc-primary-btn:disabled { opacity: 0.45; cursor: not-allowed; }
  .tsc-secondary-btn {
    padding: 7px 12px;
    border-radius: 9px;
    border: 1px solid rgba(196, 184, 219, 0.26);
    background: rgba(255, 255, 255, 0.06);
    color: inherit;
    font-size: 12.5px;
    font-weight: 600;
    cursor: pointer;
  }
  .tsc-danger-btn {
    padding: 6px 11px;
    border-radius: 9px;
    border: 1px solid rgba(239, 68, 68, 0.45);
    background: rgba(239, 68, 68, 0.14);
    color: #fca5a5;
    font-size: 12px;
    font-weight: 600;
    cursor: pointer;
  }
  .tsc-shell.light-theme .tsc-danger-btn { color: #b91c1c; background: #fee2e2; }
  .tsc-danger-btn.solid { background: #dc2626; color: #ffffff; border-color: #dc2626; }
  .tsc-alert {
    padding: 10px 14px;
    border-radius: 10px;
    font-size: 13px;
  }
  .tsc-alert.is-err { background: rgba(239, 68, 68, 0.16); border: 1px solid rgba(239, 68, 68, 0.4); color: #fca5a5; }
  .tsc-alert.is-ok { background: rgba(16, 185, 129, 0.16); border: 1px solid rgba(16, 185, 129, 0.4); color: #a7f3d0; }
  .tsc-shell.light-theme .tsc-alert.is-err { color: #991b1b; }
  .tsc-shell.light-theme .tsc-alert.is-ok { color: #065f46; }
  .tsc-empty {
    display: flex;
    flex-direction: column;
    align-items: center;
    padding: 48px 16px;
    gap: 10px;
    opacity: 0.8;
  }
  .tsc-spinner {
    width: 32px;
    height: 32px;
    border: 3px solid rgba(168, 85, 247, 0.25);
    border-top-color: #a855f7;
    border-radius: 50%;
    animation: tscSpin 0.8s linear infinite;
  }
  @keyframes tscSpin { to { transform: rotate(360deg); } }
  .tsc-confirm-backdrop {
    position: fixed;
    inset: 0;
    z-index: 100080;
    background: rgba(9, 8, 16, 0.7);
    backdrop-filter: blur(5px);
    display: flex;
    align-items: center;
    justify-content: center;
    padding: 16px;
  }
  .tsc-confirm-box {
    width: min(400px, 92vw);
    padding: 20px;
    border-radius: 16px;
    background: #1a1628;
    border: 1px solid rgba(196, 184, 219, 0.25);
  }
  .tsc-shell.light-theme .tsc-confirm-box {
    background: #ffffff;
    border-color: #cbd5e1;
  }
  .tsc-confirm-box h4 { margin: 0 0 8px; font-size: 15px; }
  .tsc-confirm-box p { margin: 0 0 16px; font-size: 13px; opacity: 0.84; }
  .tsc-confirm-actions { display: flex; justify-content: flex-end; gap: 8px; }
</style>
