"""Comprehensive test suite for Hey Luck Camera Subsystem (Phase 8).

Written using standard unittest.TestCase to ensure zero external test dependencies.

Validates:
1. Camera OFF by default.
2. Explicit permission required before activating camera hardware.
3. Visible camera state lifecycle (OFF -> STARTING -> ACTIVE -> STOPPING -> STOPPED / ERROR / BLACKOUT).
4. Immediate stop capability.
5. In-memory temporary frames (zero automatic storage or disk persistence).
6. Absolute BLACKOUT privacy mode priority and immediate termination.
7. Continuous observation background loop.
8. VisionAnalyzer & VisionService integration.
9. Camera tools execution via ToolExecutor, PermissionManager, TaskVerifier, and ExecutionContext.
"""

import time
import unittest
from typing import Any
from unittest.mock import MagicMock

from backend.ai.base import AIProvider
from backend.camera.device import (
    CameraDiscovery,
    MockCameraDevice,
    OpenCVCameraDevice,
)
from backend.camera.models import (
    CameraDeviceInfo,
    CameraFrame,
    CameraObservation,
    CameraPermission,
    CameraState,
)
from backend.camera.service import (
    CameraError,
    CameraHardwareError,
    CameraPermissionError,
    CameraPrivacyError,
    CameraService,
)
from backend.tools.execution_context import ExecutionContext
from backend.tools.permission_manager import PermissionManager
from backend.tools.task_verifier import TaskVerifier
from backend.tools.tool_executor import ToolExecutor
from backend.tools.tool_registry import ToolRegistry
from backend.tools.tool_schema import ToolRequest
from backend.tools.tools import register_default_tools
from backend.tools.tools.camera_tools import (
    get_camera_service,
    handle_analyze_camera_frame,
    handle_capture_camera_frame,
    handle_list_cameras,
    handle_start_camera,
    handle_stop_camera,
    set_camera_service,
)
from backend.vision.analyzer import VisionAnalyzer
from backend.vision.models import VisionAnalysis
from backend.vision.service import VisionService


class CameraSubsystemTests(unittest.TestCase):
    """Test suite for Camera models, device abstraction, service, and lifecycle."""

    def setUp(self) -> None:
        CameraDiscovery.clear_mock_devices()
        ExecutionContext.reset_instance()
        set_camera_service(None)

    def tearDown(self) -> None:
        CameraDiscovery.clear_mock_devices()
        ExecutionContext.reset_instance()
        set_camera_service(None)

    # -------------------------------------------------------------------------
    # 1. Models and Default State
    # -------------------------------------------------------------------------

    def test_camera_state_enum(self) -> None:
        self.assertEqual(CameraState.OFF.value, "OFF")
        self.assertEqual(CameraState.STARTING.value, "STARTING")
        self.assertEqual(CameraState.ACTIVE.value, "ACTIVE")
        self.assertEqual(CameraState.STOPPING.value, "STOPPING")
        self.assertEqual(CameraState.STOPPED.value, "STOPPED")
        self.assertEqual(CameraState.ERROR.value, "ERROR")
        self.assertEqual(CameraState.BLACKOUT.value, "BLACKOUT")

    def test_camera_off_by_default(self) -> None:
        service = CameraService()
        self.assertEqual(service.state, CameraState.OFF)
        self.assertFalse(service.is_active)
        self.assertFalse(service.has_permission())
        self.assertIsNone(service.current_device)
        self.assertIsNone(service.last_observation)

    def test_camera_frame_in_memory_temporary(self) -> None:
        mock_dev = MockCameraDevice()
        mock_dev.open()
        frame = mock_dev.capture_frame()

        self.assertIsNotNone(frame)
        self.assertTrue(frame.is_temporary)
        self.assertTrue(frame.has_content())
        self.assertEqual(frame.width, 640)
        self.assertEqual(frame.height, 480)
        self.assertEqual(frame.format, "JPEG")
        self.assertGreater(len(frame.image_bytes), 0)
        mock_dev.close()

    # -------------------------------------------------------------------------
    # 2. Permission Management (Rule 12)
    # -------------------------------------------------------------------------

    def test_permission_required_to_start(self) -> None:
        service = CameraService(default_device=MockCameraDevice())
        self.assertFalse(service.has_permission())

        with self.assertRaises(CameraPermissionError) as ctx:
            service.start()
        self.assertIn("explicit user permission", str(ctx.exception).lower())
        self.assertEqual(service.state, CameraState.OFF)

    def test_grant_and_revoke_permission(self) -> None:
        mock_dev = MockCameraDevice()
        service = CameraService(default_device=mock_dev)

        # Grant
        granted = service.request_permission(granted_by="test_user")
        self.assertTrue(granted)
        self.assertTrue(service.has_permission())
        info = service.get_permission_info()
        self.assertTrue(info.is_granted)
        self.assertEqual(info.granted_by, "test_user")
        self.assertIsNotNone(info.granted_at)

        # Start
        service.start()
        self.assertTrue(service.is_active)
        self.assertEqual(service.state, CameraState.ACTIVE)

        # Revoke stops active camera immediately
        service.revoke_permission()
        self.assertFalse(service.has_permission())
        self.assertFalse(service.is_active)
        self.assertEqual(service.state, CameraState.STOPPED)

    # -------------------------------------------------------------------------
    # 3. Lifecycle & Immediate Stop
    # -------------------------------------------------------------------------

    def test_camera_lifecycle_success(self) -> None:
        mock_dev = MockCameraDevice()
        service = CameraService(default_device=mock_dev)
        service.request_permission()

        # Start
        started = service.start()
        self.assertTrue(started)
        self.assertTrue(service.is_active)
        self.assertEqual(service.state, CameraState.ACTIVE)
        self.assertTrue(mock_dev.is_open)

        # Capture frame
        frame = service.capture_frame()
        self.assertIsNotNone(frame)
        self.assertTrue(frame.has_content())

        # Immediate stop
        service.stop()
        self.assertFalse(service.is_active)
        self.assertEqual(service.state, CameraState.STOPPED)
        self.assertFalse(mock_dev.is_open)
        self.assertEqual(mock_dev.close_called_count, 1)

    def test_camera_hardware_failure_handling(self) -> None:
        mock_dev = MockCameraDevice(should_fail_open=True)
        service = CameraService(default_device=mock_dev)
        service.request_permission()

        with self.assertRaises(CameraHardwareError):
            service.start()

        self.assertEqual(service.state, CameraState.ERROR)
        self.assertFalse(service.is_active)

    def test_capture_when_not_active_raises_error(self) -> None:
        service = CameraService(default_device=MockCameraDevice())
        service.request_permission()

        with self.assertRaises(CameraError) as ctx:
            service.capture_frame()
        self.assertIn("not active", str(ctx.exception).lower())

    # -------------------------------------------------------------------------
    # 4. Privacy BLACKOUT Mode (Rule 14)
    # -------------------------------------------------------------------------

    def test_blackout_mode_blocks_start(self) -> None:
        service = CameraService(default_device=MockCameraDevice(), privacy_mode="BLACKOUT")
        service.request_permission()
        self.assertEqual(service.state, CameraState.BLACKOUT)

        with self.assertRaises(CameraPrivacyError) as ctx:
            service.start()
        self.assertIn("blackout", str(ctx.exception).lower())

    def test_setting_blackout_mode_immediately_stops_camera(self) -> None:
        mock_dev = MockCameraDevice()
        service = CameraService(default_device=mock_dev)
        service.request_permission()
        service.start()
        self.assertTrue(service.is_active)

        # Switch to BLACKOUT
        service.set_privacy_mode("BLACKOUT")
        self.assertFalse(service.is_active)
        self.assertEqual(service.state, CameraState.BLACKOUT)
        self.assertFalse(mock_dev.is_open)

    def test_blackout_blocks_frame_capture(self) -> None:
        mock_dev = MockCameraDevice()
        service = CameraService(default_device=mock_dev)
        service.request_permission()
        service.start()

        service.set_privacy_mode("BLACKOUT")
        with self.assertRaises(CameraPrivacyError):
            service.capture_frame()

    def test_blackout_observe_and_analyze_returns_blackout_status(self) -> None:
        service = CameraService(default_device=MockCameraDevice(), privacy_mode="BLACKOUT")
        obs = service.observe_and_analyze()
        self.assertTrue(obs.is_blackout)
        self.assertEqual(obs.status, "blackout")
        self.assertEqual(obs.privacy_mode, "BLACKOUT")

    # -------------------------------------------------------------------------
    # 5. Continuous Observation Worker
    # -------------------------------------------------------------------------

    def test_continuous_observation_lifecycle(self) -> None:
        mock_dev = MockCameraDevice()
        service = CameraService(default_device=mock_dev)
        service.request_permission()

        observations: list[CameraObservation] = []

        def on_observation(obs: CameraObservation) -> None:
            observations.append(obs)

        service.start_continuous_observation(interval_sec=0.05, callback=on_observation)
        time.sleep(0.18)
        service.stop_continuous_observation()

        self.assertGreaterEqual(len(observations), 2)
        for obs in observations:
            self.assertEqual(obs.status, "success")

        # Stop continuous observation should be clean
        service.stop()
        self.assertEqual(service.state, CameraState.STOPPED)

    # -------------------------------------------------------------------------
    # 6. Vision Analyzer & Service Integration
    # -------------------------------------------------------------------------

    def test_vision_analyzer_camera_frame_heuristic(self) -> None:
        analyzer = VisionAnalyzer(provider=None)
        mock_dev = MockCameraDevice()
        mock_dev.open()
        frame = mock_dev.capture_frame()

        analysis = analyzer.analyze_camera_frame(frame)
        self.assertIsInstance(analysis, VisionAnalysis)
        self.assertIn("Camera frame (640x480, JPEG)", analysis.description)
        self.assertEqual(analysis.confidence, 0.6)
        mock_dev.close()

    def test_vision_analyzer_camera_frame_with_ai(self) -> None:
        mock_ai = MagicMock(spec=AIProvider)
        mock_ai.is_available.return_value = True
        mock_ai.analyze_image.return_value = (
            '{"description": "A desk with a laptop and a notebook.", "elements": [{"element_type": "object", "label": "laptop", "x": 10, "y": 10, "width": 100, "height": 80}]}'
        )

        analyzer = VisionAnalyzer(provider=mock_ai)
        mock_dev = MockCameraDevice()
        mock_dev.open()
        frame = mock_dev.capture_frame()

        analysis = analyzer.analyze_camera_frame(frame, prompt="What is on the desk?")
        self.assertEqual(analysis.description, "A desk with a laptop and a notebook.")
        self.assertEqual(len(analysis.detected_elements), 1)
        self.assertEqual(analysis.detected_elements[0].label, "laptop")
        mock_dev.close()

    def test_vision_service_observe_camera_and_privacy_propagation(self) -> None:
        cam_service = CameraService(default_device=MockCameraDevice())
        cam_service.request_permission()
        cam_service.start()

        vis_service = VisionService(camera_service=cam_service)
        obs = vis_service.observe_camera()
        self.assertEqual(obs.status, "success")

        # Propagate privacy mode
        vis_service.set_privacy_mode("BLACKOUT")
        self.assertEqual(cam_service.privacy_mode, "BLACKOUT")
        self.assertEqual(cam_service.state, CameraState.BLACKOUT)
        self.assertFalse(cam_service.is_active)

    # -------------------------------------------------------------------------
    # 7. Camera Tools & Execution Context
    # -------------------------------------------------------------------------

    def test_camera_tools_handlers(self) -> None:
        mock_dev = MockCameraDevice()
        cam_service = CameraService(default_device=mock_dev)
        set_camera_service(cam_service)

        # 1. list_cameras
        res_list = handle_list_cameras()
        self.assertTrue(res_list.success)
        self.assertIn("devices", res_list.result)

        # 2. start_camera (auto-grants confirmation-approved permission)
        res_start = handle_start_camera()
        self.assertTrue(res_start.success)
        self.assertEqual(res_start.result["state"], "ACTIVE")
        self.assertTrue(cam_service.is_active)

        ctx = ExecutionContext.get_instance()
        self.assertEqual(ctx.get_camera_state(), "ACTIVE")

        # 3. capture_camera_frame
        res_cap = handle_capture_camera_frame()
        self.assertTrue(res_cap.success)
        self.assertTrue(res_cap.result["is_temporary"])
        self.assertIsNotNone(ctx.get_camera_observation())

        # 4. analyze_camera_frame
        res_ana = handle_analyze_camera_frame(prompt="Inspect room")
        self.assertTrue(res_ana.success)
        self.assertEqual(res_ana.result["status"], "success")

        # 5. stop_camera
        res_stop = handle_stop_camera()
        self.assertTrue(res_stop.success)
        self.assertEqual(res_stop.result["state"], "STOPPED")
        self.assertEqual(ctx.get_camera_state(), "STOPPED")

    def test_camera_tools_via_tool_executor_confirmation_flow(self) -> None:
        registry = ToolRegistry()
        register_default_tools(registry)

        perm_mgr = PermissionManager()
        executor = ToolExecutor(registry=registry, permission_manager=perm_mgr)

        mock_dev = MockCameraDevice()
        cam_service = CameraService(default_device=mock_dev)
        set_camera_service(cam_service)

        # 1. Attempt to start camera without confirmation
        req_start = ToolRequest(tool_name="start_camera", arguments={})
        res_unconfirmed = executor.execute(req_start, confirmed=False)
        self.assertFalse(res_unconfirmed.success)
        self.assertTrue(res_unconfirmed.metadata.get("needs_confirmation"))
        self.assertFalse(cam_service.is_active)

        # 2. Confirm start camera
        res_confirmed = executor.execute(req_start, confirmed=True)
        self.assertTrue(res_confirmed.success)
        self.assertTrue(cam_service.is_active)

        # 3. Capture frame
        req_cap = ToolRequest(tool_name="capture_camera_frame", arguments={})
        res_cap = executor.execute(req_cap)
        self.assertTrue(res_cap.success)

        # 4. Stop camera
        req_stop = ToolRequest(tool_name="stop_camera", arguments={})
        res_stop = executor.execute(req_stop)
        self.assertTrue(res_stop.success)
        self.assertFalse(cam_service.is_active)

    # -------------------------------------------------------------------------
    # 8. Task Verifier Tests
    # -------------------------------------------------------------------------

    def test_task_verifier_camera_state(self) -> None:
        v_ok = TaskVerifier.verify_camera_state("ACTIVE", "ACTIVE")
        self.assertTrue(v_ok.verified)
        self.assertEqual(v_ok.verification_method, "camera_subsystem_state_inspection")

        v_fail = TaskVerifier.verify_camera_state("ACTIVE", "OFF")
        self.assertFalse(v_fail.verified)

    def test_task_verifier_camera_frame(self) -> None:
        mock_dev = MockCameraDevice()
        mock_dev.open()
        frame = mock_dev.capture_frame()

        v_ok = TaskVerifier.verify_camera_frame(frame)
        self.assertTrue(v_ok.verified)
        self.assertTrue(v_ok.evidence["is_temporary"])

        # Non-temporary or empty frame verification fails
        non_temp = CameraFrame(width=100, height=100, is_temporary=False, image_bytes=b"")
        v_fail = TaskVerifier.verify_camera_frame(non_temp)
        self.assertFalse(v_fail.verified)
        mock_dev.close()


if __name__ == "__main__":
    unittest.main()
