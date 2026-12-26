const DEFAULT_SERVER_URL = "https://pixieset-mcp.callmetak.com";

const serverUrlInput = document.getElementById("serverUrl");
const passphraseInput = document.getElementById("passphrase");
const btnSync = document.getElementById("btnSync");
const btnVerify = document.getElementById("btnVerify");
const statusEl = document.getElementById("status");

function setStatus(text, kind = "") {
  statusEl.textContent = text;
  statusEl.className = kind ? `status ${kind}` : "status";
}

function matchesHost(cookieDomain, targetHost) {
  const d = (cookieDomain || "").toLowerCase().replace(/^\./, "");
  const h = targetHost.toLowerCase();
  return h === d || h.endsWith(`.${d}`);
}

function sortMostSpecificFirst(cookies) {
  return [...cookies].sort((a, b) => {
    const aHostOnly = a.hostOnly ? 1 : 0;
    const bHostOnly = b.hostOnly ? 1 : 0;
    if (aHostOnly !== bHostOnly) return bHostOnly - aHostOnly;
    const aDomLen = (a.domain || "").length;
    const bDomLen = (b.domain || "").length;
    if (aDomLen !== bDomLen) return bDomLen - aDomLen;
    return (b.path || "").length - (a.path || "").length;
  });
}

function formatCookies(cookies) {
  const map = new Map();
  const labels = [];
  for (const c of sortMostSpecificFirst(cookies)) {
    if (c && c.name && !map.has(c.name)) {
      map.set(c.name, c.value || "");
      labels.push(`${c.name}@${c.domain}`);
    }
  }
  return {
    header: Array.from(map.entries())
      .map(([k, v]) => `${k}=${v}`)
      .join("; "),
    labels,
  };
}

async function getAllVisibleCookies() {
  const stores = await chrome.cookies.getAllCookieStores();
  const storeIds = stores.length ? stores.map((s) => s.id) : [undefined];
  const all = [];
  for (const storeId of storeIds) {
    const base = storeId ? { storeId } : {};
    const unpartitioned = await chrome.cookies.getAll(base);
    all.push(...unpartitioned);
    try {
      const partitioned = await chrome.cookies.getAll({ ...base, partitionKey: {} });
      all.push(...partitioned);
    } catch {
      // Older Chromium without partitionKey support
    }
  }
  return all.filter((c) => (c.domain || "").toLowerCase().includes("pixieset.com"));
}

async function probeLocalEndpoint(url) {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), 5000);
  try {
    const res = await fetch(url, {
      credentials: "include",
      redirect: "manual",
      headers: {
        Accept: "application/json",
        "X-Requested-With": "XMLHttpRequest",
      },
      signal: controller.signal,
    });
    if (res.type === "opaqueredirect") return "302 (login redirect)";
    const ct = (res.headers.get("content-type") || "").split(";")[0];
    return `HTTP ${res.status} (${ct || "no-ct"})`;
  } catch (err) {
    return `err (${err && err.name ? err.name : "failed"})`;
  } finally {
    clearTimeout(timer);
  }
}

async function fetchMetaCsrf(url) {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), 4000);
  try {
    const res = await fetch(url, {
      credentials: "include",
      signal: controller.signal,
    });
    if (!res.ok) return "";
    const html = await res.text();
    const match =
      html.match(/<meta[^>]+name=["']csrf[-_]token["'][^>]+content=["']([^"']+)["']/i) ||
      html.match(/<meta[^>]+content=["']([^"']+)["'][^>]+name=["']csrf[-_]token["']/i);
    return match ? match[1].trim() : "";
  } catch {
    return "";
  } finally {
    clearTimeout(timer);
  }
}

async function saveConfig() {
  const serverUrl = (serverUrlInput.value || DEFAULT_SERVER_URL).trim().replace(/\/+$/, "");
  const passphrase = passphraseInput.value || "";
  await chrome.storage.local.set({ serverUrl, passphrase });
  return { serverUrl, passphrase };
}

async function loadConfig() {
  const stored = await chrome.storage.local.get(["serverUrl", "passphrase"]);
  serverUrlInput.value = stored.serverUrl || DEFAULT_SERVER_URL;
  passphraseInput.value = stored.passphrase || "";
}

btnSync.addEventListener("click", async () => {
  btnSync.disabled = true;
  btnVerify.disabled = true;
  try {
    const { serverUrl, passphrase } = await saveConfig();
    if (!passphrase) {
      setStatus("Enter your admin passphrase first.", "err");
      return;
    }

    setStatus("Probing Studio and Gallery in browser...");
    const [localStudioProbe, localGalleryProbe] = await Promise.all([
      probeLocalEndpoint("https://studio.pixieset.com/api/v1/notifications/all"),
      probeLocalEndpoint("https://galleries.pixieset.com/api/v1/data/bootstrap"),
    ]);

    setStatus("Reading all Pixieset cookies...");
    const allPixieset = await getAllVisibleCookies();
    const studioRes = formatCookies(
      allPixieset.filter((c) => matchesHost(c.domain, "studio.pixieset.com"))
    );
    const galleryRes = formatCookies(
      allPixieset.filter((c) => matchesHost(c.domain, "galleries.pixieset.com"))
    );

    const studio_cookie = studioRes.header;
    const gallery_cookie = galleryRes.header;
    if (!studio_cookie && !gallery_cookie) {
      setStatus(
        "No Pixieset cookies found. Open Studio and Gallery and sign in first.",
        "err"
      );
      return;
    }

    const [studio_csrf_token, gallery_csrf_token] = await Promise.all([
      studio_cookie ? fetchMetaCsrf("https://studio.pixieset.com/") : Promise.resolve(""),
      gallery_cookie ? fetchMetaCsrf("https://galleries.pixieset.com/") : Promise.resolve(""),
    ]);

    setStatus("Syncing and verifying on server...");
    const res = await fetch(`${serverUrl}/session/sync`, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "X-Session-Passphrase": passphrase,
      },
      body: JSON.stringify({
        studio_cookie,
        gallery_cookie,
        studio_csrf_token,
        gallery_csrf_token,
      }),
    });

    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      setStatus(data.message || `Server returned HTTP ${res.status}.`, "err");
      return;
    }

    const studioTxt = data.studio_authenticated ? "Authenticated" : "Failed";
    const galleryTxt = data.gallery_authenticated ? "Authenticated" : "Failed";
    const kind = data.studio_authenticated && data.gallery_authenticated ? "ok" : (data.ok ? "" : "err");
    setStatus(
      `Studio: ${studioTxt} (browser: ${localStudioProbe})\n` +
        `Studio (${studioRes.labels.length}): ${studioRes.labels.join(", ")}\n` +
        `Gallery: ${galleryTxt} (browser: ${localGalleryProbe})\n` +
        `Gallery (${galleryRes.labels.length}): ${galleryRes.labels.join(", ")}`,
      kind
    );
  } catch (err) {
    setStatus(`Sync error: ${err && err.message ? err.message : String(err)}`, "err");
  } finally {
    btnSync.disabled = false;
    btnVerify.disabled = false;
  }
});

btnVerify.addEventListener("click", async () => {
  btnSync.disabled = true;
  btnVerify.disabled = true;
  try {
    const { serverUrl, passphrase } = await saveConfig();
    if (!passphrase) {
      setStatus("Enter your admin passphrase first.", "err");
      return;
    }
    setStatus("Checking server session...");
    const res = await fetch(`${serverUrl}/session/verify`, {
      method: "POST",
      headers: { "X-Session-Passphrase": passphrase },
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      setStatus(data.message || `Server returned HTTP ${res.status}.`, "err");
      return;
    }
    const fmt = (v) => (v === true ? "Authenticated" : v === false ? "Expired / Failed" : "Not set");
    setStatus(
      `Studio: ${fmt(data.studio_authenticated)}\nGallery: ${fmt(data.gallery_authenticated)}`,
      data.ok ? "ok" : "err"
    );
  } catch (err) {
    setStatus(`Check error: ${err && err.message ? err.message : String(err)}`, "err");
  } finally {
    btnSync.disabled = false;
    btnVerify.disabled = false;
  }
});

loadConfig();
