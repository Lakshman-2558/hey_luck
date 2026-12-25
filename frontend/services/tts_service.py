"""Text-to-speech with automatic voice selection from reply script."""

from __future__ import annotations

import asyncio
import tempfile
import threading
import time
import uuid
from pathlib import Path

from backend.core.config import get_settings
from backend.core.logging import get_logger
from frontend.services.language import EDGE_VOICE_BY_LANG, detect_lang_from_text, prepare_text_for_tts

logger = get_logger(__name__)


class TTSServiceError(Exception):
    """Raised when speech synthesis fails."""


class TTSService:
    """Speak text; edge-tts picks Telugu/Hindi/English voice from the text itself."""

    def __init__(self, *, rate: int = 195, volume: float = 1.0) -> None:
        settings = get_settings()
        self._rate = rate
        self._volume = volume
        self._engine_name = (settings.tts_engine or "edge").strip().lower()
        self._default_voice = (settings.tts_voice or "").strip() or EDGE_VOICE_BY_LANG["en"]
        self._elevenlabs_api_key = (settings.elevenlabs_api_key or "").strip()
        self._elevenlabs_voice_id = (settings.elevenlabs_voice_id or "").strip() or "21m00Tcm4TlvDq8ikWAM"
        self._elevenlabs_model_id = (settings.elevenlabs_model_id or "").strip() or "eleven_multilingual_v2"
        self._lock = threading.Lock()
        self._cancel_lock = threading.Lock()
        self._cancel_gen = 0
        self._stop_event = threading.Event()
        self._pyttsx3_playing = False

    @property
    def cancel_generation(self) -> int:
        """Monotonic counter incremented on every stop() call to prevent stale speak() races."""
        with self._cancel_lock:
            return self._cancel_gen

    @property
    def is_playing(self) -> bool:
        """Return True if TTS audio is actively playing."""
        if self._pyttsx3_playing:
            return True
        try:
            import pygame
            return bool(pygame.mixer.get_init() and pygame.mixer.music.get_busy())
        except Exception:
            return False

    def stop(self) -> None:
        """Signal active TTS playback to stop immediately without cross-thread mixer unloading."""
        with self._cancel_lock:
            self._cancel_gen += 1
        self._stop_event.set()
        try:
            import pygame
            if pygame.mixer.get_init() and pygame.mixer.music.get_busy():
                pygame.mixer.music.stop()
        except Exception:
            pass

    def speak(
        self,
        text: str,
        *,
        language: str | None = None,
        cancel_generation: int | None = None,
    ) -> None:
        cleaned = (text or "").strip()
        if not cleaned:
            return
        with self._lock:
            if cancel_generation is not None and self.cancel_generation != cancel_generation:
                logger.info("[TTS] skipped stale speak() cancelled before lock acquisition")
                return
            self._stop_event.clear()
            if self._engine_name == "pyttsx3":
                self._speak_pyttsx3(cleaned)
            elif self._engine_name == "gemini":
                try:
                    self._speak_gemini(cleaned)
                except Exception as exc:
                    if self._stop_event.is_set():
                        return
                    logger.warning("Gemini TTS failed (%s); falling back to edge-tts.", exc)
                    try:
                        self._speak_edge(cleaned, language=language)
                    except Exception as edge_exc:
                        if self._stop_event.is_set():
                            return
                        logger.warning("Edge TTS fallback failed (%s); falling back to offline pyttsx3.", edge_exc)
                        self._speak_pyttsx3(cleaned)
            elif self._engine_name == "elevenlabs":
                try:
                    self._speak_elevenlabs(cleaned)
                except Exception as exc:
                    if self._stop_event.is_set():
                        return
                    logger.warning("ElevenLabs TTS failed (%s); falling back to edge-tts.", exc)
                    try:
                        self._speak_edge(cleaned, language=language)
                    except Exception as edge_exc:
                        if self._stop_event.is_set():
                            return
                        logger.warning("Edge TTS fallback failed (%s); falling back to offline pyttsx3.", edge_exc)
                        self._speak_pyttsx3(cleaned)
            else:
                try:
                    self._speak_edge(cleaned, language=language)
                except Exception as exc:
                    if self._stop_event.is_set():
                        return
                    logger.warning("Edge TTS failed (%s); falling back to offline pyttsx3.", exc)
                    self._speak_pyttsx3(cleaned)

    def _play_audio_file(self, tmp_path: Path, text: str) -> None:
        """Play a temporary MP3/WAV file via pygame with barge-in stop and accurate watchdog."""
        import pygame

        audio_duration = 0.0
        if tmp_path.suffix.lower() == ".wav":
            try:
                import wave
                with wave.open(str(tmp_path), "rb") as wf:
                    rate = wf.getframerate() or 24000
                    audio_duration = wf.getnframes() / float(rate)
            except Exception:
                audio_duration = 0.0

        try:
            if self._stop_event.is_set():
                logger.info("[TTS] cancel before playback started")
                return
            if not pygame.mixer.get_init():
                pygame.mixer.init()
            pygame.mixer.music.load(str(tmp_path))
            pygame.mixer.music.set_volume(self._volume)
            pygame.mixer.music.play()

            start_play = time.perf_counter()
            max_play_time = max(20.0, audio_duration + 12.0, len(text) * 0.45 + 12.0)
            while pygame.mixer.music.get_busy():
                if self._stop_event.wait(timeout=0.02):
                    pygame.mixer.music.stop()
                    logger.info("[TTS] cancel (stopped mid-playback)")
                    break
                if time.perf_counter() - start_play > max_play_time:
                    logger.warning("[TTS] Playback exceeded watchdog limit (%.1fs). Forcing stop.", max_play_time)
                    pygame.mixer.music.stop()
                    break
        finally:
            try:
                if pygame.mixer.get_init():
                    pygame.mixer.music.stop()
                    pygame.mixer.music.unload()
            except Exception:
                pass
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass

    def _speak_gemini(self, text: str) -> None:
        from backend.voice.gemini_tts import GeminiTTSService

        audio_bytes, media_type = GeminiTTSService().synthesize_bytes(text)
        ext = ".mp3" if "mpeg" in media_type or "mp3" in media_type else ".wav"
        tmp_path = Path(tempfile.gettempdir()) / f"hey_luck_tts_gemini_{uuid.uuid4().hex}{ext}"
        try:
            with open(tmp_path, "wb") as f:
                f.write(audio_bytes)
            self._play_audio_file(tmp_path, text)
        except Exception as exc:
            tmp_path.unlink(missing_ok=True)
            raise TTSServiceError(f"Failed to speak with Gemini TTS: {exc}") from exc

    def speak_stream(
        self,
        text_generator: Iterator[str],
        audio_queue: Any | None = None,
        output_sink: Any | None = None,
    ) -> float | None:
        """Stream ElevenLabs synthesized audio chunks from text generator with fault tolerance."""
        from backend.voice.streaming_tts import ElevenLabsStreamingTTS, ElevenLabsStreamingTTSError
        import time

        streaming_tts = ElevenLabsStreamingTTS()
        t0 = time.perf_counter()
        ttfa: float | None = None
        chunks_sent = 0

        try:
            for text_chunk in text_generator:
                cleaned = (text_chunk or "").strip()
                if not cleaned:
                    continue
                for audio_chunk in streaming_tts.stream_text(cleaned):
                    if audio_chunk:
                        if ttfa is None:
                            ttfa = time.perf_counter() - t0
                            logger.info("Time to first ElevenLabs audio chunk (TTFA): %.4fs", ttfa)
                        chunks_sent += 1
                        if audio_queue:
                            audio_queue.enqueue_chunk(audio_chunk)
                        elif output_sink:
                            output_sink(audio_chunk)
                        else:
                            self.speak(cleaned)
            if audio_queue:
                audio_queue.finish_stream()
            return ttfa
        except ElevenLabsStreamingTTSError as exc:
            logger.warning("Streaming ElevenLabs TTS error (%s). Falling back to non-streaming speak.", exc)
            return None
        except Exception as exc:
            logger.exception("Unexpected error during streaming TTS: %s", exc)
            if audio_queue:
                audio_queue.interrupt()
            return ttfa

    def _speak_edge(self, text: str, *, language: str | None = None) -> None:
        try:
            import edge_tts
            import pygame
        except ImportError as exc:
            raise TTSServiceError(
                "edge-tts/pygame missing. Run: pip install edge-tts pygame"
            ) from exc

        spoken_text, voice = prepare_text_for_tts(
            text,
            fallback_voice=self._default_voice,
            language=language,
        )
        lang = detect_lang_from_text(spoken_text)
        tmp_path = Path(tempfile.gettempdir()) / f"hey_luck_tts_{uuid.uuid4().hex}.mp3"
        logger.info("TTS edge lang=%s voice=%s chars=%s", lang, voice, len(spoken_text))

        async def _synthesize() -> None:
            communicate = edge_tts.Communicate(spoken_text, voice)
            await asyncio.wait_for(communicate.save(str(tmp_path)), timeout=25.0)

        try:
            if self._stop_event.is_set():
                logger.info("[TTS] cancel before edge synthesis")
                return
            try:
                asyncio.run(_synthesize())
            except Exception as primary_exc:
                # Retry once with a widely available natural female neural voice before offline fallback
                if self._stop_event.is_set() or lang != "en" or voice == "en-IN-NeerjaNeural":
                    raise
                logger.warning(
                    "Edge TTS voice '%s' failed (%s); retrying with female voice 'en-IN-NeerjaNeural'.",
                    voice,
                    primary_exc,
                )
                voice = "en-IN-NeerjaNeural"
                asyncio.run(_synthesize())
            if self._stop_event.is_set():
                logger.info("[TTS] cancel after edge synthesis")
                tmp_path.unlink(missing_ok=True)
                return
            self._play_audio_file(tmp_path, text)
        except Exception as exc:  # noqa: BLE001
            tmp_path.unlink(missing_ok=True)
            raise TTSServiceError(f"Failed to speak with edge-tts: {exc}") from exc

    def _speak_pyttsx3(self, text: str) -> None:
        import pyttsx3

        engine = None
        finished = threading.Event()
        token = None
        try:
            logger.info("TTS pyttsx3 chars=%s", len(text))
            engine = pyttsx3.init()
            engine.setProperty("rate", self._rate)
            engine.setProperty("volume", self._volume)

            lang = detect_lang_from_text(text)
            matched_voice = _find_pyttsx3_voice(engine, lang)
            if matched_voice:
                engine.setProperty("voice", matched_voice)
                logger.info("TTS pyttsx3 selected female/matched voice=%s lang=%s", matched_voice, lang)
            elif lang != "en":
                logger.warning(
                    "Offline pyttsx3 fallback has no installed Windows voice for lang=%s; "
                    "install edge-tts/network connectivity or Windows %s speech pack for native pronunciation.",
                    lang,
                    lang,
                )

            def _on_finished(name: str | None = None, completed: bool = True) -> None:
                finished.set()

            token = engine.connect("finished-utterance", _on_finished)
            self._pyttsx3_playing = True
            engine.say(text)
            engine.startLoop(False)

            start_play = time.perf_counter()
            max_play_time = max(15.0, len(text) * 0.45 + 10.0)
            while not finished.is_set():
                if self._stop_event.is_set():
                    engine.stop()
                    logger.info("[TTS] pyttsx3 cancelled mid-playback")
                    break
                if time.perf_counter() - start_play > max_play_time:
                    logger.warning("[TTS] pyttsx3 playback exceeded watchdog limit (%.1fs). Stopping.", max_play_time)
                    engine.stop()
                    break
                engine.iterate()
                time.sleep(0.03)
        except Exception as exc:  # noqa: BLE001
            raise TTSServiceError(f"Failed to speak: {exc}") from exc
        finally:
            self._pyttsx3_playing = False
            if engine is not None:
                if token is not None:
                    try:
                        engine.disconnect(token)
                    except Exception:  # noqa: BLE001
                        pass
                try:
                    engine.endLoop()
                except Exception:  # noqa: BLE001
                    pass
                try:
                    engine.stop()
                except Exception:  # noqa: BLE001
                    pass

    def _speak_elevenlabs(self, text: str) -> None:
        try:
            import httpx
            import pygame
        except ImportError as exc:
            raise TTSServiceError(
                "httpx/pygame missing. Run: pip install httpx pygame"
            ) from exc

        if not self._elevenlabs_api_key or self._elevenlabs_api_key == "your_elevenlabs_api_key_here":
            raise TTSServiceError(
                "ELEVENLABS_API_KEY is not set or is a placeholder. Please configure it in your .env file."
            )

        url = f"https://api.elevenlabs.io/v1/text-to-speech/{self._elevenlabs_voice_id}"
        headers = {
            "Accept": "audio/mpeg",
            "Content-Type": "application/json",
            "xi-api-key": self._elevenlabs_api_key,
        }
        data = {
            "text": text,
            "model_id": self._elevenlabs_model_id,
            "voice_settings": {
                "stability": 0.5,
                "similarity_boost": 0.75,
            }
        }
        tmp_path = Path(tempfile.gettempdir()) / f"hey_luck_tts_eleven_{uuid.uuid4().hex}.mp3"
        logger.info("TTS ElevenLabs voice=%s model=%s chars=%s", self._elevenlabs_voice_id, self._elevenlabs_model_id, len(text))

        try:
            with httpx.Client() as client:
                response = client.post(url, json=data, headers=headers, timeout=30.0)
                if response.status_code != 200:
                    try:
                        err_msg = response.json().get("detail", {}).get("message", response.text)
                    except Exception:
                        err_msg = response.text
                    raise TTSServiceError(f"ElevenLabs API error (HTTP {response.status_code}): {err_msg}")
                
                with open(tmp_path, "wb") as f:
                    f.write(response.content)

            self._play_audio_file(tmp_path, text)
        except Exception as exc:
            tmp_path.unlink(missing_ok=True)
            if isinstance(exc, TTSServiceError):
                raise
            raise TTSServiceError(f"Failed to speak with ElevenLabs: {exc}") from exc


_FEMALE_VOICE_HINTS = (
    "zira",
    "heera",
    "aria",
    "ava",
    "jenny",
    "neerja",
    "hazel",
    "susan",
    "eva",
    "shruti",
    "swara",
    "pallavi",
    "aarohi",
    "sapna",
    "sobhana",
    "tanishaa",
    "dhwani",
    "female",
)


def _is_female_voice(voice: object) -> bool:
    gender = str(getattr(voice, "gender", "") or "").lower()
    if "female" in gender:
        return True
    name = str(getattr(voice, "name", "") or "").lower()
    vid = str(getattr(voice, "id", "") or "").lower()
    return any(hint in name or hint in vid for hint in _FEMALE_VOICE_HINTS)


def _find_pyttsx3_voice(engine: object, lang_code: str) -> str | None:
    """Return a matching SAPI5 voice id, strongly preferring FEMALE voices even on English fallback."""
    try:
        voices = list(engine.getProperty("voices") or [])  # type: ignore[attr-defined]
    except Exception:
        return None
    if not voices:
        return None
    target = (lang_code or "en").lower()

    def _matches_lang(voice: object) -> bool:
        langs = [str(l).lower() for l in (getattr(voice, "languages", None) or [])]
        name = str(getattr(voice, "name", "") or "").lower()
        vid = str(getattr(voice, "id", "") or "").lower()
        return any(l.startswith(target) for l in langs) or f"_{target}_" in vid or f"-{target}-" in vid or target in name

    # 1. Exact language match + female
    for voice in voices:
        if _matches_lang(voice) and _is_female_voice(voice):
            return getattr(voice, "id", None)
    # 2. Any installed female voice (avoids Windows default male David voice)
    for voice in voices:
        if _is_female_voice(voice):
            return getattr(voice, "id", None)
    # 3. Any language match
    if target != "en":
        for voice in voices:
            if _matches_lang(voice):
                return getattr(voice, "id", None)
    return None
