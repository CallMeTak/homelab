const MAX_RECORDED_CALLS = 500;
const PIXIESET_API_HOSTS = new Set(["studio.pixieset.com", "galleries.pixieset.com"]);

function isPixiesetTab(url) {
  try {
    const parsed = new URL(url || "");
    return PIXIESET_API_HOSTS.has(parsed.hostname.toLowerCase());
  } catch {
    return false;
  }
}

async function updateBadge() {
  const { recording = false, recordedCalls = [] } = await chrome.storage.local.get([
    "recording",
    "recordedCalls",
  ]);
  if (recording) {
    await chrome.action.setBadgeBackgroundColor({ color: "#dc2626" });
    await chrome.action.setBadgeText({ text: String(recordedCalls.length || "REC") });
  } else if (recordedCalls.length > 0) {
    await chrome.action.setBadgeBackgroundColor({ color: "#2563eb" });
    await chrome.action.setBadgeText({ text: String(recordedCalls.length) });
  } else {
    await chrome.action.setBadgeText({ text: "" });
  }
}

async function injectRecorderIntoTab(tabId) {
  try {
    await chrome.scripting.executeScript({
      target: { tabId },
      files: ["recorder_bridge.js"],
      world: "ISOLATED",
    });
    await chrome.scripting.executeScript({
      target: { tabId },
      files: ["recorder_page.js"],
      world: "MAIN",
    });
  } catch {
    // Tab may have closed or navigated away.
  }
}

async function injectIntoAllPixiesetTabs() {
  const tabs = await chrome.tabs.query({
    url: ["https://studio.pixieset.com/*", "https://galleries.pixieset.com/*"],
  });
  await Promise.all(tabs.map((t) => (t.id ? injectRecorderIntoTab(t.id) : Promise.resolve())));
}

chrome.tabs.onUpdated.addListener(async (tabId, changeInfo, tab) => {
  if (changeInfo.status !== "loading" && changeInfo.status !== "complete") return;
  if (!isPixiesetTab(tab.url)) return;
  const { recording = false } = await chrome.storage.local.get("recording");
  if (recording) {
    await injectRecorderIntoTab(tabId);
  }
});

chrome.runtime.onMessage.addListener((message, _sender, sendResponse) => {
  if (!message || typeof message !== "object") return false;

  if (message.type === "START_RECORDING") {
    (async () => {
      await chrome.storage.local.set({ recording: true });
      await injectIntoAllPixiesetTabs();
      await updateBadge();
      sendResponse({ ok: true });
    })();
    return true;
  }

  if (message.type === "STOP_RECORDING") {
    (async () => {
      await chrome.storage.local.set({ recording: false });
      await updateBadge();
      sendResponse({ ok: true });
    })();
    return true;
  }

  if (message.type === "CLEAR_RECORDING") {
    (async () => {
      await chrome.storage.local.set({ recordedCalls: [] });
      await updateBadge();
      sendResponse({ ok: true });
    })();
    return true;
  }

  if (message.type === "API_EVENT" && message.event) {
    (async () => {
      const { recording = false, recordedCalls = [] } = await chrome.storage.local.get([
        "recording",
        "recordedCalls",
      ]);
      if (!recording) {
        sendResponse({ ok: false });
        return;
      }
      const next = [...recordedCalls, message.event].slice(-MAX_RECORDED_CALLS);
      await chrome.storage.local.set({ recordedCalls: next });
      await updateBadge();
      sendResponse({ ok: true, count: next.length });
    })();
    return true;
  }

  return false;
});

chrome.runtime.onInstalled.addListener(() => {
  updateBadge();
});
chrome.runtime.onStartup.addListener(() => {
  updateBadge();
});
