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

function formatCookies(cookies) {
  const map = new Map();
  for (const c of cookies) {
    if (c && c.name) {
      map.set(c.name, c.value || "");
    }
  }
  return Array.from(map.entries())
    .map(([k, v]) => `${k}=${v}`)
    .join("; ");
}

function matchesHost(cookieDomain, targetHost) {
  const d = (cookieDomain || "").toLowerCase().replace(/^\./, "");
  const h = targetHost.toLowerCase();
  return h === d || h.endsWith(`.${d}`);
}

async function collectPixiesetCookies() {
  const stores = await chrome.cookies.getAllCookieStores();
  const storeIds = stores.length ? stores.map((s) => s.id) : [undefined];

  const studioList = [];
  const galleryList = [];
  const allFound = [];

  for (const storeId of storeIds) {
    const baseQuery = storeId ? { storeId } : {};
    const [byStudioUrl, byGalleryUrl, byDomain] = await Promise.all([
      chrome.cookies.getAll({ ...baseQuery, url: "https://studio.pixieset.com/" }),
      chrome.cookies.getAll({ ...baseQuery, url: "https://galleries.pixieset.com/" }),
      chrome.cookies.getAll({ ...baseQuery, domain: "pixieset.com" }),
    ]);

    studioList.push(...byStudioUrl);
    galleryList.push(...byGalleryUrl);
    allFound.push(...byStudioUrl, ...byGalleryUrl, ...byDomain);

    for (const c of byDomain) {
      if (matchesHost(c.domain, "studio.pixieset.com")) {
        studioList.push(c);
      }
      if (matchesHost(c.domain, "galleries.pixieset.com")) {
        galleryList.push(c);
      }
    }
  }

  return {
    studio_cookie: formatCookies(studioList),
    gallery_cookie: formatCookies(galleryList),
    studioCount: studioList.length,
    galleryCount: galleryList.length,
    totalFound: allFound.length,
    storeCount: storeIds.length,
  };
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

    setStatus("Reading Studio and Gallery cookies...");
    const {
      studio_cookie,
      gallery_cookie,
      totalFound,
      storeCount,
    } = await collectPixiesetCookies();

    if (!studio_cookie && !gallery_cookie) {
      setStatus(
        `No Pixieset cookies found (checked ${storeCount} store(s), total=${totalFound}).\n` +
          "Check:\n" +
          "1. You are signed in to studio.pixieset.com in THIS browser profile.\n" +
          "2. If using Incognito/Private mode, enable 'Allow in Incognito' in extension details.\n" +
          "3. In extension details -> Site access, allow https://*.pixieset.com/*.",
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

    const studioTxt = data.studio_authenticated ? "Authenticated" : "Failed (open Studio)";
    const galleryTxt = data.gallery_authenticated ? "Authenticated" : "Failed (open Gallery)";
    const kind = data.studio_authenticated && data.gallery_authenticated ? "ok" : (data.ok ? "" : "err");
    setStatus(`Synced to encrypted store.\nStudio: ${studioTxt}\nGallery: ${galleryTxt}`, kind);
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
