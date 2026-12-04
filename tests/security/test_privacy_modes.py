"""Tests for global Privacy Modes and SecurityManager lifecycle.

Phase 9: Centralized Privacy, Blackout and Voice Security.
"""

import unittest
from unittest.mock import MagicMock

from backend.security import (
    PrivacyMode,
    SecurityManager,
    get_security_manager,
    reset_security_manager,
    set_security_manager,
)


class TestPrivacyModes(unittest.TestCase):
    """Test suite for PrivacyMode enum, SecurityManager lifecycle, and listener notifications."""

    def setUp(self) -> None:
        reset_security_manager()

    def tearDown(self) -> None:
        reset_security_manager()

    def test_default_privacy_mode_is_normal(self) -> None:
        manager = get_security_manager()
        self.assertEqual(manager.privacy_mode, PrivacyMode.NORMAL)
        self.assertTrue(manager.is_normal)
        self.assertFalse(manager.is_private)
        self.assertFalse(manager.is_blackout)

    def test_mode_transitions(self) -> None:
        manager = SecurityManager()
        self.assertEqual(manager.privacy_mode, PrivacyMode.NORMAL)

        # Transition to PRIVATE
        manager.set_privacy_mode(PrivacyMode.PRIVATE)
        self.assertEqual(manager.privacy_mode, PrivacyMode.PRIVATE)
        self.assertTrue(manager.is_private)
        self.assertFalse(manager.is_normal)
        self.assertFalse(manager.is_blackout)

        # Transition to BLACKOUT
        manager.set_privacy_mode(PrivacyMode.BLACKOUT)
        self.assertEqual(manager.privacy_mode, PrivacyMode.BLACKOUT)
        self.assertTrue(manager.is_blackout)
        self.assertFalse(manager.is_private)
        self.assertFalse(manager.is_normal)

        # Transition back to NORMAL
        manager.set_privacy_mode(PrivacyMode.NORMAL)
        self.assertEqual(manager.privacy_mode, PrivacyMode.NORMAL)
        self.assertTrue(manager.is_normal)

    def test_string_mode_transitions(self) -> None:
        manager = SecurityManager()
        manager.set_privacy_mode("private")
        self.assertEqual(manager.privacy_mode, PrivacyMode.PRIVATE)

        manager.set_privacy_mode("BLACKOUT")
        self.assertEqual(manager.privacy_mode, PrivacyMode.BLACKOUT)

        manager.set_privacy_mode("normal")
        self.assertEqual(manager.privacy_mode, PrivacyMode.NORMAL)

    def test_listener_notification_on_mode_change(self) -> None:
        manager = SecurityManager()
        received_modes: list[PrivacyMode] = []

        def on_mode_change(mode: PrivacyMode) -> None:
            received_modes.append(mode)

        manager.subscribe_privacy_mode_change(on_mode_change)

        manager.set_privacy_mode(PrivacyMode.PRIVATE)
        manager.set_privacy_mode(PrivacyMode.BLACKOUT)
        manager.set_privacy_mode(PrivacyMode.NORMAL)

        self.assertEqual(
            received_modes,
            [PrivacyMode.PRIVATE, PrivacyMode.BLACKOUT, PrivacyMode.NORMAL],
        )

        # Test unsubscribe
        manager.unsubscribe_privacy_mode_change(on_mode_change)
        manager.set_privacy_mode(PrivacyMode.PRIVATE)
        self.assertEqual(len(received_modes), 3)

    def test_recursion_prevention_on_privacy_event(self) -> None:
        manager = SecurityManager()
        call_count = 0

        def recursive_listener(mode: PrivacyMode) -> None:
            nonlocal call_count
            call_count += 1
            if call_count < 5:
                # Attempt recursive mode transition inside callback
                manager.set_privacy_mode(PrivacyMode.NORMAL)

        manager.subscribe_privacy_mode_change(recursive_listener)
        manager.set_privacy_mode(PrivacyMode.BLACKOUT)

        # Must not enter infinite recursion
        self.assertEqual(call_count, 1)

    def test_singleton_get_and_set_security_manager(self) -> None:
        custom_manager = SecurityManager(privacy_mode=PrivacyMode.PRIVATE)
        set_security_manager(custom_manager)
        self.assertIs(get_security_manager(), custom_manager)
        self.assertTrue(get_security_manager().is_private)

        reset_security_manager()
        new_manager = get_security_manager()
        self.assertIsNot(new_manager, custom_manager)
        self.assertEqual(new_manager.privacy_mode, PrivacyMode.NORMAL)


if __name__ == "__main__":
    unittest.main()
