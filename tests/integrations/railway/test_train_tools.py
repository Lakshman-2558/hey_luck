"""Tests for train tools integration with ToolExecutor, ToolRegistry, and SecurityManager."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock

from backend.integrations.railway.models import FreshnessLevel, TrainStatus
from backend.integrations.railway.service import TrainTrackingService
from backend.memory.storage.database import init_db
from backend.security.manager import SecurityManager, get_security_manager
from backend.security.types import PrivacyMode
from backend.tools.permission_manager import PermissionManager
from backend.tools.tool_executor import ToolExecutor
from backend.tools.tool_registry import ToolRegistry
from backend.tools.tool_schema import PermissionLevel, ToolRequest
from backend.tools.tools import register_default_tools
from backend.tools.tools.train_tools import (
    TRAIN_GET_STATUS_SCHEMA,
    TRAIN_SEARCH_SCHEMA,
    TRAIN_START_TRACKING_SCHEMA,
    TRAIN_STOP_TRACKING_SCHEMA,
)


class TestTrainTools(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp_dir.name) / "test_train_tools.db"
        init_db(self.db_path)
        get_security_manager().set_privacy_mode(PrivacyMode.NORMAL)

        self.mock_service = MagicMock(spec=TrainTrackingService)
        TrainTrackingService._instance = self.mock_service

        self.registry = register_default_tools(ToolRegistry())
        self.permission_manager = PermissionManager(allow_high_risk=True)
        self.executor = ToolExecutor(registry=self.registry, permission_manager=self.permission_manager)

    def tearDown(self):
        get_security_manager().set_privacy_mode(PrivacyMode.NORMAL)
        TrainTrackingService._instance = None
        import gc
        gc.collect()
        try:
            self.temp_dir.cleanup()
        except Exception:
            pass

    def test_tools_registered_in_registry(self):
        self.assertTrue(self.registry.has_tool("train_search"))
        self.assertTrue(self.registry.has_tool("train_get_status"))
        self.assertTrue(self.registry.has_tool("train_start_tracking"))
        self.assertTrue(self.registry.has_tool("train_stop_tracking"))
        self.assertTrue(self.registry.has_tool("train_get_tracking"))
        self.assertTrue(self.registry.has_tool("train_list_tracking"))

    def test_train_search_execution(self):
        mock_sched = MagicMock()
        mock_sched.train_number = "17239"
        mock_sched.train_name = "Simhadri Express"
        mock_sched.source = "Guntur"
        mock_sched.destination = "Visakhapatnam"
        mock_sched.route = []
        mock_sched.to_dict.return_value = {"train_number": "17239"}
        self.mock_service.search_train.return_value = mock_sched

        req = ToolRequest(tool_name="train_search", arguments={"train_number": "17239"})
        res = self.executor.execute(req)
        self.assertTrue(res.success)
        self.assertIn("Simhadri Express", str(res.result))

    def test_train_get_status_execution(self):
        status = TrainStatus(
            train_number="17239",
            train_name="Simhadri Express",
            journey_date="20260913",
            source="Guntur",
            destination="Visakhapatnam",
            current_station="Vijayawada Jn",
            delay_minutes=10,
            next_station="Eluru",
            estimated_arrival="16:50",
            freshness=FreshnessLevel.FRESH.value,
        )
        self.mock_service.get_live_status.return_value = status

        req = ToolRequest(tool_name="train_get_status", arguments={"train_number": "17239", "departure_date": "today"})
        res = self.executor.execute(req)
        self.assertTrue(res.success)
        self.assertIn("Vijayawada Jn", str(res.result))
        self.assertIn("Delay: 10 minutes", str(res.result))

    def test_train_start_tracking_execution(self):
        mock_rec = MagicMock()
        mock_rec.tracking_id = "TRK-17239-MOCK"
        mock_rec.train_number = "17239"
        mock_rec.journey_date = "20260913"
        mock_rec.last_verified_status = None
        mock_rec.to_dict.return_value = {"tracking_id": "TRK-17239-MOCK"}
        self.mock_service.start_tracking.return_value = mock_rec

        req = ToolRequest(tool_name="train_start_tracking", arguments={"train_number": "17239", "departure_date": "today"})
        res = self.executor.execute(req, confirmed=True)
        self.assertTrue(res.success)
        self.assertIn("Tracking train 17239", str(res.result))

    def test_blackout_mode_blocks_network(self):
        # In blackout mode, network requests should raise or fail
        self.mock_service.get_live_status.side_effect = PermissionError("Blocked in BLACKOUT mode")
        get_security_manager().set_privacy_mode(PrivacyMode.BLACKOUT)

        req = ToolRequest(tool_name="train_get_status", arguments={"train_number": "17239"})
        res = self.executor.execute(req)
        self.assertFalse(res.success)
        self.assertIn("BLACKOUT", res.error)
