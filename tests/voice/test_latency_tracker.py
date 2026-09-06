"""Unit tests for LatencyTracker and LatencyReport (Phase 3)."""

import unittest

from backend.voice.latency_tracker import LatencyReport, LatencyTracker


class TestLatencyTracker(unittest.TestCase):
    """Test suite verifying high-precision latency instrumentation."""

    def test_latency_tracker_calculations(self) -> None:
        tracker = LatencyTracker()
        tracker.start_turn()

        tracker.record_listen(0.00)
        tracker.record_stt(0.65)
        tracker.record_first_token(0.15)
        tracker.record_first_audio(0.30)
        tracker.record_bargein(0.01)

        report: LatencyReport = tracker.build_report()

        self.assertEqual(report.listen_latency_sec, 0.00)
        self.assertEqual(report.stt_latency_sec, 0.65)
        self.assertEqual(report.gemini_first_token_sec, 0.15)
        self.assertEqual(report.tts_first_audio_sec, 0.30)
        self.assertAlmostEqual(report.total_first_audio_sec, 0.45)
        self.assertEqual(report.bargein_latency_sec, 0.01)

    def test_format_dashboard_contains_metrics(self) -> None:
        report = LatencyReport(
            listen_latency_sec=0.00,
            stt_latency_sec=0.65,
            gemini_first_token_sec=0.15,
            tts_first_audio_sec=0.30,
            total_first_audio_sec=0.45,
            bargein_latency_sec=0.01,
        )
        dashboard_str = report.format_dashboard()
        self.assertIn("HEY LUCK LATENCY DASHBOARD", dashboard_str)
        self.assertIn("Time to Listen:", dashboard_str)
        self.assertIn("FIRST-AUDIO LATENCY:", dashboard_str)


if __name__ == "__main__":
    unittest.main()
