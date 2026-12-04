"""Desktop notification adapter using Windows Forms / PowerShell balloon tooltips."""

from __future__ import annotations

import subprocess
from backend.core.logging import get_logger
from backend.platform.base.notification import BaseNotificationPlatform

logger = get_logger(__name__)


class DesktopNotificationPlatform(BaseNotificationPlatform):
    """Desktop notification implementation using PowerShell / Windows balloon toast."""

    def show_notification(self, title: str, message: str, sound: bool = True) -> bool:
        """Shows Windows toast/balloon notification via PowerShell."""
        try:
            safe_title = title.replace('"', '`"').replace("$", "`$")
            safe_msg = message.replace('"', '`"').replace("$", "`$")
            ps_script = (
                f'[void] [System.Reflection.Assembly]::LoadWithPartialName("System.Windows.Forms"); '
                f'$obj = New-Object System.Windows.Forms.NotifyIcon; '
                f'$obj.Icon = [System.Drawing.SystemIcons]::Information; '
                f'$obj.BalloonTipTitle = "{safe_title}"; '
                f'$obj.BalloonTipText = "{safe_msg}"; '
                f'$obj.Visible = $True; '
                f'$obj.ShowBalloonTip(5000); '
                f'Start-Sleep -Seconds 2; '
                f'$obj.Dispose()'
            )
            subprocess.Popen(["powershell", "-WindowStyle", "Hidden", "-Command", ps_script], shell=False)
            return True
        except Exception as exc:
            logger.warning("DesktopNotificationPlatform show_notification failed: %s", exc)
            return False
