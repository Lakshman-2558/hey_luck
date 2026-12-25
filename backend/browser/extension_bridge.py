"""Authenticated Loopback Companion Extension Bridge & ExtensionEdgeDriver for Existing Edge."""

from __future__ import annotations

import asyncio
from collections import deque
from dataclasses import dataclass, field
import threading
import time
from typing import Any, Callable
import uuid

from backend.browser.backend_adapter import BrowserActionResult, BrowserDriver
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
from backend.browser.targeting import (
    build_action_lifecycle,
    classify_browser_failure,
    compute_element_fingerprint,
    validate_element_reference,
)
from backend.core.logging import get_logger

logger = get_logger(__name__)

_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1", "testclient"})


def is_loopback_client_host(host: str | None) -> bool:
    """Ensure companion extension connections originate strictly from local loopback."""
    clean = (host or "").strip().lower()
    if not clean:
        return False
    if clean in _LOOPBACK_HOSTS:
        return True
    if clean.startswith("127."):
        return True
    return False


@dataclass
class _ExtensionClientEntry:
    owner_id: str
    extension_id: str
    browser_name: str = "Microsoft Edge"
    browser_version: str = ""
    connected_at: float = field(default_factory=time.time)
    last_seen_at: float = field(default_factory=time.time)
    tabs: list[BrowserTabInfo] = field(default_factory=list)
    active_tab_id: str | None = None
    ws_sender: Callable[[dict[str, Any]], None] | None = None
    command_queue: deque[dict[str, Any]] = field(default_factory=deque)


@dataclass
class _PendingExtensionRPC:
    request_id: str
    owner_id: str
    session_id: str
    event: threading.Event = field(default_factory=threading.Event)
    response: dict[str, Any] = field(default_factory=dict)
    cancelled: bool = False


class EdgeExtensionBridge:
    """Thread-safe local bridge connecting Hey Luck sessions to the user's running Microsoft Edge extension.

    Security invariants:
    - Loopback-only host enforcement (127.0.0.1 / localhost / ::1).
    - Every extension registration, tab update, and RPC result is owner-scoped.
    - Every session maintains an explicit ``authorized_tabs`` set; unrelated personal Edge tabs
      cannot be inspected, clicked, typed into, or navigated without explicit user selection.
    - Never extracts or exposes browser cookies, passwords, or Edge profile directories.
    - Disconnecting or stopping control never closes Edge windows or tabs.
    """

    def __init__(self, *, stale_timeout_sec: float = 90.0) -> None:
        self._lock = threading.RLock()
        self._stale_timeout_sec = max(15.0, float(stale_timeout_sec))
        # (owner_id, extension_id) -> _ExtensionClientEntry
        self._clients: dict[tuple[str, str], _ExtensionClientEntry] = {}
        # (owner_id, session_id) -> set of authorized tab IDs
        self._authorized_tabs: dict[tuple[str, str], set[str]] = {}
        # request_id -> _PendingExtensionRPC
        self._pending_rpcs: dict[str, _PendingExtensionRPC] = {}

    @staticmethod
    def _norm_owner(owner_id: str | None) -> str:
        return (owner_id or "local").strip() or "local"

    @staticmethod
    def _norm_sid(session_id: str | None) -> str:
        return (session_id or "default").strip() or "default"

    @staticmethod
    def _filter_safe_tabs(raw_tabs: list[dict[str, Any]] | None) -> tuple[list[BrowserTabInfo], str | None]:
        tabs: list[BrowserTabInfo] = []
        active_id: str | None = None
        for item in raw_tabs or []:
            if not isinstance(item, dict):
                continue
            tid = str(item.get("tab_id") or item.get("id") or "").strip()
            if not tid:
                continue
            t_url = str(item.get("url") or "about:blank").strip()
            if t_url.startswith(("devtools://", "edge://devtools", "chrome-extension://", "extension://")):
                continue
            is_act = bool(item.get("is_active") or item.get("active"))
            if is_act and active_id is None:
                active_id = tid
            tabs.append(
                BrowserTabInfo(
                    tab_id=tid,
                    url=t_url[:400],
                    title=sanitize_web_content(str(item.get("title") or ""), max_chars=180),
                    is_active=is_act,
                )
            )
        if active_id is None and tabs:
            for t in tabs:
                if t.url.startswith(("http://", "https://")):
                    active_id = t.tab_id
                    break
            if active_id is None:
                active_id = tabs[0].tab_id
        return tabs, active_id

    def register_extension(
        self,
        *,
        owner_id: str = "local",
        extension_id: str = "edge_default",
        browser_name: str = "Microsoft Edge",
        browser_version: str = "",
        tabs: list[dict[str, Any]] | None = None,
        ws_sender: Callable[[dict[str, Any]], None] | None = None,
    ) -> dict[str, Any]:
        owner = self._norm_owner(owner_id)
        ext_id = (extension_id or "edge_default").strip()[:120]
        parsed_tabs, active_id = self._filter_safe_tabs(tabs)
        now = time.time()
        with self._lock:
            key = (owner, ext_id)
            existing = self._clients.get(key)
            if existing is None:
                existing = _ExtensionClientEntry(
                    owner_id=owner,
                    extension_id=ext_id,
                    browser_name=(browser_name or "Microsoft Edge")[:80],
                    browser_version=(browser_version or "")[:80],
                    connected_at=now,
                    last_seen_at=now,
                    tabs=parsed_tabs,
                    active_tab_id=active_id,
                    ws_sender=ws_sender,
                )
                self._clients[key] = existing
            else:
                existing.browser_name = (browser_name or existing.browser_name)[:80]
                if browser_version:
                    existing.browser_version = browser_version[:80]
                existing.last_seen_at = now
                if tabs is not None:
                    existing.tabs = parsed_tabs
                    existing.active_tab_id = active_id
                if ws_sender is not None:
                    existing.ws_sender = ws_sender
            return {
                "connected": True,
                "owner_id": owner,
                "extension_id": ext_id,
                "tab_count": len(existing.tabs),
                "tabs": [t.model_dump() for t in existing.tabs],
            }

    def update_tabs(
        self,
        *,
        owner_id: str = "local",
        extension_id: str = "edge_default",
        tabs: list[dict[str, Any]],
    ) -> list[BrowserTabInfo]:
        owner = self._norm_owner(owner_id)
        ext_id = (extension_id or "edge_default").strip()[:120]
        parsed_tabs, active_id = self._filter_safe_tabs(tabs)
        with self._lock:
            key = (owner, ext_id)
            client = self._clients.get(key)
            if client is None:
                client = _ExtensionClientEntry(
                    owner_id=owner,
                    extension_id=ext_id,
                    tabs=parsed_tabs,
                    active_tab_id=active_id,
                )
                self._clients[key] = client
            else:
                client.tabs = parsed_tabs
                client.active_tab_id = active_id
                client.last_seen_at = time.time()
            return [t.model_copy(deep=True) for t in parsed_tabs]

    def disconnect_extension(self, *, owner_id: str = "local", extension_id: str | None = None) -> None:
        owner = self._norm_owner(owner_id)
        with self._lock:
            for key in list(self._clients.keys()):
                if key[0] == owner and (extension_id is None or key[1] == extension_id):
                    self._clients.pop(key, None)
            for rpc in list(self._pending_rpcs.values()):
                if rpc.owner_id == owner:
                    rpc.cancelled = True
                    rpc.response = {"ok": False, "error": "Microsoft Edge companion extension disconnected."}
                    rpc.event.set()

    def _get_live_client_locked(self, owner_id: str) -> _ExtensionClientEntry | None:
        owner = self._norm_owner(owner_id)
        now = time.time()
        candidates = [
            c
            for (c_owner, _), c in self._clients.items()
            if c_owner == owner and (now - c.last_seen_at) <= self._stale_timeout_sec
        ]
        if not candidates:
            return None
        candidates.sort(key=lambda c: c.last_seen_at, reverse=True)
        return candidates[0]

    def is_extension_connected(self, *, owner_id: str = "local") -> bool:
        with self._lock:
            return self._get_live_client_locked(owner_id) is not None

    def get_status(self, *, owner_id: str = "local") -> dict[str, Any]:
        with self._lock:
            client = self._get_live_client_locked(owner_id)
            if client is None:
                return {
                    "extension_connected": False,
                    "extension_id": "",
                    "browser_name": "Microsoft Edge",
                    "browser_version": "",
                    "discovered_tabs": [],
                }
            return {
                "extension_connected": True,
                "extension_id": client.extension_id,
                "browser_name": client.browser_name,
                "browser_version": client.browser_version,
                "discovered_tabs": [
                    {
                        "tab_id": t.tab_id,
                        "url": t.url,
                        "title": t.title,
                        "is_active": t.is_active,
                    }
                    for t in client.tabs
                ],
            }

    def list_tabs(self, *, owner_id: str = "local") -> tuple[list[BrowserTabInfo], str | None]:
        with self._lock:
            client = self._get_live_client_locked(owner_id)
            if client is None:
                return [], None
            return [t.model_copy(deep=True) for t in client.tabs], client.active_tab_id

    def authorize_tab(
        self,
        *,
        owner_id: str,
        session_id: str,
        tab_id: str,
        exclusive: bool = False,
    ) -> None:
        key = (self._norm_owner(owner_id), self._norm_sid(session_id))
        clean_tid = str(tab_id or "").strip()
        if not clean_tid:
            return
        ws_notify = None
        with self._lock:
            if exclusive or key not in self._authorized_tabs:
                self._authorized_tabs[key] = {clean_tid}
            else:
                self._authorized_tabs[key].add(clean_tid)
            client = self._get_live_client_locked(owner_id)
            if client is not None and client.ws_sender is not None:
                ws_notify = client.ws_sender
        if ws_notify is not None:
            try:
                ws_notify({"type": "authorize_tab", "tab_id": clean_tid})
            except Exception:
                pass

    def revoke_tab(self, *, owner_id: str, session_id: str, tab_id: str) -> None:
        """Revoke authorization for a single Edge tab without touching other tabs or closing Edge."""
        owner = self._norm_owner(owner_id)
        sid = self._norm_sid(session_id)
        clean_tid = str(tab_id or "").strip()
        if not clean_tid:
            return
        ws_notify = None
        with self._lock:
            key = (owner, sid)
            allowed = self._authorized_tabs.get(key)
            if allowed is not None:
                allowed.discard(clean_tid)
            for rpc in list(self._pending_rpcs.values()):
                if rpc.owner_id == owner and rpc.session_id == sid and not rpc.event.is_set():
                    rpc.cancelled = True
                    rpc.response = {"ok": False, "error": f"Tab '{clean_tid}' authorization revoked."}
                    rpc.event.set()
            client = self._get_live_client_locked(owner)
            if client is not None and client.ws_sender is not None:
                ws_notify = client.ws_sender
        if ws_notify is not None:
            try:
                ws_notify({"type": "revoke_tab", "tab_id": clean_tid})
            except Exception:
                pass

    def revoke_session_tabs(self, *, owner_id: str, session_id: str) -> None:
        key = (self._norm_owner(owner_id), self._norm_sid(session_id))
        ws_notify = None
        with self._lock:
            self._authorized_tabs.pop(key, None)
            client = self._get_live_client_locked(owner_id)
            if client is not None and client.ws_sender is not None:
                ws_notify = client.ws_sender
        if ws_notify is not None:
            try:
                ws_notify({"type": "revoke_tabs"})
            except Exception:
                pass

    def is_tab_authorized(self, *, owner_id: str, session_id: str, tab_id: str | None) -> bool:
        if not tab_id:
            return False
        key = (self._norm_owner(owner_id), self._norm_sid(session_id))
        with self._lock:
            return str(tab_id) in self._authorized_tabs.get(key, set())

    def get_authorized_tabs(self, *, owner_id: str, session_id: str) -> list[str]:
        key = (self._norm_owner(owner_id), self._norm_sid(session_id))
        with self._lock:
            return sorted(self._authorized_tabs.get(key, set()))

    def abort_session_commands(
        self,
        *,
        owner_id: str,
        session_id: str,
        reason: str = "Browser control stopped by user.",
    ) -> int:
        owner = self._norm_owner(owner_id)
        sid = self._norm_sid(session_id)
        aborted = 0
        with self._lock:
            for rpc in list(self._pending_rpcs.values()):
                if rpc.owner_id == owner and rpc.session_id == sid and not rpc.event.is_set():
                    rpc.cancelled = True
                    rpc.response = {"ok": False, "error": reason}
                    rpc.event.set()
                    aborted += 1
        return aborted

    def pop_next_command(
        self,
        *,
        owner_id: str = "local",
        extension_id: str = "edge_default",
    ) -> dict[str, Any] | None:
        owner = self._norm_owner(owner_id)
        ext_id = (extension_id or "edge_default").strip()[:120]
        with self._lock:
            client = self._clients.get((owner, ext_id)) or self._get_live_client_locked(owner)
            if client is None:
                return None
            client.last_seen_at = time.time()
            while client.command_queue:
                cmd = client.command_queue.popleft()
                req_id = str(cmd.get("request_id") or "")
                rpc = self._pending_rpcs.get(req_id)
                if rpc is not None and not rpc.cancelled:
                    return cmd
            return None

    def submit_command_result(
        self,
        *,
        owner_id: str,
        request_id: str,
        ok: bool,
        data: dict[str, Any] | None = None,
        error: str | None = None,
    ) -> bool:
        owner = self._norm_owner(owner_id)
        with self._lock:
            rpc = self._pending_rpcs.get(request_id)
            if rpc is None or rpc.owner_id != owner:
                return False
            if rpc.cancelled:
                return False
            rpc.response = {
                "ok": bool(ok),
                "data": dict(data or {}),
                "error": error,
            }
            client = self._get_live_client_locked(owner)
            if client is not None:
                client.last_seen_at = time.time()
            rpc.event.set()
            return True

    def execute_command(
        self,
        *,
        owner_id: str,
        session_id: str,
        command: str,
        tab_id: str | None = None,
        params: dict[str, Any] | None = None,
        timeout_sec: float = 15.0,
    ) -> dict[str, Any]:
        owner = self._norm_owner(owner_id)
        sid = self._norm_sid(session_id)
        cmd_name = (command or "").strip()
        allowed_cmds = {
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
            "wait_for_update",
        }
        if cmd_name not in allowed_cmds:
            return {"ok": False, "error": f"Unsupported browser command '{cmd_name}'."}

        if cmd_name != "list_tabs":
            if not tab_id or not self.is_tab_authorized(owner_id=owner, session_id=sid, tab_id=tab_id):
                return {
                    "ok": False,
                    "error": (
                        f"Tab '{tab_id}' is not authorized for session '{sid}'. "
                        "Select and authorize this tab before Hey Luck can control it."
                    ),
                    "data": {"failure_category": "unauthorized"},
                }

        req_id = f"extcmd_{uuid.uuid4().hex[:12]}"
        payload = {
            "type": "browser_command",
            "request_id": req_id,
            "session_id": sid,
            "command": cmd_name,
            "tab_id": tab_id,
            "params": dict(params or {}),
        }
        rpc = _PendingExtensionRPC(request_id=req_id, owner_id=owner, session_id=sid)

        with self._lock:
            client = self._get_live_client_locked(owner)
            if client is None:
                return {
                    "ok": False,
                    "error": "Microsoft Edge companion extension is disconnected or not installed.",
                }
            self._pending_rpcs[req_id] = rpc
            sender = client.ws_sender
            if sender is not None:
                try:
                    sender(payload)
                except Exception as exc:
                    logger.debug("Extension WS push failed, queueing for HTTP poll: %s", exc)
                    client.command_queue.append(payload)
            else:
                client.command_queue.append(payload)

        try:
            signaled = rpc.event.wait(timeout=max(1.0, float(timeout_sec)))
            if not signaled:
                return {
                    "ok": False,
                    "error": f"Microsoft Edge companion extension timed out executing '{cmd_name}'.",
                }
            return dict(rpc.response or {"ok": False, "error": "Empty response from Edge extension."})
        finally:
            with self._lock:
                self._pending_rpcs.pop(req_id, None)


def _observation_from_extension_payload(raw_obs: dict[str, Any] | None) -> PageObservation:
    """Convert and strictly sanitize raw DOM/screenshot data returned by the Edge extension."""
    data = raw_obs if isinstance(raw_obs, dict) else {}
    url = str(data.get("url") or "about:blank")[:400]
    title = sanitize_web_content(str(data.get("title") or ""), max_chars=200)
    visible_text = sanitize_web_content(str(data.get("visibleText") or data.get("visible_text") or ""), max_chars=3500)

    obs_obj = PageObservation(
        url=url,
        title=title,
        visible_text=visible_text,
    )
    elements: list[PageElementInfo] = []
    for idx, el in enumerate(data.get("elements") or [], start=1):
        if not isinstance(el, dict):
            continue
        role = str(el.get("role") or "element")[:40]
        name = sanitize_web_content(str(el.get("name") or ""), max_chars=140)
        text = sanitize_web_content(str(el.get("text") or ""), max_chars=140)
        placeholder = sanitize_web_content(str(el.get("placeholder") or ""), max_chars=100)
        container_text = sanitize_web_content(str(el.get("containerText") or el.get("container_text") or ""), max_chars=140)
        href = str(el.get("href") or "")[:300]
        tag = str(el.get("tag") or "")[:20]
        element_id = str(el.get("elementId") or el.get("element_id") or "")[:80]
        test_id = str(el.get("testId") or el.get("test_id") or "")[:80]
        raw_rect = el.get("rect") if isinstance(el.get("rect"), dict) else {}
        rect = {
            k: float(raw_rect[k])
            for k in ("x", "y", "width", "height")
            if k in raw_rect and isinstance(raw_rect[k], (int, float))
        }
        fp = str(el.get("fingerprint") or "") or compute_element_fingerprint(
            role=role,
            tag=tag,
            name=name,
            text=text,
            placeholder=placeholder,
            element_id=element_id,
            test_id=test_id,
            container_text=container_text,
            href=href,
        )
        elements.append(
            PageElementInfo(
                ref=str(el.get("ref") or f"e{idx}"),
                role=role,
                name=name,
                text=text,
                placeholder=placeholder,
                value=sanitize_web_content(str(el.get("value") or ""), max_chars=120),
                href=href,
                container_text=container_text,
                disabled=bool(el.get("disabled", False)),
                tag=tag,
                checked=el.get("checked") if isinstance(el.get("checked"), bool) else None,
                element_id=element_id,
                test_id=test_id,
                fingerprint=fp,
                observation_id=obs_obj.observation_id,
                rect=rect,
            )
        )
        if len(elements) >= 120:
            break

    search_results: list[SearchResultItem] = []
    for r in data.get("searchResults") or data.get("search_results") or []:
        if not isinstance(r, dict):
            continue
        search_results.append(
            SearchResultItem(
                index=int(r.get("index") or len(search_results) + 1),
                title=sanitize_web_content(str(r.get("title") or ""), max_chars=160),
                subtitle=sanitize_web_content(str(r.get("subtitle") or ""), max_chars=180),
                url=str(r.get("url") or "")[:350],
                element_ref=str(r.get("element_ref") or ""),
                price=sanitize_web_content(str(r.get("price") or ""), max_chars=40),
                rating=sanitize_web_content(str(r.get("rating") or ""), max_chars=30),
            )
        )
        if len(search_results) >= 15:
            break

    raw_cart = data.get("cartSummary") or data.get("cart_summary") or {}
    cart_summary: dict[str, Any] = {}
    if isinstance(raw_cart, dict):
        if raw_cart.get("text"):
            cart_summary["text"] = sanitize_web_content(str(raw_cart["text"]), max_chars=500)
        if isinstance(raw_cart.get("items"), list):
            cart_summary["items"] = [sanitize_web_content(str(x), max_chars=120) for x in raw_cart["items"][:20]]
        if raw_cart.get("total"):
            cart_summary["total"] = sanitize_web_content(str(raw_cart["total"]), max_chars=60)

    raw_forms = data.get("formFields") or data.get("form_fields") or {}
    form_fields = (
        {
            sanitize_web_content(str(k), max_chars=80): sanitize_web_content(str(v), max_chars=120)
            for k, v in raw_forms.items()
        }
        if isinstance(raw_forms, dict)
        else {}
    )
    modals = [sanitize_web_content(str(m), max_chars=260) for m in (data.get("modals") or [])[:5]]
    has_gate, gate_reason = detect_gate_or_captcha(
        visible_text=visible_text,
        has_password_field=bool(data.get("hasPasswordField", False)),
        has_captcha_iframe=bool(data.get("hasCaptchaIframe", False)),
        url=str(data.get("url") or obs_obj.url or ""),
        password_in_active_modal=bool(data.get("passwordInActiveModal", False)),
    )
    shot = data.get("screenshot_b64") or data.get("screenshotB64")
    if isinstance(shot, str) and shot.startswith("data:image/"):
        shot = shot.split(",", 1)[-1]

    obs_obj.elements = elements
    obs_obj.search_results = search_results
    obs_obj.cart_summary = cart_summary
    obs_obj.form_fields = form_fields
    obs_obj.modals = modals
    obs_obj.has_captcha_or_auth_gate = has_gate
    obs_obj.captcha_or_auth_reason = gate_reason
    obs_obj.screenshot_b64 = shot if isinstance(shot, str) else None
    return obs_obj


class ExtensionEdgeDriver(BrowserDriver):
    """BrowserDriver backed by the authenticated Hey Luck Edge Companion Extension."""

    def __init__(
        self,
        *,
        owner_id: str = "local",
        session_id: str = "default",
        bridge: EdgeExtensionBridge | None = None,
        controlled_tab_id: str | None = None,
    ) -> None:
        self._owner_id = (owner_id or "local").strip() or "local"
        self._session_id = (session_id or "default").strip() or "default"
        self._bridge = bridge or get_edge_extension_bridge()
        self._controlled_tab_id = (controlled_tab_id or "").strip() or None
        self._last_observation_by_tab: dict[str, PageObservation] = {}
        if self._controlled_tab_id:
            self._bridge.authorize_tab(
                owner_id=self._owner_id,
                session_id=self._session_id,
                tab_id=self._controlled_tab_id,
            )

    @property
    def controlled_tab_id(self) -> str | None:
        return self._controlled_tab_id

    def set_controlled_tab(self, tab_id: str | None) -> None:
        clean = (tab_id or "").strip() or None
        self._controlled_tab_id = clean
        if clean:
            self._bridge.authorize_tab(
                owner_id=self._owner_id,
                session_id=self._session_id,
                tab_id=clean,
                exclusive=True,
            )

    def is_connected(self) -> bool:
        return self._bridge.is_extension_connected(owner_id=self._owner_id)

    def connect_existing(self) -> BrowserActionResult:
        if not self.is_connected():
            return BrowserActionResult(
                success=False,
                verified=False,
                error="Microsoft Edge companion extension is not connected.",
            )
        tabs, active_id = self._bridge.list_tabs(owner_id=self._owner_id)
        if not tabs:
            resp = self._bridge.execute_command(
                owner_id=self._owner_id,
                session_id=self._session_id,
                command="list_tabs",
            )
            if not resp.get("ok"):
                return BrowserActionResult(
                    success=False,
                    verified=False,
                    error=str(resp.get("error") or "Failed to query open Edge tabs."),
                )
            tabs, active_id = self._bridge.list_tabs(owner_id=self._owner_id)

        selected_id = self._controlled_tab_id if self._controlled_tab_id and any(t.tab_id == self._controlled_tab_id for t in tabs) else None
        cur_tab = next((t for t in tabs if t.tab_id == (selected_id or active_id)), None)
        return BrowserActionResult(
            success=True,
            verified=True,
            url=cur_tab.url if cur_tab else "about:blank",
            title=cur_tab.title if cur_tab else "",
            message=f"Connected to user Microsoft Edge ({len(tabs)} open tab{'s' if len(tabs) != 1 else ''}).",
            tabs=tabs,
            active_tab_id=selected_id or active_id,
        )

    def _require_target_tab(self) -> tuple[str | None, str | None]:
        if not self.is_connected():
            return None, "Microsoft Edge companion extension is disconnected."
        tid = self._controlled_tab_id
        if not tid:
            return None, "No Edge tab is selected and authorized for Hey Luck control."
        if not self._bridge.is_tab_authorized(owner_id=self._owner_id, session_id=self._session_id, tab_id=tid):
            return None, f"Tab '{tid}' is not authorized for control in this session."
        return tid, None

    def list_tabs(self) -> tuple[list[BrowserTabInfo], str | None]:
        tabs, active_id = self._bridge.list_tabs(owner_id=self._owner_id)
        return tabs, self._controlled_tab_id or active_id

    def open_url(self, url: str, *, new_tab: bool = False) -> BrowserActionResult:
        ok, norm_url, err = validate_browser_url(url)
        if not ok:
            return BrowserActionResult(success=False, verified=False, error=err)
        tid = self._controlled_tab_id
        if not new_tab:
            tid, t_err = self._require_target_tab()
            if t_err:
                return BrowserActionResult(success=False, verified=False, error=t_err)
        resp = self._bridge.execute_command(
            owner_id=self._owner_id,
            session_id=self._session_id,
            command="open_url",
            tab_id=tid,
            params={"url": norm_url, "new_tab": bool(new_tab)},
        )
        if not resp.get("ok"):
            return BrowserActionResult(
                success=False,
                verified=False,
                error=str(resp.get("error") or f"Failed to open {norm_url} in Edge."),
            )
        data = resp.get("data") or {}
        new_tid = str(data.get("tab_id") or tid or "")
        if new_tab and new_tid:
            self._controlled_tab_id = new_tid
            self._bridge.authorize_tab(owner_id=self._owner_id, session_id=self._session_id, tab_id=new_tid)
        obs = _observation_from_extension_payload(data.get("observation") or data)
        tabs, _ = self.list_tabs()
        return BrowserActionResult(
            success=True,
            verified=bool(obs.url and obs.url != "about:blank"),
            url=obs.url,
            title=obs.title,
            message=f"Opened {obs.title or obs.url} in authorized Edge tab",
            observation=obs,
            tabs=tabs,
            active_tab_id=self._controlled_tab_id,
        )

    def inspect_page(self, *, include_screenshot: bool = False) -> BrowserActionResult:
        tid, t_err = self._require_target_tab()
        if t_err:
            return BrowserActionResult(success=False, verified=False, error=t_err)
        resp = self._bridge.execute_command(
            owner_id=self._owner_id,
            session_id=self._session_id,
            command="inspect_page",
            tab_id=tid,
            params={"include_screenshot": bool(include_screenshot)},
        )
        if not resp.get("ok"):
            return BrowserActionResult(
                success=False,
                verified=False,
                error=str(resp.get("error") or "Failed to inspect authorized Edge tab."),
            )
        data = resp.get("data") or {}
        obs = _observation_from_extension_payload(data.get("observation") or data)
        obs.tab_id = tid
        self._last_observation_by_tab[tid] = obs
        tabs, _ = self.list_tabs()
        return BrowserActionResult(
            success=True,
            verified=True,
            url=obs.url,
            title=obs.title,
            message="Inspected active Edge page",
            action_lifecycle=build_action_lifecycle(
                attempted=True,
                executed=True,
                expected_change_observed=True,
                goal_achieved=True,
            ),
            observation=obs,
            tabs=tabs,
            active_tab_id=tid,
        )

    def _run_dom_action(
        self,
        command: str,
        params: dict[str, Any],
        action_label: str,
        *,
        target: str = "",
        container: str = "",
        input_only: bool = False,
    ) -> BrowserActionResult:
        from backend.browser.targeting import resolve_target_candidates
        from backend.tools.task_verifier import TaskVerifier

        tid, t_err = self._require_target_tab()
        if t_err or not tid:
            return BrowserActionResult(
                success=False,
                verified=False,
                error=t_err or "No authorized tab.",
                failure_category="unauthorized",
                action_lifecycle=build_action_lifecycle(attempted=True, executed=False),
            )
        prior_obs = self._last_observation_by_tab.get(tid)
        before_res = self.inspect_page(include_screenshot=False)
        before_obs = before_res.observation or PageObservation()
        before_checked = {el.ref: el.checked for el in before_obs.elements if el.checked is not None}

        req_params = dict(params)
        if target and command in ("click", "type_text", "select_option"):
            ok_ref, ref_el, ref_cat, ref_err = validate_element_reference(
                target,
                prior_obs,
                before_obs,
                container=container,
            )
            if not ok_ref:
                return BrowserActionResult(
                    success=False,
                    verified=False,
                    url=before_obs.url,
                    title=before_obs.title,
                    error=ref_err,
                    failure_category=ref_cat or "stale_element_ref",
                    observation=before_obs,
                    action_lifecycle=build_action_lifecycle(attempted=True, executed=False),
                )
            if ref_el is not None:
                if ref_el.disabled:
                    return BrowserActionResult(
                        success=False,
                        verified=False,
                        url=before_obs.url,
                        title=before_obs.title,
                        error=f"Element '{target}' ({ref_el.name or ref_el.text}) is disabled.",
                        failure_category="element_disabled",
                        observation=before_obs,
                        action_lifecycle=build_action_lifecycle(attempted=True, executed=False),
                    )
                req_params["expected_meta"] = {
                    "expectedName": ref_el.name or ref_el.text or ref_el.placeholder,
                    "fingerprint": ref_el.fingerprint,
                }
            elif before_obs.elements and command in ("click", "type_text"):
                cand, cand_cat, cand_err = resolve_target_candidates(
                    before_obs.elements,
                    target,
                    container=container,
                    input_only=input_only,
                )
                if cand is None and cand_cat in ("ambiguous_target", "element_disabled"):
                    return BrowserActionResult(
                        success=False,
                        verified=False,
                        url=before_obs.url,
                        title=before_obs.title,
                        error=cand_err,
                        failure_category=cand_cat,
                        observation=before_obs,
                        action_lifecycle=build_action_lifecycle(attempted=True, executed=False),
                    )
                if cand_cat == "element_disabled":
                    return BrowserActionResult(
                        success=False,
                        verified=False,
                        url=before_obs.url,
                        title=before_obs.title,
                        error=cand_err,
                        failure_category="element_disabled",
                        observation=before_obs,
                        action_lifecycle=build_action_lifecycle(attempted=True, executed=False),
                    )

        resp = self._bridge.execute_command(
            owner_id=self._owner_id,
            session_id=self._session_id,
            command=command,
            tab_id=tid,
            params=req_params,
        )
        if not resp.get("ok"):
            raw_data = resp.get("data") or {}
            err_msg = str(resp.get("error") or f"Action '{action_label}' failed in Edge tab.")
            cat = str(raw_data.get("failure_category") or "") or classify_browser_failure(err_msg)
            return BrowserActionResult(
                success=False,
                verified=False,
                url=before_obs.url,
                title=before_obs.title,
                error=err_msg,
                failure_category=cat,
                observation=before_obs,
                action_lifecycle=build_action_lifecycle(attempted=True, executed=False),
            )
        data = resp.get("data") or {}
        after_obs = _observation_from_extension_payload(data.get("observation") or data)
        after_obs.tab_id = tid
        self._last_observation_by_tab[tid] = after_obs

        if command == "scroll":
            s_res = TaskVerifier.verify_browser_scroll(
                direction=str(params.get("direction") or "down"),
                moved=data.get("moved"),
                before_pos=float(data.get("before") or 0),
                after_pos=float(data.get("after") or 0),
                before_text=before_obs.visible_text,
                after_text=after_obs.visible_text,
                scroll_target=str(data.get("scroll_target") or ""),
            )
            verified = s_res.verified
            fail_cat = "" if verified else (
                "wrong_scroll_container" if data.get("scroll_target") == "wrong_scroll_container" else "wrong_scroll_container"
            )
        elif command == "type_text":
            typed_val = str(data.get("typed_value") or "")
            expected_txt = str(params.get("text") or "")
            if params.get("submit"):
                v_res = TaskVerifier.verify_browser_dom_change(
                    action=action_label,
                    before_url=before_obs.url,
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
                verified = bool(v_res.verified)
                fail_cat = "" if verified else "no_expected_result"
            else:
                if "typed_value" in data:
                    verified = (expected_txt.strip().lower() in typed_val.lower()) if expected_txt.strip() else True
                else:
                    verified = bool(data.get("verified")) or (after_obs.visible_text != before_obs.visible_text) or (after_obs.form_fields != before_obs.form_fields)
                fail_cat = "" if verified else "input_resolution_failure"
        elif command == "select_option":
            expected_opt = str(params.get("value") or "").strip().lower()
            selected_val = str(data.get("selected_value") or "").strip().lower()
            if "selection_confirmed" in data or "selected_value" in data:
                verified = bool(data.get("selection_confirmed", True)) and (
                    not expected_opt or expected_opt in selected_val or expected_opt in (after_obs.visible_text or "").lower()
                )
            else:
                verified = expected_opt in (after_obs.visible_text or "").lower()
            fail_cat = "" if verified else "no_expected_result"
        else:
            v_res = TaskVerifier.verify_browser_dom_change(
                action=action_label,
                before_url=before_obs.url,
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
            form_changed = after_obs.form_fields != before_obs.form_fields
            verified = bool(v_res.verified or checked_changed or form_changed)
            fail_cat = "" if verified else "no_expected_result"

        tabs, _ = self.list_tabs()
        return BrowserActionResult(
            success=True,
            verified=verified,
            url=after_obs.url,
            title=after_obs.title,
            message=str(data.get("message") or (f"Executed '{action_label}'" if verified else f"Executed '{action_label}' (unverified)")),
            failure_category=fail_cat,
            action_lifecycle=build_action_lifecycle(
                attempted=True,
                executed=True,
                expected_change_observed=verified,
                goal_achieved=verified,
            ),
            observation=after_obs,
            tabs=tabs,
            active_tab_id=tid,
        )

    def click(self, target: str, *, container: str = "") -> BrowserActionResult:
        return self._run_dom_action(
            "click",
            {"target": target, "container": container},
            f"click:{target}",
            target=target,
            container=container,
        )

    def type_text(
        self,
        target: str,
        text: str,
        *,
        submit: bool = False,
        clear: bool = True,
        container: str = "",
    ) -> BrowserActionResult:
        return self._run_dom_action(
            "type_text",
            {
                "target": target,
                "text": text,
                "submit": bool(submit),
                "clear": bool(clear),
                "container": container,
            },
            f"type:{target}",
            target=target,
            container=container,
            input_only=True,
        )

    def select_option(self, target: str, value: str, *, container: str = "") -> BrowserActionResult:
        return self._run_dom_action(
            "select_option",
            {"target": target, "value": value, "container": container},
            f"select:{target}",
            target=target,
            container=container,
        )

    def scroll(self, direction: str = "down", amount: int = 500, *, target: str = "") -> BrowserActionResult:
        return self._run_dom_action(
            "scroll",
            {"direction": direction, "amount": int(amount or 500), "target": target},
            f"scroll:{direction}",
        )

    def go_back(self) -> BrowserActionResult:
        return self._run_dom_action("go_back", {}, "go_back")

    def switch_tab(self, tab_id_or_index: str | int) -> BrowserActionResult:
        if not self.is_connected():
            return BrowserActionResult(success=False, verified=False, error="Microsoft Edge companion extension is disconnected.")
        tabs, _ = self._bridge.list_tabs(owner_id=self._owner_id)
        chosen: BrowserTabInfo | None = None
        raw = str(tab_id_or_index or "").strip()
        if raw:
            chosen = next((t for t in tabs if t.tab_id == raw), None)
        if chosen is None and (isinstance(tab_id_or_index, int) or raw.isdigit()):
            idx = int(raw) - 1
            if 0 <= idx < len(tabs):
                chosen = tabs[idx]
        if chosen is None:
            return BrowserActionResult(success=False, verified=False, error=f"Tab '{tab_id_or_index}' not found in Edge.")

        if not self._bridge.is_tab_authorized(
            owner_id=self._owner_id,
            session_id=self._session_id,
            tab_id=chosen.tab_id,
        ):
            return BrowserActionResult(
                success=False,
                verified=False,
                error=f"Tab '{chosen.tab_id}' is not authorized for control in this session.",
            )

        self._controlled_tab_id = chosen.tab_id
        resp = self._bridge.execute_command(
            owner_id=self._owner_id,
            session_id=self._session_id,
            command="switch_tab",
            tab_id=chosen.tab_id,
            params={"tab_id": chosen.tab_id},
        )
        if not resp.get("ok"):
            return BrowserActionResult(
                success=False,
                verified=False,
                error=str(resp.get("error") or f"Could not focus tab '{chosen.tab_id}' in Edge."),
            )
        insp = self.inspect_page(include_screenshot=True)
        return BrowserActionResult(
            success=True,
            verified=True,
            url=insp.url if insp.success else chosen.url,
            title=insp.title if insp.success else chosen.title,
            message=f"Selected & authorized Edge tab '{chosen.title or chosen.url}'",
            observation=insp.observation,
            tabs=tabs,
            active_tab_id=chosen.tab_id,
        )

    def close_tab(self, tab_id: str | None = None) -> BrowserActionResult:
        # Never close personal user Edge tabs unless explicitly requested on an authorized tab
        target_tid = (tab_id or "").strip() or self._controlled_tab_id
        if not target_tid or not self._bridge.is_tab_authorized(owner_id=self._owner_id, session_id=self._session_id, tab_id=target_tid):
            return BrowserActionResult(
                success=False,
                verified=False,
                error="Cannot close an unauthorized Edge tab.",
            )
        resp = self._bridge.execute_command(
            owner_id=self._owner_id,
            session_id=self._session_id,
            command="close_tab",
            tab_id=target_tid,
            params={"tab_id": target_tid},
        )
        if not resp.get("ok"):
            return BrowserActionResult(success=False, verified=False, error=str(resp.get("error") or "Failed to close tab."))
        if target_tid == self._controlled_tab_id:
            self._controlled_tab_id = None
        tabs, active_id = self._bridge.list_tabs(owner_id=self._owner_id)
        return BrowserActionResult(
            success=True,
            verified=True,
            url="about:blank",
            title="",
            message=f"Closed tab {target_tid}",
            tabs=tabs,
            active_tab_id=active_id,
        )

    def wait_for_update(self, *, text: str | None = None, timeout_ms: int = 5000) -> BrowserActionResult:
        tid, t_err = self._require_target_tab()
        if t_err:
            return BrowserActionResult(success=False, verified=False, error=t_err)
        resp = self._bridge.execute_command(
            owner_id=self._owner_id,
            session_id=self._session_id,
            command="wait_for_update",
            tab_id=tid,
            params={"text": text or "", "timeout_ms": int(timeout_ms or 5000)},
            timeout_sec=max(6.0, (timeout_ms / 1000.0) + 5.0),
        )
        if not resp.get("ok"):
            return BrowserActionResult(success=False, verified=False, error=str(resp.get("error") or "Timed out waiting for Edge page update."))
        data = resp.get("data") or {}
        obs = _observation_from_extension_payload(data.get("observation") or data)
        tabs, _ = self.list_tabs()
        return BrowserActionResult(
            success=True,
            verified=bool(data.get("verified", True)),
            url=obs.url,
            title=obs.title,
            message="Edge page updated",
            observation=obs,
            tabs=tabs,
            active_tab_id=tid,
        )

    def capture_screenshot(self) -> BrowserActionResult:
        return self.inspect_page(include_screenshot=True)

    def disconnect(self) -> None:
        self._bridge.abort_session_commands(
            owner_id=self._owner_id,
            session_id=self._session_id,
            reason="Disconnected from Microsoft Edge by user.",
        )
        self._bridge.revoke_session_tabs(owner_id=self._owner_id, session_id=self._session_id)
        self._controlled_tab_id = None

    def close(self) -> None:
        # Never terminate user's Edge on close
        self.disconnect()


_global_extension_bridge_lock = threading.Lock()
_global_extension_bridge: EdgeExtensionBridge | None = None


def get_edge_extension_bridge() -> EdgeExtensionBridge:
    """Return process-wide EdgeExtensionBridge singleton."""
    global _global_extension_bridge
    with _global_extension_bridge_lock:
        if _global_extension_bridge is None:
            _global_extension_bridge = EdgeExtensionBridge()
        return _global_extension_bridge


def reset_edge_extension_bridge() -> None:
    """Reset the singleton EdgeExtensionBridge (for tests)."""
    global _global_extension_bridge
    with _global_extension_bridge_lock:
        _global_extension_bridge = None
