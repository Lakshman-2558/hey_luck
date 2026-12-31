import React, { useCallback, useEffect, useRef, useState } from "react";
import { Camera, CameraOff, Loader2, Sparkles } from "lucide-react";

interface CameraWorkspaceViewProps {
  analyzing: boolean;
  isBlackout: boolean;
  onCapture: (frameDataUrl: string, prompt?: string) => void;
  onRequestHardwareRelease?: () => Promise<void> | void;
  captureRequestId?: string | null;
  onFulfillCaptureRequest?: (requestId: string, frameDataUrl: string) => void;
  onError?: (message: string) => void;
}

const DEFAULT_PROMPT = "Analyze this image and describe what you see, including key objects and text.";
const QUICK_PROMPT = "What am I holding?";

export const CameraWorkspaceView: React.FC<CameraWorkspaceViewProps> = ({
  analyzing,
  isBlackout,
  onCapture,
  onRequestHardwareRelease,
  captureRequestId = null,
  onFulfillCaptureRequest,
  onError,
}) => {
  const videoRef = useRef<HTMLVideoElement | null>(null);
  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const streamRef = useRef<MediaStream | null>(null);
  const releaseRef = useRef(onRequestHardwareRelease);
  releaseRef.current = onRequestHardwareRelease;
  const fulfilledReqRef = useRef<string | null>(null);

  const [cameraReady, setCameraReady] = useState(false);
  const [localError, setLocalError] = useState<string | null>(null);

  const stopStream = useCallback(() => {
    const active = streamRef.current;
    if (active) {
      active.getTracks().forEach((track) => {
        try {
          track.stop();
        } catch {
          // Ignore track stop errors during teardown
        }
      });
      streamRef.current = null;
    }
    if (videoRef.current) {
      videoRef.current.srcObject = null;
    }
    setCameraReady(false);
  }, []);

  useEffect(() => {
    if (isBlackout) {
      stopStream();
      setLocalError("Camera is disabled while BLACKOUT privacy mode is active.");
      return;
    }

    let cancelled = false;
    setLocalError(null);

    if (
      typeof navigator === "undefined" ||
      !navigator.mediaDevices ||
      typeof navigator.mediaDevices.getUserMedia !== "function"
    ) {
      const msg = "Webcam access is unavailable in this environment.";
      setLocalError(msg);
      onError?.(msg);
      return;
    }

    void (async () => {
      const acquireStream = async (): Promise<MediaStream> => {
        try {
          return await navigator.mediaDevices.getUserMedia({ video: true });
        } catch (firstErr) {
          const errName = firstErr instanceof Error ? firstErr.name : "";
          const isLocked =
            errName === "NotReadableError" || errName === "TrackStartError";
          if (isLocked && releaseRef.current) {
            // Release backend OpenCV camera lock so integrated Live Vision can take over on Windows
            await releaseRef.current();
            return await navigator.mediaDevices.getUserMedia({ video: true });
          }
          throw firstErr;
        }
      };

      try {
        const stream = await acquireStream();
        if (cancelled) {
          stream.getTracks().forEach((t) => t.stop());
          return;
        }
        streamRef.current = stream;
        if (videoRef.current) {
          videoRef.current.srcObject = stream;
          if (typeof videoRef.current.play === "function") {
            try {
              const playPromise = videoRef.current.play();
              if (playPromise && typeof playPromise.catch === "function") {
                void playPromise.catch(() => undefined);
              }
            } catch {
              // Ignore unimplemented media play() in headless/test DOM environments
            }
          }
        }
        setCameraReady(true);
      } catch (err) {
        if (cancelled) return;
        const msg =
          err instanceof Error
            ? `Unable to access camera: ${err.message}`
            : "Camera permission denied or no webcam detected.";
        setLocalError(msg);
        onError?.(msg);
      }
    })();

    return () => {
      cancelled = true;
      stopStream();
    };
  }, [isBlackout, onError, stopStream]);

  const handleCapture = useCallback(
    (prompt: string = DEFAULT_PROMPT) => {
      if (analyzing || isBlackout || !cameraReady) return;
      const video = videoRef.current;
      const canvas = canvasRef.current;
      if (!video || !canvas) return;

      const width = video.videoWidth || 640;
      const height = video.videoHeight || 480;
      canvas.width = width;
      canvas.height = height;
      const ctx = canvas.getContext("2d");
      if (!ctx) return;

      // Capture un-mirrored frame so on-screen text/labels remain readable for OCR & vision
      ctx.drawImage(video, 0, 0, width, height);
      const dataUrl = canvas.toDataURL("image/jpeg", 0.8);
      onCapture(dataUrl, prompt);
    },
    [analyzing, cameraReady, isBlackout, onCapture]
  );

  // Fulfill backend analyze_camera_frame requests directly from Live Vision (zero OpenCV lock conflict)
  useEffect(() => {
    if (!captureRequestId || isBlackout || !cameraReady || !onFulfillCaptureRequest) return;
    if (fulfilledReqRef.current === captureRequestId) return;

    let cancelled = false;
    let attempts = 0;
    const tryCapture = () => {
      if (cancelled || fulfilledReqRef.current === captureRequestId) return;
      const video = videoRef.current;
      const canvas = canvasRef.current;
      if (video && canvas && (video.videoWidth > 0 || attempts >= 6)) {
        const width = video.videoWidth || 640;
        const height = video.videoHeight || 480;
        canvas.width = width;
        canvas.height = height;
        const ctx = canvas.getContext("2d");
        if (ctx) {
          ctx.drawImage(video, 0, 0, width, height);
          const dataUrl = canvas.toDataURL("image/jpeg", 0.8);
          fulfilledReqRef.current = captureRequestId;
          onFulfillCaptureRequest(captureRequestId, dataUrl);
          return;
        }
      }
      attempts += 1;
      if (attempts < 40) {
        window.setTimeout(tryCapture, 100);
      }
    };
    tryCapture();

    return () => {
      cancelled = true;
    };
  }, [cameraReady, captureRequestId, isBlackout, onFulfillCaptureRequest]);

  return (
    <div
      data-testid="camera-workspace"
      className="relative flex h-full w-full min-h-0 flex-col items-center justify-center overflow-hidden rounded-2xl border border-white/[0.12] bg-slate-950/60"
    >
      <style>{`
        @keyframes visionScanLine {
          0% { transform: translateY(0%); opacity: 0.15; }
          50% { opacity: 0.9; }
          100% { transform: translateY(100%); opacity: 0.15; }
        }
      `}</style>

      {localError ? (
        <div className="flex flex-col items-center gap-3 px-6 text-center">
          <div className="flex h-12 w-12 items-center justify-center rounded-2xl border border-rose-400/25 bg-rose-500/10 text-rose-300">
            <CameraOff className="h-5 w-5" />
          </div>
          <p className="max-w-xs text-xs leading-relaxed text-slate-300">{localError}</p>
        </div>
      ) : (
        <div className="relative flex h-full w-full items-center justify-center overflow-hidden">
          <video
            ref={videoRef}
            autoPlay
            playsInline
            muted
            data-testid="camera-live-video"
            className="h-full w-full scale-x-[-1] rounded-2xl border border-white/[0.12] object-cover"
          />

          {/* Loading shimmer before first camera frame arrives */}
          {!cameraReady && (
            <div className="absolute inset-0 flex flex-col items-center justify-center gap-2 bg-[#0b1120]/80 backdrop-blur-sm">
              <Loader2 className="h-5 w-5 animate-spin text-emerald-300" />
              <span className="text-xs text-slate-300">Starting camera preview…</span>
            </div>
          )}

          {/* Scanning Line & Analyzing Overlay */}
          {analyzing && (
            <div
              data-testid="camera-analyzing-overlay"
              className="pointer-events-none absolute inset-0 overflow-hidden rounded-2xl bg-sky-950/25 backdrop-blur-[1px]"
            >
              <div
                className="h-full w-full"
                style={{ animation: "visionScanLine 1.8s ease-in-out infinite" }}
              >
                <div className="h-[2px] w-full bg-gradient-to-r from-transparent via-sky-300 to-transparent shadow-[0_0_16px_rgba(125,211,252,0.9)]" />
              </div>
              <div className="absolute left-1/2 top-4 flex -translate-x-1/2 items-center gap-2 rounded-full border border-sky-300/35 bg-[#0b1120]/85 px-3.5 py-1.5 text-xs font-medium text-sky-100 backdrop-blur-md">
                <Loader2 className="h-3.5 w-3.5 animate-spin text-sky-300" />
                Analyzing frame…
              </div>
            </div>
          )}

          {/* Bottom Capture Controls Overlay */}
          <div className="absolute inset-x-0 bottom-3 z-20 flex flex-wrap items-center justify-center gap-2 px-3">
            <button
              type="button"
              data-testid="camera-capture-btn"
              disabled={!cameraReady || analyzing || isBlackout}
              onClick={() => handleCapture(DEFAULT_PROMPT)}
              className="inline-flex shrink-0 items-center gap-2 whitespace-nowrap rounded-full border border-[rgba(125,211,252,0.34)] bg-[rgba(10,26,38,0.88)] px-4 py-2 text-xs font-semibold text-[#f0f9ff] shadow-[0_10px_28px_rgba(2,132,199,0.22)] backdrop-blur-xl transition-all hover:border-sky-300/60 hover:bg-[#14374e] active:scale-[0.97] disabled:cursor-not-allowed disabled:opacity-50"
            >
              {analyzing ? (
                <Loader2 className="h-3.5 w-3.5 animate-spin text-sky-300" />
              ) : (
                <Camera className="h-3.5 w-3.5 text-sky-300" />
              )}
              <span>Capture &amp; Analyze</span>
            </button>

            <button
              type="button"
              data-testid="camera-quick-prompt-btn"
              disabled={!cameraReady || analyzing || isBlackout}
              onClick={() => handleCapture(QUICK_PROMPT)}
              className="inline-flex shrink-0 items-center gap-1.5 whitespace-nowrap rounded-full border border-[rgba(125,211,252,0.18)] bg-[rgba(7,19,29,0.78)] px-3.5 py-2 text-xs font-medium text-[#f0f9ff] backdrop-blur-xl transition-all hover:border-[rgba(125,211,252,0.32)] hover:bg-[rgba(15,41,58,0.72)] active:scale-[0.97] disabled:cursor-not-allowed disabled:opacity-50"
            >
              <Sparkles className="h-3.5 w-3.5 text-sky-300" />
              <span>{QUICK_PROMPT}</span>
            </button>
          </div>
        </div>
      )}

      {/* Hidden canvas for base64 JPEG capture */}
      <canvas ref={canvasRef} className="hidden" aria-hidden="true" />
    </div>
  );
};

export default CameraWorkspaceView;
