"""Browser automation driver abstraction and Playwright Microsoft Edge implementation."""

from __future__ import annotations

import asyncio
import base64
import concurrent.futures
import json
import os
import re
import subprocess
import threading
import time
import urllib.parse
import urllib.request
import uuid
import zlib
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from backend.browser.models import (
    BrowserTabInfo,
    PageElementInfo,
    PageObservation,
    SearchResultItem,
)
from backend.browser.security import (
    detect_gate_or_captcha,
    sanitize_web_content,
    validate_browser_url,
)
from backend.core.config import PROJECT_ROOT, get_settings
from backend.core.logging import get_logger

logger = get_logger(__name__)


class BrowserConnectionError(RuntimeError):
    """Raised when connecting to the user's authorized browser fails (never falls back silently)."""


_EDGE_SETUP_INSTRUCTIONS = (
    "Microsoft Edge is not exposing an authorized local debugging endpoint on {cdp_url}. "
    "Modern Edge (v136+) disables remote debugging on the default profile unless explicitly enabled. "
    "To connect Hey Luck to an existing Edge session safely:\n"
    "1. Close Edge windows using your target shortcut, OR launch a dedicated Edge window with:\n"
    "   msedge.exe --remote-debugging-port=9222 --user-data-dir=\"%LOCALAPPDATA%\\Microsoft\\Edge\\HeyLuckUserBrowser\"\n"
    "2. Sign in normally to your websites in that Edge window (cookies & logins stay inside Edge).\n"
    "3. Click 'Connect Existing Edge' in Hey Luck to discover tabs and select which tab to control."
)


def is_loopback_cdp_url(url: str) -> tuple[bool, str, str]:
    """Ensure CDP debugging endpoint targets only local loopback interfaces."""
    raw = (url or "").strip()
    if raw.lower().startswith("ws://"):
        parsed = urllib.parse.urlparse(raw)
        host = (parsed.hostname or "").strip().lower()
        if host in ("127.0.0.1", "localhost", "::1"):
            return True, raw.rstrip("/"), ""
        return (
            False,
            "",
            f"Blocked non-local CDP host '{host}'. Remote debugging must stay restricted to 127.0.0.1 / localhost.",
        )
    ok, norm, err = validate_browser_url(raw)
    if not ok:
        return False, "", err
    parsed = urllib.parse.urlparse(norm)
    host = (parsed.hostname or "").strip().lower()
    if host not in ("127.0.0.1", "localhost", "::1"):
        return (
            False,
            "",
            f"Blocked non-local CDP host '{host}'. Remote debugging must stay restricted to 127.0.0.1 / localhost.",
        )
    return True, norm.rstrip("/"), ""


def _resolve_cdp_ws_endpoint(norm_cdp: str) -> str:
    """Resolve webSocketDebuggerUrl from /json/version so Edge never fails on /json/version/ 400."""
    if norm_cdp.lower().startswith(("ws://", "wss://")):
        return norm_cdp
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(f"{norm_cdp}/json/version", timeout=1.5) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="ignore") or "{}")
        ws_url = str(data.get("webSocketDebuggerUrl") or "").strip()
        if ws_url.lower().startswith("ws://"):
            parsed = urllib.parse.urlparse(ws_url)
            if (parsed.hostname or "").strip().lower() in ("127.0.0.1", "localhost", "::1"):
                return ws_url
    except Exception:
        pass
    return norm_cdp


def _is_msedge_process_running() -> bool:
    """Read-only check whether Microsoft Edge (msedge.exe) is currently running on Windows."""
    try:
        proc = subprocess.run(
            ["tasklist", "/FI", "IMAGENAME eq msedge.exe", "/NH"],
            capture_output=True,
            text=True,
            timeout=2.0,
        )
        return "msedge.exe" in (proc.stdout or "").lower()
    except Exception:
        return False


def detect_user_edge_cdp(cdp_url: str | None = None) -> dict[str, Any]:
    """Detect whether an authorized local Microsoft Edge CDP endpoint is reachable and list tabs safely."""
    settings = get_settings()
    raw_url = (
        cdp_url
        if cdp_url is not None
        else (os.environ.get("HEY_LUCK_BROWSER_CDP_URL", "").strip() or settings.browser_cdp_url or "http://127.0.0.1:9222")
    ).strip()
    ok, norm_url, err = is_loopback_cdp_url(raw_url)
    edge_running = _is_msedge_process_running()
    if not ok:
        return {
            "cdp_reachable": False,
            "edge_running": edge_running,
            "cdp_url": raw_url,
            "browser_version": "",
            "discovered_tabs": [],
            "message": err,
            "setup_instructions": _EDGE_SETUP_INSTRUCTIONS.format(cdp_url=raw_url or "http://127.0.0.1:9222"),
        }

    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    browser_version = ""
    tabs: list[dict[str, Any]] = []
    try:
        with opener.open(f"{norm_url}/json/version", timeout=1.5) as resp:
            ver_data = json.loads(resp.read().decode("utf-8", errors="ignore") or "{}")
            browser_version = str(ver_data.get("Browser") or ver_data.get("User-Agent") or "")[:120]
        with opener.open(f"{norm_url}/json/list", timeout=1.5) as resp:
            raw_list = json.loads(resp.read().decode("utf-8", errors="ignore") or "[]")
            if isinstance(raw_list, list):
                for item in raw_list:
                    if not isinstance(item, dict):
                        continue
                    if item.get("type") not in (None, "page"):
                        continue
                    t_url = str(item.get("url") or "")
                    if t_url.startswith(("devtools://", "edge://devtools", "chrome-extension://")):
                        continue
                    tabs.append(
                        {
                            "tab_id": str(item.get("id") or ""),
                            "title": sanitize_web_content(str(item.get("title") or ""), max_chars=160),
                            "url": t_url[:350],
                        }
                    )
        return {
            "cdp_reachable": True,
            "edge_running": True if browser_version or edge_running else False,
            "cdp_url": norm_url,
            "browser_version": browser_version,
            "discovered_tabs": tabs,
            "message": (
                f"Authorized Microsoft Edge detected ({len(tabs)} open tab{'s' if len(tabs) != 1 else ''})."
            ),
            "setup_instructions": "",
        }
    except Exception as exc:
        msg = (
            f"Microsoft Edge is running, but no authorized debugging endpoint is reachable at {norm_url}."
            if edge_running
            else f"No Microsoft Edge debugging endpoint detected at {norm_url}."
        )
        logger.debug("CDP probe to %s failed: %s", norm_url, exc)
        return {
            "cdp_reachable": False,
            "edge_running": edge_running,
            "cdp_url": norm_url,
            "browser_version": "",
            "discovered_tabs": [],
            "message": msg,
            "setup_instructions": _EDGE_SETUP_INSTRUCTIONS.format(cdp_url=norm_url),
        }


class BrowserActionResult(BaseModel):
    """Result returned by BrowserDriver operations with post-action observation."""

    success: bool
    verified: bool = False
    url: str = "about:blank"
    title: str = ""
    message: str = ""
    error: str | None = None
    observation: PageObservation | None = None
    tabs: list[BrowserTabInfo] = Field(default_factory=list)
    active_tab_id: str | None = None


class BrowserDriver(ABC):
    """Replaceable browser automation backend interface."""

    @abstractmethod
    def is_connected(self) -> bool:
        ...

    @abstractmethod
    def open_url(self, url: str, *, new_tab: bool = False) -> BrowserActionResult:
        ...

    @abstractmethod
    def inspect_page(self, *, include_screenshot: bool = False) -> BrowserActionResult:
        ...

    @abstractmethod
    def click(self, target: str) -> BrowserActionResult:
        ...

    @abstractmethod
    def type_text(self, target: str, text: str, *, submit: bool = False, clear: bool = True) -> BrowserActionResult:
        ...

    @abstractmethod
    def select_option(self, target: str, value: str) -> BrowserActionResult:
        ...

    @abstractmethod
    def scroll(self, direction: str = "down", amount: int = 500) -> BrowserActionResult:
        ...

    @abstractmethod
    def go_back(self) -> BrowserActionResult:
        ...

    @abstractmethod
    def switch_tab(self, tab_id_or_index: str | int) -> BrowserActionResult:
        ...

    @abstractmethod
    def close_tab(self, tab_id: str | None = None) -> BrowserActionResult:
        ...

    @abstractmethod
    def wait_for_update(self, *, text: str | None = None, timeout_ms: int = 5000) -> BrowserActionResult:
        ...

    @abstractmethod
    def capture_screenshot(self) -> BrowserActionResult:
        ...

    @abstractmethod
    def list_tabs(self) -> tuple[list[BrowserTabInfo], str | None]:
        ...

    @abstractmethod
    def close(self) -> None:
        ...


_DOM_INSPECT_SCRIPT = r"""
(annotateRefs = true) => {
  const isVisible = (el) => {
    if (!el) return false;
    const style = window.getComputedStyle(el);
    if (!style || style.display === 'none' || style.visibility === 'hidden' || style.opacity === '0') return false;
    const rect = el.getBoundingClientRect();
    return rect.width > 0 && rect.height > 0;
  };

  const getLabel = (el) => {
    const aria = el.getAttribute('aria-label');
    if (aria) return aria.trim();
    if (el.id) {
      const lbl = document.querySelector(`label[for="${CSS.escape(el.id)}"]`);
      if (lbl && lbl.innerText) return lbl.innerText.trim();
    }
    const parentLabel = el.closest('label');
    if (parentLabel && parentLabel.innerText) return parentLabel.innerText.trim();
    return (el.getAttribute('placeholder') || el.getAttribute('title') || el.innerText || el.value || '').trim();
  };

  const getContainerText = (el) => {
    const card = el.closest(
      '[data-result-item], [data-testid*="card"], [data-testid*="item"], .menu-item, .dish-card, .product-card, .restaurant-card, [role="listitem"], [role="dialog"], article, li, tr'
    );
    if (!card || card === el) return '';
    return (card.innerText || '').replace(/\s+/g, ' ').trim().slice(0, 140);
  };

  const inferRole = (el) => {
    const explicit = el.getAttribute('role');
    if (explicit) return explicit;
    if (el.isContentEditable) return 'textbox';
    const tag = el.tagName.toLowerCase();
    if (tag === 'a') return 'link';
    if (tag === 'button') return 'button';
    if (tag === 'select') return 'combobox';
    if (tag === 'textarea') return 'textbox';
    if (tag === 'input') {
      const t = (el.getAttribute('type') || 'text').toLowerCase();
      if (t === 'submit' || t === 'button') return 'button';
      if (t === 'checkbox') return 'checkbox';
      if (t === 'radio') return 'radio';
      return 'textbox';
    }
    return tag;
  };

  const interactiveSelector = [
    'a[href]',
    'button',
    'input:not([type="hidden"])',
    'select',
    'textarea',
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
    '[onclick]',
    '[data-action]',
    '[data-result-item]'
  ].join(',');

  const seen = new Set();
  const elements = [];
  let idx = 0;

  for (const el of document.querySelectorAll(interactiveSelector)) {
    if (seen.has(el) || !isVisible(el)) continue;
    seen.add(el);
    idx += 1;
    const existingRef = el.getAttribute('data-hlk-ref') || '';
    const ref = annotateRefs ? `e${idx}` : (existingRef || `e${idx}`);
    if (annotateRefs) {
      el.setAttribute('data-hlk-ref', ref);
    }
    const tag = el.tagName.toLowerCase();
    const role = inferRole(el);
    const rawText = (el.innerText || el.textContent || '').replace(/\s+/g, ' ').trim().slice(0, 140);
    const label = getLabel(el).replace(/\s+/g, ' ').slice(0, 140);
    const typeAttr = (el.getAttribute('type') || '').toLowerCase();
    const val = typeAttr === 'password' ? '' : String(el.value ?? (el.isContentEditable ? rawText : '')).slice(0, 120);
    elements.push({
      ref,
      role,
      name: label,
      text: rawText,
      placeholder: (el.getAttribute('placeholder') || '').slice(0, 100),
      value: val,
      href: (el.getAttribute('href') || '').slice(0, 300),
      containerText: getContainerText(el),
      disabled: Boolean(el.disabled || el.getAttribute('aria-disabled') === 'true'),
      tag,
      checked: typeof el.checked === 'boolean' && (typeAttr === 'checkbox' || typeAttr === 'radio') ? el.checked : null
    });
    if (elements.length >= 100) break;
  }

  // Extract structured search / list results when present
  const searchResults = [];
  const resultContainers = document.querySelectorAll(
    '[data-result-item], [data-testid*="result"], [data-testid*="card"], [data-testid*="restaurant"], [data-testid*="dish"], .result-card, .restaurant-card, .product-card, .search-result, [role="listitem"], article'
  );
  let rIdx = 0;
  for (const card of resultContainers) {
    if (!isVisible(card) || card.closest('nav')) continue;
    const linkOrBtn = card.querySelector('a[href], button, [role="button"], [role="link"]') || (card.matches('a,button,[data-hlk-ref]') ? card : null);
    const ref = linkOrBtn ? (linkOrBtn.getAttribute('data-hlk-ref') || '') : (card.getAttribute('data-hlk-ref') || '');
    const heading = card.querySelector('h1, h2, h3, h4, .title, [data-title], strong, a');
    const title = ((heading && heading.innerText) || card.innerText || '').replace(/\s+/g, ' ').trim().slice(0, 140);
    if (!title) continue;
    rIdx += 1;
    const subtitleEl = card.querySelector('.subtitle, .meta, .cuisine, .description, p');
    const priceEl = card.querySelector('.price, [data-price]');
    const ratingEl = card.querySelector('.rating, [data-rating]');
    const anchor = card.querySelector('a[href]') || (card.matches('a[href]') ? card : null);
    searchResults.push({
      index: rIdx,
      title,
      subtitle: subtitleEl ? subtitleEl.innerText.replace(/\s+/g, ' ').trim().slice(0, 180) : '',
      url: anchor ? (anchor.href || '') : '',
      element_ref: ref,
      price: priceEl ? priceEl.innerText.trim().slice(0, 40) : '',
      rating: ratingEl ? ratingEl.innerText.trim().slice(0, 30) : ''
    });
    if (searchResults.length >= 15) break;
  }

  // Extract cart / order / form summary if present
  const cartSummary = {};
  const cartEl = document.querySelector('[data-cart], #cart, .cart, [aria-label*="cart" i], [data-testid*="cart" i]');
  if (cartEl && isVisible(cartEl)) {
    cartSummary.text = cartEl.innerText.replace(/\s+/g, ' ').trim().slice(0, 600);
    const itemEls = cartEl.querySelectorAll('[data-cart-item], .cart-item, li');
    cartSummary.items = Array.from(itemEls).map((x) => x.innerText.replace(/\s+/g, ' ').trim().slice(0, 140)).filter(Boolean).slice(0, 20);
    const totalEl = cartEl.querySelector('[data-cart-total], .cart-total, .total');
    if (totalEl) cartSummary.total = totalEl.innerText.replace(/\s+/g, ' ').trim().slice(0, 60);
  }

  // Detect active modals / dialogs
  const modals = [];
  for (const dlg of document.querySelectorAll('[role="dialog"], dialog[open], .modal.show, .modal[aria-hidden="false"]')) {
    if (isVisible(dlg)) {
      modals.push(dlg.innerText.replace(/\s+/g, ' ').trim().slice(0, 300));
    }
  }

  // Extract general-purpose form fields (never capture passwords or secret values)
  const formFields = {};
  const secretFieldRe = /(password|passcode|otp|pin|cvv|cvc|ssn|secret|token|card[_-]?num)/i;
  for (const el of document.querySelectorAll('input, select, textarea')) {
    if (!isVisible(el)) continue;
    const typeAttr = (el.getAttribute('type') || 'text').toLowerCase();
    if (typeAttr === 'password' || typeAttr === 'hidden' || typeAttr === 'submit' || typeAttr === 'button') continue;
    const keyLabel = (getLabel(el) || el.getAttribute('name') || el.id || '').replace(/\s+/g, ' ').trim().slice(0, 60);
    if (!keyLabel || secretFieldRe.test(keyLabel) || secretFieldRe.test(el.getAttribute('name') || '')) continue;
    if (typeAttr === 'checkbox' || typeAttr === 'radio') {
      if (typeAttr === 'radio' && !el.checked) continue;
      formFields[keyLabel] = typeAttr === 'checkbox' ? Boolean(el.checked) : (el.value || 'selected');
    } else if (el.tagName.toLowerCase() === 'select') {
      const opt = el.options && el.selectedIndex >= 0 ? el.options[el.selectedIndex] : null;
      formFields[keyLabel] = opt ? (opt.text || el.value || '').trim().slice(0, 80) : String(el.value || '').slice(0, 80);
    } else if (String(el.value || '').trim()) {
      formFields[keyLabel] = String(el.value).trim().slice(0, 80);
    }
    if (Object.keys(formFields).length >= 25) break;
  }

  // Extract general document / viewer / downloadable link metadata
  const pdfEmbed = document.querySelector('embed[type*="pdf" i], object[type*="pdf" i], iframe[src*=".pdf" i]');
  const downloadLinks = [];
  for (const link of document.querySelectorAll('a[download], a[href$=".pdf" i], a[href$=".csv" i], a[href$=".txt" i], a[href$=".json" i], a[href$=".docx" i], a[href$=".xlsx" i]')) {
    if (!isVisible(link)) continue;
    downloadLinks.push({
      label: (link.innerText || link.getAttribute('download') || link.href || '').replace(/\s+/g, ' ').trim().slice(0, 100),
      href: String(link.href || '').slice(0, 300),
    });
    if (downloadLinks.length >= 8) break;
  }
  const headings = Array.from(document.querySelectorAll('main h1, main h2, article h1, article h2, h1, h2'))
    .filter((h) => isVisible(h))
    .map((h) => (h.innerText || '').replace(/\s+/g, ' ').trim().slice(0, 120))
    .filter(Boolean)
    .slice(0, 6);
  const documentInfo = {
    contentType: document.contentType || 'text/html',
    hasPdfViewer: Boolean(pdfEmbed || (document.contentType || '').toLowerCase().includes('pdf') || window.location.pathname.toLowerCase().endsWith('.pdf')),
    pdfSrc: pdfEmbed ? String(pdfEmbed.getAttribute('src') || pdfEmbed.getAttribute('data') || '').slice(0, 300) : '',
    downloadLinks,
    headings,
  };

  const hasPasswordField = Boolean(document.querySelector('input[type="password"]'));
  const hasCaptchaIframe = Boolean(
    document.querySelector('iframe[src*="recaptcha" i], iframe[src*="hcaptcha" i], iframe[src*="challenges.cloudflare" i], .g-recaptcha, .h-captcha')
  );

  const visibleText = (document.body ? document.body.innerText : '').slice(0, 6000);
  return {
    url: window.location.href,
    title: document.title || '',
    visibleText,
    elements,
    searchResults,
    cartSummary,
    formFields,
    documentInfo,
    modals,
    hasPasswordField,
    hasCaptchaIframe
  };
}
"""


def _extract_document_text_from_bytes(raw_bytes: bytes, filename: str = "") -> str:
    """Safely extract readable text preview from downloaded text, CSV, JSON, HTML, or PDF files."""
    if not raw_bytes:
        return ""
    lower_name = (filename or "").lower()
    is_pdf = lower_name.endswith(".pdf") or raw_bytes[:5] == b"%PDF-"
    if is_pdf:
        try:
            import io
            import pypdf  # type: ignore

            reader = pypdf.PdfReader(io.BytesIO(raw_bytes))
            pages = [p.extract_text() or "" for p in reader.pages[:10]]
            joined = "\n".join(pages).strip()
            if joined:
                return sanitize_web_content(joined, max_chars=2500)
        except Exception:
            pass
        extracted_chunks: list[str] = []
        chunks_to_scan: list[bytes] = [raw_bytes]
        for m in re.finditer(rb"stream\r?\n(.*?)\r?\nendstream", raw_bytes, flags=re.S):
            stream_data = m.group(1)
            try:
                chunks_to_scan.append(zlib.decompress(stream_data))
            except Exception:
                chunks_to_scan.append(stream_data)
        for chunk in chunks_to_scan:
            for lit in re.findall(rb"\(([^()]{2,200})\)\s*(?:Tj|'|\"|TJ)", chunk):
                try:
                    decoded = lit.decode("utf-8", errors="ignore").replace("\\(", "(").replace("\\)", ")").strip()
                    if decoded and any(c.isalnum() for c in decoded):
                        extracted_chunks.append(decoded)
                except Exception:
                    continue
        if extracted_chunks:
            return sanitize_web_content(" ".join(extracted_chunks), max_chars=2500)
        return ""

    try:
        text = raw_bytes[:200_000].decode("utf-8", errors="ignore")
    except Exception:
        return ""
    return sanitize_web_content(text, max_chars=2500)


class PlaywrightEdgeDriver(BrowserDriver):
    """Persistent Playwright-backed browser driver using Edge/Chrome persistent profile or CDP attach."""

    def __init__(
        self,
        *,
        owner_id: str = "local",
        session_id: str | None = None,
        connection_mode: str = "auto",
        headless: bool | None = None,
        channel: str | None = None,
        user_data_dir: str | None = None,
        profile_dir: str | None = None,
        cdp_url: str | None = None,
        use_persistent_profile: bool = True,
        timeout_ms: int = 12000,
    ) -> None:
        settings = get_settings()
        if headless is None:
            env_hl = os.environ.get("HEY_LUCK_BROWSER_HEADLESS", "").strip().lower()
            headless = (env_hl in ("1", "true", "yes")) if env_hl else bool(settings.browser_headless)
        self._headless = bool(headless)
        self._owner_id = re.sub(r"[^a-zA-Z0-9_-]", "_", (owner_id or "local").strip() or "local")
        clean_sid = (session_id or "").strip()
        self._session_id = re.sub(r"[^a-zA-Z0-9_-]", "_", clean_sid) if clean_sid else ""
        self._connection_mode = (connection_mode or "auto").strip().lower()
        self._channel = (
            channel
            or os.environ.get("HEY_LUCK_BROWSER_CHANNEL", "").strip()
            or settings.browser_channel
            or "msedge"
        ).strip()
        resolved_cdp = (
            cdp_url
            if cdp_url is not None
            else (
                os.environ.get("HEY_LUCK_BROWSER_CDP_URL", "").strip()
                or settings.browser_cdp_url
            )
        ).strip()
        if self._connection_mode == "managed_profile" and cdp_url is None:
            resolved_cdp = ""
        self._cdp_url = resolved_cdp
        self._profile_dir = (
            profile_dir
            if profile_dir is not None
            else (
                os.environ.get("HEY_LUCK_BROWSER_PROFILE_DIR", "").strip()
                or settings.browser_profile_dir
            )
        ).strip()
        raw_user_data = (
            user_data_dir
            if user_data_dir is not None
            else (
                os.environ.get("HEY_LUCK_BROWSER_USER_DATA_DIR", "").strip()
                or settings.browser_user_data_dir
            )
        ).strip()
        is_isolated_named_session = bool(
            self._session_id and self._session_id not in ("default", f"default_{self._owner_id}")
        )
        if raw_user_data:
            base_dir = Path(raw_user_data).expanduser()
            self._user_data_dir: Path | None = (base_dir / self._session_id) if is_isolated_named_session else base_dir
        elif use_persistent_profile:
            if is_isolated_named_session:
                self._user_data_dir = (
                    PROJECT_ROOT / settings.data_dir / "browser_profile" / self._owner_id / self._session_id
                )
            else:
                self._user_data_dir = PROJECT_ROOT / settings.data_dir / "browser_profile" / self._owner_id
        else:
            self._user_data_dir = None
        self._download_dir = (
            PROJECT_ROOT
            / settings.data_dir
            / "browser_downloads"
            / self._owner_id
            / (self._session_id or "default")
        )
        self._use_persistent_profile = bool(use_persistent_profile and self._user_data_dir is not None)
        self._attached_over_cdp = False
        self._timeout_ms = timeout_ms
        self._op_lock = threading.Lock()
        # Playwright sync API objects MUST stay on a single clean OS thread with no foreign asyncio loop.
        self._executor = self._create_worker_executor()
        self._pw: Any = None
        self._browser: Any = None
        self._context: Any = None
        self._tabs: dict[str, Any] = {}
        self._tab_order: list[str] = []
        self._page_to_tab_id: dict[int, str] = {}
        self._listened_page_ids: set[int] = set()
        self._active_tab_id: str | None = None
        self._dialog_messages: list[str] = []
        self._pending_downloads: list[Any] = []
        self._downloads: list[dict[str, Any]] = []
        self._last_elements_by_page: dict[int, dict[str, PageElementInfo]] = {}
        self._closed = False
        self._lock = threading.RLock()

    @staticmethod
    def _worker_init() -> None:
        """Ensure Playwright worker thread has no inherited asyncio running loop."""
        try:
            asyncio.set_event_loop(None)
        except Exception:
            pass

    def _create_worker_executor(self) -> concurrent.futures.ThreadPoolExecutor:
        return concurrent.futures.ThreadPoolExecutor(
            max_workers=1,
            thread_name_prefix="PlaywrightEdgeWorker",
            initializer=self._worker_init,
        )

    @property
    def attached_over_cdp(self) -> bool:
        return self._attached_over_cdp

    @property
    def cdp_url(self) -> str:
        return self._cdp_url

    def _run(self, fn: Any, *args: Any, **kwargs: Any) -> Any:
        with self._op_lock:
            with self._lock:
                if self._closed:
                    raise RuntimeError("Browser driver has been closed.")
                executor = self._executor
            timeout_sec = max(20.0, (self._timeout_ms / 1000.0) + 10.0)
            fut = executor.submit(fn, *args, **kwargs)
            try:
                return fut.result(timeout=timeout_sec)
            except concurrent.futures.TimeoutError as exc:
                # Recycle wedged worker executor cleanly without killing user's external CDP Edge
                with self._lock:
                    if self._attached_over_cdp:
                        self._context = None
                        self._browser = None
                        self._pw = None
                        self._tabs.clear()
                        self._tab_order.clear()
                        self._page_to_tab_id.clear()
                        self._listened_page_ids.clear()
                        self._active_tab_id = None
                    try:
                        self._executor.shutdown(wait=False)
                    except Exception:
                        pass
                    self._executor = self._create_worker_executor()
                raise TimeoutError(f"Browser operation timed out after {timeout_sec:.0f}s.") from exc

    def _is_context_alive_on_thread(self) -> bool:
        if self._context is None:
            return False
        if self._browser is not None:
            try:
                if not self._browser.is_connected():
                    return False
            except Exception:
                return False
        try:
            _ = self._context.pages
            return True
        except Exception:
            return False

    def _adopt_existing_pages_on_thread(self, *, select_preferred: bool = False) -> Any | None:
        """Discover existing tabs in the attached context without creating unnecessary blank tabs."""
        if self._context is None:
            return None
        try:
            raw_pages = [p for p in (getattr(self._context, "pages", []) or []) if not p.is_closed()]
        except Exception:
            return None

        usable_pages: list[Any] = []
        for p in raw_pages:
            try:
                p_url = str(p.url or "")
            except Exception:
                p_url = ""
            if p_url.startswith(("devtools://", "edge://devtools", "chrome-extension://")):
                continue
            usable_pages.append(p)
        if not usable_pages and raw_pages:
            usable_pages = raw_pages

        alive_tids: list[str] = []
        for p in usable_pages:
            pid = id(p)
            tid = self._page_to_tab_id.get(pid)
            if not tid:
                tid = f"tab_{uuid.uuid4().hex[:6]}"
                self._page_to_tab_id[pid] = tid
            self._tabs[tid] = p
            self._attach_page_listeners(tid, p)
            alive_tids.append(tid)

        # Prune closed/stale tabs that are no longer in usable_pages
        for old_tid in list(self._tabs.keys()):
            if old_tid not in alive_tids:
                self._tabs.pop(old_tid, None)
        self._tab_order = alive_tids

        if not alive_tids:
            self._active_tab_id = None
            return None

        if select_preferred or self._active_tab_id not in alive_tids:
            # Prefer a non-blank HTTP/HTTPS page over about:blank / edge://newtab when adopting
            preferred_tid = alive_tids[0]
            for tid in alive_tids:
                try:
                    u = str(self._tabs[tid].url or "")
                except Exception:
                    u = ""
                if u.startswith(("http://", "https://")):
                    preferred_tid = tid
                    break
            self._active_tab_id = preferred_tid
        return self._tabs[self._active_tab_id]

    def _ensure_browser_on_thread(self) -> Any:
        if self._is_context_alive_on_thread():
            if self._attached_over_cdp:
                adopted = self._adopt_existing_pages_on_thread(select_preferred=False)
                if adopted is not None:
                    return adopted
            else:
                alive = [tid for tid in self._tab_order if tid in self._tabs and not self._tabs[tid].is_closed()]
                if alive:
                    self._tab_order = alive
                    if self._active_tab_id not in alive:
                        self._active_tab_id = alive[-1]
                    return self._tabs[self._active_tab_id]
            if self._attached_over_cdp or self._use_persistent_profile:
                return self._create_tab_on_thread()
            self._cleanup_on_thread()

        # Always tear down any prior Playwright instance/event loop on this thread before restarting
        if self._pw is not None or self._browser is not None or self._context is not None:
            self._cleanup_on_thread()

        from playwright.sync_api import sync_playwright

        self._pw = sync_playwright().start()
        self._attached_over_cdp = False
        launch_args = ["--disable-blink-features=AutomationControlled"]
        if self._profile_dir:
            launch_args.append(f"--profile-directory={self._profile_dir}")

        if self._cdp_url or self._connection_mode == "user_edge_cdp":
            target_cdp = self._cdp_url or "http://127.0.0.1:9222"
            ok, norm_cdp, err = is_loopback_cdp_url(target_cdp)
            if not ok:
                self._cleanup_on_thread()
                raise BrowserConnectionError(f"Invalid Edge CDP endpoint: {err}")
            try:
                connect_target = _resolve_cdp_ws_endpoint(norm_cdp)
                self._browser = self._pw.chromium.connect_over_cdp(connect_target)
            except Exception as exc:
                self._cleanup_on_thread()
                raise BrowserConnectionError(
                    f"Could not connect to existing Microsoft Edge at {norm_cdp} ({exc}). "
                    + _EDGE_SETUP_INSTRUCTIONS.format(cdp_url=norm_cdp)
                ) from exc
            self._attached_over_cdp = True
            contexts = list(getattr(self._browser, "contexts", []) or [])
            if contexts:
                self._context = contexts[0]
            else:
                self._context = self._browser.new_context(
                    viewport={"width": 1280, "height": 800},
                    accept_downloads=True,
                )
            try:
                self._context.set_default_timeout(self._timeout_ms)
            except Exception:
                pass
            self._tabs.clear()
            self._tab_order.clear()
            self._page_to_tab_id.clear()
            self._listened_page_ids.clear()
            adopted = self._adopt_existing_pages_on_thread(select_preferred=True)
            if adopted is not None:
                return adopted
            return self._create_tab_on_thread()

        if self._use_persistent_profile and self._user_data_dir is not None:
            self._user_data_dir.mkdir(parents=True, exist_ok=True)
            persistent_kwargs: dict[str, Any] = {
                "headless": self._headless,
                "viewport": {"width": 1280, "height": 800},
                "accept_downloads": True,
                "args": launch_args,
            }
            try:
                self._context = self._pw.chromium.launch_persistent_context(
                    user_data_dir=str(self._user_data_dir),
                    channel=self._channel,
                    **persistent_kwargs,
                )
            except Exception as exc:
                low_err = str(exc).lower()
                if any(k in low_err for k in ("processsingleton", "already in use", "singletonlock", "user data directory")):
                    raise RuntimeError(
                        f"Browser profile '{self._user_data_dir}' is locked by an already-open browser window. "
                        "Close that browser window, use Hey Luck's dedicated persistent profile, or set HEY_LUCK_BROWSER_CDP_URL."
                    ) from exc
                logger.warning(
                    "Playwright persistent launch with channel='%s' failed (%s); falling back to default chromium.",
                    self._channel,
                    exc,
                )
                self._context = self._pw.chromium.launch_persistent_context(
                    user_data_dir=str(self._user_data_dir),
                    **persistent_kwargs,
                )
            self._browser = getattr(self._context, "browser", None)
            self._context.set_default_timeout(self._timeout_ms)
            self._tabs.clear()
            self._tab_order.clear()
            existing_pages = [p for p in (getattr(self._context, "pages", []) or []) if not p.is_closed()]
            if existing_pages:
                for p in existing_pages:
                    tid = f"tab_{uuid.uuid4().hex[:6]}"
                    self._tabs[tid] = p
                    self._tab_order.append(tid)
                    self._attach_page_listeners(tid, p)
                self._active_tab_id = self._tab_order[0]
                return self._tabs[self._active_tab_id]
            return self._create_tab_on_thread()

        launch_kwargs: dict[str, Any] = {
            "headless": self._headless,
            "args": launch_args,
        }
        try:
            self._browser = self._pw.chromium.launch(channel=self._channel, **launch_kwargs)
        except Exception as exc:
            logger.warning("Playwright launch with channel='%s' failed (%s); falling back to default chromium.", self._channel, exc)
            self._browser = self._pw.chromium.launch(**launch_kwargs)

        self._context = self._browser.new_context(
            viewport={"width": 1280, "height": 800},
            accept_downloads=True,
        )
        self._context.set_default_timeout(self._timeout_ms)
        self._tabs.clear()
        self._tab_order.clear()
        return self._create_tab_on_thread()

    def _attach_page_listeners(self, tab_id: str, page: Any) -> None:
        pid = id(page)
        if pid in self._listened_page_ids:
            return
        self._listened_page_ids.add(pid)

        def _on_dialog(dialog: Any) -> None:
            try:
                msg = f"[{dialog.type}] {dialog.message}"
                self._dialog_messages.append(msg[:240])
                dialog.dismiss()
            except Exception:
                pass

        def _on_popup(popup_page: Any) -> None:
            try:
                new_tid = f"tab_{uuid.uuid4().hex[:6]}"
                self._tabs[new_tid] = popup_page
                self._tab_order.append(new_tid)
                self._active_tab_id = new_tid
                self._attach_page_listeners(new_tid, popup_page)
            except Exception:
                pass

        def _on_download(download: Any) -> None:
            try:
                self._pending_downloads.append(download)
            except Exception:
                pass

        page.on("dialog", _on_dialog)
        page.on("popup", _on_popup)
        page.on("download", _on_download)

    def _flush_pending_downloads_on_thread(self) -> None:
        if not self._pending_downloads:
            return
        pending = list(self._pending_downloads)
        self._pending_downloads.clear()
        for download in pending:
            try:
                suggested = str(getattr(download, "suggested_filename", "") or "download.bin")
                safe_name = re.sub(r"[^a-zA-Z0-9._-]", "_", Path(suggested).name) or "download.bin"
                self._download_dir.mkdir(parents=True, exist_ok=True)
                target_path = (self._download_dir / f"{uuid.uuid4().hex[:8]}_{safe_name}").resolve()
                if self._download_dir.resolve() not in target_path.parents:
                    continue
                download.save_as(str(target_path))
                if target_path.exists():
                    raw_bytes = target_path.read_bytes()
                    size_bytes = len(raw_bytes)
                    if size_bytes > 15 * 1024 * 1024:
                        target_path.unlink(missing_ok=True)
                        continue
                    preview = _extract_document_text_from_bytes(raw_bytes, safe_name)
                    self._downloads.append(
                        {
                            "filename": safe_name,
                            "path": str(target_path),
                            "url": str(getattr(download, "url", "") or ""),
                            "size_bytes": size_bytes,
                            "extracted_preview": preview[:1200],
                        }
                    )
                    if len(self._downloads) > 15:
                        self._downloads = self._downloads[-15:]
            except Exception as exc:
                logger.debug("Download handler warning: %s", exc)

    def _create_tab_on_thread(self) -> Any:
        page = self._context.new_page()
        tid = f"tab_{uuid.uuid4().hex[:6]}"
        self._page_to_tab_id[id(page)] = tid
        self._tabs[tid] = page
        self._tab_order.append(tid)
        self._active_tab_id = tid
        self._attach_page_listeners(tid, page)
        return page

    def _get_active_page_on_thread(self) -> Any:
        return self._ensure_browser_on_thread()

    def _list_tabs_on_thread(self) -> tuple[list[BrowserTabInfo], str | None]:
        if self._attached_over_cdp and self._is_context_alive_on_thread():
            self._adopt_existing_pages_on_thread(select_preferred=False)
        tabs_info: list[BrowserTabInfo] = []
        alive_order: list[str] = []
        for tid in self._tab_order:
            page = self._tabs.get(tid)
            if page is None or page.is_closed():
                self._tabs.pop(tid, None)
                continue
            alive_order.append(tid)
            try:
                url = page.url or "about:blank"
            except Exception:
                url = "about:blank"
            try:
                title = page.title() or ""
            except Exception:
                title = ""
            tabs_info.append(
                BrowserTabInfo(
                    tab_id=tid,
                    url=url,
                    title=title,
                    is_active=(tid == self._active_tab_id),
                )
            )
        self._tab_order = alive_order
        if self._active_tab_id not in alive_order:
            self._active_tab_id = alive_order[-1] if alive_order else None
            for t in tabs_info:
                t.is_active = t.tab_id == self._active_tab_id
        return tabs_info, self._active_tab_id

    def _inspect_page_on_thread(
        self,
        page: Any,
        *,
        include_screenshot: bool = False,
        annotate_refs: bool = True,
    ) -> PageObservation:
        try:
            page.wait_for_load_state("domcontentloaded", timeout=min(4000, self._timeout_ms))
        except Exception:
            pass
        self._flush_pending_downloads_on_thread()

        raw = page.evaluate(_DOM_INSPECT_SCRIPT, annotate_refs)
        elements = [
            PageElementInfo(
                ref=str(el.get("ref") or ""),
                role=str(el.get("role") or "element"),
                name=sanitize_web_content(str(el.get("name") or ""), max_chars=140),
                text=sanitize_web_content(str(el.get("text") or ""), max_chars=140),
                placeholder=sanitize_web_content(str(el.get("placeholder") or ""), max_chars=100),
                value=sanitize_web_content(str(el.get("value") or ""), max_chars=120),
                href=str(el.get("href") or ""),
                container_text=sanitize_web_content(str(el.get("containerText") or ""), max_chars=140),
                disabled=bool(el.get("disabled", False)),
                tag=str(el.get("tag") or ""),
                checked=el.get("checked"),
            )
            for el in (raw.get("elements") or [])
        ]
        if annotate_refs:
            self._last_elements_by_page[id(page)] = {
                el.ref.lower(): el for el in elements if el.ref
            }
        results = [
            SearchResultItem(
                index=int(item.get("index") or i + 1),
                title=sanitize_web_content(str(item.get("title") or ""), max_chars=140),
                subtitle=sanitize_web_content(str(item.get("subtitle") or ""), max_chars=180),
                url=str(item.get("url") or ""),
                element_ref=str(item.get("element_ref") or ""),
                price=sanitize_web_content(str(item.get("price") or ""), max_chars=40),
                rating=sanitize_web_content(str(item.get("rating") or ""), max_chars=30),
            )
            for i, item in enumerate(raw.get("searchResults") or [])
        ]

        visible_clean = sanitize_web_content(str(raw.get("visibleText") or ""), max_chars=3500)
        has_gate, gate_reason = detect_gate_or_captcha(
            visible_text=visible_clean,
            has_password_field=bool(raw.get("hasPasswordField", False)),
            has_captcha_iframe=bool(raw.get("hasCaptchaIframe", False)),
        )

        modals = [sanitize_web_content(str(m), max_chars=300) for m in (raw.get("modals") or [])]
        if self._dialog_messages:
            modals.extend(self._dialog_messages[-3:])
            self._dialog_messages.clear()

        raw_cart = raw.get("cartSummary") or {}
        cart_clean: dict[str, Any] = {}
        if isinstance(raw_cart, dict) and raw_cart:
            if raw_cart.get("text"):
                cart_clean["text"] = sanitize_web_content(str(raw_cart["text"]), max_chars=600)
            if raw_cart.get("items"):
                cart_clean["items"] = [
                    sanitize_web_content(str(it), max_chars=140) for it in raw_cart["items"]
                ]
            if raw_cart.get("total"):
                cart_clean["total"] = sanitize_web_content(str(raw_cart["total"]), max_chars=60)

        raw_forms = raw.get("formFields") or {}
        form_clean: dict[str, Any] = {}
        if isinstance(raw_forms, dict):
            for k, v in list(raw_forms.items())[:25]:
                clean_k = sanitize_web_content(str(k), max_chars=60)
                if clean_k:
                    form_clean[clean_k] = v if isinstance(v, bool) else sanitize_web_content(str(v), max_chars=100)

        raw_doc = raw.get("documentInfo") or {}
        doc_clean: dict[str, Any] = {}
        if isinstance(raw_doc, dict):
            doc_clean = {
                "contentType": str(raw_doc.get("contentType") or "text/html")[:80],
                "hasPdfViewer": bool(raw_doc.get("hasPdfViewer", False)),
                "pdfSrc": str(raw_doc.get("pdfSrc") or "")[:300],
                "downloadLinks": [
                    {
                        "label": sanitize_web_content(str(item.get("label") or ""), max_chars=100),
                        "href": str(item.get("href") or "")[:300],
                    }
                    for item in (raw_doc.get("downloadLinks") or [])[:8]
                    if isinstance(item, dict)
                ],
                "headings": [
                    sanitize_web_content(str(h), max_chars=120)
                    for h in (raw_doc.get("headings") or [])[:6]
                ],
            }

        shot_b64: str | None = None
        if include_screenshot:
            try:
                png_bytes = page.screenshot(type="jpeg", quality=65, full_page=False)
                shot_b64 = base64.b64encode(png_bytes).decode("ascii")
            except Exception as exc:
                logger.debug("Screenshot capture warning: %s", exc)

        return PageObservation(
            url=str(raw.get("url") or page.url or "about:blank"),
            title=sanitize_web_content(str(raw.get("title") or ""), max_chars=200),
            visible_text=visible_clean,
            elements=elements,
            search_results=results,
            cart_summary=cart_clean,
            form_fields=form_clean,
            document_info=doc_clean,
            downloads=list(self._downloads),
            modals=modals,
            has_captcha_or_auth_gate=has_gate,
            captcha_or_auth_reason=gate_reason,
            screenshot_b64=shot_b64,
        )

    def _pick_best_locator(self, candidate_loc: Any) -> Any | None:
        """Select the first visible candidate when multiple matches exist."""
        try:
            cnt = candidate_loc.count()
        except Exception:
            return None
        if not isinstance(cnt, int) or cnt <= 0:
            return None
        if cnt == 1:
            return candidate_loc.first
        limit = min(cnt, 8)
        for i in range(limit):
            item = candidate_loc.nth(i)
            try:
                if item.is_visible():
                    return item
            except Exception:
                return item
        return candidate_loc.first

    def _find_container_scope_on_thread(self, page: Any, container: str) -> Any | None:
        clean_ctx = (container or "").strip()
        if not clean_ctx:
            return None
        pattern = re.compile(re.escape(clean_ctx), re.I)
        card_selectors = (
            '[data-result-item], [data-testid*="card"], [data-testid*="item"], '
            '.menu-item, .dish-card, .product-card, .restaurant-card, '
            '[role="listitem"], [role="dialog"], article, li, tr'
        )
        try:
            matches = page.locator(card_selectors).filter(has_text=pattern)
            cnt = matches.count()
            if isinstance(cnt, int) and cnt > 0:
                best = None
                best_len = 10**9
                for i in range(min(cnt, 10)):
                    cand = matches.nth(i)
                    try:
                        if not cand.is_visible():
                            continue
                        txt_len = len(cand.inner_text(timeout=500) or "")
                        if txt_len < best_len:
                            best_len = txt_len
                            best = cand
                    except Exception:
                        if best is None:
                            best = cand
                if best is not None:
                    return best
        except Exception:
            pass

        # Fallback: mark tightest visible div/section matching container text
        try:
            marked = page.evaluate(
                """(ctxText) => {
                  const needle = (ctxText || '').toLowerCase();
                  if (!needle) return false;
                  let best = null;
                  let bestLen = 1e9;
                  for (const el of document.querySelectorAll('div, section, article, li, tr')) {
                    const st = window.getComputedStyle(el);
                    if (!st || st.display === 'none' || st.visibility === 'hidden') continue;
                    const txt = (el.innerText || '').trim();
                    if (!txt || txt.length > 900) continue;
                    if (txt.toLowerCase().includes(needle) && txt.length < bestLen) {
                      best = el;
                      bestLen = txt.length;
                    }
                  }
                  if (!best) return false;
                  for (const prev of document.querySelectorAll('[data-hlk-scope]')) {
                    prev.removeAttribute('data-hlk-scope');
                  }
                  best.setAttribute('data-hlk-scope', 'active');
                  return true;
                }""",
                clean_ctx,
            )
            if marked is True:
                return page.locator('[data-hlk-scope="active"]').first
        except Exception:
            pass
        return None

    def _resolve_in_scope_on_thread(self, scope: Any, clean: str) -> Any | None:
        for role in ("button", "link", "textbox", "searchbox", "combobox", "menuitem", "option", "tab", "checkbox", "radio"):
            try:
                loc = self._pick_best_locator(scope.get_by_role(role, name=clean, exact=False))
                if loc is not None:
                    return loc
            except Exception:
                pass

        for getter_name in ("get_by_label", "get_by_placeholder", "get_by_text"):
            getter = getattr(scope, getter_name, None)
            if getter is None:
                continue
            try:
                loc = self._pick_best_locator(getter(clean, exact=False))
                if loc is not None:
                    return loc
            except Exception:
                pass

        try:
            loc = self._pick_best_locator(scope.locator(clean))
            if loc is not None:
                return loc
        except Exception:
            pass
        return None

    def _resolve_locator_on_thread(self, page: Any, target: str, *, container: str = "") -> Any:
        raw_target = (target or "").strip()
        clean_container = (container or "").strip()
        if " >> " in raw_target and not clean_container:
            ctx_part, tgt_part = raw_target.split(" >> ", 1)
            clean_container = ctx_part.strip()
            clean = tgt_part.strip()
        else:
            clean = raw_target
        if not clean:
            raise ValueError("Target element reference or label cannot be empty.")

        cached_map = self._last_elements_by_page.get(id(page), {})
        cached_info = cached_map.get(clean.lower()) if clean.lower().startswith("e") and clean[1:].isdigit() else None

        # 1. Exact semantic ref handle assigned during inspect_page (e.g. "e3")
        if clean.lower().startswith("e") and clean[1:].isdigit() and not clean_container:
            loc = page.locator(f'[data-hlk-ref="{clean.lower()}"]').first
            try:
                if loc.count() > 0:
                    return loc
            except Exception:
                pass
            # Ref became stale after SPA re-render: re-resolve semantically from cached snapshot!
            if cached_info is not None:
                fallback_container = cached_info.container_text[:60] if cached_info.container_text else ""
                fallback_name = cached_info.name or cached_info.text or cached_info.placeholder
                if fallback_name:
                    if fallback_container:
                        c_scope = self._find_container_scope_on_thread(page, fallback_container)
                        if c_scope is not None:
                            scoped_loc = self._resolve_in_scope_on_thread(c_scope, fallback_name)
                            if scoped_loc is not None:
                                return scoped_loc
                    sem_loc = self._resolve_in_scope_on_thread(page, fallback_name)
                    if sem_loc is not None:
                        return sem_loc

        # 2. Container-scoped targeting (disambiguates repeated controls like multiple "ADD" buttons)
        effective_container = clean_container or (cached_info.container_text[:60] if cached_info and cached_info.container_text else "")
        if effective_container:
            target_label = clean
            if cached_info is not None:
                target_label = cached_info.name or cached_info.text or cached_info.placeholder or clean
            c_scope = self._find_container_scope_on_thread(page, effective_container)
            if c_scope is not None:
                if clean.lower().startswith("e") and clean[1:].isdigit():
                    ref_in_scope = c_scope.locator(f'[data-hlk-ref="{clean.lower()}"]').first
                    try:
                        if ref_in_scope.count() > 0:
                            return ref_in_scope
                    except Exception:
                        pass
                scoped_loc = self._resolve_in_scope_on_thread(c_scope, target_label)
                if scoped_loc is not None:
                    return scoped_loc

        # 3. Page-wide semantic accessibility / label / placeholder / text / CSS lookup
        found = self._resolve_in_scope_on_thread(page, clean)
        if found is not None:
            return found

        raise LookupError(f"Could not find interactive element matching '{clean}' on the current page.")

    def _dismiss_blocking_overlay_on_thread(self, page: Any) -> bool:
        """Attempt non-destructive dismissal of overlays/popups blocking pointer clicks."""
        dismissed = False
        try:
            page.keyboard.press("Escape")
            page.wait_for_timeout(150)
            dismissed = True
        except Exception:
            pass
        for label in ("Close", "Dismiss", "Got it", "Not now", "Skip", "No thanks", "×", "✕"):
            try:
                btn = self._pick_best_locator(
                    page.locator('[role="dialog"], .modal, [class*="modal" i], [class*="overlay" i], [class*="drawer" i]')
                    .get_by_role("button", name=label, exact=False)
                )
                if btn is None:
                    btn = self._pick_best_locator(page.get_by_role("button", name=label, exact=True))
                if btn is not None:
                    btn.click(timeout=1500)
                    page.wait_for_timeout(150)
                    return True
            except Exception:
                continue
        return dismissed

    def _read_input_value_on_thread(self, page: Any, loc: Any) -> str:
        try:
            val = loc.input_value(timeout=1500)
            if val is not None:
                return str(val)
        except Exception:
            pass
        try:
            val2 = loc.evaluate(
                "el => el && el.isContentEditable ? (el.innerText || el.textContent || '') : (el && el.value !== undefined ? el.value : (el ? (el.textContent || '') : ''))"
            )
            if isinstance(val2, str):
                return val2
        except Exception:
            pass
        try:
            txt = loc.inner_text(timeout=1000)
            if isinstance(txt, str):
                return txt
        except Exception:
            pass
        return ""

    def _cleanup_on_thread(self) -> None:
        if self._attached_over_cdp:
            # Detach cleanly without closing the user's running external browser window.
            for obj, method in ((self._browser, "close"), (self._pw, "stop")):
                if obj is not None:
                    try:
                        getattr(obj, method)()
                    except Exception:
                        pass
        else:
            for obj, method in ((self._context, "close"), (self._browser, "close"), (self._pw, "stop")):
                if obj is not None:
                    try:
                        getattr(obj, method)()
                    except Exception:
                        pass
        self._tabs.clear()
        self._tab_order.clear()
        self._page_to_tab_id.clear()
        self._listened_page_ids.clear()
        self._active_tab_id = None
        self._context = None
        self._browser = None
        self._pw = None
        self._attached_over_cdp = False

    def disconnect(self) -> None:
        """Detach cleanly from the active browser connection without closing external user Edge."""
        with self._lock:
            if self._closed:
                return
        try:
            self._run(self._cleanup_on_thread)
        except Exception:
            pass

    def connect_existing(self, cdp_url: str | None = None) -> BrowserActionResult:
        """Explicitly connect/re-attach to existing authorized Edge and discover open tabs."""
        if cdp_url:
            self._cdp_url = cdp_url.strip()
        self._connection_mode = "user_edge_cdp"

        def _op() -> BrowserActionResult:
            page = self._ensure_browser_on_thread()
            obs = self._inspect_page_on_thread(page, include_screenshot=True)
            tabs, active_id = self._list_tabs_on_thread()
            return BrowserActionResult(
                success=True,
                verified=True,
                url=obs.url,
                title=obs.title,
                message=f"Connected to Microsoft Edge ({len(tabs)} open tab{'s' if len(tabs) != 1 else ''})",
                observation=obs,
                tabs=tabs,
                active_tab_id=active_id,
            )

        try:
            return self._run(_op)
        except Exception as exc:
            return BrowserActionResult(success=False, verified=False, error=str(exc))

    def is_connected(self) -> bool:
        if self._closed or self._context is None:
            return False
        try:
            return bool(self._run(self._is_context_alive_on_thread))
        except Exception:
            return False

    def open_url(self, url: str, *, new_tab: bool = False) -> BrowserActionResult:
        ok, normalized, err = validate_browser_url(url)
        if not ok:
            return BrowserActionResult(success=False, verified=False, error=err)

        def _op() -> BrowserActionResult:
            page = self._ensure_browser_on_thread()
            if new_tab and page.url not in ("about:blank", ""):
                page = self._create_tab_on_thread()
            before_dl_count = len(self._downloads)
            try:
                page.goto(normalized, wait_until="domcontentloaded")
            except Exception as nav_exc:
                if "download is starting" not in str(nav_exc).lower():
                    raise
                page.wait_for_timeout(350)
            obs = self._inspect_page_on_thread(page, include_screenshot=True)
            tabs, active_id = self._list_tabs_on_thread()
            download_triggered = len(self._downloads) > before_dl_count
            return BrowserActionResult(
                success=True,
                verified=bool((obs.url and obs.url != "about:blank") or download_triggered),
                url=obs.url,
                title=obs.title,
                message=(
                    f"Downloaded file from {normalized}"
                    if download_triggered
                    else f"Opened {obs.title or obs.url}"
                ),
                observation=obs,
                tabs=tabs,
                active_tab_id=active_id,
            )

        try:
            return self._run(_op)
        except Exception as exc:
            return BrowserActionResult(success=False, verified=False, error=f"Failed to open URL '{normalized}': {exc}")

    def inspect_page(self, *, include_screenshot: bool = False) -> BrowserActionResult:
        def _op() -> BrowserActionResult:
            page = self._get_active_page_on_thread()
            obs = self._inspect_page_on_thread(page, include_screenshot=include_screenshot)
            tabs, active_id = self._list_tabs_on_thread()
            return BrowserActionResult(
                success=True,
                verified=True,
                url=obs.url,
                title=obs.title,
                message=f"Inspected page '{obs.title or obs.url}'",
                observation=obs,
                tabs=tabs,
                active_tab_id=active_id,
            )

        try:
            return self._run(_op)
        except Exception as exc:
            return BrowserActionResult(success=False, verified=False, error=f"Page inspection failed: {exc}")

    def click(self, target: str, *, container: str = "") -> BrowserActionResult:
        def _op() -> BrowserActionResult:
            from backend.tools.task_verifier import TaskVerifier

            page = self._get_active_page_on_thread()
            before_url = page.url
            before_dl_count = len(self._downloads)
            # Never renumber data-hlk-ref attributes before resolving an eN ref
            before_obs = self._inspect_page_on_thread(
                page,
                include_screenshot=False,
                annotate_refs=False,
            )
            before_checked = {el.ref: el.checked for el in before_obs.elements if el.checked is not None}
            before_forms = dict(before_obs.form_fields)
            loc = self._resolve_locator_on_thread(page, target, container=container)
            try:
                loc.scroll_into_view_if_needed(timeout=3000)
            except Exception:
                pass
            try:
                loc.click(timeout=5000)
            except Exception as click_exc:
                err_low = str(click_exc).lower()
                if any(
                    hint in err_low
                    for hint in ("intercept", "obscur", "pointer", "timeout", "another element")
                ):
                    self._dismiss_blocking_overlay_on_thread(page)
                    loc = self._resolve_locator_on_thread(page, target, container=container)
                    try:
                        loc.evaluate("el => el && el.scrollIntoView({block: 'center', inline: 'nearest'})")
                    except Exception:
                        pass
                    loc.click(timeout=5000)
                else:
                    raise
            try:
                page.wait_for_load_state("domcontentloaded", timeout=2500)
            except Exception:
                pass
            page.wait_for_timeout(180)
            # If popup opened, active page may have switched inside _on_popup
            active_page = self._tabs.get(self._active_tab_id or "", page)
            if active_page.is_closed():
                active_page = page
            after_obs = self._inspect_page_on_thread(
                active_page,
                include_screenshot=True,
                annotate_refs=True,
            )
            tabs, active_id = self._list_tabs_on_thread()
            v_res = TaskVerifier.verify_browser_dom_change(
                action=f"click:{target}",
                before_url=before_url,
                after_url=after_obs.url,
                before_text=before_obs.visible_text,
                after_text=after_obs.visible_text,
                before_cart=before_obs.cart_summary,
                after_cart=after_obs.cart_summary,
                before_modals=before_obs.modals,
                after_modals=after_obs.modals,
                before_results_count=len(before_obs.search_results),
                after_results_count=len(after_obs.search_results),
                before_elements_count=len(before_obs.elements),
                after_elements_count=len(after_obs.elements),
            )
            after_checked = {el.ref: el.checked for el in after_obs.elements if el.checked is not None}
            checked_changed = after_checked != before_checked
            form_changed = after_obs.form_fields != before_forms
            download_triggered = len(self._downloads) > before_dl_count
            changed = bool(v_res.verified or checked_changed or form_changed or download_triggered)
            return BrowserActionResult(
                success=True,
                verified=changed,
                url=after_obs.url,
                title=after_obs.title,
                message=(
                    f"Clicked '{target}' -> navigated to {after_obs.url}"
                    if after_obs.url != before_url
                    else (
                        f"Clicked '{target}' and verified page update"
                        if changed
                        else f"Clicked '{target}' (DOM unchanged; unverified)"
                    )
                ),
                observation=after_obs,
                tabs=tabs,
                active_tab_id=active_id,
            )

        try:
            return self._run(_op)
        except Exception as exc:
            return BrowserActionResult(success=False, verified=False, error=f"Click on '{target}' failed: {exc}")

    def type_text(
        self,
        target: str,
        text: str,
        *,
        submit: bool = False,
        clear: bool = True,
        container: str = "",
    ) -> BrowserActionResult:
        def _op() -> BrowserActionResult:
            from backend.tools.task_verifier import TaskVerifier

            page = self._get_active_page_on_thread()
            before_obs = self._inspect_page_on_thread(
                page,
                include_screenshot=False,
                annotate_refs=False,
            )
            loc = self._resolve_locator_on_thread(page, target, container=container)
            try:
                loc.scroll_into_view_if_needed(timeout=3000)
            except Exception:
                pass

            # Support non-input search triggers/wrappers that reveal nested or focused inputs when clicked
            try:
                is_editable = loc.evaluate(
                    "el => Boolean(el && (el.tagName === 'INPUT' || el.tagName === 'TEXTAREA' || el.isContentEditable))"
                )
            except Exception:
                is_editable = True

            if is_editable is False:
                try:
                    loc.click(timeout=4000)
                    page.wait_for_timeout(150)
                except Exception:
                    pass
                editable_selector = (
                    'input:not([type="hidden"]), textarea, [contenteditable="true"], '
                    '[contenteditable=""], [role="textbox"], [role="searchbox"]'
                )
                nested = self._pick_best_locator(loc.locator(editable_selector))
                if nested is not None:
                    loc = nested
                else:
                    modal_inp = self._pick_best_locator(page.locator(f'[role="dialog"] {editable_selector}'))
                    if modal_inp is not None:
                        loc = modal_inp
                    else:
                        focused = self._pick_best_locator(page.locator(':focus'))
                        if focused is not None:
                            loc = focused

            # Fill with safe fallback to click-to-focus + keyboard typing for contenteditable / custom inputs
            if clear:
                try:
                    loc.fill(text, timeout=5000)
                except Exception:
                    loc.click(timeout=4000)
                    try:
                        page.keyboard.press("Control+A")
                        page.keyboard.press("Backspace")
                    except Exception:
                        pass
                    page.keyboard.type(text, delay=10)
            else:
                try:
                    loc.type(text, timeout=5000)
                except Exception:
                    loc.click(timeout=4000)
                    page.keyboard.type(text, delay=10)

            actual_val = self._read_input_value_on_thread(page, loc)
            if submit:
                try:
                    loc.press("Enter", timeout=3000)
                except Exception:
                    page.keyboard.press("Enter")
                try:
                    page.wait_for_load_state("domcontentloaded", timeout=3000)
                except Exception:
                    pass
                page.wait_for_timeout(200)
            obs = self._inspect_page_on_thread(
                page,
                include_screenshot=True,
                annotate_refs=True,
            )
            tabs, active_id = self._list_tabs_on_thread()
            input_matches = bool(text) and ((text in actual_val) or (actual_val.strip() == text.strip()))
            if submit:
                v_res = TaskVerifier.verify_browser_dom_change(
                    action=f"type_submit:{target}",
                    before_url=before_obs.url,
                    after_url=obs.url,
                    before_text=before_obs.visible_text,
                    after_text=obs.visible_text,
                    before_cart=before_obs.cart_summary,
                    after_cart=obs.cart_summary,
                    before_modals=before_obs.modals,
                    after_modals=obs.modals,
                    before_results_count=len(before_obs.search_results),
                    after_results_count=len(obs.search_results),
                    before_elements_count=len(before_obs.elements),
                    after_elements_count=len(obs.elements),
                )
                verified = v_res.verified
            else:
                verified = input_matches
            return BrowserActionResult(
                success=True,
                verified=verified,
                url=obs.url,
                title=obs.title,
                message=(
                    f"Entered text into '{target}'"
                    + (" and submitted" if submit else "")
                    + ("" if verified else " (outcome unverified)")
                ),
                observation=obs,
                tabs=tabs,
                active_tab_id=active_id,
            )

        try:
            return self._run(_op)
        except Exception as exc:
            return BrowserActionResult(success=False, verified=False, error=f"Typing into '{target}' failed: {exc}")

    def select_option(self, target: str, value: str, *, container: str = "") -> BrowserActionResult:
        def _op() -> BrowserActionResult:
            from backend.tools.task_verifier import TaskVerifier

            page = self._get_active_page_on_thread()
            before_obs = self._inspect_page_on_thread(
                page,
                include_screenshot=False,
                annotate_refs=False,
            )
            loc = self._resolve_locator_on_thread(page, target, container=container)
            try:
                tag_name = loc.evaluate("el => (el && el.tagName ? el.tagName.toLowerCase() : '')")
            except Exception:
                tag_name = "select"

            selected: Any = None
            if not isinstance(tag_name, str) or tag_name == "select":
                selected = loc.select_option(label=value, timeout=4000)
                if not selected:
                    selected = loc.select_option(value=value, timeout=4000)
            else:
                # Custom ARIA / React combobox dropdown: open trigger then pick option matching value
                loc.click(timeout=4000)
                page.wait_for_timeout(150)
                opt = self._pick_best_locator(
                    page.get_by_role("option", name=value, exact=False)
                )
                if opt is None:
                    opt = self._pick_best_locator(
                        page.locator('[role="listbox"] li, [role="menuitem"], .dropdown-item').filter(
                            has_text=re.compile(re.escape(value), re.I)
                        )
                    )
                if opt is None:
                    raise LookupError(f"Option '{value}' not found inside custom dropdown '{target}'.")
                opt.click(timeout=4000)
                page.wait_for_timeout(150)
                selected = [value]

            obs = self._inspect_page_on_thread(
                page,
                include_screenshot=True,
                annotate_refs=True,
            )
            tabs, active_id = self._list_tabs_on_thread()
            dom_res = TaskVerifier.verify_browser_dom_change(
                action=f"select:{target}",
                before_url=before_obs.url,
                after_url=obs.url,
                before_text=before_obs.visible_text,
                after_text=obs.visible_text,
                before_modals=before_obs.modals,
                after_modals=obs.modals,
                before_elements_count=len(before_obs.elements),
                after_elements_count=len(obs.elements),
            )
            verified = bool(selected) and (value.lower() in (obs.visible_text or "").lower() or dom_res.verified or isinstance(selected, list))
            return BrowserActionResult(
                success=True,
                verified=verified,
                url=obs.url,
                title=obs.title,
                message=f"Selected option '{value}' in '{target}'",
                observation=obs,
                tabs=tabs,
                active_tab_id=active_id,
            )

        try:
            return self._run(_op)
        except Exception as exc:
            return BrowserActionResult(success=False, verified=False, error=f"Selecting option '{value}' in '{target}' failed: {exc}")

    def scroll(self, direction: str = "down", amount: int = 500, *, target: str = "") -> BrowserActionResult:
        def _op() -> BrowserActionResult:
            from backend.tools.task_verifier import TaskVerifier

            page = self._get_active_page_on_thread()
            before_obs = self._inspect_page_on_thread(
                page,
                include_screenshot=False,
                annotate_refs=False,
            )
            dir_low = (direction or "down").strip().lower()
            amt = abs(int(amount or 500))
            clean_target = (target or "").strip()

            scroll_res = page.evaluate(
                """({dir, amt, targetSel}) => {
                  const canScroll = (el) => {
                    if (!el) return false;
                    const st = window.getComputedStyle(el);
                    if (!st || st.display === 'none' || st.visibility === 'hidden') return false;
                    const oy = (st.overflowY || '').toLowerCase();
                    return el.scrollHeight > el.clientHeight + 4 && (oy === 'auto' || oy === 'scroll' || oy === 'overlay' || el === document.scrollingElement);
                  };
                  const applyScroll = (el) => {
                    const before = el.scrollTop;
                    if (dir === 'top') el.scrollTop = 0;
                    else if (dir === 'bottom') el.scrollTop = el.scrollHeight;
                    else if (dir === 'up') el.scrollTop = Math.max(0, before - amt);
                    else el.scrollTop = Math.min(el.scrollHeight, before + amt);
                    return { moved: Math.abs(el.scrollTop - before) > 0, before, after: el.scrollTop };
                  };

                  if (targetSel) {
                    const explicit = document.querySelector(`[data-hlk-ref="${targetSel.toLowerCase()}"]`) || document.querySelector(targetSel);
                    if (explicit && explicit.scrollHeight > explicit.clientHeight + 4) {
                      return { ...applyScroll(explicit), target: 'explicit' };
                    }
                  }

                  // Try modal/dialog scrollable container first if visible
                  for (const dlg of document.querySelectorAll('[role="dialog"], dialog[open], .modal.show')) {
                    if (canScroll(dlg)) {
                      const r = applyScroll(dlg);
                      if (r.moved) return { ...r, target: 'modal' };
                    }
                    for (const child of dlg.querySelectorAll('*')) {
                      if (canScroll(child)) {
                        const r = applyScroll(child);
                        if (r.moved) return { ...r, target: 'modal-inner' };
                      }
                    }
                  }

                  // Try main window scrollingElement
                  const root = document.scrollingElement || document.documentElement || document.body;
                  if (root && root.scrollHeight > window.innerHeight + 4) {
                    const beforeY = window.scrollY || root.scrollTop;
                    if (dir === 'top') window.scrollTo(0, 0);
                    else if (dir === 'bottom') window.scrollTo(0, root.scrollHeight);
                    else if (dir === 'up') window.scrollBy(0, -amt);
                    else window.scrollBy(0, amt);
                    const afterY = window.scrollY || root.scrollTop;
                    if (Math.abs(afterY - beforeY) > 0) {
                      return { moved: true, before: beforeY, after: afterY, target: 'window' };
                    }
                  }

                  // Fallback: largest scrollable inner container on the page (fixed SPA layouts)
                  let best = null;
                  let bestArea = 0;
                  for (const el of document.querySelectorAll('div, main, section, ul, aside')) {
                    if (!canScroll(el)) continue;
                    const rect = el.getBoundingClientRect();
                    const area = rect.width * rect.height;
                    if (area > bestArea) {
                      best = el;
                      bestArea = area;
                    }
                  }
                  if (best) {
                    return { ...applyScroll(best), target: 'inner-container' };
                  }
                  return { moved: false, before: 0, after: 0, target: 'none' };
                }""",
                {"dir": dir_low, "amt": amt, "targetSel": clean_target},
            )
            page.wait_for_timeout(120)
            obs = self._inspect_page_on_thread(
                page,
                include_screenshot=True,
                annotate_refs=True,
            )
            tabs, active_id = self._list_tabs_on_thread()
            dom_res = TaskVerifier.verify_browser_dom_change(
                action=f"scroll:{dir_low}",
                before_url=before_obs.url,
                after_url=obs.url,
                before_text=before_obs.visible_text,
                after_text=obs.visible_text,
                before_elements_count=len(before_obs.elements),
                after_elements_count=len(obs.elements),
            )
            moved = bool(scroll_res.get("moved")) if isinstance(scroll_res, dict) and "moved" in scroll_res else dom_res.verified
            scroll_target = scroll_res.get("target", "window") if isinstance(scroll_res, dict) else "window"
            return BrowserActionResult(
                success=True,
                verified=bool(moved or dom_res.verified),
                url=obs.url,
                title=obs.title,
                message=(
                    f"Scrolled {dir_low} ({scroll_target})"
                    if (moved or dom_res.verified)
                    else f"Scrolled {dir_low} (at boundary or non-scrollable)"
                ),
                observation=obs,
                tabs=tabs,
                active_tab_id=active_id,
            )

        try:
            return self._run(_op)
        except Exception as exc:
            return BrowserActionResult(success=False, verified=False, error=f"Scroll failed: {exc}")

    def go_back(self) -> BrowserActionResult:
        def _op() -> BrowserActionResult:
            page = self._get_active_page_on_thread()
            page.go_back(wait_until="domcontentloaded", timeout=5000)
            obs = self._inspect_page_on_thread(page, include_screenshot=True)
            tabs, active_id = self._list_tabs_on_thread()
            return BrowserActionResult(
                success=True,
                verified=True,
                url=obs.url,
                title=obs.title,
                message=f"Navigated back to {obs.url}",
                observation=obs,
                tabs=tabs,
                active_tab_id=active_id,
            )

        try:
            return self._run(_op)
        except Exception as exc:
            return BrowserActionResult(success=False, verified=False, error=f"Go back failed: {exc}")

    def switch_tab(self, tab_id_or_index: str | int) -> BrowserActionResult:
        def _op() -> BrowserActionResult:
            tabs, _ = self._list_tabs_on_thread()
            target_tid: str | None = None
            if isinstance(tab_id_or_index, int) or str(tab_id_or_index).isdigit():
                idx = int(tab_id_or_index) - 1
                if 0 <= idx < len(tabs):
                    target_tid = tabs[idx].tab_id
            else:
                cand = str(tab_id_or_index).strip()
                if cand in self._tabs and not self._tabs[cand].is_closed():
                    target_tid = cand
            if not target_tid:
                raise LookupError(f"Tab '{tab_id_or_index}' not found.")
            self._active_tab_id = target_tid
            page = self._tabs[target_tid]
            try:
                page.bring_to_front()
            except Exception:
                pass
            obs = self._inspect_page_on_thread(page, include_screenshot=True)
            tabs_after, active_after = self._list_tabs_on_thread()
            return BrowserActionResult(
                success=True,
                verified=True,
                url=obs.url,
                title=obs.title,
                message=f"Switched to tab {target_tid} ({obs.title or obs.url})",
                observation=obs,
                tabs=tabs_after,
                active_tab_id=active_after,
            )

        try:
            return self._run(_op)
        except Exception as exc:
            return BrowserActionResult(success=False, verified=False, error=f"Switch tab failed: {exc}")

    def close_tab(self, tab_id: str | None = None) -> BrowserActionResult:
        def _op() -> BrowserActionResult:
            tid = (tab_id or self._active_tab_id or "").strip()
            page = self._tabs.get(tid)
            if page is None or page.is_closed():
                raise LookupError("No matching open tab to close.")
            page.close()
            self._tabs.pop(tid, None)
            tabs, active_id = self._list_tabs_on_thread()
            if active_id and active_id in self._tabs:
                obs = self._inspect_page_on_thread(self._tabs[active_id], include_screenshot=True)
                return BrowserActionResult(
                    success=True,
                    verified=True,
                    url=obs.url,
                    title=obs.title,
                    message=f"Closed tab {tid}",
                    observation=obs,
                    tabs=tabs,
                    active_tab_id=active_id,
                )
            return BrowserActionResult(
                success=True,
                verified=True,
                message=f"Closed tab {tid}",
                tabs=tabs,
                active_tab_id=active_id,
            )

        try:
            return self._run(_op)
        except Exception as exc:
            return BrowserActionResult(success=False, verified=False, error=f"Close tab failed: {exc}")

    def wait_for_update(self, *, text: str | None = None, timeout_ms: int = 5000) -> BrowserActionResult:
        def _op() -> BrowserActionResult:
            page = self._get_active_page_on_thread()
            if text:
                page.get_by_text(text, exact=False).first.wait_for(timeout=max(500, int(timeout_ms)))
            else:
                try:
                    page.wait_for_load_state("networkidle", timeout=min(3000, int(timeout_ms)))
                except Exception:
                    page.wait_for_timeout(400)
            obs = self._inspect_page_on_thread(page, include_screenshot=True)
            tabs, active_id = self._list_tabs_on_thread()
            return BrowserActionResult(
                success=True,
                verified=True,
                url=obs.url,
                title=obs.title,
                message=f"Page ready ({obs.title or obs.url})",
                observation=obs,
                tabs=tabs,
                active_tab_id=active_id,
            )

        try:
            return self._run(_op)
        except Exception as exc:
            return BrowserActionResult(success=False, verified=False, error=f"Wait timed out: {exc}")

    def capture_screenshot(self) -> BrowserActionResult:
        return self.inspect_page(include_screenshot=True)

    def list_tabs(self) -> tuple[list[BrowserTabInfo], str | None]:
        try:
            return self._run(self._list_tabs_on_thread)
        except Exception:
            return [], None

    def close(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
        try:
            fut = self._executor.submit(self._cleanup_on_thread)
            fut.result(timeout=5.0)
        except Exception:
            pass
        finally:
            self._executor.shutdown(wait=False)
