"""Dynamic Visualization Intent Detection and Structured Visual Spec Generation.

Detects when user requests or assistant replies warrant an interactive diagram,
flowchart, architecture view, chart, or SVG visual explanation, and builds a
validated VisualizationSpec via the provider-agnostic AIProviderManager.
"""

from __future__ import annotations

import base64
import json
import re
import urllib.parse
import uuid
from typing import Any, Literal

import httpx
from pydantic import BaseModel, Field

from backend.ai import AIProviderError, ModelProfileName, build_routing_kwargs, get_ai_manager
from backend.core.config import get_settings
from backend.core.logging import get_logger
from backend.security import PrivacyBlackoutError, get_security_manager

logger = get_logger(__name__)

VisualizationKind = Literal[
    "diagram",
    "flowchart",
    "architecture",
    "sequence",
    "mindmap",
    "chart",
    "visual_explanation",
    "image",
    "none",
]

VisualizationRenderType = Literal["mermaid", "chart", "svg", "image", "steps"]


class VisualizationStep(BaseModel):
    """One interactive step in a step-by-step visual explanation."""

    step_number: int
    title: str
    description: str
    tag: str | None = None


class VisualizationIntent(BaseModel):
    """Result of evaluating whether a turn requests or contains visual content."""

    requested: bool = False
    kind: VisualizationKind = "none"
    reason: str = ""
    confidence: float = 0.0


class ChartSeriesItem(BaseModel):
    """Series definition for interactive SVG charts."""

    key: str
    label: str
    color: str = "#60A5FA"


class VisualizationSpec(BaseModel):
    """Typed payload rendered inside the left-panel Visualization Workspace."""

    id: str = Field(default_factory=lambda: f"viz_{uuid.uuid4().hex[:10]}")
    title: str
    subtitle: str = ""
    type: VisualizationRenderType
    kind: str = "diagram"
    mermaid_code: str | None = None
    chart_type: Literal["bar", "line", "area", "pie"] | None = None
    chart_data: list[dict[str, Any]] | None = None
    chart_x_key: str | None = None
    chart_series: list[ChartSeriesItem] | None = None
    chart_unit: str | None = None
    svg_markup: str | None = None
    image_url: str | None = None
    steps: list[VisualizationStep] | None = None
    summary: str = ""
    source: str = "ai"


class _StructuredChartRow(BaseModel):
    """Gemini-schema-safe data point row for charts."""

    label: str
    value: float
    secondary_value: float | None = None


class _GeneratedVisualizationPayload(BaseModel):
    """Schema passed to AIProvider.generate_structured (primitive/explicit types only)."""

    render_type: Literal["mermaid", "chart", "svg", "steps"] = Field(
        description=(
            "Choose 'mermaid' for flowcharts, system architectures, sequence diagrams, "
            "ER diagrams, class diagrams, state machines, or mindmaps. "
            "Choose 'chart' for quantitative comparisons, trends, metrics, or breakdowns. "
            "Choose 'steps' for step-by-step visual explanations of how a process works. "
            "Choose 'svg' for spatial/conceptual visual illustrations."
        )
    )
    kind: Literal[
        "diagram",
        "flowchart",
        "architecture",
        "sequence",
        "mindmap",
        "chart",
        "visual_explanation",
    ]
    title: str = Field(description="Concise title for the visualization (3-8 words).")
    subtitle: str = Field(default="", description="Short 1-line subtitle describing the visual.")
    summary: str = Field(default="", description="Brief 1-2 sentence explanation of key takeaways.")
    mermaid_code: str | None = Field(
        default=None,
        description="Valid Mermaid diagram definition when render_type is 'mermaid'. No markdown fences.",
    )
    chart_type: Literal["bar", "line", "area", "pie"] | None = Field(
        default=None,
        description="Chart type when render_type is 'chart'.",
    )
    chart_x_label: str | None = Field(default="Category", description="Label for the X axis / slice name.")
    chart_primary_label: str | None = Field(default="Value", description="Legend label for primary series.")
    chart_secondary_label: str | None = Field(default=None, description="Optional legend label for second series.")
    chart_unit: str | None = Field(default=None, description="Optional unit suffix e.g. '%', 'ms', 'USD'.")
    chart_rows: list[_StructuredChartRow] = Field(
        default_factory=list,
        description="Data points when render_type is 'chart' (3 to 12 items).",
    )
    svg_markup: str | None = Field(
        default=None,
        description=(
            "Self-contained dark-theme SVG markup with viewBox='0 0 800 480' when render_type is 'svg'. "
            "Must use clean vector shapes, gradients, and readable light text (#E2E8F0) on dark/transparent background. "
            "Never include <script> or event handlers."
        ),
    )
    steps: list[VisualizationStep] = Field(
        default_factory=list,
        description="3 to 8 sequential steps when render_type is 'steps'.",
    )


_MERMAID_FENCE_RE = re.compile(r"```mermaid\s*\n(.*?)```", re.DOTALL | re.IGNORECASE)
_VISUAL_CODE_FENCE_RE = re.compile(
    r"```(?:svg|mermaid)\b[^\n]*\n.*?```|```xml\b[^\n]*\n\s*(?:<\?xml[^>]*>\s*)?<svg\b.*?```",
    re.DOTALL | re.IGNORECASE,
)
_SVG_SCRIPT_RE = re.compile(r"<\s*(script|foreignObject|iframe|object|embed)\b[^>]*>.*?<\s*/\s*\1\s*>", re.DOTALL | re.IGNORECASE)
_SVG_SELF_CLOSE_DANGEROUS_RE = re.compile(r"<\s*(script|foreignObject|iframe|object|embed)\b[^>]*/\s*>", re.IGNORECASE)
_SVG_EVENT_ATTR_RE = re.compile(r"\s+on[a-z]+\s*=\s*(\"[^\"]*\"|'[^']*'|[^\s>]+)", re.IGNORECASE)
_SVG_JS_URI_RE = re.compile(r"(href|xlink:href)\s*=\s*([\"'])\s*javascript:[^\"']*\2", re.IGNORECASE)

_DIAGRAM_PATTERNS: tuple[tuple[re.Pattern[str], VisualizationKind], ...] = (
    (re.compile(r"\b(flowchart|flow\s*chart|decision\s*tree|workflow\s*diagram)\b", re.I), "flowchart"),
    (re.compile(r"\b(architecture|system\s*design|infra(structure)?\s*diagram|pipeline\s*diagram|microservices?\s*diagram)\b", re.I), "architecture"),
    (re.compile(r"\b(sequence\s*diagram|call\s*flow|request\s*flow)\b", re.I), "sequence"),
    (re.compile(r"\b(mind\s*map|concept\s*map)\b", re.I), "mindmap"),
    (re.compile(r"\b(diagram|er\s*diagram|class\s*diagram|state\s*diagram|block\s*diagram|uml|gantt)\b", re.I), "diagram"),
    (re.compile(r"\b(bar\s*chart|line\s*chart|pie\s*chart|area\s*chart|histogram|scatter\s*plot|chart|graph|plot)\b", re.I), "chart"),
    (
        re.compile(
            r"\b(generate|create|make|draw|paint|sketch|render|design|produce|show)\b"
            r"(?:\s+(?:me|us))?(?:\s+(?:a|an|the|some))?(?:\s+[a-z0-9'_-]+){0,6}\s+"
            r"(image|images|picture|pictures|pic|pics|photo|photograph|artwork|illustration|portrait|wallpaper|logo|poster|icon|drawing|painting|sketch|scene)\b",
            re.I,
        ),
        "image",
    ),
    (re.compile(r"\b(draw|paint|sketch)\s+(?:me\s+)?(?:a|an|the)\b", re.I), "image"),
    (re.compile(r"\b(visual\s*explanation|visualize|visualise|visually|show\s+me\s+(how|a\s+visual)|illustrate|render\s+(a|an)|generate\s+(an?\s+)?visual)\b", re.I), "visual_explanation"),
    (re.compile(r"\b(create|make|build|generate|show)\s+(an?\s+)?(visual|infographic)\b", re.I), "visual_explanation"),
)


def detect_visualization_intent(
    user_message: str,
    assistant_reply: str | None = None,
) -> VisualizationIntent:
    """Deterministically detect if the user asked for or the reply includes a visual."""
    reply_text = (assistant_reply or "").strip()
    if reply_text and _MERMAID_FENCE_RE.search(reply_text):
        return VisualizationIntent(
            requested=True,
            kind="diagram",
            reason="Assistant reply contains a Mermaid diagram block.",
            confidence=0.98,
        )

    msg = (user_message or "").strip()
    if not msg:
        return VisualizationIntent(requested=False, kind="none", reason="Empty prompt.", confidence=0.0)

    # Avoid false positives on ordinary email/file/app/camera-analysis commands
    if re.search(
        r"\b(show\s+me\s+my\s+(emails?|inbox|calendar|reminders?|files?|photos?|pictures?|images?|screenshots?)|"
        r"open\s+(youtube|chrome|edge|gmail|notepad)|"
        r"what(?:'s|\s+is)\s+in\s+(?:this|the)\s+(?:image|photo|picture)|"
        r"(?:analyze|describe|read|inspect|upload|attach)\s+(?:this|the|my|an?)\s+(?:image|photo|picture|screenshot))\b",
        msg,
        re.I,
    ):
        return VisualizationIntent(requested=False, kind="none", reason="Standard action/analysis command.", confidence=0.0)

    for pattern, kind in _DIAGRAM_PATTERNS:
        if pattern.search(msg):
            return VisualizationIntent(
                requested=True,
                kind=kind,
                reason=f"Matched visual request pattern ({kind}).",
                confidence=0.9,
            )

    return VisualizationIntent(requested=False, kind="none", reason="No visual intent detected.", confidence=0.0)


def sanitize_svg(raw_svg: str) -> str:
    """Strip executable scripts, foreignObjects, and event handlers from SVG markup."""
    cleaned = (raw_svg or "").strip()
    if not cleaned:
        return ""
    cleaned = _SVG_SCRIPT_RE.sub("", cleaned)
    cleaned = _SVG_SELF_CLOSE_DANGEROUS_RE.sub("", cleaned)
    cleaned = _SVG_EVENT_ATTR_RE.sub("", cleaned)
    cleaned = _SVG_JS_URI_RE.sub("", cleaned)
    if "<svg" not in cleaned.lower():
        return ""
    if "viewbox" not in cleaned.lower():
        cleaned = re.sub(r"<svg\b", '<svg viewBox="0 0 800 480"', cleaned, count=1, flags=re.I)
    return cleaned


def _sanitize_mermaid(raw_code: str) -> str:
    """Normalize Mermaid syntax returned by models so client rendering succeeds reliably."""
    code = (raw_code or "").strip()
    code = re.sub(r"^```(?:mermaid)?\s*|\s*```$", "", code, flags=re.IGNORECASE).strip()
    if "\\n" in code and "\n" not in code:
        code = code.replace("\\n", "\n")

    def _quote_label(m: re.Match[str]) -> str:
        node_id, label = m.group(1), m.group(2).strip()
        if not label or (label.startswith('"') and label.endswith('"')):
            return m.group(0)
        if any(ch in label for ch in ("(", ")", ":", "/", "&", ",")):
            safe_lbl = label.replace('"', "'")
            return f'{node_id}["{safe_lbl}"]'
        return m.group(0)

    # Quote unquoted node labels containing punctuation inside flowchart blocks like A[API (v1)]
    first_line = code.splitlines()[0].strip().lower() if code else ""
    if first_line.startswith(("flowchart", "graph")):
        code = re.sub(r"\b([A-Za-z0-9_-]+)\[([^\]\"]+)\]", _quote_label, code)
    return code


def strip_visual_code_blocks(text: str) -> str:
    """Remove raw fenced SVG and Mermaid code blocks already shown in the Visualization Stage."""
    raw = text or ""
    if not raw.strip():
        return ""
    cleaned = _VISUAL_CODE_FENCE_RE.sub("", raw)
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned).strip()
    return cleaned


def _extract_image_title(prompt: str) -> str:
    """Derive a concise human-readable title from an image generation prompt."""
    short_title = re.sub(
        r"^(?:please\s+|can\s+you\s+)?(?:generate|create|make|draw|paint|sketch|render|show)\s+(?:me\s+)?(?:an?\s+)?(?:image|picture|photo|artwork|illustration|portrait|wallpaper|logo|poster)\s+(?:of\s+)?",
        "",
        (prompt or "").strip(),
        flags=re.I,
    ).strip(" .!?")
    return (short_title or prompt or "Generated Image")[:64].strip().capitalize() or "Generated Image"


def _sniff_image_mime(data: bytes, header_content_type: str = "") -> str | None:
    """Validate and infer a safe raster image MIME type from response headers or magic bytes."""
    ctype = (header_content_type or "").split(";", 1)[0].strip().lower()
    if ctype.startswith("image/") and ctype != "image/svg+xml":
        return ctype
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"RIFF") and len(data) >= 12 and data[8:12] == b"WEBP":
        return "image/webp"
    if data.startswith((b"GIF87a", b"GIF89a")):
        return "image/gif"
    return None


def _fetch_pollinations_image(
    prompt: str,
    *,
    width: int = 1024,
    height: int = 1024,
    timeout_sec: float | None = None,
    api_key: str | None = None,
) -> tuple[bytes, str]:
    """Fetch a raster image from Pollinations.ai and return (bytes, mime_type).

    Tries the authenticated gateway (gen.pollinations.ai) first when POLLINATIONS_API_KEY
    is configured, then falls back to the classic public image.pollinations.ai endpoint.
    """
    settings = get_settings()
    resolved_key = (
        api_key if api_key is not None else getattr(settings, "pollinations_api_key", "")
    ).strip()
    resolved_timeout = float(
        timeout_sec if timeout_sec is not None else getattr(settings, "pollinations_timeout_sec", 20.0)
    )
    resolved_timeout = max(2.0, min(resolved_timeout, 60.0))

    encoded = urllib.parse.quote(prompt.strip(), safe="")
    candidates: list[tuple[str, dict[str, str]]] = []
    if resolved_key:
        candidates.append(
            (
                f"https://gen.pollinations.ai/image/{encoded}?width={width}&height={height}&nologo=true",
                {"Authorization": f"Bearer {resolved_key}"},
            )
        )
    candidates.append(
        (
            f"https://image.pollinations.ai/prompt/{encoded}?width={width}&height={height}&nologo=true",
            {},
        )
    )

    last_err: Exception | None = None
    for url, headers in candidates:
        host = urllib.parse.urlsplit(url).netloc
        try:
            resp = httpx.get(
                url,
                headers=headers,
                timeout=resolved_timeout,
                follow_redirects=True,
            )
            if resp.status_code != 200:
                last_err = AIProviderError(f"Pollinations ({host}) returned HTTP {resp.status_code}.")
                logger.info("Pollinations image attempt on %s returned HTTP %d", host, resp.status_code)
                continue
            body = resp.content or b""
            mime = _sniff_image_mime(body, resp.headers.get("content-type", ""))
            if not body or not mime:
                last_err = AIProviderError(f"Pollinations ({host}) did not return valid raster image bytes.")
                logger.info("Pollinations image attempt on %s returned non-image payload.", host)
                continue
            return body, mime
        except Exception as exc:  # noqa: BLE001
            last_err = exc
            logger.info("Pollinations image attempt on %s failed: %s", host, type(exc).__name__)

    raise AIProviderError(f"Pollinations image generation failed: {last_err}")


def extract_visualization_from_reply(reply: str, title_hint: str = "") -> VisualizationSpec | None:
    """Extract an embedded Mermaid diagram block directly from an assistant reply if present."""
    match = _MERMAID_FENCE_RE.search(reply or "")
    if not match:
        return None
    code = match.group(1).strip()
    if not code:
        return None

    lower_head = code.splitlines()[0].strip().lower() if code.splitlines() else ""
    kind = "diagram"
    if lower_head.startswith("sequencediagram"):
        kind = "sequence"
    elif lower_head.startswith("mindmap"):
        kind = "mindmap"
    elif lower_head.startswith(("flowchart", "graph")):
        kind = "flowchart"

    title = (title_hint or "System Diagram").strip()[:72]
    return VisualizationSpec(
        title=title,
        subtitle="Extracted directly from assistant response",
        type="mermaid",
        kind=kind,
        mermaid_code=code,
        source="extracted",
    )


class VisualizationService:
    """Generates structured VisualizationSpec payloads using AIProviderManager."""

    def __init__(self, ai_provider: Any | None = None) -> None:
        self._provider = ai_provider

    def _get_provider(self) -> Any:
        return self._provider or get_ai_manager()

    def generate(
        self,
        user_message: str,
        *,
        assistant_reply: str = "",
        preferred_kind: str | None = None,
    ) -> VisualizationSpec:
        """Generate or extract a VisualizationSpec for the given turn."""
        sec = get_security_manager()
        if sec.is_blackout:
            raise PrivacyBlackoutError("Visualization generation is blocked in BLACKOUT mode.")

        cleaned_msg = (user_message or "").strip()
        if not cleaned_msg:
            raise AIProviderError("Cannot generate visualization from an empty request.")

        # 1. Reuse embedded Mermaid block if assistant already produced one
        if assistant_reply:
            extracted = extract_visualization_from_reply(
                assistant_reply,
                title_hint=cleaned_msg[:60],
            )
            if extracted is not None:
                return extracted

        intent = detect_visualization_intent(cleaned_msg, assistant_reply)
        target_kind = preferred_kind or (intent.kind if intent.requested else "visual_explanation")
        provider = self._get_provider()

        # 2. For explicit image requests: primary AI raster provider -> Pollinations.ai -> SVG fallback
        svg_fallback_reason = ""
        if target_kind == "image":
            can_gen_img = callable(getattr(provider, "generate_image", None)) and (
                getattr(provider, "supports_image_generation", True) is not False
            )
            if can_gen_img:
                try:
                    img_res = provider.generate_image(cleaned_msg)
                    if isinstance(img_res, tuple) and len(img_res) == 2 and img_res[0]:
                        img_bytes, mime_type = img_res
                        b64 = base64.b64encode(img_bytes).decode("ascii")
                        title = _extract_image_title(cleaned_msg)
                        return VisualizationSpec(
                            title=title,
                            subtitle="Generated in Hey Luck Visualization Workspace",
                            summary=(assistant_reply[:280].strip() if assistant_reply else f"Visual render for: {cleaned_msg[:120]}"),
                            type="image",
                            kind="image",
                            image_url=f"data:{mime_type or 'image/png'};base64,{b64}",
                            source="ai",
                        )
                except PrivacyBlackoutError:
                    raise
                except (NotImplementedError, AIProviderError) as img_exc:
                    logger.info("Raster image generation unavailable (%s); trying Pollinations.ai.", img_exc)
                    svg_fallback_reason = "Vector illustration (raster image quota or model unavailable)"
                except Exception as img_exc:
                    logger.info("Raster image generation fallback triggered (%s); trying Pollinations.ai.", img_exc)
                    svg_fallback_reason = "Vector illustration fallback"
            else:
                svg_fallback_reason = "Vector illustration (active provider has no raster image model)"

            # Primary free raster fallback: Pollinations.ai (respects BLACKOUT checked above)
            try:
                if sec.is_blackout:
                    raise PrivacyBlackoutError("Visualization generation is blocked in BLACKOUT mode.")
                poll_bytes, poll_mime = _fetch_pollinations_image(cleaned_msg)
                poll_b64 = base64.b64encode(poll_bytes).decode("ascii")
                title = _extract_image_title(cleaned_msg)
                return VisualizationSpec(
                    title=title,
                    subtitle="Generated via Pollinations.ai",
                    summary=(
                        strip_visual_code_blocks(assistant_reply)[:280].strip()
                        if assistant_reply
                        else f"Visual render for: {cleaned_msg[:120]}"
                    ),
                    type="image",
                    kind="image",
                    image_url=f"data:{poll_mime or 'image/jpeg'};base64,{poll_b64}",
                    source="pollinations",
                )
            except PrivacyBlackoutError:
                raise
            except Exception as poll_exc:
                logger.info("Pollinations.ai fallback unavailable (%s); falling back to structured SVG visual.", poll_exc)

        svg_directive = (
            "- IMPORTANT: The user requested a visual image/illustration and raster generation is unavailable, "
            "so you MUST choose render_type='svg' (and NEVER 'steps') and craft a rich, detailed, multi-layered dark-theme SVG illustration "
            "(viewBox='0 0 800 480', crisp gradients, shapes, icons, composition, readable labels #E2E8F0, blue #60A5FA & purple #A78BFA accents).\n"
            if target_kind == "image"
            else "- For 'visual_explanation' or spatial/conceptual illustrations where neither Mermaid nor charts fit best: use render_type='svg' with crisp dark-UI SVG markup (viewBox='0 0 800 480', light text #E2E8F0, blue #60A5FA and purple #A78BFA accents, clean geometry and labels, NO <script> tags), OR render_type='steps' for interactive step-by-step explanations.\n"
        )

        prompt = (
            "Create a structured, high-clarity visual specification for the user's request.\n"
            f"User request: {cleaned_msg}\n"
            f"Detected visual category: {target_kind}\n"
            + (f"Assistant context: {assistant_reply[:1200]}\n" if assistant_reply else "")
            + "\nGuidelines:\n"
            "- For 'flowchart', 'architecture', 'sequence', 'diagram', or 'mindmap': use render_type='mermaid'. "
            "Output valid Mermaid syntax without ``` fences. Quote node labels containing spaces, parentheses, or punctuation, e.g. A[\"API Gateway (FastAPI)\"].\n"
            "- For 'chart': use render_type='chart' with 4-10 realistic or context-accurate chart_rows (label, value, optional secondary_value) and set chart_type ('bar', 'line', 'area', or 'pie').\n"
            + svg_directive
            + "- Never produce placeholder text like 'TODO' or 'Sample'. Make the visual genuinely informative."
        )

        raw_json = provider.generate_structured(
            prompt,
            _GeneratedVisualizationPayload,
            **build_routing_kwargs(
                provider,
                profile=ModelProfileName.GENERAL,
                task_category="visualization",
            ),
        )
        data = json.loads(raw_json) if isinstance(raw_json, str) else raw_json
        parsed = _GeneratedVisualizationPayload.model_validate(data)

        spec = self._to_spec(parsed, fallback_title=cleaned_msg[:64])
        if svg_fallback_reason and spec.type == "svg":
            spec.subtitle = svg_fallback_reason
        return spec

    @staticmethod
    def _to_spec(payload: _GeneratedVisualizationPayload, fallback_title: str) -> VisualizationSpec:
        title = (payload.title or fallback_title).strip() or "Visual Workspace"
        if payload.render_type == "mermaid":
            code = _sanitize_mermaid(payload.mermaid_code or "")
            if not code:
                raise AIProviderError("AI provider returned an empty Mermaid diagram.")
            return VisualizationSpec(
                title=title,
                subtitle=payload.subtitle,
                summary=payload.summary,
                type="mermaid",
                kind=payload.kind,
                mermaid_code=code,
                source="ai",
            )

        if payload.render_type == "chart":
            if not payload.chart_rows:
                raise AIProviderError("AI provider returned a chart without data points.")
            x_key = "label"
            rows: list[dict[str, Any]] = []
            has_secondary = any(r.secondary_value is not None for r in payload.chart_rows)
            for row in payload.chart_rows:
                item: dict[str, Any] = {"label": row.label, "primary": row.value}
                if has_secondary and row.secondary_value is not None:
                    item["secondary"] = row.secondary_value
                rows.append(item)

            series = [
                ChartSeriesItem(
                    key="primary",
                    label=payload.chart_primary_label or "Value",
                    color="#60A5FA",
                )
            ]
            if has_secondary:
                series.append(
                    ChartSeriesItem(
                        key="secondary",
                        label=payload.chart_secondary_label or "Comparison",
                        color="#A78BFA",
                    )
                )

            return VisualizationSpec(
                title=title,
                subtitle=payload.subtitle,
                summary=payload.summary,
                type="chart",
                kind="chart",
                chart_type=payload.chart_type or "bar",
                chart_data=rows,
                chart_x_key=x_key,
                chart_series=series,
                chart_unit=payload.chart_unit,
                source="ai",
            )

        if payload.render_type == "steps":
            if not payload.steps:
                raise AIProviderError("AI provider returned step-by-step visualization without steps.")
            return VisualizationSpec(
                title=title,
                subtitle=payload.subtitle,
                summary=payload.summary,
                type="steps",
                kind=payload.kind,
                steps=payload.steps,
                source="ai",
            )

        safe_svg = sanitize_svg(payload.svg_markup or "")
        if not safe_svg:
            raise AIProviderError("AI provider returned invalid or empty SVG markup.")
        return VisualizationSpec(
            title=title,
            subtitle=payload.subtitle,
            summary=payload.summary,
            type="svg",
            kind=payload.kind,
            svg_markup=safe_svg,
            source="ai",
        )
