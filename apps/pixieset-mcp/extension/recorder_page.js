(() => {
  if (window.__pixiesetMcpRecorderInstalled) return;
  window.__pixiesetMcpRecorderInstalled = true;

  const MAX_TEXT_CHARS = 16000;
  const REDACT_KEYS = new Set(["password", "token", "_token", "secret", "csrf", "cookie"]);

  function surfaceForHost(hostname) {
    if (hostname === "studio.pixieset.com") return "studio";
    if (hostname === "galleries.pixieset.com") return "gallery";
    return null;
  }

  function sanitizeValue(val, depth = 0) {
    if (depth > 8) return "<max_depth>";
    if (Array.isArray(val)) {
      return val.slice(0, 25).map((item) => sanitizeValue(item, depth + 1));
    }
    if (val && typeof val === "object") {
      const out = {};
      for (const [k, v] of Object.entries(val)) {
        if (REDACT_KEYS.has(k.toLowerCase())) {
          out[k] = "<redacted>";
        } else {
          out[k] = sanitizeValue(v, depth + 1);
        }
      }
      return out;
    }
    if (typeof val === "string" && val.length > 500) {
      return val.slice(0, 500) + "...<truncated>";
    }
    return val;
  }

  function parseBody(raw) {
    if (raw == null || raw === "") return null;
    if (typeof raw === "string") {
      const trimmed = raw.trim();
      if (!trimmed) return null;
      if (trimmed.startsWith("{") || trimmed.startsWith("[")) {
        try {
          return sanitizeValue(JSON.parse(trimmed));
        } catch {
          return trimmed.slice(0, 500);
        }
      }
      // URL-encoded form body
      if (trimmed.includes("=") && !trimmed.includes("<html")) {
        try {
          const params = new URLSearchParams(trimmed);
          const obj = {};
          for (const [k, v] of params.entries()) {
            obj[k] = REDACT_KEYS.has(k.toLowerCase()) ? "<redacted>" : v;
          }
          return obj;
        } catch {
          return trimmed.slice(0, 500);
        }
      }
      return trimmed.slice(0, 500);
    }
    if (raw instanceof FormData) {
      const obj = {};
      for (const [k, v] of raw.entries()) {
        obj[k] = v instanceof File ? `<file:${v.name}:${v.type}:${v.size}>` : (REDACT_KEYS.has(k.toLowerCase()) ? "<redacted>" : String(v));
      }
      return obj;
    }
    if (raw instanceof URLSearchParams) {
      const obj = {};
      for (const [k, v] of raw.entries()) {
        obj[k] = REDACT_KEYS.has(k.toLowerCase()) ? "<redacted>" : v;
      }
      return obj;
    }
    return `<${Object.prototype.toString.call(raw)}>`;
  }

  function shouldRecord(urlStr) {
    try {
      const parsed = new URL(urlStr, window.location.origin);
      const surface = surfaceForHost(parsed.hostname.toLowerCase());
      if (!surface) return null;
      if (!parsed.pathname.startsWith("/api/")) return null;
      const query = {};
      for (const [k, v] of parsed.searchParams.entries()) {
        query[k] = v;
      }
      return {
        surface,
        path: parsed.pathname,
        query: Object.keys(query).length ? query : null,
      };
    } catch {
      return null;
    }
  }

  function emit(event) {
    window.postMessage({ source: "pixieset-mcp-recorder", event }, "*");
  }

  // Wrap window.fetch
  const origFetch = window.fetch.bind(window);
  window.fetch = async function wrappedFetch(input, init) {
    const urlStr = typeof input === "string" ? input : (input && input.url) || "";
    const meta = shouldRecord(urlStr);
    if (!meta) {
      return origFetch(input, init);
    }

    const method = ((init && init.method) || (input && input.method) || "GET").toUpperCase();
    const requestBody = parseBody(init ? init.body : null);
    const response = await origFetch(input, init);

    try {
      const cloned = response.clone();
      const ct = (cloned.headers.get("content-type") || "").toLowerCase();
      let responseBody = null;
      if (ct.includes("json")) {
        const text = await cloned.text();
        responseBody = parseBody(text.slice(0, MAX_TEXT_CHARS));
      }
      emit({
        timestamp: new Date().toISOString(),
        surface: meta.surface,
        method,
        path: meta.path,
        query: meta.query,
        request_body: requestBody,
        status: response.status,
        response_body: responseBody,
      });
    } catch {
      // Never break page fetch on recorder error.
    }
    return response;
  };

  // Wrap XMLHttpRequest
  const origOpen = XMLHttpRequest.prototype.open;
  const origSend = XMLHttpRequest.prototype.send;

  XMLHttpRequest.prototype.open = function wrappedOpen(method, url, ...rest) {
    this.__pixiesetMcpMeta = {
      method: String(method || "GET").toUpperCase(),
      url: String(url || ""),
    };
    return origOpen.call(this, method, url, ...rest);
  };

  XMLHttpRequest.prototype.send = function wrappedSend(body) {
    const rawMeta = this.__pixiesetMcpMeta;
    const meta = rawMeta ? shouldRecord(rawMeta.url) : null;
    if (meta) {
      const requestBody = parseBody(body);
      this.addEventListener("loadend", () => {
        try {
          const ct = (this.getResponseHeader("content-type") || "").toLowerCase();
          let responseBody = null;
          if (ct.includes("json") && (!this.responseType || this.responseType === "text")) {
            responseBody = parseBody((this.responseText || "").slice(0, MAX_TEXT_CHARS));
          } else if (this.responseType === "json" && this.response != null) {
            responseBody = sanitizeValue(this.response);
          }
          emit({
            timestamp: new Date().toISOString(),
            surface: meta.surface,
            method: rawMeta.method,
            path: meta.path,
            query: meta.query,
            request_body: requestBody,
            status: this.status,
            response_body: responseBody,
          });
        } catch {
          // Never break page XHR.
        }
      });
    }
    return origSend.call(this, body);
  };
})();
