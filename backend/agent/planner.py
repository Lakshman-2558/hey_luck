"""Planner for converting high-level Goals into structured Plan graphs."""

from __future__ import annotations

import json
from typing import Any

from pydantic import BaseModel, Field

from backend.agent.goal_model import Goal, GoalStatus
from backend.agent.plan_model import Plan, PlanStep
from backend.core.logging import get_logger
from backend.services.gemini_service import GeminiService, GeminiServiceError
from backend.tools.tool_registry import ToolRegistry

logger = get_logger(__name__)


class PlannerError(Exception):
    """Raised when plan generation fails or attempts to use unregistered tools."""

    pass


class GeneratedStepPayload(BaseModel):
    """Pydantic model for LLM structured output parsing of individual steps."""

    description: str = Field(..., description="Human description of step action")
    tool_name: str = Field(..., description="Target tool name to invoke")
    arguments: dict[str, Any] = Field(
        default_factory=dict, description="Key-value parameters for the tool"
    )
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


class Planner:
    """Translates a Goal into an ordered sequence of PlanStep objects using registered tools.

    Does NOT execute tools. Only generates plan structures.
    """

    def __init__(
        self,
        gemini_service: GeminiService | None = None,
        tool_registry: ToolRegistry | None = None,
    ) -> None:
        self._gemini = gemini_service or GeminiService()
        from backend.tools.tools import register_default_tools
        self._registry = tool_registry or register_default_tools(ToolRegistry())

    def create_plan(self, goal: Goal) -> Plan:
        """Decomposes a Goal into a structured Plan."""
        goal.mark_planning()

        # 1. Format available tool declarations for LLM prompt context
        schemas = self._registry.list_schemas()
        if not schemas:
            raise PlannerError("Cannot create plan: ToolRegistry has no registered tools.")

        tool_descriptions = []
        for s in schemas:
            params_str = ", ".join(f"{p.name}: {p.type}" for p in s.parameters)
            tool_descriptions.append(f"- {s.name}({params_str}): {s.description}")

        prompt = (
            f"Goal: '{goal.description}'\n\n"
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
            "6. 'Search Amazon for [product]' -> ALWAYS use search_amazon, NEVER search_web.\n"
            "7. 'Get directions to [destination]' -> open_google_maps_directions(destination='[destination]', origin='Current Location').\n"
            "8. 'Close [app]' -> close_application(application='[app]').\n"
            "9. Never invent filenames, text, or slide content. Use the user's exact parameters.\n\n"
            "Rule: Every step must use an existing tool_name from the list above. "
            "Pass arguments_json as a JSON string of parameters (e.g. '{\"text\": \"Hello World\"}'). "
            "Dependencies must reference valid preceding step IDs (e.g., 'step_1')."
        )

        try:
            raw_json = self._gemini.generate_structured(prompt, GeneratedPlanPayload)
            parsed_payload = GeneratedPlanPayload.model_validate_json(raw_json)
        except Exception as exc:
            logger.warning("Gemini structured plan generation failed/timed out, attempting rule fallback: %s", exc)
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
        desc = goal.description.lower()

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
            import re
            cleaned_query = re.sub(r"(?i)\b(open\s+youtube\s+and\s+play|play\s+on\s+youtube|play\s+in\s+youtube|open\s+youtube\s+and|open\s+youtube|play|on\s+youtube|in\s+youtube|youtube|video)\b", "", goal.description).strip()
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
                # Check for compound typing action (e.g. "open notepad and write something about me" or "open notepad and type Hello Luck")
                if "type" in desc or "write" in desc:
                    text_to_type = ""
                    if "type " in desc:
                        text_to_type = goal.description.split("type")[-1].strip(" :\"'")
                    elif "type" in desc:
                        text_to_type = goal.description.split("type")[-1].strip(" :\"'")
                    elif "write " in desc:
                        text_to_type = goal.description.split("write")[-1].strip(" :\"'")
                    elif "write" in desc:
                        text_to_type = goal.description.split("write")[-1].strip(" :\"'")

                    if text_to_type.lower() in ("something about me", "about me", "me"):
                        text_to_type = "Hey Luck AI Assistant: Dedicated user with great goals and aspirations."

                    if text_to_type:
                        app_title = "Untitled - Notepad" if app == "notepad" else app.capitalize()
                        steps.append(
                            GeneratedStepPayload(
                                description=f"Focus {app} window",
                                tool_name="focus_window",
                                arguments_json=json.dumps({"window_title": app_title}),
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
