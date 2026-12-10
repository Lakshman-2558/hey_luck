import React, { useState } from "react";
import { Laptop, QrCode, RefreshCw, ShieldBan, Smartphone, Trash2 } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import type { DeviceSummary } from "@/types/assistant";

interface DevicesDrawerProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  devices: DeviceSummary[];
  loading: boolean;
  onRefresh: () => void;
  onCreatePairingCode: () => Promise<{ pairing_code: string; pairing_url: string; expires_in: number }>;
  onRevokeDevice: (deviceId: string) => void;
  onRemoveDevice: (deviceId: string) => void;
}

export const DevicesDrawer: React.FC<DevicesDrawerProps> = ({
  open,
  onOpenChange,
  devices,
  loading,
  onRefresh,
  onCreatePairingCode,
  onRevokeDevice,
  onRemoveDevice,
}) => {
  const [pairingInfo, setPairingInfo] = useState<{
    pairing_code: string;
    pairing_url: string;
    expires_in: number;
  } | null>(null);
  const [pairError, setPairError] = useState<string | null>(null);

  const handleGenerateCode = async () => {
    setPairError(null);
    try {
      const res = await onCreatePairingCode();
      setPairingInfo(res);
    } catch (err) {
      setPairError(err instanceof Error ? err.message : "Failed to create pairing code.");
    }
  };

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-xl">
        <DialogHeader>
          <div className="flex items-center justify-between pr-6">
            <div>
              <DialogTitle>Connected Devices</DialogTitle>
              <DialogDescription>
                Manage desktop and paired mobile clients connected to your Hey Luck brain.
              </DialogDescription>
            </div>
            <div className="flex items-center gap-1.5">
              <Button variant="ghost" size="icon-sm" onClick={onRefresh} title="Refresh">
                <RefreshCw className="h-3.5 w-3.5" />
              </Button>
              <Button size="sm" onClick={() => void handleGenerateCode()}>
                <QrCode className="h-3.5 w-3.5" />
                Pair Mobile
              </Button>
            </div>
          </div>
        </DialogHeader>

        {pairError && (
          <div className="mb-3 rounded-xl border border-rose-500/30 bg-rose-500/10 px-3 py-2 text-xs text-rose-200">
            {pairError}
          </div>
        )}

        {pairingInfo && (
          <div className="mb-3 rounded-xl border border-blue-500/35 bg-blue-950/30 p-3 text-xs">
            <div className="font-semibold text-blue-200">One-Time Pairing Code</div>
            <div className="mt-1 font-mono text-sm tracking-wider text-white">
              {pairingInfo.pairing_code}
            </div>
            <div className="mt-1 break-all text-[11px] text-slate-400">
              {pairingInfo.pairing_url}
            </div>
          </div>
        )}

        <div className="max-h-[340px] space-y-2 overflow-y-auto pr-1">
          {loading ? (
            <div className="py-10 text-center text-xs text-slate-400">Loading devices…</div>
          ) : devices.length === 0 ? (
            <div className="py-10 text-center text-xs text-slate-400">No registered devices yet.</div>
          ) : (
            devices.map((d) => (
              <div
                key={d.device_id}
                className="flex items-center justify-between gap-3 rounded-xl border border-slate-800/80 bg-slate-900/50 px-3 py-2.5"
              >
                <div className="flex min-w-0 items-center gap-2.5">
                  {d.device_type === "desktop" ? (
                    <Laptop className="h-4 w-4 shrink-0 text-blue-400" />
                  ) : (
                    <Smartphone className="h-4 w-4 shrink-0 text-violet-400" />
                  )}
                  <div className="min-w-0">
                    <div className="flex items-center gap-2">
                      <span className="truncate text-xs font-medium text-slate-100">
                        {d.device_name}
                      </span>
                      {d.is_current_device && <Badge variant="default">This PC</Badge>}
                      {d.status === "revoked" ? (
                        <Badge variant="destructive">Revoked</Badge>
                      ) : d.is_online ? (
                        <Badge variant="emerald">Online</Badge>
                      ) : (
                        <Badge variant="muted">Offline</Badge>
                      )}
                    </div>
                    <p className="truncate text-[11px] text-slate-400">
                      {d.platform_os || d.device_type}
                    </p>
                  </div>
                </div>

                {!d.is_current_device && (
                  <div className="flex shrink-0 items-center gap-1">
                    {d.status !== "revoked" && (
                      <Button
                        size="icon-sm"
                        variant="ghost"
                        title="Revoke access"
                        onClick={() => onRevokeDevice(d.device_id)}
                      >
                        <ShieldBan className="h-3.5 w-3.5 text-amber-300" />
                      </Button>
                    )}
                    <Button
                      size="icon-sm"
                      variant="ghost"
                      title="Remove device"
                      onClick={() => onRemoveDevice(d.device_id)}
                    >
                      <Trash2 className="h-3.5 w-3.5 text-rose-400" />
                    </Button>
                  </div>
                )}
              </div>
            ))
          )}
        </div>
      </DialogContent>
    </Dialog>
  );
};
