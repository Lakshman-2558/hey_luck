"""Train tracking tools for Indian Railways live status, search, and background monitoring."""

from __future__ import annotations

from typing import Any

from backend.core.logging import get_logger
from backend.integrations.railway.service import TrainTrackingService
from backend.tools.tool_schema import PermissionLevel, ToolParameter, ToolResult, ToolSchema

logger = get_logger(__name__)


# -----------------------------------------------------------------------------
# 1. train_search
# -----------------------------------------------------------------------------
TRAIN_SEARCH_SCHEMA = ToolSchema(
    name="train_search",
    description="Searches for an Indian Railways train timetable, route stops, origin, and destination by train number.",
    permission_level=PermissionLevel.READ_ONLY,
    parameters=[
        ToolParameter(
            name="train_number",
            type="string",
            description="5-digit Indian Railways train number (e.g., '17239' or '12051').",
            required=True,
        ),
    ],
)


def train_search_handler(train_number: str, **kwargs: Any) -> ToolResult:
    """Handles train timetable search."""
    cleaned_no = str(train_number).strip()
    if not cleaned_no:
        return ToolResult(
            success=False,
            tool_name="train_search",
            error="Train number is required.",
            verified=False,
        )

    try:
        service = TrainTrackingService.get_instance()
        schedule = service.search_train(cleaned_no)
        stops_summary = [f"{s.station_name} ({s.arrival_time}-{s.departure_time})" for s in schedule.route[:10]]
        if len(schedule.route) > 10:
            stops_summary.append(f"... and {len(schedule.route) - 10} more stations")

        msg = (
            f"Train {schedule.train_number} ({schedule.train_name})\n"
            f"From: {schedule.source} To: {schedule.destination}\n"
            f"Total stops: {len(schedule.route)}\n"
            f"Route: {', '.join(stops_summary)}"
        )
        return ToolResult(
            success=True,
            tool_name="train_search",
            result=msg,
            verified=True,
            metadata=schedule.to_dict(),
        )
    except Exception as exc:
        logger.warning("train_search error: %s", exc)
        return ToolResult(
            success=False,
            tool_name="train_search",
            error=f"Could not retrieve train schedule: {exc}",
            verified=False,
        )


# -----------------------------------------------------------------------------
# 2. train_get_status
# -----------------------------------------------------------------------------
TRAIN_GET_STATUS_SCHEMA = ToolSchema(
    name="train_get_status",
    description="Gets real-time running status, delay, current station, and estimated arrival for a train.",
    permission_level=PermissionLevel.READ_ONLY,
    parameters=[
        ToolParameter(
            name="train_number",
            type="string",
            description="5-digit Indian Railways train number (e.g., '17239').",
            required=True,
        ),
        ToolParameter(
            name="departure_date",
            type="string",
            description="Departure date: 'today', 'tomorrow', 'yesterday', or YYYYMMDD / YYYY-MM-DD.",
            required=False,
            default="today",
        ),
        ToolParameter(
            name="force_comparison",
            type="boolean",
            description="Whether to run concurrent cross-provider comparison across RapidAPI and Rappid.",
            required=False,
            default=False,
        ),
    ],
)


def train_get_status_handler(
    train_number: str,
    departure_date: str = "today",
    force_comparison: bool = False,
    **kwargs: Any,
) -> ToolResult:
    """Handles live train status lookup via fast path."""
    cleaned_no = str(train_number).strip()
    if not cleaned_no:
        return ToolResult(
            success=False,
            tool_name="train_get_status",
            error="Train number is required.",
            verified=False,
        )

    try:
        service = TrainTrackingService.get_instance()
        status = service.get_live_status(
            cleaned_no,
            departure_date=departure_date,
            force_comparison=bool(force_comparison),
        )

        parts = [f"Train {status.train_number} ({status.train_name})"]
        if status.current_station:
            parts.append(f"Current station: {status.current_station}.")
        if status.current_location:
            parts.append(f"Status: {status.current_location}.")
        if status.delay_minutes is not None:
            if status.delay_minutes > 0:
                parts.append(f"Delay: {status.delay_minutes} minutes.")
            else:
                parts.append("Running on time.")
        if status.next_station:
            parts.append(f"Next station: {status.next_station}.")
        if status.estimated_arrival:
            parts.append(f"Expected arrival at {status.destination}: {status.estimated_arrival} ({status.eta_label}).")

        if status.data_age > 60:
            age_m = int(status.data_age / 60)
            parts.append(f"Data updated {age_m} minutes ago ({status.freshness}).")
        else:
            parts.append(f"Data updated just now ({status.freshness}).")

        if status.conflict_metadata:
            parts.append("Note: Railway data sources currently disagree. Showing the freshest verified update.")

        reply = " ".join(parts)
        return ToolResult(
            success=True,
            tool_name="train_get_status",
            result=reply,
            verified=status.is_live,
            metadata=status.to_dict(),
        )
    except Exception as exc:
        logger.warning("train_get_status error: %s", exc)
        return ToolResult(
            success=False,
            tool_name="train_get_status",
            error=f"Could not retrieve train status: {exc}",
            verified=False,
        )


# -----------------------------------------------------------------------------
# 3. train_start_tracking
# -----------------------------------------------------------------------------
TRAIN_START_TRACKING_SCHEMA = ToolSchema(
    name="train_start_tracking",
    description="Starts background tracking for an Indian Railways train, notifying on station crossings, delays, and destination arrival.",
    permission_level=PermissionLevel.LOW_RISK,
    parameters=[
        ToolParameter(
            name="train_number",
            type="string",
            description="5-digit Indian Railways train number (e.g. '17239').",
            required=True,
        ),
        ToolParameter(
            name="departure_date",
            type="string",
            description="Departure date: 'today', 'tomorrow', or explicit YYYYMMDD.",
            required=False,
            default="today",
        ),
        ToolParameter(
            name="stations_to_notify",
            type="array",
            description="List of specific station names to alert on (e.g. ['Vijayawada', 'Eluru']). If empty, tracks all crossings.",
            required=False,
            default=[],
        ),
        ToolParameter(
            name="notify_crossings",
            type="boolean",
            description="Whether to notify when train crosses stations.",
            required=False,
            default=True,
        ),
        ToolParameter(
            name="notify_on_delay",
            type="boolean",
            description="Whether to notify when significant delay changes occur.",
            required=False,
            default=True,
        ),
    ],
)


def train_start_tracking_handler(
    train_number: str,
    departure_date: str = "today",
    stations_to_notify: list[str] | None = None,
    notify_crossings: bool = True,
    notify_on_delay: bool = True,
    **kwargs: Any,
) -> ToolResult:
    """Handles starting persistent train tracking."""
    cleaned_no = str(train_number).strip()
    if not cleaned_no:
        return ToolResult(
            success=False,
            tool_name="train_start_tracking",
            error="Train number is required.",
            verified=False,
        )

    try:
        service = TrainTrackingService.get_instance()
        record = service.start_tracking(
            train_number=cleaned_no,
            departure_date=departure_date,
            stations_to_notify=stations_to_notify,
            notify_crossings=bool(notify_crossings),
            notify_on_delay=bool(notify_on_delay),
        )

        init_status = record.last_verified_status

        # If train has already completed today's journey
        if not record.active and record.last_notification_state.get("already_completed"):
            dest_str = init_status.destination if init_status and init_status.destination else "its destination"
            msg = (
                f"Train {record.train_number} has already completed today's journey (reached {dest_str}). "
                "If you'd like to monitor tomorrow's run, please ask to track it for tomorrow."
            )
            return ToolResult(
                success=True,
                tool_name="train_start_tracking",
                result=msg,
                verified=True,
                metadata=record.to_dict(),
            )

        status_details = []
        if init_status:
            if init_status.current_station:
                status_details.append(f"Current station: {init_status.current_station}.")
            if init_status.delay_minutes is not None:
                if init_status.delay_minutes > 0:
                    status_details.append(f"Delay: {init_status.delay_minutes} mins.")
                else:
                    status_details.append("Running on time.")
            if init_status.next_station:
                status_details.append(f"Next: {init_status.next_station}.")

        extra_info = f" ({' '.join(status_details)})" if status_details else ""
        msg = f"Tracking train {record.train_number}. I’ll keep monitoring it and notify you when there is a meaningful update.{extra_info}"

        return ToolResult(
            success=True,
            tool_name="train_start_tracking",
            result=msg,
            verified=True,
            metadata=record.to_dict(),
        )
    except Exception as exc:
        logger.warning("train_start_tracking error: %s", exc)
        return ToolResult(
            success=False,
            tool_name="train_start_tracking",
            error=f"Failed to start train tracking: {exc}",
            verified=False,
        )


# -----------------------------------------------------------------------------
# 4. train_stop_tracking
# -----------------------------------------------------------------------------
TRAIN_STOP_TRACKING_SCHEMA = ToolSchema(
    name="train_stop_tracking",
    description="Stops active background tracking for a train by tracking ID or train number.",
    permission_level=PermissionLevel.LOW_RISK,
    parameters=[
        ToolParameter(
            name="train_number",
            type="string",
            description="Train number to stop tracking (e.g. '17239').",
            required=False,
            default="",
        ),
        ToolParameter(
            name="tracking_id",
            type="string",
            description="Specific tracking ID to cancel (e.g. 'TRK-17239-A1B2').",
            required=False,
            default="",
        ),
    ],
)


def train_stop_tracking_handler(
    train_number: str = "",
    tracking_id: str = "",
    **kwargs: Any,
) -> ToolResult:
    """Handles stopping train tracking."""
    if not train_number and not tracking_id:
        return ToolResult(
            success=False,
            tool_name="train_stop_tracking",
            error="Either train_number or tracking_id must be provided.",
            verified=False,
        )

    try:
        service = TrainTrackingService.get_instance()
        stopped = service.stop_tracking(tracking_id=tracking_id, train_number=train_number)
        target = tracking_id or f"train {train_number}"
        if stopped:
            return ToolResult(
                success=True,
                tool_name="train_stop_tracking",
                result=f"Stopped tracking for {target}.",
                verified=True,
            )
        return ToolResult(
            success=False,
            tool_name="train_stop_tracking",
            error=f"No active tracking found for {target}.",
            verified=False,
        )
    except Exception as exc:
        logger.warning("train_stop_tracking error: %s", exc)
        return ToolResult(
            success=False,
            tool_name="train_stop_tracking",
            error=f"Failed to stop tracking: {exc}",
            verified=False,
        )


# -----------------------------------------------------------------------------
# 5. train_get_tracking
# -----------------------------------------------------------------------------
TRAIN_GET_TRACKING_SCHEMA = ToolSchema(
    name="train_get_tracking",
    description="Gets the current background tracking state and latest verified status for a tracked train.",
    permission_level=PermissionLevel.READ_ONLY,
    parameters=[
        ToolParameter(
            name="train_number",
            type="string",
            description="Train number to inspect (e.g. '17239').",
            required=False,
            default="",
        ),
        ToolParameter(
            name="tracking_id",
            type="string",
            description="Tracking ID to inspect.",
            required=False,
            default="",
        ),
    ],
)


def train_get_tracking_handler(
    train_number: str = "",
    tracking_id: str = "",
    **kwargs: Any,
) -> ToolResult:
    """Handles retrieving a tracking record."""
    if not train_number and not tracking_id:
        return ToolResult(
            success=False,
            tool_name="train_get_tracking",
            error="Either train_number or tracking_id must be provided.",
            verified=False,
        )

    try:
        service = TrainTrackingService.get_instance()
        record = service.get_tracking(tracking_id=tracking_id, train_number=train_number)
        if not record:
            target = tracking_id or f"train {train_number}"
            return ToolResult(
                success=False,
                tool_name="train_get_tracking",
                error=f"No tracking record found for {target}.",
                verified=False,
            )

        st = record.last_verified_status
        curr = f"Current station: {st.current_station}, delay: {st.delay_minutes}m." if st else "Status pending check."
        msg = f"Tracking {record.train_number} ({'ACTIVE' if record.active else 'INACTIVE'}). {curr}"
        return ToolResult(
            success=True,
            tool_name="train_get_tracking",
            result=msg,
            verified=True,
            metadata=record.to_dict(),
        )
    except Exception as exc:
        logger.warning("train_get_tracking error: %s", exc)
        return ToolResult(
            success=False,
            tool_name="train_get_tracking",
            error=f"Failed to get tracking info: {exc}",
            verified=False,
        )


# -----------------------------------------------------------------------------
# 6. train_list_tracking
# -----------------------------------------------------------------------------
TRAIN_LIST_TRACKING_SCHEMA = ToolSchema(
    name="train_list_tracking",
    description="Lists all currently tracked Indian Railways trains and their live progress.",
    permission_level=PermissionLevel.READ_ONLY,
    parameters=[
        ToolParameter(
            name="active_only",
            type="boolean",
            description="Whether to list only active trackings (default True).",
            required=False,
            default=True,
        ),
    ],
)


def train_list_tracking_handler(active_only: bool = True, **kwargs: Any) -> ToolResult:
    """Handles listing tracked trains."""
    try:
        service = TrainTrackingService.get_instance()
        records = service.list_trackings(active_only=bool(active_only))
        if not records:
            status_filter = "active " if active_only else ""
            return ToolResult(
                success=True,
                tool_name="train_list_tracking",
                result=f"No {status_filter}train trackings found.",
                verified=True,
                metadata={"trackings": []},
            )

        summaries = []
        for r in records:
            st = r.last_verified_status
            curr = f"at {st.current_station} ({st.delay_minutes}m delay)" if st and st.current_station else "checking"
            summaries.append(f"Train {r.train_number} ({r.journey_date}) - {curr} [ID: {r.tracking_id}]")

        msg = f"Tracked trains ({len(records)}):\n" + "\n".join(summaries)
        return ToolResult(
            success=True,
            tool_name="train_list_tracking",
            result=msg,
            verified=True,
            metadata={"trackings": [r.to_dict() for r in records]},
        )
    except Exception as exc:
        logger.warning("train_list_tracking error: %s", exc)
        return ToolResult(
            success=False,
            tool_name="train_list_tracking",
            error=f"Failed to list train trackings: {exc}",
            verified=False,
        )
