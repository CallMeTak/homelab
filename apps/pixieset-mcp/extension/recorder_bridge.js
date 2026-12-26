(() => {
  if (window.__pixiesetMcpBridgeInstalled) return;
  window.__pixiesetMcpBridgeInstalled = true;

  window.addEventListener("message", (event) => {
    if (event.source !== window) return;
    const msg = event.data;
    if (!msg || msg.source !== "pixieset-mcp-recorder" || !msg.event) return;
    try {
      chrome.runtime.sendMessage({ type: "API_EVENT", event: msg.event });
    } catch {
      // Extension context may have reloaded.
    }
  });
})();
