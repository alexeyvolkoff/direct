import { writable } from 'svelte/store';
import { Capacitor, registerPlugin } from '@capacitor/core';

/**
 * Self-contained version store used for App Store iOS builds (VITE_DISABLE_OTA=1).
 * Contains zero remote code/bundle update logic or third-party updater dependencies
 * to ensure strict compliance with App Store Review Guideline 2.5.2.
 */

const NativeStorage = registerPlugin('NativeStorage');
const DEFAULT_VERSION =
  (typeof import.meta !== 'undefined' && import.meta.env && import.meta.env.VITE_APP_VERSION) || '3.1.5';

export const appVersion = writable(DEFAULT_VERSION);
export const otaState = writable({
  version: DEFAULT_VERSION,
  currentVersion: DEFAULT_VERSION,
  serverVersion: '',
  updateAvailable: false,
  isUpdating: false,
  isNative: typeof window !== 'undefined' && Capacitor.isNativePlatform(),
  otaSupported: false,
  statusText: '',
  dismissed: true,
  downloadPercent: 0,
  error: null,
});

if (typeof window !== 'undefined' && Capacitor.isNativePlatform()) {
  try {
    if (NativeStorage && typeof NativeStorage.getAppVersion === 'function') {
      NativeStorage.getAppVersion()
        .then((res) => {
          const ver = res?.version;
          if (ver && ver !== '1.0' && !ver.startsWith('1.0.')) {
            appVersion.set(ver);
            otaState.update((s) => ({ ...s, version: ver, currentVersion: ver }));
            window.__omdAppVersion = ver;
          }
        })
        .catch(() => {});
    }
  } catch (_) {}
}

export function isNewerVersion() {
  return false;
}

export async function checkForOtaUpdate() {
  return null;
}

export async function performOtaUpdate() {
  return false;
}

export function dismissOtaNotification() {
  otaState.update((s) => ({ ...s, dismissed: true }));
}

export async function applyOtaUpdateNow() {
  return false;
}
