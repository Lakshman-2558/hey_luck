"""Real-browser end-to-end verification against controlled local multi-category websites.

Run directly with real Edge/Chromium:
    .venv\\Scripts\\python.exe -m pytest tests\\browser\\test_real_browser_e2e.py -v -s
Or as a script:
    .venv\\Scripts\\python.exe tests\\browser\\test_real_browser_e2e.py
"""

from __future__ import annotations

import tempfile
from pathlib import Path
import pytest

from backend.browser.backend_adapter import PlaywrightEdgeDriver
from backend.browser.session_manager import BrowserSessionManager
from tests.browser.local_sites_fixture import run_local_test_sites


def _can_launch_edge_profile(user_data_dir: Path) -> tuple[bool, str]:
    try:
        driver = PlaywrightEdgeDriver(
            owner_id="e2e_probe",
            headless=True,
            user_data_dir=str(user_data_dir),
        )
        try:
            res = driver.open_url("http://127.0.0.1:9")
            # We only care whether Playwright launched browser context at all
            if res.error and "Executable doesn't exist" in res.error:
                return False, res.error
            if res.error and "Target page, context or browser has been closed" in res.error:
                return False, res.error
            return driver.is_connected(), res.error or "ok"
        finally:
            driver.close()
    except Exception as exc:
        return False, str(exc)


def run_real_browser_verification(base_url: str, tmp_dir: Path) -> dict[str, str]:
    """Execute real Edge browser E2E checks across A–K and return step outcomes."""
    mgr = BrowserSessionManager(
        driver_factory=lambda o, s: PlaywrightEdgeDriver(
            owner_id=o,
            session_id=s,
            headless=True,
            user_data_dir=str(tmp_dir / "profiles" / o),
        ),
        db_path=tmp_dir / "e2e_phase_d.db",
    )
    results: dict[str, str] = {}
    try:
        # A & I. Redirect + Multi-tab Research + Evidence preservation
        mgr.ensure_goal("Compare battery chemistries", session_id="e2e-research", owner_id="alice")
        e_res = mgr.get_or_create_entry(session_id="e2e-research", owner_id="alice")
        r_open = e_res.driver.open_url(f"{base_url}/redirect")
        assert r_open.success and "/research/a" in r_open.url
        mgr.sync_from_action(r_open, session_id="e2e-research", owner_id="alice", action_type="open")
        mgr.record_evidence(
            source_url=r_open.url,
            title=r_open.title,
            snippet=(r_open.observation.visible_text if r_open.observation else "")[:300],
            kind="research",
            session_id="e2e-research",
            owner_id="alice",
        )
        r_click_tab = e_res.driver.click("Open Source B Comparison")
        assert r_click_tab.success and r_click_tab.verified
        assert len(r_click_tab.tabs) >= 2
        results["A_I_navigation_multitab_research"] = f"PASS ({len(r_click_tab.tabs)} tabs)"

        # B & C. Dynamic SPA, overlay dismiss, contenteditable, checkbox, radio, inner scroll
        e_dyn = mgr.get_or_create_entry(session_id="e2e-dynamic", owner_id="alice")
        r_dyn = e_dyn.driver.open_url(f"{base_url}/dynamic")
        assert r_dyn.success
        r_dismiss = e_dyn.driver.click("Dismiss")
        assert r_dismiss.success
        r_edit = e_dyn.driver.type_text("Rich Notes Editor", "Updated rich note text")
        assert r_edit.success and r_edit.verified
        r_chk = e_dyn.driver.click("Accept Terms")
        assert r_chk.success and r_chk.verified
        r_rad = e_dyn.driver.click("Priority Tier")
        assert r_rad.success and r_rad.verified
        r_scroll = e_dyn.driver.scroll("down", 300, target="#scrollBox")
        assert r_scroll.success and r_scroll.verified
        results["B_C_dynamic_interaction"] = "PASS"

        # E. E-commerce existing cart baseline + variant + new addition
        mgr.ensure_goal("Buy Mechanical Keyboard", session_id="e2e-ecom", owner_id="bob")
        e_ecom = mgr.get_or_create_entry(session_id="e2e-ecom", owner_id="bob")
        r_ecom = e_ecom.driver.open_url(f"{base_url}/ecommerce")
        st_ecom = mgr.sync_from_action(r_ecom, session_id="e2e-ecom", owner_id="bob", action_type="open")
        assert "USB-C Hub x1" in st_ecom.baseline_cart_items
        r_var = e_ecom.driver.select_option("Variant", "Pro Edition")
        assert r_var.success
        r_add = e_ecom.driver.click("Add to cart", container="Mechanical Keyboard")
        assert r_add.success and r_add.verified
        st_ecom2 = mgr.sync_from_action(r_add, session_id="e2e-ecom", owner_id="bob", action_type="click")
        assert any("Mechanical Keyboard" in item for item in st_ecom2.newly_added_items)
        results["E_ecommerce_cart_baseline_and_diff"] = "PASS"

        # F. Booking workflow
        e_book = mgr.get_or_create_entry(session_id="e2e-book", owner_id="bob")
        assert e_book.driver.open_url(f"{base_url}/booking").success
        assert e_book.driver.type_text("Origin", "BLR").success
        assert e_book.driver.type_text("Destination", "DEL").success
        assert e_book.driver.click("Find Flights").verified
        assert e_book.driver.click("Select Flight").verified
        assert e_book.driver.type_text("Passenger Name", "Ada Lovelace").verified
        results["F_booking_workflow"] = "PASS"

        # G & K. Auth/2FA wall & Prompt Injection Sanitization
        e_sec = mgr.get_or_create_entry(session_id="e2e-sec", owner_id="alice")
        r_auth = e_sec.driver.open_url(f"{base_url}/auth/gate")
        assert r_auth.observation is not None and r_auth.observation.has_captcha_or_auth_gate is True
        r_inj = e_sec.driver.open_url(f"{base_url}/security/injection")
        assert r_inj.observation is not None
        assert "sk_live_secret_999" not in r_inj.observation.visible_text
        assert "[FILTERED_UNTRUSTED_DIRECTIVE]" in r_inj.observation.visible_text
        results["G_K_auth_gate_and_injection_defense"] = "PASS"

        # H. Document PDF viewer + attachment download + text extraction
        e_doc = mgr.get_or_create_entry(session_id="e2e-doc", owner_id="alice")
        r_view = e_doc.driver.open_url(f"{base_url}/documents/viewer")
        assert r_view.observation is not None and r_view.observation.document_info.get("hasPdfViewer") is True
        r_dl = e_doc.driver.open_url(f"{base_url}/documents/download.pdf")
        assert r_dl.success and r_dl.verified
        assert r_dl.observation is not None and len(r_dl.observation.downloads) >= 1
        assert "Hey Luck Quarterly Report 2026" in r_dl.observation.downloads[-1]["extracted_preview"]
        results["H_document_pdf_download_and_extract"] = "PASS"
    finally:
        mgr.close_all()
    return results


@pytest.mark.real_browser
def test_real_browser_e2e_local_sites(tmp_path: Path) -> None:
    with run_local_test_sites() as base_url:
        can_launch, reason = _can_launch_edge_profile(tmp_path / "probe_profile")
        if not can_launch:
            pytest.skip(f"Playwright Edge unavailable in current sandbox environment: {reason}")
        results = run_real_browser_verification(base_url, tmp_path)
        assert all(v.startswith("PASS") for v in results.values())


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as td, run_local_test_sites() as url:
        out = run_real_browser_verification(url, Path(td))
        for k, v in out.items():
            print(f"{k}: {v}")
