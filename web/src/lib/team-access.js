import { writable } from "svelte/store";

// Populated strictly when the connected node mounts the closed team_pro plugin (/team/status -> enabled: true).
// On pure open-source self-hosted nodes, `enabled` stays false and all Team/Pro UI remains hidden.
export const teamAccessStore = writable({
  enabled: false,
  active: false,
  isOwner: false,
  showSignConsole: false,
  showTeamConsole: false,
  pendingSignCount: 0,
  totalSignCount: 0,
  seatsUsed: 0,
  maxSeats: 5,
});

export function resetTeamAccess() {
  teamAccessStore.set({
    enabled: false,
    active: false,
    isOwner: false,
    showSignConsole: false,
    showTeamConsole: false,
    pendingSignCount: 0,
    totalSignCount: 0,
    seatsUsed: 0,
    maxSeats: 5,
  });
}

export function applyTeamStatusSnapshot(data) {
  if (!data || !data.enabled) {
    resetTeamAccess();
    return;
  }
  const isOwner = Boolean(data.is_owner);
  const active = Boolean(data.active);
  const isMember = Boolean(data.is_team_member);
  teamAccessStore.set({
    enabled: true,
    active,
    isOwner,
    showTeamConsole: isOwner || active,
    showSignConsole: isOwner || active || isMember,
    pendingSignCount: Number(data.envelopes_pending_count || 0),
    totalSignCount: Number(data.envelopes_total_count || 0),
    seatsUsed: Number(data.seats_used || 0),
    maxSeats: Number(data.max_seats || 5),
  });
}
