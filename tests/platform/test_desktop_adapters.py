"""Unit tests for Desktop platform adapters."""

from pathlib import Path
from unittest.mock import MagicMock, patch
import pytest

from backend.platform.desktop.audio import DesktopAudioPlatform
from backend.platform.desktop.camera import DesktopCameraPlatform
from backend.platform.desktop.input import DesktopInputPlatform
from backend.platform.desktop.notification import DesktopNotificationPlatform
from backend.platform.desktop.path import DesktopPathPlatform
from backend.platform.desktop.screen import DesktopScreenPlatform


class TestDesktopAdapters:
    def test_desktop_audio_platform(self):
        import time
        mock_input = MagicMock()

        def _mock_capture(stop_event=None):
            yield b"chunk1"
            while stop_event and not stop_event.is_set():
                time.sleep(0.01)

        mock_input.capture_continuous.side_effect = _mock_capture
        adapter = DesktopAudioPlatform(audio_input=mock_input)

        chunks_received = []
        adapter.start_recording(lambda c: chunks_received.append(c))
        assert adapter.is_recording() is True
        adapter.stop_recording()
        time.sleep(0.05)
        assert adapter.is_recording() is False
        assert len(chunks_received) >= 1

    def test_desktop_camera_platform(self):
        mock_service = MagicMock()
        mock_service.is_running = True
        mock_frame = MagicMock()
        from PIL import Image
        img = Image.new("RGB", (64, 64), color="blue")
        mock_frame.image = img
        mock_service.capture_frame.return_value = mock_frame

        adapter = DesktopCameraPlatform(camera_service=mock_service)
        assert adapter.is_active() is True

        captured = adapter.capture_frame()
        assert captured is img

        jpeg = adapter.capture_jpeg_bytes()
        assert isinstance(jpeg, bytes)
        assert len(jpeg) > 0

    def test_desktop_screen_platform(self):
        mock_engine = MagicMock()
        from PIL import Image
        import io
        img = Image.new("RGB", (100, 100), color="red")
        buf = io.BytesIO()
        img.save(buf, format="PNG")

        mock_screenshot = MagicMock()
        mock_screenshot.image_bytes = buf.getvalue()
        mock_engine.capture_fullscreen.return_value = mock_screenshot

        adapter = DesktopScreenPlatform(capture_engine=mock_engine)
        screen_img = adapter.capture_screen()
        assert screen_img is not None
        assert screen_img.size == (100, 100)

        size = adapter.get_screen_size()
        assert len(size) == 2
        assert size[0] > 0 and size[1] > 0

    def test_desktop_input_platform(self):
        adapter = DesktopInputPlatform()
        with patch("pyautogui.write") as mock_write, patch("pyautogui.press") as mock_press:
            res_type = adapter.type_text("hello")
            assert res_type is True
            mock_write.assert_called_once_with("hello", interval=0.0)

            res_press = adapter.press_key("enter")
            assert res_press is True
            mock_press.assert_called_once_with("enter")

    def test_desktop_notification_platform(self):
        adapter = DesktopNotificationPlatform()
        with patch("subprocess.Popen") as mock_popen:
            res = adapter.show_notification("Test Title", "Test Message")
            assert res is True
            assert mock_popen.called

    def test_desktop_path_platform(self):
        adapter = DesktopPathPlatform()
        temp_dir = adapter.get_temp_directory()
        assert isinstance(temp_dir, Path)
        assert temp_dir.exists()

        assert adapter.is_path_safe(temp_dir) is True
        assert adapter.is_path_safe("C:\\Windows\\System32") is False
