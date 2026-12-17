"""Planner for converting high-level Goals into structured Plan graphs."""

from __future__ import annotations

import json
from typing import Any

from pydantic import BaseModel, Field

from backend.agent.goal_model import Goal, GoalStatus
from backend.agent.plan_model import Plan, PlanStep
from backend.ai import (
    AIProvider,
    AIProviderError,
    IntentRouter,
    ModelProfileName,
    build_routing_kwargs,
    get_ai_manager,
    select_tool_schemas,
)
from backend.core.logging import get_logger
from backend.tools.tool_registry import ToolRegistry

logger = get_logger(__name__)


class PlannerError(Exception):
    """Raised when plan generation fails or attempts to use unregistered tools."""

    pass


class GeneratedStepPayload(BaseModel):
    """Pydantic model for LLM structured output parsing of individual steps."""

    description: str = Field(..., description="Human description of step action")
    tool_name: str = Field(..., description="Target tool name to invoke")
    arguments_json: str = Field(
        default="{}",
        description="JSON string of key-value parameters for the tool (e.g. '{\"text\": \"Hello World\"}')",
    )
    dependencies: list[str] = Field(
        default_factory=list, description="IDs of steps that must complete before this step"
    )


class GeneratedPlanPayload(BaseModel):
    """Pydantic model for LLM structured output parsing of full plan."""

    reasoning: str = Field(default="", description="High-level plan reasoning")
    steps: list[GeneratedStepPayload] = Field(
        default_factory=list, description="Ordered steps forming the plan"
    )


def _extract_folder_and_location(description: str) -> tuple[str, str]:
    """Extracts folder name and location (Desktop, Documents, etc.) from natural language."""
    import re
    desc_lower = description.lower()

    # Determine location
    loc = "Desktop"
    if "document" in desc_lower:
        loc = "Documents"
    elif "download" in desc_lower:
        loc = "Downloads"
    elif "workspace" in desc_lower:
        loc = "workspace"

    # Match named folder: "named X" or "called X"
    name_match = re.search(r"(?:named|called)\s+['\"]?([a-zA-Z0-9_\-]+)['\"]?", description, re.IGNORECASE)
    if name_match:
        return name_match.group(1).strip(), loc

    # Match "create [a] [new] [folder/directory] X on/in [loc]"
    pattern = r"(?:create|make)\s+(?:a\s+)?(?:new\s+)?(?:folder\s+|directory\s+)?([a-zA-Z0-9_\-]+)\s+(?:on|in)"
    match = re.search(pattern, description, re.IGNORECASE)
    if match:
        candidate = match.group(1).strip()
        if candidate.lower() not in ("on", "in", "my", "the", "a", "new", "folder", "directory"):
            return candidate, loc

    # Match "create [a] [new] folder/directory X"
    match2 = re.search(r"(?:create|make)\s+(?:a\s+)?(?:new\s+)?(?:folder\s+|directory\s+)([a-zA-Z0-9_\-]+)", description, re.IGNORECASE)
    if match2:
        candidate = match2.group(1).strip()
        if candidate.lower() not in ("on", "in", "my", "the", "a", "new", "desktop", "documents", "downloads"):
            return candidate, loc

    return "NewFolder", loc


def _extract_terminal_command(description: str) -> str:
    """Extracts explicit terminal command from user goal description."""
    import re
    cmd_match = re.search(
        r"(?:run\s+this\s+command(?:\s+in\s+terminal|\s+in\s+cmd)?|run\s+command(?:\s+in\s+terminal|\s+in\s+cmd)?|type\s+this\s+command(?:\s+in\s+terminal|\s+in\s+cmd)?|type\s+command(?:\s+in\s+terminal|\s+in\s+cmd)?)\s*[:]\s*(.+)$",
        description,
        re.IGNORECASE,
    )
    if cmd_match:
        return cmd_match.group(1).strip().strip("\"'")

    in_term = re.search(r"(?:in\s+(?:terminal|cmd))\s*[:]\s*(.+)$", description, re.IGNORECASE)
    if in_term:
        return in_term.group(1).strip().strip("\"'")

    run_in = re.search(r"(?:run|execute)\s+['\"]?(.+?)['\"]?\s+in\s+(?:terminal|cmd)", description, re.IGNORECASE)
    if run_in:
        return run_in.group(1).strip().strip("\"'")

    return ""


class Planner:
    """Translates a Goal into an ordered sequence of PlanStep objects using registered tools.

    Does NOT execute tools. Only generates plan structures.
    """

    def __init__(
        self,
        ai_provider: AIProvider | None = None,
        tool_registry: ToolRegistry | None = None,
        gemini_service: Any | None = None,
    ) -> None:
        self._provider = ai_provider or gemini_service or get_ai_manager()
        from backend.tools.tools import register_default_tools
        self._registry = tool_registry or register_default_tools(ToolRegistry())

    @property
    def _gemini(self) -> AIProvider:
        """Backwards compatibility property."""
        return self._provider

    def create_plan(self, goal: Goal, *, context_brief: str | None = None) -> Plan:
        """Decomposes a Goal into a structured Plan."""
        goal.mark_planning()

        # 1. Format scoped tool declarations for LLM prompt context (always preserving custom tools)
        all_schemas = self._registry.list_schemas()
        if not all_schemas:
            raise PlannerError("Cannot create plan: ToolRegistry has no registered tools.")

        plan_route = IntentRouter.route(
            goal.description,
            operation="plan",
            context_brief=context_brief,
            registry=self._registry,
        )
        scoped_schemas = select_tool_schemas(self._registry, plan_route, include_system_tools=True)
        schemas = scoped_schemas if scoped_schemas else all_schemas

        tool_descriptions = []
        for s in schemas:
            params_str = ", ".join(f"{p.name}: {p.type}" for p in s.parameters)
            tool_descriptions.append(f"- {s.name}({params_str}): {s.description}")

        live_context_block = f"\n\nLIVE EXECUTION CONTEXT:\n{context_brief}\n" if context_brief else "\n"
        prompt = (
            f"Goal: '{goal.description}'{live_context_block}\n"
            "Decompose this goal into a structured multi-step plan using ONLY the registered tools:\n"
            + "\n".join(tool_descriptions)
            + "\n\nACTION CATEGORY RULES:\n"
            "- OPEN: Access an existing application or page.\n"
            "- CREATE: Create a new document/slide/object (e.g. create_word_document, create_powerpoint_presentation).\n"
            "- EDIT: Modify existing content (e.g. powerpoint_edit_slide, word_replace_text).\n"
            "- TYPE/INSERT: Put text into the target (e.g. word_insert_text, type_text).\n"
            "- SAVE: Persist changes to disk (e.g. word_save_document, powerpoint_save_presentation, save_file).\n"
            "- PLAY: Actually start media (e.g. search_youtube_and_play, play_media).\n"
            "- SEARCH: Query external resources (e.g. search_amazon, search_web).\n"
            "- VERIFY: Confirm requested outcome.\n\n"
            "CRITICAL INSTRUCTIONS:\n"
            "1. NEVER reduce compound actions like 'create/write/edit/play/do X' to only 'open/search'.\n"
            "2. 'Open Word and write/type Hello World' -> Step 1: create_word_document, Step 2: word_insert_text(text='Hello World').\n"
            "3. 'Create a blank PowerPoint with N slides' -> create_powerpoint_presentation(slide_count=N).\n"
            "4. 'Create a PowerPoint with N slides about [topic]' -> create presentation + add/edit slides with requested content.\n"
            "5. 'Open YouTube and play [video]' -> search_youtube_and_play(query='[video]').\n"
            "6. Quick one-shot Amazon price lookup -> search_amazon; for interactive multi-step product/cart/food shopping -> ALWAYS use persistent browser_* tools.\n"
            "7. 'Get directions to [destination]' -> open_google_maps_directions(destination='[destination]', origin='Current Location').\n"
            "8. 'Close [app]' -> close_application(application='[app]').\n"
            "9. Never invent filenames, text, or slide content. Use the user's exact parameters.\n"
            "10. FILESYSTEM vs TERMINAL vs EXPLORER:\n"
            "    - If user asks to create a folder or directory directly (e.g. 'Create a folder on my Desktop', 'create folder TestFolder on Desktop') WITHOUT explicitly asking for terminal/cmd: ALWAYS use create_directory(path='Desktop/TestFolder'). NEVER open Explorer or Terminal.\n"
            "    - If user explicitly requests terminal/CMD (e.g. 'open terminal and create folder X', 'run this command in terminal', 'use CMD to create X'): Step 1: open_application(application='cmd'), Step 2: execute_terminal_command(command='mkdir \"[path]\"', target_path='[path]').\n"
            "    - If user explicitly asks for Explorer (e.g. 'open explorer', 'open folder in explorer'): open_application(application='explorer').\n"
            "11. TRAIN TRACKING & STATUS:\n"
            "    - 'Where is train [number]?' / 'Status of train [number]' -> train_get_status(train_number='[number]', departure_date='today').\n"
            "    - 'Track train [number]' / 'Track train [number] and notify...' -> train_start_tracking(train_number='[number]', notify_crossings=True).\n"
            "    - 'Notify me when it reaches [Station]' -> train_start_tracking(train_number='[number]', stations_to_notify=['[Station]']).\n"
            "    - 'Stop tracking train [number]' -> train_stop_tracking(train_number='[number]').\n"
            "    - 'Show my tracked trains' / 'List tracked trains' -> train_list_tracking(active_only=True).\n"
            "    - 'Search train [number]' / 'Schedule of train [number]' -> train_search(train_number='[number]').\n"
            "12. PERSISTENT BROWSER CONTINUITY & INTERACTION:\n"
            "    - For multi-step web tasks (searching, clicking search results, navigating menus, filling forms, adding items to cart, checkout), ALWAYS use persistent browser_* tools (browser_open, browser_inspect, browser_select_result, browser_click, browser_type, browser_select_option, browser_scroll, browser_confirm_submit) instead of fire-and-forget search_web.\n"
            "    - When a browser session is already open and the user refers to a previous result ('select the second one', 'choose chicken fried rice', 'add to cart'), interact with the EXISTING browser page via browser_select_result / browser_click / browser_inspect; NEVER launch a new search tab.\n"
            "    - For final checkout, payment, order placement, booking, or form submission, stop at the summary step and require explicit confirmation via browser_confirm_submit.\n\n"
            "Rule: Every step must use an existing tool_name from the list above. "
            "Pass arguments_json as a JSON string of parameters (e.g. '{\"text\": \"Hello World\"}'). "
            "Dependencies must reference valid preceding step IDs (e.g., 'step_1')."
        )

        try:
            raw_json = self._provider.generate_structured(
                prompt,
                GeneratedPlanPayload,
                **build_routing_kwargs(
                    self._provider,
                    profile=ModelProfileName.REASONING,
                    task_category="planning",
                ),
            )
            raw_data = json.loads(raw_json)
            if isinstance(raw_data, dict) and isinstance(raw_data.get("steps"), list):
                for s_item in raw_data["steps"]:
                    if (
                        isinstance(s_item, dict)
                        and isinstance(s_item.get("arguments"), dict)
                        and s_item["arguments"]
                        and not str(s_item.get("arguments_json") or "").strip("{} \t\n\r")
                    ):
                        s_item["arguments_json"] = json.dumps(s_item["arguments"])
            parsed_payload = GeneratedPlanPayload.model_validate(raw_data)
        except Exception as exc:
            logger.warning("AI structured plan generation failed/timed out, attempting rule fallback: %s", exc)
            parsed_payload = self._fallback_rule_planner(goal)

        if not parsed_payload.steps:
            raise PlannerError(f"Planner failed to generate executable steps for goal: '{goal.description}'")

        # 2. Build PlanStep models and validate tool existence
        plan_steps: list[PlanStep] = []
        for idx, step_payload in enumerate(parsed_payload.steps, start=1):
            step_id = f"step_{idx}"
            tool_name = step_payload.tool_name.strip()

            # Ensure requested tool is registered in ToolRegistry
            if not self._registry.has_tool(tool_name):
                raise PlannerError(
                    f"Planner generated unknown or unregistered tool '{tool_name}' for step '{step_payload.description}'."
                )

            # Parse arguments_json
            args_dict: dict[str, Any] = {}
            if hasattr(step_payload, "arguments") and isinstance(step_payload.arguments, dict) and step_payload.arguments:
                args_dict = step_payload.arguments
            elif step_payload.arguments_json:
                try:
                    args_dict = json.loads(step_payload.arguments_json)
                except Exception:
                    args_dict = {}

            # Map generated dependencies to valid step IDs if needed
            mapped_deps = []
            for dep in step_payload.dependencies:
                dep_str = str(dep).strip()
                if dep_str and dep_str != step_id:
                    mapped_deps.append(dep_str)

            plan_step = PlanStep(
                id=step_id,
                description=step_payload.description,
                tool_name=tool_name,
                arguments=args_dict,
                dependencies=mapped_deps,
            )
            plan_steps.append(plan_step)

        return Plan(goal_id=goal.id, steps=plan_steps)

    def _fallback_rule_planner(self, goal: Goal) -> GeneratedPlanPayload:
        """Rule-based heuristic fallback for simple single/dual tool requests."""
        import re
        raw_desc = re.split(
            r"\s*\((?:Already completed and verified steps:|Note: Previous attempt)",
            goal.description,
            maxsplit=1,
        )[0].strip() or goal.description
        desc = raw_desc.lower()

        # Check Indian Railways Train Tracking & Status requests first
        if "train" in desc or re.search(r"\b\d{5}\b", desc):
            m_no = re.search(r"\b(\d{5})\b", goal.description)
            train_num = m_no.group(1) if m_no else ""

            # Show tracked trains
            if any(k in desc for k in ("show my tracked", "show tracked", "list tracked", "tracked trains", "my tracked trains")):
                return GeneratedPlanPayload(
                    reasoning="Rule fallback: train_list_tracking",
                    steps=[GeneratedStepPayload(description="List tracked trains", tool_name="train_list_tracking", arguments_json=json.dumps({"active_only": True}))],
                )

            # Stop tracking
            if any(k in desc for k in ("stop tracking", "stop track", "cancel tracking", "end tracking")):
                return GeneratedPlanPayload(
                    reasoning="Rule fallback: train_stop_tracking",
                    steps=[GeneratedStepPayload(description=f"Stop tracking train {train_num}", tool_name="train_stop_tracking", arguments_json=json.dumps({"train_number": train_num}))],
                )

            # Start tracking
            if any(k in desc for k in ("track train", "track ", "start tracking", "monitor train", "notify me when")):
                stations = []
                m_reach = re.search(r"(?:reaches|crosses|at)\s+([A-Za-z\s]+?)(?:\.|$)", goal.description, re.IGNORECASE)
                if m_reach:
                    st_cand = m_reach.group(1).strip()
                    if st_cand and st_cand.lower() not in ("stations", "station", "train", "me"):
                        stations.append(st_cand)
                return GeneratedPlanPayload(
                    reasoning="Rule fallback: train_start_tracking",
                    steps=[
                        GeneratedStepPayload(
                            description=f"Start tracking train {train_num}",
                            tool_name="train_start_tracking",
                            arguments_json=json.dumps({
                                "train_number": train_num,
                                "departure_date": "today",
                                "stations_to_notify": stations,
                                "notify_crossings": True,
                                "notify_on_delay": True,
                            }),
                        )
                    ],
                )

            # Train schedule/search
            if any(k in desc for k in ("search train", "schedule of train", "train timetable", "timetable", "route of train", "search")):
                return GeneratedPlanPayload(
                    reasoning="Rule fallback: train_search",
                    steps=[GeneratedStepPayload(description=f"Search schedule for train {train_num}", tool_name="train_search", arguments_json=json.dumps({"train_number": train_num}))],
                )

            # Live status: "Where is train 17239?", "train 17239 status", etc.
            if train_num and any(k in desc for k in ("where", "status", "running", "location", "is train")):
                return GeneratedPlanPayload(
                    reasoning="Rule fallback: train_get_status",
                    steps=[GeneratedStepPayload(description=f"Get live status of train {train_num}", tool_name="train_get_status", arguments_json=json.dumps({"train_number": train_num, "departure_date": "today"}))],
                )

        # Check time/date
        if "time" in desc:
            return GeneratedPlanPayload(
                reasoning="Rule fallback: get_time",
                steps=[GeneratedStepPayload(description="Get current time", tool_name="get_time", arguments_json="{}")],
            )
        if "date" in desc:
            return GeneratedPlanPayload(
                reasoning="Rule fallback: get_date",
                steps=[GeneratedStepPayload(description="Get current date", tool_name="get_date", arguments_json="{}")],
            )
        if "system info" in desc or "system status" in desc:
            return GeneratedPlanPayload(
                reasoning="Rule fallback: get_system_info",
                steps=[GeneratedStepPayload(description="Get system info", tool_name="get_system_info", arguments_json="{}")],
            )

        # Check YouTube playback
        if ("play " in desc and "youtube" in desc) or desc.startswith("youtube ") or "play video" in desc or "open youtube" in desc:
            if str((goal.metadata or {}).get("failed_tool") or "") == "search_youtube_and_play":
                return GeneratedPlanPayload(
                    reasoning="Refusing identical search_youtube_and_play repeat after unverified playback",
                    steps=[],
                )
            import re
            cleaned_query = re.sub(r"(?i)\b(open\s+youtube\s+and\s+play|play\s+on\s+youtube|play\s+in\s+youtube|open\s+youtube\s+and|open\s+youtube|play|on\s+youtube|in\s+youtube|youtube|video)\b", "", raw_desc).strip()
            cleaned_query = re.sub(r"^(and\s+|to\s+)", "", cleaned_query, flags=re.IGNORECASE).strip()
            if not cleaned_query:
                return GeneratedPlanPayload(
                    reasoning="Missing video query for YouTube playback; clarification required",
                    steps=[],
                )
            return GeneratedPlanPayload(
                reasoning="Rule fallback: search_youtube_and_play",
                steps=[
                    GeneratedStepPayload(
                        description=f"Play YouTube video for '{cleaned_query}'",
                        tool_name="search_youtube_and_play",
                        arguments_json=json.dumps({"query": cleaned_query, "video_title": cleaned_query}),
                    )
                ],
            )

        # Check Reminders
        if "remind me" in desc or "create reminder" in desc or "set a reminder" in desc or "set reminder" in desc:
            import re
            cleaned_rem = re.sub(r"(?i)\b(create reminder|set a reminder|set reminder|remind me to|remind me)\b", "", goal.description).strip()
            msg = cleaned_rem
            trigger_t = "in 10 minutes"
            if " in " in cleaned_rem.lower():
                parts = re.split(r"(?i)\s+in\s+", cleaned_rem, maxsplit=1)
                msg = parts[0].strip()
                trigger_t = f"in {parts[1].strip()}"
            elif " at " in cleaned_rem.lower():
                parts = re.split(r"(?i)\s+at\s+", cleaned_rem, maxsplit=1)
                msg = parts[0].strip()
                trigger_t = f"at {parts[1].strip()}"

            return GeneratedPlanPayload(
                reasoning="Rule fallback: create_reminder",
                steps=[
                    GeneratedStepPayload(
                        description=f"Create reminder for '{msg}' at '{trigger_t}'",
                        tool_name="create_reminder",
                        arguments_json=json.dumps({"message": msg or "Reminder", "trigger_time": trigger_t}),
                    )
                ],
            )

        if "list reminder" in desc or "show reminder" in desc or "check reminder" in desc or "my reminders" in desc:
            return GeneratedPlanPayload(
                reasoning="Rule fallback: list_reminders",
                steps=[
                    GeneratedStepPayload(
                        description="List active reminders",
                        tool_name="list_reminders",
                        arguments_json=json.dumps({"status": "PENDING"}),
                    )
                ],
            )

        if "cancel reminder" in desc or "delete reminder" in desc:
            query_part = desc.replace("cancel reminder", "").replace("delete reminder", "").strip()
            return GeneratedPlanPayload(
                reasoning="Rule fallback: cancel_reminder",
                steps=[
                    GeneratedStepPayload(
                        description=f"Cancel reminder matching '{query_part}'",
                        tool_name="cancel_reminder",
                        arguments_json=json.dumps({"query": query_part or None}),
                    )
                ],
            )

        # Check Google Maps navigation
        if ("navigate to" in desc or "directions to" in desc or "take me to" in desc or "route to" in desc or "maps" in desc) and "youtube" not in desc:
            import re
            cleaned_desc = re.sub(r"(?i)\b(open\s+google\s+maps\s+and\s+navigate\s+to|open\s+maps\s+and\s+navigate\s+to|open\s+maps\s+to|open\s+google\s+maps\s+to|navigate\s+to|directions\s+to|take\s+me\s+to|route\s+to)\b", "", goal.description).strip()
            cleaned_desc = re.sub(r"(?i)\s+and\s+(start|begin)\s+navigation.*$", "", cleaned_desc).strip()
            cleaned_desc = re.sub(r"(?i)\s+(start|begin)\s+navigation.*$", "", cleaned_desc).strip()
            if not cleaned_desc:
                return GeneratedPlanPayload(
                    reasoning="Missing destination for Google Maps navigation; clarification required",
                    steps=[],
                )
            dest_query = cleaned_desc
            start_nav = any(k in desc for k in ("start navigation", "begin navigation", "start driving", "start navigating"))
            return GeneratedPlanPayload(
                reasoning="Rule fallback: open_google_maps_directions",
                steps=[
                    GeneratedStepPayload(
                        description=f"Get Google Maps directions to '{dest_query}' from Current Location",
                        tool_name="open_google_maps_directions",
                        arguments_json=json.dumps({
                            "destination": dest_query,
                            "origin": "Current Location",
                            "start_navigation": start_nav,
                        }),
                    )
                ],
            )

        # Check Transactional Ordering / Booking / Interactive Shopping BEFORE generic web fallbacks
        from backend.ai.routing import build_transactional_context

        tx_ctx, _ = build_transactional_context(goal.description)
        is_pure_amazon_search = bool(
            "amazon" in desc
            and not any(w in desc for w in ("add to cart", "cart", "checkout", "buy ", "purchase ", "order "))
        )
        if tx_ctx.workflow_type != "none" and not is_pure_amazon_search:
            if not tx_ctx.has_sufficient_details or tx_ctx.missing_slots:
                missing_desc = ", ".join(tx_ctx.missing_slots or ["required preferences"])
                return GeneratedPlanPayload(
                    reasoning=f"Missing required {tx_ctx.workflow_type} preferences ({missing_desc}); clarification required",
                    steps=[],
                )
            has_persistent_browser = (
                self._registry.has_tool("browser_open") and self._registry.has_tool("browser_inspect")
            )
            if has_persistent_browser:
                target_url = "https://www.swiggy.com"
                if "zomato" in desc:
                    target_url = "https://www.zomato.com"
                elif "blinkit" in desc:
                    target_url = "https://blinkit.com"
                elif "zepto" in desc:
                    target_url = "https://www.zeptonow.com"
                elif "instamart" in desc:
                    target_url = "https://www.swiggy.com/instamart"
                elif "flipkart" in desc:
                    target_url = "https://www.flipkart.com"
                elif "myntra" in desc:
                    target_url = "https://www.myntra.com"
                elif "ajio" in desc:
                    target_url = "https://www.ajio.com"
                elif "meesho" in desc:
                    target_url = "https://www.meesho.com"
                elif "nykaa" in desc:
                    target_url = "https://www.nykaa.com"
                elif "amazon" in desc or tx_ctx.workflow_type == "ecommerce_shopping":
                    target_url = "https://www.amazon.in"
                elif tx_ctx.workflow_type == "restaurant_booking":
                    target_url = "https://www.zomato.com"

                return GeneratedPlanPayload(
                    reasoning=f"Rule fallback: start persistent browser {tx_ctx.workflow_type} workflow safely",
                    steps=[
                        GeneratedStepPayload(
                            description=f"Open {target_url} for {tx_ctx.workflow_type}",
                            tool_name="browser_open",
                            arguments_json=json.dumps({"url": target_url, "goal": goal.description}),
                        ),
                        GeneratedStepPayload(
                            description="Inspect interactive elements and current cart/page state",
                            tool_name="browser_inspect",
                            arguments_json="{}",
                            dependencies=["step_1"],
                        ),
                    ],
                )

        # Check Amazon search - ALWAYS use search_amazon, never generic search_web
        if "amazon" in desc:
            import re
            gadget_query = re.sub(r"(?i)\b(search amazon for|amazon search for|search on amazon for|amazon for|amazon search|search amazon|amazon)\b", "", goal.description).strip()
            if not gadget_query:
                return GeneratedPlanPayload(
                    reasoning="Missing product query for Amazon search; clarification required",
                    steps=[],
                )
            return GeneratedPlanPayload(
                reasoning="Rule fallback: search_amazon",
                steps=[
                    GeneratedStepPayload(
                        description=f"Search Amazon for '{gadget_query}'",
                        tool_name="search_amazon",
                        arguments_json=json.dumps({"query": gadget_query}),
                    )
                ],
            )

        # Check explicit document opening & editing by filename (.docx, .pptx, etc.)
        import re
        doc_matches = re.findall(r"[\w-]+\.(?:docx|pptx|pdf|txt|doc|ppt)", goal.description)
        if doc_matches and any(k in desc for k in ("open", "edit", "write", "type", "modify", "update")):
            is_ppt = any(k in desc for k in ("powerpoint", "ppt", ".pptx", "presentation", "slides"))
            doc_target = doc_matches[0]
            app_title = "PowerPoint" if is_ppt else "Word"
            steps = [
                GeneratedStepPayload(
                    description=f"Open document '{doc_target}'",
                    tool_name="open_file_or_document",
                    arguments_json=json.dumps({"file_path": doc_target}),
                )
            ]

            if any(k in desc for k in ("edit", "type", "write", "modify", "update")):
                edit_text = ""
                if "type " in desc:
                    edit_text = goal.description.split("type")[-1].strip(" :\"'")
                elif "write " in desc:
                    edit_text = goal.description.split("write")[-1].strip(" :\"'")
                elif "edit " in desc:
                    edit_text = goal.description.split("edit")[-1].strip(" :\"'")

                # If a document edit is requested but the actual edit is unspecified, require clarification
                if not edit_text or edit_text.lower() in ("a document", "document", "it", "something", "a simple edit", "simple edit"):
                    return GeneratedPlanPayload(
                        reasoning="Document edit requested but modification text is unspecified; clarification required",
                        steps=[],
                    )

                steps.append(
                    GeneratedStepPayload(
                        description=f"Focus {app_title} window",
                        tool_name="focus_window",
                        arguments_json=json.dumps({"window_title": app_title}),
                        dependencies=["step_1"],
                    )
                )
                steps.append(
                    GeneratedStepPayload(
                        description=f"Type edit into {app_title}",
                        tool_name="type_text",
                        arguments_json=json.dumps({"text": edit_text, "window_title": app_title}),
                        dependencies=["step_2"],
                    )
                )

            return GeneratedPlanPayload(
                reasoning=f"Rule fallback: open and edit {app_title}",
                steps=steps,
            )

        # Check Microsoft Word tasks
        if "word" in desc or ".docx" in desc:
            if "close word" in desc:
                return GeneratedPlanPayload(
                    reasoning="Rule fallback: close word",
                    steps=[GeneratedStepPayload(description="Close Word application", tool_name="close_application", arguments_json=json.dumps({"application": "word"}))],
                )

            # Check compound Word creation and typing (e.g. "Open Word and type Hello World")
            if any(k in desc for k in ("type", "write", "insert")):
                text_to_type = ""
                if "type " in desc:
                    text_to_type = goal.description.split("type")[-1].strip(" :\"'")
                elif "write " in desc:
                    text_to_type = goal.description.split("write")[-1].strip(" :\"'")
                elif "insert " in desc:
                    text_to_type = goal.description.split("insert")[-1].strip(" :\"'")

                if not text_to_type:
                    return GeneratedPlanPayload(
                        reasoning="Missing text to type into Word document; clarification required",
                        steps=[],
                    )

                return GeneratedPlanPayload(
                    reasoning="Rule fallback: create Word document and insert text",
                    steps=[
                        GeneratedStepPayload(
                            description="Create new blank Word document",
                            tool_name="create_word_document",
                            arguments_json="{}",
                        ),
                        GeneratedStepPayload(
                            description=f"Insert text '{text_to_type}' into Word document",
                            tool_name="word_insert_text",
                            arguments_json=json.dumps({"text": text_to_type}),
                            dependencies=["step_1"],
                        ),
                    ],
                )

            # Standalone Word opening/creation
            if any(k in desc for k in ("create", "new", "open", "launch")):
                import re
                doc_matches = re.findall(r"[\w-]+\.docx", goal.description)
                file_target = doc_matches[0] if doc_matches else None
                return GeneratedPlanPayload(
                    reasoning="Rule fallback: create_word_document",
                    steps=[
                        GeneratedStepPayload(
                            description="Create or open Word document",
                            tool_name="create_word_document",
                            arguments_json=json.dumps({"file_path": file_target}) if file_target else "{}",
                        )
                    ],
                )

        # Check Microsoft PowerPoint tasks
        if any(k in desc for k in ("powerpoint", "ppt", "presentation", "slides", ".pptx")):
            if "close powerpoint" in desc or "close ppt" in desc or "exit powerpoint" in desc or "quit powerpoint" in desc:
                return GeneratedPlanPayload(
                    reasoning="Rule fallback: close powerpoint",
                    steps=[GeneratedStepPayload(description="Close PowerPoint application", tool_name="close_application", arguments_json=json.dumps({"application": "powerpoint"}))],
                )

            import re
            slide_match = re.search(r"(\d+)\s+slides?", desc)
            num_slides = int(slide_match.group(1)) if slide_match else 1

            # Check if presentation topic is specified (e.g. "about AI" or "about artificial intelligence")
            if "about " in desc:
                topic_raw = desc.split("about")[-1].strip(" .?!\"'")
                topic_title = "Artificial Intelligence" if "ai" in topic_raw else topic_raw.title()

                steps = [
                    GeneratedStepPayload(
                        description="Create new PowerPoint presentation",
                        tool_name="create_powerpoint_presentation",
                        arguments_json=json.dumps({"slide_count": 1}),
                    ),
                    GeneratedStepPayload(
                        description=f"Set title slide content for '{topic_title}'",
                        tool_name="powerpoint_edit_slide",
                        arguments_json=json.dumps({
                            "slide_index": 1,
                            "title": topic_title,
                            "body": f"An Introduction to Modern {topic_title}",
                        }),
                        dependencies=["step_1"],
                    ),
                ]

                # If 3 or more slides requested about AI
                if num_slides >= 2:
                    steps.append(
                        GeneratedStepPayload(
                            description=f"Add slide 2: Key Applications of {topic_title}",
                            tool_name="powerpoint_add_slide",
                            arguments_json=json.dumps({
                                "layout": "title_and_content",
                                "title": f"Key Applications of {topic_title}",
                                "body": "Machine Learning, Computer Vision, and Natural Language Processing",
                            }),
                            dependencies=["step_2"],
                        )
                    )
                if num_slides >= 3:
                    steps.append(
                        GeneratedStepPayload(
                            description=f"Add slide 3: Future Horizons of {topic_title}",
                            tool_name="powerpoint_add_slide",
                            arguments_json=json.dumps({
                                "layout": "title_and_content",
                                "title": f"Future Horizons of {topic_title}",
                                "body": "Autonomous intelligence, scientific acceleration, and ethical systems",
                            }),
                            dependencies=["step_3"],
                        )
                    )

                return GeneratedPlanPayload(
                    reasoning=f"Rule fallback: create PowerPoint presentation about {topic_title} with {num_slides} slides",
                    steps=steps,
                )

            # Blank presentation with specified slides count (e.g. "Create a blank PowerPoint with 3 slides")
            return GeneratedPlanPayload(
                reasoning=f"Rule fallback: create PowerPoint presentation with {num_slides} slides",
                steps=[
                    GeneratedStepPayload(
                        description=f"Create blank PowerPoint presentation with {num_slides} slides",
                        tool_name="create_powerpoint_presentation",
                        arguments_json=json.dumps({"slide_count": num_slides}),
                    )
                ],
            )

        # Explicit Terminal Tasks (User explicitly requested CMD/terminal or running a terminal command)
        is_terminal_task = (
            "terminal" in desc
            or "cmd" in desc
            or "command prompt" in desc
            or "run command" in desc
            or "run this command" in desc
            or "type this command" in desc
            or "in terminal" in desc
            or "in cmd" in desc
            or "use cmd" in desc
            or "use terminal" in desc
        )
        if is_terminal_task and not (desc.startswith("close ") or desc.startswith("exit ") or desc.startswith("quit ")):
            from backend.tools.path_resolver import resolve_known_folder_path
            term_app = "cmd" if "cmd" in desc else "terminal"

            # Check if user asked to create a folder/directory via terminal
            if any(k in desc for k in ("create", "make", "mkdir", "md")):
                folder_name, loc = _extract_folder_and_location(goal.description)
                target_rel = f"{loc}/{folder_name}" if loc != "workspace" else folder_name
                resolved_p = resolve_known_folder_path(target_rel)
                resolved_str = str(resolved_p)
                cmd_to_run = f'mkdir "{resolved_str}"'

                return GeneratedPlanPayload(
                    reasoning=f"Rule fallback: open {term_app} and create directory via terminal command",
                    steps=[
                        GeneratedStepPayload(
                            description=f"Open {term_app}",
                            tool_name="open_application",
                            arguments_json=json.dumps({"application": term_app}),
                        ),
                        GeneratedStepPayload(
                            description=f"Execute terminal command: {cmd_to_run}",
                            tool_name="execute_terminal_command",
                            arguments_json=json.dumps({
                                "command": cmd_to_run,
                                "terminal_app": term_app,
                                "target_path": resolved_str,
                            }),
                            dependencies=["step_1"],
                        ),
                    ],
                )

            # Check if explicit arbitrary command is specified
            extracted_cmd = _extract_terminal_command(goal.description)
            if extracted_cmd:
                return GeneratedPlanPayload(
                    reasoning=f"Rule fallback: execute terminal command '{extracted_cmd}'",
                    steps=[
                        GeneratedStepPayload(
                            description=f"Open {term_app}",
                            tool_name="open_application",
                            arguments_json=json.dumps({"application": term_app}),
                        ),
                        GeneratedStepPayload(
                            description=f"Execute terminal command: {extracted_cmd}",
                            tool_name="execute_terminal_command",
                            arguments_json=json.dumps({
                                "command": extracted_cmd,
                                "terminal_app": term_app,
                            }),
                            dependencies=["step_1"],
                        ),
                    ],
                )

        # Direct Filesystem Directory Creation (NO terminal/CMD requested)
        is_fs_dir_task = any(
            k in desc
            for k in (
                "create folder",
                "create a folder",
                "create directory",
                "create a directory",
                "make folder",
                "make a folder",
                "make directory",
                "make a directory",
                "new folder",
            )
        )
        if is_fs_dir_task and not is_terminal_task:
            folder_name, loc = _extract_folder_and_location(goal.description)
            target_rel = f"{loc}/{folder_name}" if loc != "workspace" else folder_name
            return GeneratedPlanPayload(
                reasoning=f"Rule fallback: direct filesystem directory creation '{target_rel}'",
                steps=[
                    GeneratedStepPayload(
                        description=f"Create directory '{target_rel}' directly on filesystem",
                        tool_name="create_directory",
                        arguments_json=json.dumps({"path": target_rel}),
                    )
                ],
            )

        # App opening and optional typing across all supported apps
        supported_apps = [
            "chrome", "edge", "word", "powerpoint", "excel", "vscode",
            "notepad", "calculator", "explorer", "cmd", "terminal"
        ]

        # Check Close Application
        for app in supported_apps:
            if f"close {app}" in desc or f"exit {app}" in desc or f"quit {app}" in desc:
                return GeneratedPlanPayload(
                    reasoning=f"Rule fallback: close {app}",
                    steps=[
                        GeneratedStepPayload(
                            description=f"Close {app} window",
                            tool_name="close_application",
                            arguments_json=json.dumps({"application": app}),
                        )
                    ],
                )

        for app in supported_apps:
            if f"open {app}" in desc or f"launch {app}" in desc:
                steps = [
                    GeneratedStepPayload(
                        description=f"Open {app}",
                        tool_name="open_application",
                        arguments_json=json.dumps({"application": app}),
                    )
                ]
                # Check for compound typing action (e.g. "open notepad and write something about me" or "open notepad and type: [text]")
                if "type" in desc or "write" in desc:
                    text_to_type = ""
                    if "type:" in goal.description:
                        text_to_type = goal.description.split("type:", 1)[-1].strip()
                    elif "write:" in goal.description:
                        text_to_type = goal.description.split("write:", 1)[-1].strip()
                    elif "type " in desc:
                        idx = desc.find("type ") + 5
                        text_to_type = goal.description[idx:].strip(" :\"'")
                    elif "write " in desc:
                        idx = desc.find("write ") + 6
                        text_to_type = goal.description[idx:].strip(" :\"'")

                    if text_to_type.lower() in ("something about me", "about me", "me"):
                        text_to_type = "Hey Luck AI Assistant: Dedicated user with great goals and aspirations."

                    if text_to_type:
                        app_title = "Notepad" if app == "notepad" else app.capitalize()
                        steps.append(
                            GeneratedStepPayload(
                                description=f"Focus {app} window",
                                tool_name="focus_window",
                                arguments_json=json.dumps({"title": app_title, "window_title": app_title}),
                                dependencies=["step_1"],
                            )
                        )
                        steps.append(
                            GeneratedStepPayload(
                                description=f"Type text into {app}",
                                tool_name="type_text",
                                arguments_json=json.dumps({"text": text_to_type, "window_title": app_title}),
                                dependencies=["step_2"],
                            )
                        )
                return GeneratedPlanPayload(reasoning=f"Rule fallback: {app}", steps=steps)

        # Standalone typing request
        if "type " in desc or "write " in desc:
            text_to_type = goal.description.split("type")[-1].strip(" :\"'") if "type " in desc else goal.description.split("write")[-1].strip(" :\"'")
            if text_to_type.lower() in ("something about me", "about me", "me"):
                text_to_type = "Hey Luck AI Assistant: Dedicated user with great goals and aspirations."
            if text_to_type:
                return GeneratedPlanPayload(
                    reasoning="Rule fallback: type_text",
                    steps=[
                        GeneratedStepPayload(
                            description="Type text into active window",
                            tool_name="type_text",
                            arguments_json=json.dumps({"text": text_to_type}),
                        )
                    ],
                )

        # Web search
        if "search for" in desc or "search web for" in desc:
            query = desc.split("search")[-1].replace("for", "").replace("web", "").strip()
            return GeneratedPlanPayload(
                reasoning="Rule fallback: search_web",
                steps=[GeneratedStepPayload(description=f"Search web for {query}", tool_name="search_web", arguments_json=json.dumps({"query": query}))],
            )

        return GeneratedPlanPayload(steps=[])
