import { writable } from "svelte/store";

export const DISCORD_INVITE_URL = "https://discord.gg/qAQpfmrBPW";

export const supportModalOpen = writable(false);
export const supportModalInitialCategory = writable("question");
export const supportModalInitialTab = writable("chat"); // 'chat' | 'tickets'

export function openSupportModal(category = "question", tab = "chat") {
  supportModalInitialCategory.set(category || "question");
  supportModalInitialTab.set(tab || "chat");
  supportModalOpen.set(true);
}

export function closeSupportModal() {
  supportModalOpen.set(false);
}
