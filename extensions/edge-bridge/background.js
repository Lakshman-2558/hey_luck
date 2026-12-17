/* Hey Luck Edge Companion Extension — Hardened Authenticated Loopback Bridge (Phase F3) */

const DEFAULT_BACKEND_URL = "http://127.0.0.1:8000";
const KEEPALIVE_ALARM = "heyluck_edge_keepalive";
const ALLOWED_COMMANDS = new Set([
  "list_tabs",
  "switch_tab",
  "open_url",
  "inspect_page",
  "click",
  "type_text",
  "select_option",
  "scroll",
  "go_back",
  "close_tab",
  "wait_for_update"
]);

let ws = null;
let reconnectTimer = null;
let connectInFlight = null;
let bootstrapInFlight = null;
let connectEpoch = 0;
let reconnectAttempts = 0;
let lastBootstrapAttemptAt = 0;
let extensionId = "edge_" + Math.random().toString(16).slice(2, 10);
let authorizedTabIds = new Set();
let controlPaused = false;
let connectionState = "disconnected";

function isLoopbackUrl(rawUrl) {
  try {
    const u = new URL(rawUrl);
    return (
      (u.protocol === "http:" || u.protocol === "https:") &&
      (u.hostname === "127.0.0.1" || u.hostname === "localhost" || u.hostname === "[::1]")
    );
  } catch {
    return false;
  }
}

function isSafeWebUrl(rawUrl) {
  try {
    const u = new URL(rawUrl);
    return u.protocol === "http:" || u.protocol === "https:";
  } catch {
    return false;
  }
}

async function getConfig() {
  const data = await chrome.storage.local.get([
    "backendUrl",
    "authToken",
    "manualToken",
    "tokenExpiresAt",
    "extensionId",
    "authorizedTabIds",
    "controlPaused"
  ]);
  if (data.extensionId) {
    extensionId = data.extensionId;
  } else {
    await chrome.storage.local.set({ extensionId });
  }
  if (Array.isArray(data.authorizedTabIds)) {
    authorizedTabIds = new Set(data.authorizedTabIds.map(String));
  }
  controlPaused = Boolean(data.controlPaused);
  const backendUrl = isLoopbackUrl(data.backendUrl) ? data.backendUrl.replace(/\/+$/, "") : DEFAULT_BACKEND_URL;
  return {
    backendUrl,
    authToken: String(data.authToken || "").trim(),
    manualToken: Boolean(data.manualToken),
    tokenExpiresAt: Number(data.tokenExpiresAt || 0),
    extensionId
  };
}

function isExpiringSignedToken(cfg) {
  if (!cfg || !cfg.authToken) return true;
  if (!cfg.authToken.startsWith("hlk.")) return false;
  if (cfg.tokenExpiresAt > 0 && Date.now() >= cfg.tokenExpiresAt - 120000) {
    return true;
  }
  return false;
}

async function bootstrapLoopbackToken(backendUrl, forceRefresh = false) {
  if (!isLoopbackUrl(backendUrl) || typeof fetch !== "function") {
    return { token: "", status: 0 };
  }
  if (!forceRefresh && Date.now() - lastBootstrapAttemptAt < 1500 && !bootstrapInFlight) {
    return { token: "", status: 0 };
  }
  if (bootstrapInFlight) {
    return bootstrapInFlight;
  }
  const run = (async () => {
    lastBootstrapAttemptAt = Date.now();
    try {
      const resp = await fetch(`${backendUrl}/api/v1/auth/desktop-bootstrap`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ device_name: "Hey Luck Edge Companion" })
      });
      if (!resp.ok) {
        return { token: "", status: resp.status };
      }
      const data = await resp.json();
      const token = String(data && data.token ? data.token : "").trim();
      if (!token) {
        return { token: "", status: 500 };
      }
      const ttlSec = Math.max(60, Number(data.expires_in || 86400));
      const tokenExpiresAt = Date.now() + ttlSec * 1000;
      await chrome.storage.local.set({
        authToken: token,
        tokenExpiresAt,
        manualToken: false
      });
      return { token, status: 200 };
    } catch {
      return { token: "", status: 0 };
    }
  })();
  bootstrapInFlight = run;
  try {
    return await run;
  } finally {
    if (bootstrapInFlight === run) {
      bootstrapInFlight = null;
    }
  }
}

async function persistAuthorizedTabs() {
  await chrome.storage.local.set({ authorizedTabIds: Array.from(authorizedTabIds) });
}

async function querySafeTabs() {
  const tabs = await chrome.tabs.query({});
  return tabs
    .filter((t) => {
      const u = String(t.url || "");
      return !u.startsWith("devtools://") && !u.startsWith("edge://devtools") && !u.startsWith("chrome-extension://");
    })
    .map((t) => ({
      tab_id: String(t.id),
      url: String(t.url || "about:blank"),
      title: String(t.title || ""),
      is_active: Boolean(t.active)
    }));
}

async function syncTabsToBackend() {
  const tabs = await querySafeTabs();
  const liveIds = new Set(tabs.map((t) => String(t.tab_id)));
  let changed = false;
  for (const tid of Array.from(authorizedTabIds)) {
    if (!liveIds.has(tid)) {
      authorizedTabIds.delete(tid);
      changed = true;
    }
  }
  if (changed) {
    await persistAuthorizedTabs();
  }

  const activeSocket = ws;
  if (activeSocket && activeSocket.readyState === WebSocket.OPEN) {
    try {
      activeSocket.send(JSON.stringify({ type: "tabs_update", extension_id: extensionId, tabs }));
      return;
    } catch {
      // Fall through to HTTP sync if the socket closed mid-send
    }
  }
  const cfg = await getConfig();
  let tokenToUse = cfg.authToken;
  if ((!tokenToUse || isExpiringSignedToken(cfg)) && !cfg.manualToken) {
    const boot = await bootstrapLoopbackToken(cfg.backendUrl, false);
    if (boot.token) tokenToUse = boot.token;
  }
  if (!tokenToUse) return;
  try {
    const resp = await fetch(`${cfg.backendUrl}/api/v1/browser/extension/tabs`, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        Authorization: `Bearer ${tokenToUse}`
      },
      body: JSON.stringify({ extension_id: cfg.extensionId, tabs })
    });
    if (resp && resp.status === 401 && (!cfg.manualToken || tokenToUse.startsWith("hlk."))) {
      await chrome.storage.local.set({ authToken: "", tokenExpiresAt: 0, manualToken: false });
      const boot = await bootstrapLoopbackToken(cfg.backendUrl, true);
      if (boot.token) {
        await fetch(`${cfg.backendUrl}/api/v1/browser/extension/tabs`, {
          method: "POST",
          headers: {
            "Content-Type": "application/json",
            Authorization: `Bearer ${boot.token}`
          },
          body: JSON.stringify({ extension_id: cfg.extensionId, tabs })
        });
        void connectWebSocket(true);
      }
    }
  } catch {
    // Ignore transient offline backend
  }
}

function detachSocket(socket) {
  if (!socket) return;
  socket.onopen = null;
  socket.onmessage = null;
  socket.onclose = null;
  socket.onerror = null;
  try {
    if (socket.readyState === WebSocket.OPEN || socket.readyState === WebSocket.CONNECTING) {
      socket.close();
    }
  } catch {
    // Ignore close errors during teardown
  }
}

async function connectWebSocket(forceReconnect = false) {
  if (forceReconnect) {
    connectEpoch += 1;
    if (reconnectTimer) {
      clearTimeout(reconnectTimer);
      reconnectTimer = null;
    }
    const prevSocket = ws;
    ws = null;
    detachSocket(prevSocket);
  } else {
    if (ws && (ws.readyState === WebSocket.OPEN || ws.readyState === WebSocket.CONNECTING)) {
      return;
    }
    if (connectInFlight) {
      return connectInFlight;
    }
  }

  const myEpoch = ++connectEpoch;
  const run = (async () => {
    const cfg = await getConfig();
    if (myEpoch !== connectEpoch) {
      return;
    }
    if (!isLoopbackUrl(cfg.backendUrl)) {
      connectionState = "unconfigured";
      return;
    }
    let activeToken = cfg.authToken;
    const needsAutoBootstrap = !activeToken || (!cfg.manualToken && isExpiringSignedToken(cfg));
    if (needsAutoBootstrap) {
      const boot = await bootstrapLoopbackToken(cfg.backendUrl, forceReconnect);
      if (myEpoch !== connectEpoch) {
        return;
      }
      if (boot.token) {
        activeToken = boot.token;
      } else if (boot.status === 403) {
        connectionState = "blocked_blackout";
        scheduleReconnect(true);
        return;
      } else if (!activeToken) {
        connectionState = "disconnected";
        scheduleReconnect(true);
        return;
      }
    }
    if (!forceReconnect && ws && (ws.readyState === WebSocket.OPEN || ws.readyState === WebSocket.CONNECTING)) {
      return;
    }

    const wsUrl = cfg.backendUrl.replace(/^http/, "ws") + "/api/v1/browser/extension/ws";
    connectionState = "connecting";
    let socket;
    try {
      socket = new WebSocket(wsUrl);
      ws = socket;
    } catch {
      ws = null;
      connectionState = "disconnected";
      scheduleReconnect();
      return;
    }

    let authAccepted = false;
    let authRejected = false;

    socket.onopen = async () => {
      if (ws !== socket || socket.readyState !== WebSocket.OPEN) {
        return;
      }
      try {
        const tabs = await querySafeTabs();
        if (ws !== socket || socket.readyState !== WebSocket.OPEN) {
          return;
        }
        // Token stays inside the first WS frame, never in the URL
        socket.send(
          JSON.stringify({
            type: "auth",
            token: activeToken,
            extension_id: cfg.extensionId,
            browser_name: "Microsoft Edge",
            browser_version: navigator.userAgent,
            tabs
          })
        );
        connectionState = "connected";
      } catch {
        if (ws === socket) {
          connectionState = "disconnected";
        }
      }
    };

    socket.onmessage = async (evt) => {
      if (ws !== socket) return;
      let msg;
      try {
        msg = JSON.parse(evt.data);
      } catch {
        return;
      }
      if (msg.type === "auth_ok") {
        authAccepted = true;
        reconnectAttempts = 0;
        connectionState = "connected";
        return;
      }
      if (msg.type === "error") {
        if (!authAccepted && /token|auth|expired/i.test(String(msg.error || ""))) {
          authRejected = true;
        }
        return;
      }
      if (msg.type === "authorize_tab" && msg.tab_id) {
        authorizedTabIds.add(String(msg.tab_id));
        await persistAuthorizedTabs();
        return;
      }
      if (msg.type === "revoke_tab" && msg.tab_id) {
        authorizedTabIds.delete(String(msg.tab_id));
        await persistAuthorizedTabs();
        return;
      }
      if (msg.type === "revoke_tabs") {
        authorizedTabIds.clear();
        await persistAuthorizedTabs();
        return;
      }
      if (msg.type === "browser_command") {
        const result = await handleCommand(msg);
        if (ws === socket && socket.readyState === WebSocket.OPEN) {
          try {
            socket.send(
              JSON.stringify({
                type: "command_result",
                request_id: msg.request_id,
                ok: result.ok,
                data: result.data || {},
                error: result.error || null
              })
            );
          } catch {
            // Socket closed before command_result could be sent
          }
        }
      }
    };

    socket.onclose = async (evt) => {
      if (ws !== socket) return;
      ws = null;
      // Clean up tab authorization grants when the session WebSocket disconnects
      authorizedTabIds.clear();
      void persistAuthorizedTabs();

      const closedAsAuthErr = Boolean(authRejected || (evt && evt.code === 1008 && !authAccepted));
      if (closedAsAuthErr && (!cfg.manualToken || activeToken.startsWith("hlk."))) {
        connectionState = "refreshing_auth";
        try {
          await chrome.storage.local.set({ authToken: "", tokenExpiresAt: 0, manualToken: false });
        } catch {}
        scheduleReconnect(reconnectAttempts > 0);
        return;
      }

      connectionState = closedAsAuthErr ? "auth_failed" : "disconnected";
      scheduleReconnect(closedAsAuthErr);
    };
    socket.onerror = () => {
      if (ws !== socket) return;
      connectionState = "disconnected";
    };
  })();

  connectInFlight = run;
  try {
    await run;
  } finally {
    if (connectInFlight === run) {
      connectInFlight = null;
    }
  }
}

function scheduleReconnect(useBackoff = true) {
  if (reconnectTimer) clearTimeout(reconnectTimer);
  const step = useBackoff ? Math.min(reconnectAttempts, 4) : 0;
  const delayMs = useBackoff ? Math.min(60000, 4000 * Math.pow(2, step)) : 1500;
  reconnectAttempts = Math.min(reconnectAttempts + 1, 10);
  reconnectTimer = setTimeout(() => {
    void connectWebSocket();
  }, delayMs);
}

// --- Universal Sanitized In-Tab DOM Engine (strictly scoped to single authorized tab) ---

function pageInspectScript(annotateRefs = true) {
  const isSensitiveKey = (txt) => /password|passwd|passcode|otp|cvv|cvc|card.?num|secret|token|ssn|api.?key/i.test(String(txt || ""));
  const isVisible = (el) => {
    if (!el || !el.isConnected) return false;
    const st = window.getComputedStyle(el);
    if (!st || st.display === "none" || st.visibility === "hidden" || st.opacity === "0") return false;
    const rect = el.getBoundingClientRect();
    return rect.width > 0 && rect.height > 0;
  };
  const getLabel = (el) => {
    const aria = el.getAttribute("aria-label");
    if (aria) return aria.trim();
    const labelledBy = el.getAttribute("aria-labelledby");
    if (labelledBy) {
      const parts = labelledBy.split(/\s+/).map((id) => {
        const refEl = document.getElementById(id);
        return refEl ? (refEl.innerText || refEl.textContent || "").trim() : "";
      }).filter(Boolean);
      if (parts.length) return parts.join(" ");
    }
    if (el.id) {
      const lbl = document.querySelector(`label[for="${CSS.escape(el.id)}"]`);
      if (lbl && lbl.innerText) return lbl.innerText.trim();
    }
    const parentLabel = el.closest("label");
    if (parentLabel && parentLabel.innerText) return parentLabel.innerText.trim();
    return (el.getAttribute("placeholder") || el.getAttribute("title") || el.innerText || el.value || "").trim();
  };
  const getContainerText = (el) => {
    const card = el.closest(
      '[data-result-item], [data-testid*="card"], [data-testid*="item"], [data-testid*="product"], [data-testid*="row"], .menu-item, .dish-card, .product-card, .restaurant-card, [role="listitem"], [role="dialog"], [role="row"], article, li, tr, section'
    );
    if (!card || card === el) return "";
    return (card.innerText || "").replace(/\s+/g, " ").trim().slice(0, 140);
  };
  const inferRole = (el) => {
    const explicit = el.getAttribute("role");
    if (explicit) return explicit;
    if (el.isContentEditable) return "textbox";
    const tag = el.tagName.toLowerCase();
    if (tag === "a") return "link";
    if (tag === "button") return "button";
    if (tag === "select") return "combobox";
    if (tag === "textarea") return "textbox";
    if (tag === "input") {
      const t = (el.getAttribute("type") || "text").toLowerCase();
      if (t === "submit" || t === "button" || t === "reset") return "button";
      if (t === "checkbox") return "checkbox";
      if (t === "radio") return "radio";
      return "textbox";
    }
    return tag;
  };

  const interactiveSelector = [
    "a[href]",
    "button",
    'input:not([type="hidden"])',
    "select",
    "textarea",
    '[contenteditable="true"]',
    '[contenteditable=""]',
    '[role="button"]',
    '[role="link"]',
    '[role="textbox"]',
    '[role="searchbox"]',
    '[role="combobox"]',
    '[aria-haspopup="listbox"]',
    '[aria-haspopup="menu"]',
    '[role="menuitem"]',
    '[role="option"]',
    '[role="tab"]',
    '[role="checkbox"]',
    '[role="radio"]',
    '[role="switch"]',
    "[data-action]",
    "[data-result-item]"
  ].join(",");

  const seen = new Set();
  const elements = [];
  let idx = 0;
  for (const el of document.querySelectorAll(interactiveSelector)) {
    if (seen.has(el) || !isVisible(el)) continue;
    seen.add(el);
    idx += 1;
    const ref = annotateRefs ? `e${idx}` : (el.getAttribute("data-hlk-ref") || `e${idx}`);
    if (annotateRefs) el.setAttribute("data-hlk-ref", ref);
    const typeAttr = (el.getAttribute("type") || "").toLowerCase();
    const rawText = (el.innerText || el.textContent || "").replace(/\s+/g, " ").trim().slice(0, 140);
    const labelStr = getLabel(el).replace(/\s+/g, " ").slice(0, 140);
    const keyMeta = `${labelStr} ${el.id || ""} ${el.getAttribute("name") || ""} ${el.getAttribute("autocomplete") || ""}`;
    const hideVal = typeAttr === "password" || isSensitiveKey(keyMeta);
    const val = hideVal ? "" : String(el.value ?? (el.isContentEditable ? rawText : "")).slice(0, 120);
    const r = el.getBoundingClientRect();
    elements.push({
      ref,
      role: inferRole(el),
      name: labelStr,
      text: rawText,
      placeholder: (el.getAttribute("placeholder") || "").slice(0, 100),
      value: val,
      href: (el.getAttribute("href") || "").slice(0, 300),
      containerText: getContainerText(el),
      disabled: Boolean(el.disabled || el.getAttribute("aria-disabled") === "true"),
      tag: el.tagName.toLowerCase(),
      elementId: (el.id || "").slice(0, 80),
      testId: (el.getAttribute("data-testid") || el.getAttribute("data-test-id") || el.getAttribute("data-qa") || "").slice(0, 80),
      rect: { x: Math.round(r.left), y: Math.round(r.top), width: Math.round(r.width), height: Math.round(r.height) },
      checked: typeof el.checked === "boolean" && (typeAttr === "checkbox" || typeAttr === "radio") ? el.checked : null
    });
    if (elements.length >= 120) break;
  }

  const searchResults = [];
  const resultContainers = document.querySelectorAll(
    '[data-result-item], [data-testid*="result"], [data-testid*="card"], [data-testid*="product"], [data-testid*="restaurant"], [data-testid*="dish"], .result-card, .restaurant-card, .product-card, .search-result, [role="listitem"], article'
  );
  let rIdx = 0;
  for (const card of resultContainers) {
    if (!isVisible(card) || card.closest("nav")) continue;
    const linkOrBtn = card.querySelector('a[href], button, [role="button"], [role="link"]') || (card.matches("a,button,[data-hlk-ref]") ? card : null);
    const ref = linkOrBtn ? (linkOrBtn.getAttribute("data-hlk-ref") || "") : (card.getAttribute("data-hlk-ref") || "");
    const heading = card.querySelector("h1, h2, h3, h4, .title, [data-title], strong, a");
    const title = ((heading && heading.innerText) || card.innerText || "").replace(/\s+/g, " ").trim().slice(0, 140);
    if (!title) continue;
    rIdx += 1;
    const subtitleEl = card.querySelector(".subtitle, .meta, .cuisine, .description, p");
    const priceEl = card.querySelector(".price, [data-price]");
    const ratingEl = card.querySelector(".rating, [data-rating]");
    const anchor = card.querySelector("a[href]") || (card.matches("a[href]") ? card : null);
    searchResults.push({
      index: rIdx,
      title,
      subtitle: subtitleEl ? subtitleEl.innerText.replace(/\s+/g, " ").trim().slice(0, 180) : "",
      url: anchor ? (anchor.href || "") : "",
      element_ref: ref,
      price: priceEl ? priceEl.innerText.trim().slice(0, 40) : "",
      rating: ratingEl ? ratingEl.innerText.trim().slice(0, 30) : ""
    });
    if (searchResults.length >= 15) break;
  }

  const cartSummary = {};
  const cartEl = document.querySelector('[data-cart], #cart, .cart, [aria-label*="cart" i], [data-testid*="cart" i]');
  if (cartEl && isVisible(cartEl)) {
    cartSummary.text = cartEl.innerText.replace(/\s+/g, " ").trim().slice(0, 500);
    const itemEls = cartEl.querySelectorAll("[data-cart-item], .cart-item, li");
    cartSummary.items = Array.from(itemEls).map((x) => x.innerText.replace(/\s+/g, " ").trim().slice(0, 120)).filter(Boolean).slice(0, 20);
  }

  const modals = [];
  for (const dlg of document.querySelectorAll('[role="dialog"], dialog[open], .modal.show, .modal[aria-hidden="false"]')) {
    if (isVisible(dlg)) modals.push(dlg.innerText.replace(/\s+/g, " ").trim().slice(0, 260));
  }

  const formFields = {};
  for (const inp of document.querySelectorAll('input:not([type="hidden"]):not([type="password"]), textarea, select')) {
    if (!isVisible(inp)) continue;
    const key = getLabel(inp) || inp.getAttribute("name") || inp.id;
    if (!key) continue;
    const keyMeta = `${key} ${inp.id || ""} ${inp.getAttribute("name") || ""} ${inp.getAttribute("autocomplete") || ""}`;
    if (isSensitiveKey(keyMeta)) continue;
    if (inp.tagName.toLowerCase() === "select") {
      const selOpt = inp.options && inp.selectedIndex >= 0 ? inp.options[inp.selectedIndex] : null;
      formFields[key.slice(0, 60)] = selOpt ? String(selOpt.text || inp.value || "").slice(0, 120) : String(inp.value || "").slice(0, 120);
    } else {
      formFields[key.slice(0, 60)] = String(inp.value || "").slice(0, 120);
    }
  }

  const visibleText = (document.body ? document.body.innerText : "").replace(/\s+/g, " ").trim().slice(0, 3500);
  const hasPasswordField = Boolean(document.querySelector('input[type="password"]'));
  const hasCaptchaIframe = Boolean(document.querySelector('iframe[src*="recaptcha"], iframe[src*="hcaptcha"], iframe[src*="turnstile"]'));
  return {
    url: window.location.href,
    title: document.title || "",
    scrollY: window.scrollY || 0,
    visibleText,
    elements,
    searchResults,
    cartSummary,
    formFields,
    modals,
    hasPasswordField,
    hasCaptchaIframe
  };
}

function pageClickScript(target, container, expectedMeta) {
  const meta = expectedMeta || {};
  let cleanTarget = String(target || "").trim();
  let cleanContainer = String(container || "").trim();
  if (!cleanContainer && cleanTarget.includes(">>")) {
    const parts = cleanTarget.split(">>");
    cleanContainer = parts[0].trim();
    cleanTarget = parts.slice(1).join(">>").trim();
  }
  const isVisible = (el) => {
    if (!el || !el.isConnected) return false;
    const st = window.getComputedStyle(el);
    if (!st || st.display === "none" || st.visibility === "hidden" || st.opacity === "0") return false;
    const r = el.getBoundingClientRect();
    return r.width > 0 && r.height > 0;
  };
  const isDisabled = (el) => Boolean(el.disabled || el.getAttribute("aria-disabled") === "true");
  const getLabel = (el) => {
    const aria = el.getAttribute("aria-label");
    if (aria) return aria.trim();
    if (el.id) {
      const lbl = document.querySelector(`label[for="${CSS.escape(el.id)}"]`);
      if (lbl && lbl.innerText) return lbl.innerText.trim();
    }
    const pl = el.closest("label");
    if (pl && pl.innerText) return pl.innerText.trim();
    return (el.getAttribute("placeholder") || el.getAttribute("title") || el.innerText || el.value || "").trim();
  };
  const getContainerText = (el) => {
    const card = el.closest('[data-result-item], [data-testid*="card"], [data-testid*="item"], [data-testid*="product"], [data-testid*="row"], .menu-item, .dish-card, .product-card, .restaurant-card, [role="listitem"], [role="dialog"], [role="row"], article, li, tr, section');
    return card && card !== el ? (card.innerText || "").replace(/\s+/g, " ").trim() : "";
  };

  let scope = document;
  if (cleanContainer) {
    const cards = document.querySelectorAll('[data-result-item], [data-testid*="card"], [data-testid*="item"], [data-testid*="product"], [data-testid*="row"], .menu-item, .dish-card, .product-card, .restaurant-card, [role="listitem"], [role="dialog"], [role="row"], article, li, tr, section, div');
    const cLow = cleanContainer.toLowerCase();
    let bestCard = null;
    let bestLen = 1e9;
    for (const card of cards) {
      if (!isVisible(card)) continue;
      const txt = (card.innerText || "").trim();
      if (txt && txt.length <= 1200 && txt.toLowerCase().includes(cLow) && txt.length < bestLen) {
        bestCard = card;
        bestLen = txt.length;
      }
    }
    if (!bestCard) {
      return { ok: false, failure_category: "target_not_found", error: `Container '${cleanContainer}' not found on the current page.` };
    }
    scope = bestCard;
  }

  let chosen = null;
  if (/^e\d+$/i.test(cleanTarget)) {
    const el = scope.querySelector(`[data-hlk-ref="${cleanTarget.toLowerCase()}"]`) || (cleanContainer ? null : document.querySelector(`[data-hlk-ref="${cleanTarget.toLowerCase()}"]`));
    if (!el || !isVisible(el)) {
      return { ok: false, failure_category: "stale_element_ref", error: `Element reference '${cleanTarget}' is no longer present or visible (stale_element_ref). Call browser_inspect.` };
    }
    if (meta.expectedName) {
      const liveLbl = getLabel(el).toLowerCase();
      const expLbl = String(meta.expectedName).trim().toLowerCase();
      if (expLbl && liveLbl && liveLbl !== expLbl && !liveLbl.includes(expLbl) && !expLbl.includes(liveLbl)) {
        return {
          ok: false,
          failure_category: "stale_element_ref",
          error: `Stale element reference '${cleanTarget}': expected '${meta.expectedName}', found '${getLabel(el)}' (stale_element_ref).`
        };
      }
    }
    chosen = el;
  }

  if (!chosen) {
    const tLow = cleanTarget.toLowerCase();
    const clickables = Array.from(
      scope.querySelectorAll('a[href], button, input[type="button"], input[type="submit"], input[type="checkbox"], input[type="radio"], [role="button"], [role="link"], [role="menuitem"], [role="option"], [role="tab"], [role="checkbox"], [role="radio"], [role="switch"]')
    ).filter(isVisible);

    const scored = [];
    for (const el of clickables) {
      const lbl = getLabel(el).replace(/\s+/g, " ").toLowerCase();
      const txt = (el.innerText || el.value || "").replace(/\s+/g, " ").trim().toLowerCase();
      const tid = (el.getAttribute("data-testid") || el.getAttribute("data-test-id") || "").toLowerCase();
      const eid = (el.id || "").toLowerCase();
      if (eid && (`#${eid}` === tLow || eid === tLow)) scored.push({ score: 100, el });
      else if (tid && tid === tLow) scored.push({ score: 98, el });
      else if (lbl === tLow) scored.push({ score: 95, el });
      else if (txt === tLow) scored.push({ score: 90, el });
      else if (lbl.includes(tLow)) scored.push({ score: 70, el });
      else if (txt.includes(tLow)) scored.push({ score: 65, el });
    }

    if (!scored.length && (cleanTarget.startsWith("#") || cleanTarget.startsWith(".") || cleanTarget.startsWith("["))) {
      try {
        for (const el of scope.querySelectorAll(cleanTarget)) {
          if (isVisible(el)) scored.push({ score: 50, el });
        }
      } catch {}
    }

    if (!scored.length) {
      return { ok: false, failure_category: "target_not_found", error: `Could not find interactive clickable element matching '${cleanTarget}' (target_not_found).` };
    }

    const topScore = Math.max(...scored.map((s) => s.score));
    const topCands = scored.filter((s) => s.score === topScore).map((s) => s.el);
    const enabledCands = topCands.filter((el) => !isDisabled(el));
    if (!enabledCands.length) {
      return { ok: false, failure_category: "element_disabled", error: `Target '${cleanTarget}' is currently disabled (element_disabled).` };
    }
    if (enabledCands.length > 1 && !cleanContainer) {
      const cardNames = Array.from(new Set(enabledCands.map((el) => getContainerText(el).slice(0, 45)).filter(Boolean)));
      return {
        ok: false,
        failure_category: "ambiguous_target",
        error: `Ambiguous target '${cleanTarget}': ${enabledCands.length} matching controls found (${cardNames.slice(0, 3).join("; ") || "multiple contexts"}). Specify 'container' (ambiguous_target).`
      };
    }
    chosen = enabledCands[0];
  }

  if (isDisabled(chosen)) {
    return { ok: false, failure_category: "element_disabled", error: `Target '${cleanTarget}' is disabled (element_disabled).` };
  }

  chosen.scrollIntoView({ behavior: "instant", block: "center", inline: "center" });
  let rect = chosen.getBoundingClientRect();

  // Offset below any sticky/fixed top header if needed
  for (const hdr of document.querySelectorAll("header, nav, [style*='sticky'], [style*='fixed']")) {
    if (!isVisible(hdr)) continue;
    const hst = window.getComputedStyle(hdr);
    if (hst.position === "fixed" || hst.position === "sticky") {
      const hr = hdr.getBoundingClientRect();
      if (hr.top <= 4 && hr.bottom > rect.top && hr.height < window.innerHeight * 0.45 && !hdr.contains(chosen)) {
        window.scrollBy(0, -(hr.bottom - rect.top + 16));
        rect = chosen.getBoundingClientRect();
        break;
      }
    }
  }

  if (rect.width <= 0 || rect.height <= 0) {
    return { ok: false, failure_category: "element_outside_viewport", error: `Target '${cleanTarget}' has no clickable viewport area.` };
  }

  const cx = Math.min(Math.max(rect.left + rect.width / 2, 1), window.innerWidth - 2);
  const cy = Math.min(Math.max(rect.top + rect.height / 2, 1), window.innerHeight - 2);
  const topAtPoint = document.elementFromPoint(cx, cy);
  if (topAtPoint && topAtPoint !== chosen && !chosen.contains(topAtPoint) && !topAtPoint.contains(chosen)) {
    const blockerDesc = (topAtPoint.getAttribute("aria-label") || topAtPoint.id || topAtPoint.className || topAtPoint.tagName || "overlay").toString().slice(0, 80);
    return {
      ok: false,
      failure_category: "click_intercepted",
      error: `Click on '${cleanTarget}' intercepted at (${Math.round(cx)}, ${Math.round(cy)}) by '${blockerDesc}' (click_intercepted).`
    };
  }

  chosen.focus({ preventScroll: true });
  chosen.click();
  return {
    ok: true,
    message: `Clicked '${cleanTarget}'`,
    clickedName: getLabel(chosen).slice(0, 120),
    clickedTag: chosen.tagName.toLowerCase()
  };
}

function pageClickSearchTriggerScript(target, container) {
  const cleanTarget = String(target || "").trim();
  const cleanContainer = String(container || "").trim();
  if (!cleanTarget || /^e\d+$/i.test(cleanTarget) || cleanTarget.startsWith("#") || cleanTarget.startsWith(".") || cleanTarget.startsWith("[")) {
    return { ok: false };
  }
  const isVisible = (el) => {
    if (!el || !el.isConnected) return false;
    const st = window.getComputedStyle(el);
    if (!st || st.display === "none" || st.visibility === "hidden" || st.opacity === "0") return false;
    const r = el.getBoundingClientRect();
    return r.width > 0 && r.height > 0;
  };
  let scope = document;
  if (cleanContainer) {
    const cLow = cleanContainer.toLowerCase();
    for (const card of document.querySelectorAll('section, article, form, [role="dialog"], div')) {
      if (isVisible(card) && (card.innerText || "").toLowerCase().includes(cLow)) {
        scope = card;
        break;
      }
    }
  }
  const tLow = cleanTarget.toLowerCase();
  const triggers = Array.from(
    scope.querySelectorAll('a[href], button, [role="button"], [role="link"], [role="search"], [tabindex]')
  ).filter(isVisible);
  let best = null;
  let bestScore = -1;
  for (const el of triggers) {
    const lbl = (el.getAttribute("aria-label") || el.getAttribute("title") || el.innerText || el.textContent || "").replace(/\s+/g, " ").trim().toLowerCase();
    if (!lbl || lbl.length > 140) continue;
    let sc = -1;
    if (lbl === tLow) sc = 95;
    else if (tLow.length >= 4 && lbl.includes(tLow)) sc = 75;
    else if (lbl.length >= 4 && tLow.includes(lbl)) sc = 65;
    if (sc > bestScore) {
      bestScore = sc;
      best = el;
    }
  }
  if (!best) return { ok: false };
  best.scrollIntoView({ behavior: "instant", block: "center", inline: "nearest" });
  best.click();
  return { ok: true };
}

function pageFocusFallbackInput(targetHint) {
  const isVisible = (el) => {
    if (!el || !el.isConnected || el.disabled || el.readOnly) return false;
    const st = window.getComputedStyle(el);
    if (!st || st.display === "none" || st.visibility === "hidden" || st.opacity === "0") return false;
    const r = el.getBoundingClientRect();
    return r.width > 0 && r.height > 0;
  };
  const ae = document.activeElement;
  if (ae && isVisible(ae) && (ae.tagName === "INPUT" || ae.tagName === "TEXTAREA" || ae.isContentEditable)) {
    return ae.getAttribute("placeholder") || ae.getAttribute("aria-label") || ae.id || ae.getAttribute("name") || "focused";
  }
  const cands = Array.from(document.querySelectorAll('input[type="search"], [role="searchbox"], [role="dialog"] input:not([type="hidden"]), input:not([type="hidden"]):not([type="button"]):not([type="submit"])')).filter(isVisible);
  if (cands.length === 1) {
    const x = cands[0];
    return x.getAttribute("placeholder") || x.getAttribute("aria-label") || x.id || x.getAttribute("name") || "";
  }
  return "";
}

function pageTypeScript(target, text, submit, clear, container, expectedMeta) {
  const meta = expectedMeta || {};
  let cleanTarget = String(target || "").trim();
  let cleanContainer = String(container || "").trim();
  if (!cleanContainer && cleanTarget.includes(">>")) {
    const parts = cleanTarget.split(">>");
    cleanContainer = parts[0].trim();
    cleanTarget = parts.slice(1).join(">>").trim();
  }
  const isVisible = (el) => {
    if (!el || !el.isConnected) return false;
    const st = window.getComputedStyle(el);
    if (!st || st.display === "none" || st.visibility === "hidden" || st.opacity === "0") return false;
    const r = el.getBoundingClientRect();
    return r.width > 0 && r.height > 0;
  };
  const getLabel = (el) => {
    const aria = el.getAttribute("aria-label");
    if (aria) return aria.trim();
    if (el.id) {
      const lbl = document.querySelector(`label[for="${CSS.escape(el.id)}"]`);
      if (lbl && lbl.innerText) return lbl.innerText.trim();
    }
    const pl = el.closest("label");
    if (pl && pl.innerText) return pl.innerText.trim();
    return (el.getAttribute("placeholder") || el.getAttribute("name") || el.getAttribute("title") || "").trim();
  };

  let scope = document;
  if (cleanContainer) {
    const cards = document.querySelectorAll('[data-result-item], [data-testid*="card"], [data-testid*="item"], form, [role="dialog"], section, article, div');
    const cLow = cleanContainer.toLowerCase();
    let bestCard = null;
    let bestLen = 1e9;
    for (const card of cards) {
      if (!isVisible(card)) continue;
      const txt = (card.innerText || "").trim();
      if (txt && txt.length <= 1500 && txt.toLowerCase().includes(cLow) && txt.length < bestLen) {
        bestCard = card;
        bestLen = txt.length;
      }
    }
    if (!bestCard) {
      return { ok: false, failure_category: "input_resolution_failure", error: `Container '${cleanContainer}' not found for input '${cleanTarget}' (input_resolution_failure).` };
    }
    scope = bestCard;
  }

  let el = null;
  if (/^e\d+$/i.test(cleanTarget)) {
    const candidate = scope.querySelector(`[data-hlk-ref="${cleanTarget.toLowerCase()}"]`) || (cleanContainer ? null : document.querySelector(`[data-hlk-ref="${cleanTarget.toLowerCase()}"]`));
    if (!candidate || !isVisible(candidate)) {
      return { ok: false, failure_category: "stale_element_ref", error: `Input reference '${cleanTarget}' is stale or missing (stale_element_ref).` };
    }
    if (meta.expectedName) {
      const liveLbl = getLabel(candidate).toLowerCase();
      const expLbl = String(meta.expectedName).trim().toLowerCase();
      if (expLbl && liveLbl && liveLbl !== expLbl && !liveLbl.includes(expLbl)) {
        return { ok: false, failure_category: "stale_element_ref", error: `Input reference '${cleanTarget}' shifted to '${getLabel(candidate)}' (stale_element_ref).` };
      }
    }
    el = candidate;
  }

  if (!el) {
    const tLow = cleanTarget.toLowerCase();
    const inputs = Array.from(
      scope.querySelectorAll('input:not([type="hidden"]):not([type="button"]):not([type="submit"]), textarea, [contenteditable="true"], [contenteditable=""], [role="textbox"], [role="searchbox"]')
    ).filter(isVisible);

    const scored = [];
    for (const x of inputs) {
      const lbl = getLabel(x).toLowerCase();
      const ph = (x.getAttribute("placeholder") || "").toLowerCase();
      const nm = (x.getAttribute("name") || "").toLowerCase();
      const eid = (x.id || "").toLowerCase();
      const tid = (x.getAttribute("data-testid") || "").toLowerCase();
      if (eid && (`#${eid}` === tLow || eid === tLow)) scored.push({ score: 100, el: x });
      else if (tid && tid === tLow) scored.push({ score: 98, el: x });
      else if (lbl === tLow || nm === tLow) scored.push({ score: 95, el: x });
      else if (ph === tLow) scored.push({ score: 90, el: x });
      else if (lbl.includes(tLow) || ph.includes(tLow) || nm.includes(tLow)) scored.push({ score: 70, el: x });
    }
    if (!scored.length && (cleanTarget.startsWith("#") || cleanTarget.startsWith(".") || cleanTarget.startsWith("["))) {
      try {
        for (const x of scope.querySelectorAll(cleanTarget)) {
          if (isVisible(x)) scored.push({ score: 50, el: x });
        }
      } catch {}
    }
    if (!scored.length) {
      return { ok: false, failure_category: "input_resolution_failure", error: `Input element matching '${cleanTarget}' not found (input_resolution_failure). Refusing unsafe fallback.` };
    }
    const topScore = Math.max(...scored.map((s) => s.score));
    const topCands = scored.filter((s) => s.score === topScore).map((s) => s.el);
    const editableCands = topCands.filter((x) => !x.disabled && !x.readOnly && x.getAttribute("aria-disabled") !== "true");
    if (!editableCands.length) {
      return { ok: false, failure_category: "element_disabled", error: `Input '${cleanTarget}' is disabled or read-only (element_disabled).` };
    }
    if (editableCands.length > 1 && !cleanContainer) {
      return { ok: false, failure_category: "ambiguous_target", error: `Ambiguous input '${cleanTarget}': ${editableCands.length} inputs matched. Specify 'container' (ambiguous_target).` };
    }
    el = editableCands[0];
  }

  if (el.disabled || el.readOnly || el.getAttribute("aria-disabled") === "true") {
    return { ok: false, failure_category: "element_disabled", error: `Input '${cleanTarget}' is disabled or read-only (element_disabled).` };
  }

  el.scrollIntoView({ behavior: "instant", block: "center", inline: "nearest" });
  el.focus();
  if (el.isContentEditable) {
    const nextVal = clear ? text : (el.innerText || "") + text;
    el.innerText = nextVal;
    el.dispatchEvent(new InputEvent("input", { bubbles: true, data: text, inputType: "insertText" }));
  } else {
    const nextVal = clear ? text : String(el.value || "") + text;
    const proto = el.tagName.toLowerCase() === "textarea" ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
    const desc = Object.getOwnPropertyDescriptor(proto, "value");
    if (desc && desc.set) desc.set.call(el, nextVal);
    else el.value = nextVal;
    el.dispatchEvent(new Event("input", { bubbles: true }));
    el.dispatchEvent(new Event("change", { bubbles: true }));
  }
  const actualVal = el.isContentEditable ? (el.innerText || "") : String(el.value || "");
  const inputApplied = Boolean(text) ? actualVal.includes(text) : actualVal === "";
  if (!inputApplied) {
    return { ok: false, failure_category: "input_resolution_failure", error: `Typed '${text}' into '${cleanTarget}', but input value read back as '${actualVal}'.` };
  }
  if (submit) {
    const form = el.closest("form");
    el.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", code: "Enter", keyCode: 13, bubbles: true }));
    el.dispatchEvent(new KeyboardEvent("keyup", { key: "Enter", code: "Enter", keyCode: 13, bubbles: true }));
    if (form) {
      if (form.requestSubmit) form.requestSubmit();
      else form.submit();
    }
  }
  return { ok: true, value: actualVal, inputApplied: true, submitted: Boolean(submit) };
}

async function pageSelectOptionScript(target, value, container, expectedMeta) {
  const meta = expectedMeta || {};
  const cleanTarget = String(target || "").trim();
  const vLow = String(value || "").trim().toLowerCase();
  const isVisible = (el) => {
    if (!el || !el.isConnected) return false;
    const st = window.getComputedStyle(el);
    if (!st || st.display === "none" || st.visibility === "hidden" || st.opacity === "0") return false;
    const r = el.getBoundingClientRect();
    return r.width > 0 && r.height > 0;
  };
  const getLabel = (el) => {
    const aria = el.getAttribute("aria-label");
    if (aria) return aria.trim();
    if (el.id) {
      const lbl = document.querySelector(`label[for="${CSS.escape(el.id)}"]`);
      if (lbl && lbl.innerText) return lbl.innerText.trim();
    }
    const pl = el.closest("label");
    if (pl && pl.innerText) return pl.innerText.trim();
    return (el.getAttribute("name") || el.getAttribute("title") || el.innerText || "").trim();
  };

  let scope = document;
  if (container) {
    const cLow = String(container).trim().toLowerCase();
    for (const card of document.querySelectorAll('form, [role="dialog"], section, article, .product-card, div')) {
      if (isVisible(card) && (card.innerText || "").toLowerCase().includes(cLow)) {
        scope = card;
        break;
      }
    }
  }

  let ctrl = null;
  if (/^e\d+$/i.test(cleanTarget)) {
    ctrl = scope.querySelector(`[data-hlk-ref="${cleanTarget.toLowerCase()}"]`) || document.querySelector(`[data-hlk-ref="${cleanTarget.toLowerCase()}"]`);
    if (!ctrl || !isVisible(ctrl)) {
      return { ok: false, failure_category: "stale_element_ref", error: `Dropdown '${cleanTarget}' is stale or missing.` };
    }
    if (meta.expectedName && getLabel(ctrl).toLowerCase().indexOf(String(meta.expectedName).toLowerCase()) === -1) {
      return { ok: false, failure_category: "stale_element_ref", error: `Dropdown reference '${cleanTarget}' changed (stale_element_ref).` };
    }
  } else {
    const tLow = cleanTarget.toLowerCase();
    const cands = Array.from(scope.querySelectorAll('select, [role="combobox"], [aria-haspopup="listbox"], [aria-haspopup="menu"], button')).filter(isVisible);
    const scored = [];
    for (const el of cands) {
      const lbl = getLabel(el).toLowerCase();
      if (lbl === tLow) scored.push({ score: 100, el });
      else if (lbl.includes(tLow)) scored.push({ score: 70, el });
    }
    if (!scored.length) {
      return { ok: false, failure_category: "target_not_found", error: `Dropdown '${cleanTarget}' not found (target_not_found).` };
    }
    const topScore = Math.max(...scored.map((s) => s.score));
    const top = scored.filter((s) => s.score === topScore).map((s) => s.el);
    if (top.length > 1 && !container) {
      return { ok: false, failure_category: "ambiguous_target", error: `Ambiguous dropdown '${cleanTarget}': multiple controls matched (ambiguous_target).` };
    }
    ctrl = top[0];
  }

  if (ctrl.disabled || ctrl.getAttribute("aria-disabled") === "true") {
    return { ok: false, failure_category: "element_disabled", error: `Dropdown '${cleanTarget}' is disabled (element_disabled).` };
  }

  if (ctrl.tagName.toLowerCase() === "select") {
    const opts = Array.from(ctrl.options || []);
    const exactOpts = opts.filter((o) => o.text.trim().toLowerCase() === vLow || o.value.trim().toLowerCase() === vLow);
    const partialOpts = exactOpts.length ? exactOpts : opts.filter((o) => o.text.trim().toLowerCase().includes(vLow) || o.value.trim().toLowerCase().includes(vLow));
    if (!partialOpts.length) {
      return { ok: false, failure_category: "target_not_found", error: `Option '${value}' not found in '${cleanTarget}'.` };
    }
    if (partialOpts.length > 1) {
      return { ok: false, failure_category: "ambiguous_target", error: `Ambiguous option '${value}' matched ${partialOpts.length} options in '${cleanTarget}' (ambiguous_target).` };
    }
    const chosenOpt = partialOpts[0];
    if (chosenOpt.disabled) {
      return { ok: false, failure_category: "element_disabled", error: `Option '${value}' is disabled (element_disabled).` };
    }
    ctrl.value = chosenOpt.value;
    ctrl.dispatchEvent(new Event("input", { bubbles: true }));
    ctrl.dispatchEvent(new Event("change", { bubbles: true }));
    const actualOpt = ctrl.options[ctrl.selectedIndex];
    const actualText = actualOpt ? actualOpt.text.trim() : "";
    const actualVal = String(ctrl.value || "");
    const verified = actualVal.toLowerCase() === chosenOpt.value.toLowerCase() || actualText.toLowerCase() === chosenOpt.text.trim().toLowerCase();
    return { ok: verified, selectedValue: actualText || actualVal, error: verified ? null : "Selected option did not stick." };
  }

  // Custom ARIA / React combobox / menu dropdown
  ctrl.scrollIntoView({ behavior: "instant", block: "center" });
  ctrl.click();
  await new Promise((r) => setTimeout(r, 150));

  const optEls = Array.from(
    document.querySelectorAll('[role="option"], [role="menuitem"], [role="listbox"] li, .dropdown-item, [data-option]')
  ).filter(isVisible);
  const exactCustom = optEls.filter((o) => (o.innerText || o.getAttribute("data-value") || "").trim().toLowerCase() === vLow);
  const partialCustom = exactCustom.length
    ? exactCustom
    : optEls.filter((o) => (o.innerText || o.getAttribute("data-value") || "").trim().toLowerCase().includes(vLow));

  if (!partialCustom.length) {
    return { ok: false, failure_category: "target_not_found", error: `Option '${value}' not found inside custom dropdown '${cleanTarget}'.` };
  }
  if (partialCustom.length > 1) {
    return { ok: false, failure_category: "ambiguous_target", error: `Ambiguous option '${value}' matched ${partialCustom.length} items in '${cleanTarget}' (ambiguous_target).` };
  }
  const optEl = partialCustom[0];
  if (optEl.getAttribute("aria-disabled") === "true") {
    return { ok: false, failure_category: "element_disabled", error: `Option '${value}' is disabled (element_disabled).` };
  }
  optEl.click();
  await new Promise((r) => setTimeout(r, 150));

  const triggerText = (ctrl.value || ctrl.innerText || ctrl.getAttribute("aria-label") || "").trim();
  const ariaSelected = Array.from(document.querySelectorAll('[role="option"][aria-selected="true"]')).some((o) =>
    (o.innerText || "").toLowerCase().includes(vLow)
  );
  const selectedConfirmed = triggerText.toLowerCase().includes(vLow) || ariaSelected;
  return {
    ok: true,
    selectedValue: triggerText,
    selectionConfirmed: selectedConfirmed
  };
}

function pageScrollScript(direction, amount, target) {
  const dir = String(direction || "down").toLowerCase();
  const px = Math.abs(Number(amount || 500));
  const cleanTarget = String(target || "").trim();

  const canScroll = (el) => {
    if (!el || !el.isConnected) return false;
    const st = window.getComputedStyle(el);
    if (!st || st.display === "none" || st.visibility === "hidden") return false;
    const oy = (st.overflowY || "").toLowerCase();
    return el.scrollHeight > el.clientHeight + 4 && (oy === "auto" || oy === "scroll" || oy === "overlay" || el === document.scrollingElement);
  };
  const applyScroll = (el, label) => {
    const before = el === window ? (window.scrollY || 0) : el.scrollTop;
    if (el === window) {
      const root = document.scrollingElement || document.documentElement || document.body;
      if (dir === "top") window.scrollTo(0, 0);
      else if (dir === "bottom") window.scrollTo(0, root.scrollHeight);
      else if (dir === "up") window.scrollBy(0, -px);
      else window.scrollBy(0, px);
      const after = window.scrollY || 0;
      return { ok: true, moved: Math.abs(after - before) > 0, before, after, target: label };
    }
    if (dir === "top") el.scrollTop = 0;
    else if (dir === "bottom") el.scrollTop = el.scrollHeight;
    else if (dir === "up") el.scrollTop = Math.max(0, before - px);
    else el.scrollTop = Math.min(el.scrollHeight, before + px);
    const after = el.scrollTop;
    return { ok: true, moved: Math.abs(after - before) > 0, before, after, target: label };
  };

  if (cleanTarget) {
    let explicit = null;
    if (/^e\d+$/i.test(cleanTarget)) {
      explicit = document.querySelector(`[data-hlk-ref="${cleanTarget.toLowerCase()}"]`);
    } else {
      try { explicit = document.querySelector(cleanTarget); } catch {}
      if (!explicit) {
        const needle = cleanTarget.toLowerCase();
        for (const c of document.querySelectorAll('div, section, ul, aside, main, [role="dialog"]')) {
          if (canScroll(c) && (c.innerText || "").toLowerCase().includes(needle)) {
            explicit = c;
            break;
          }
        }
      }
    }
    if (explicit && canScroll(explicit)) {
      return applyScroll(explicit, "explicit");
    }
    if (explicit) {
      let cur = explicit.parentElement;
      while (cur && cur !== document.body && cur !== document.documentElement) {
        if (canScroll(cur)) return applyScroll(cur, "explicit-ancestor");
        cur = cur.parentElement;
      }
    }
    return { ok: true, moved: false, before: 0, after: 0, target: "wrong_scroll_container" };
  }

  for (const dlg of document.querySelectorAll('[role="dialog"], dialog[open], .modal.show')) {
    if (canScroll(dlg)) {
      const r = applyScroll(dlg, "modal");
      if (r.moved) return r;
    }
    for (const child of dlg.querySelectorAll("*")) {
      if (canScroll(child)) {
        const r = applyScroll(child, "modal-inner");
        if (r.moved) return r;
      }
    }
  }

  const root = document.scrollingElement || document.documentElement || document.body;
  if (root && root.scrollHeight > window.innerHeight + 4) {
    const r = applyScroll(window, "window");
    if (r.moved) return r;
  }

  let best = null;
  let bestArea = 0;
  for (const el of document.querySelectorAll("div, main, section, ul, aside")) {
    if (!canScroll(el)) continue;
    const rect = el.getBoundingClientRect();
    const area = rect.width * rect.height;
    if (area > bestArea) {
      best = el;
      bestArea = area;
    }
  }
  if (best) return applyScroll(best, "inner-container");
  return { ok: true, moved: false, before: 0, after: 0, target: "none" };
}

async function captureTabScreenshotIfActive(tabId) {
  try {
    const tab = await chrome.tabs.get(Number(tabId));
    if (!tab.active) return null;
    const dataUrl = await chrome.tabs.captureVisibleTab(tab.windowId, { format: "jpeg", quality: 65 });
    return dataUrl && dataUrl.includes(",") ? dataUrl.split(",", 2)[1] : null;
  } catch {
    return null;
  }
}

async function inspectTab(tabId, includeScreenshot = false) {
  const results = await chrome.scripting.executeScript({
    target: { tabId: Number(tabId) },
    func: pageInspectScript,
    args: [true]
  });
  const obs = results && results[0] ? results[0].result : {};
  if (includeScreenshot) {
    const shot = await captureTabScreenshotIfActive(tabId);
    if (shot) obs.screenshot_b64 = shot;
  }
  return obs;
}

async function handleCommand(msg) {
  const cmd = String(msg?.command || "").trim();
  if (!ALLOWED_COMMANDS.has(cmd)) {
    return { ok: false, error: `Unsupported or disallowed command '${cmd}'` };
  }

  const params = msg && typeof msg.params === "object" && msg.params ? msg.params : {};
  const rawTabId = msg?.tab_id != null ? String(msg.tab_id).trim() : "";
  const tabId = rawTabId && /^\d+$/.test(rawTabId) ? Number(rawTabId) : null;
  if (rawTabId && tabId === null) {
    return { ok: false, error: `Invalid tab ID '${rawTabId}'.` };
  }

  if (controlPaused && cmd !== "list_tabs") {
    return { ok: false, error: "Hey Luck control is paused in Edge Companion Extension." };
  }

  try {
    if (cmd === "list_tabs") {
      const tabs = await querySafeTabs();
      return { ok: true, data: { tabs } };
    }

    if (cmd === "switch_tab") {
      const paramTid = params.tab_id != null ? String(params.tab_id).trim() : "";
      const tid = paramTid && /^\d+$/.test(paramTid) ? Number(paramTid) : tabId;
      if (!tid) return { ok: false, error: "Invalid tab ID for switch_tab." };
      // Never auto-authorize an unapproved existing tab inside the extension
      if (!authorizedTabIds.has(String(tid))) {
        return { ok: false, error: `Tab '${tid}' is not authorized in Edge Companion Extension.` };
      }
      await chrome.tabs.update(tid, { active: true });
      const obs = await inspectTab(tid, true);
      return { ok: true, data: { tab_id: String(tid), observation: obs } };
    }

    if (cmd === "open_url") {
      const targetUrl = String(params.url || "").trim();
      if (!isSafeWebUrl(targetUrl)) {
        return { ok: false, error: "Blocked unsafe or invalid URL scheme. Only http/https allowed." };
      }
      if (params.new_tab) {
        if (!tabId || !authorizedTabIds.has(String(tabId))) {
          return { ok: false, error: "Cannot open a new controlled tab before user authorizes a session tab." };
        }
        const created = await chrome.tabs.create({ url: targetUrl, active: true });
        authorizedTabIds.add(String(created.id));
        await persistAuthorizedTabs();
        await new Promise((r) => setTimeout(r, 700));
        const obs = await inspectTab(created.id, true);
        return { ok: true, data: { tab_id: String(created.id), observation: obs } };
      }
      if (!tabId || !authorizedTabIds.has(String(tabId))) {
        return { ok: false, error: "Tab is not authorized for open_url in Edge Companion Extension." };
      }
      await chrome.tabs.update(tabId, { url: targetUrl, active: true });
      await new Promise((r) => setTimeout(r, 700));
      const obs = await inspectTab(tabId, true);
      return { ok: true, data: { tab_id: String(tabId), observation: obs } };
    }

    if (!tabId || !authorizedTabIds.has(String(tabId))) {
      return { ok: false, error: `Tab '${rawTabId || "none"}' is not authorized for '${cmd}' in Edge Companion Extension.` };
    }

    if (cmd === "inspect_page") {
      const obs = await inspectTab(tabId, Boolean(params.include_screenshot));
      return { ok: true, data: { observation: obs } };
    }

    if (cmd === "click") {
      const targetStr = String(params.target || "").trim();
      if (!targetStr) return { ok: false, error: "Click target cannot be empty." };
      const res = await chrome.scripting.executeScript({
        target: { tabId },
        func: pageClickScript,
        args: [targetStr, String(params.container || ""), params.expected_meta || {}]
      });
      const out = res?.[0]?.result || { ok: false, error: "Click script returned empty." };
      if (!out.ok) return { ok: false, error: out.error, data: { failure_category: out.failure_category || "click_intercepted" } };
      await new Promise((r) => setTimeout(r, 350));
      const obs = await inspectTab(tabId, true);
      return { ok: true, data: { message: out.message, clicked_name: out.clickedName || "", observation: obs } };
    }

    if (cmd === "type_text") {
      const targetStr = String(params.target || "").trim();
      if (!targetStr) return { ok: false, error: "Input target cannot be empty." };
      const containerStr = String(params.container || "");
      let res = await chrome.scripting.executeScript({
        target: { tabId },
        func: pageTypeScript,
        args: [targetStr, String(params.text || ""), Boolean(params.submit), params.clear !== false, containerStr, params.expected_meta || {}]
      });
      let out = res?.[0]?.result || { ok: false, error: "Type script returned empty." };
      if (!out.ok && out.failure_category === "input_resolution_failure") {
        const trigRes = await chrome.scripting.executeScript({
          target: { tabId },
          func: pageClickSearchTriggerScript,
          args: [targetStr, containerStr]
        });
        if (trigRes?.[0]?.result?.ok) {
          await new Promise((r) => setTimeout(r, 650));
          res = await chrome.scripting.executeScript({
            target: { tabId },
            func: pageTypeScript,
            args: [targetStr, String(params.text || ""), Boolean(params.submit), params.clear !== false, containerStr, params.expected_meta || {}]
          });
          out = res?.[0]?.result || out;
          if (!out.ok) {
            const hintRes = await chrome.scripting.executeScript({
              target: { tabId },
              func: pageFocusFallbackInput,
              args: [targetStr]
            });
            const revealedTarget = String(hintRes?.[0]?.result || "").trim();
            if (revealedTarget && revealedTarget !== "focused") {
              res = await chrome.scripting.executeScript({
                target: { tabId },
                func: pageTypeScript,
                args: [revealedTarget, String(params.text || ""), Boolean(params.submit), params.clear !== false, containerStr, {}]
              });
              out = res?.[0]?.result || out;
            }
          }
        }
      }
      if (!out.ok) return { ok: false, error: out.error, data: { failure_category: out.failure_category || "input_resolution_failure" } };
      await new Promise((r) => setTimeout(r, params.submit ? 600 : 200));
      const obs = await inspectTab(tabId, true);
      return { ok: true, data: { typed_value: out.value || "", submitted: Boolean(params.submit), observation: obs } };
    }

    if (cmd === "select_option") {
      const targetStr = String(params.target || "").trim();
      const valStr = String(params.value || "").trim();
      if (!targetStr || !valStr) return { ok: false, error: "Dropdown target and option value are required." };
      const res = await chrome.scripting.executeScript({
        target: { tabId },
        func: pageSelectOptionScript,
        args: [targetStr, valStr, String(params.container || ""), params.expected_meta || {}]
      });
      const out = res?.[0]?.result || { ok: false, error: "Select script failed." };
      if (!out.ok) return { ok: false, error: out.error, data: { failure_category: out.failure_category || "target_not_found" } };
      const obs = await inspectTab(tabId, true);
      return {
        ok: true,
        data: {
          selected_value: out.selectedValue || valStr,
          selection_confirmed: Boolean(out.selectionConfirmed !== false),
          observation: obs
        }
      };
    }

    if (cmd === "scroll") {
      const scrollRes = await chrome.scripting.executeScript({
        target: { tabId },
        func: pageScrollScript,
        args: [String(params.direction || "down"), Number(params.amount || 500), String(params.target || "")]
      });
      const out = scrollRes?.[0]?.result || { moved: false, before: 0, after: 0, target: "none" };
      const obs = await inspectTab(tabId, true);
      return {
        ok: true,
        data: {
          moved: Boolean(out.moved),
          before: Number(out.before || 0),
          after: Number(out.after || 0),
          scroll_target: String(out.target || "window"),
          observation: obs
        }
      };
    }

    if (cmd === "go_back") {
      await chrome.tabs.goBack(tabId);
      await new Promise((r) => setTimeout(r, 400));
      const obs = await inspectTab(tabId, true);
      return { ok: true, data: { observation: obs } };
    }

    if (cmd === "close_tab") {
      await chrome.tabs.remove(tabId);
      authorizedTabIds.delete(String(tabId));
      await persistAuthorizedTabs();
      return { ok: true, data: {} };
    }

    if (cmd === "wait_for_update") {
      await new Promise((r) => setTimeout(r, Math.min(3000, Math.max(100, Number(params.timeout_ms || 1000)))));
      const obs = await inspectTab(tabId, true);
      return { ok: true, data: { observation: obs, verified: true } };
    }

    return { ok: false, error: `Unsupported command '${cmd}'` };
  } catch (err) {
    return { ok: false, error: String(err && err.message ? err.message : err) };
  }
}

chrome.runtime.onMessage.addListener((msg, _sender, sendResponse) => {
  if (msg?.type === "get_popup_state") {
    Promise.all([getConfig(), querySafeTabs()]).then(([cfg, tabs]) => {
      sendResponse({
        backendUrl: cfg.backendUrl,
        hasToken: Boolean(cfg.authToken),
        manualToken: Boolean(cfg.manualToken),
        connectionState,
        controlPaused,
        authorizedTabIds: Array.from(authorizedTabIds),
        tabs
      });
    });
    return true;
  }
  if (msg?.type === "save_config") {
    const cleanUrl = isLoopbackUrl(msg.backendUrl) ? msg.backendUrl.replace(/\/+$/, "") : DEFAULT_BACKEND_URL;
    const payload = { backendUrl: cleanUrl };
    if (msg.clearManualToken) {
      payload.authToken = "";
      payload.tokenExpiresAt = 0;
      payload.manualToken = false;
    } else if (msg.authToken !== undefined && String(msg.authToken).trim() !== "") {
      payload.authToken = String(msg.authToken).trim();
      payload.manualToken = true;
      payload.tokenExpiresAt = 0;
    }
    reconnectAttempts = 0;
    chrome.storage.local.set(payload).then(() => {
      void connectWebSocket(true);
      sendResponse({ ok: true });
    });
    return true;
  }
  if (msg?.type === "toggle_pause") {
    controlPaused = Boolean(msg.paused);
    chrome.storage.local.set({ controlPaused }).then(() => sendResponse({ ok: true, controlPaused }));
    return true;
  }
  if (msg?.type === "authorize_tab" && msg.tabId) {
    authorizedTabIds.add(String(msg.tabId));
    void persistAuthorizedTabs().then(() => {
      void syncTabsToBackend();
      sendResponse({ ok: true });
    });
    return true;
  }
  if (msg?.type === "revoke_tab" && msg.tabId) {
    authorizedTabIds.delete(String(msg.tabId));
    void persistAuthorizedTabs().then(() => {
      void syncTabsToBackend();
      sendResponse({ ok: true });
    });
    return true;
  }
});

chrome.tabs.onCreated.addListener(() => void syncTabsToBackend());
chrome.tabs.onRemoved.addListener((tabId) => {
  authorizedTabIds.delete(String(tabId));
  void persistAuthorizedTabs();
  void syncTabsToBackend();
});
chrome.tabs.onUpdated.addListener((_id, changeInfo) => {
  if (changeInfo.status === "complete" || changeInfo.title || changeInfo.url) {
    void syncTabsToBackend();
  }
});
chrome.tabs.onActivated.addListener(() => void syncTabsToBackend());

chrome.alarms.create(KEEPALIVE_ALARM, { periodInMinutes: 0.4 });
chrome.alarms.onAlarm.addListener((alarm) => {
  if (alarm.name === KEEPALIVE_ALARM) {
    void connectWebSocket();
    void syncTabsToBackend();
  }
});

void connectWebSocket();
