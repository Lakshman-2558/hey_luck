"""Built-in tools registration helper."""

from backend.tools.tool_registry import ToolRegistry
from backend.tools.tools.browser_tools import (
    NAVIGATE_BROWSER_SCHEMA,
    OPEN_BROWSER_SCHEMA,
    OPEN_GOOGLE_MAPS_DIRECTIONS_SCHEMA,
    OPEN_WEBSITE_SCHEMA,
    RESEARCH_WEB_SCHEMA,
    SEARCH_AMAZON_SCHEMA,
    SEARCH_WEB_SCHEMA,
    SEARCH_YOUTUBE_AND_PLAY_SCHEMA,
    navigate_browser_handler,
    open_browser_handler,
    open_google_maps_directions_handler,
    open_website_handler,
    research_web_handler,
    search_amazon_handler,
    search_web_handler,
    search_youtube_and_play_handler,
)
from backend.tools.tools.computer_tools import (
    CLICK_ELEMENT_SCHEMA,
    COPY_TO_CLIPBOARD_SCHEMA,
    DOUBLE_CLICK_SCHEMA,
    EXECUTE_TERMINAL_COMMAND_SCHEMA,
    FOCUS_WINDOW_SCHEMA,
    MOUSE_CLICK_SCHEMA,
    PASTE_FROM_CLIPBOARD_SCHEMA,
    PLAY_MEDIA_SCHEMA,
    PRESS_HOTKEY_SCHEMA,
    PRESS_KEY_SCHEMA,
    SAVE_FILE_SCHEMA,
    SCROLL_SCHEMA,
    SELECT_ALL_SCHEMA,
    TYPE_TEXT_SCHEMA,
    click_element_handler,
    copy_to_clipboard_handler,
    double_click_handler,
    execute_terminal_command_handler,
    focus_window_handler,
    mouse_click_handler,
    paste_from_clipboard_handler,
    play_media_handler,
    press_hotkey_handler,
    press_key_handler,
    save_file_handler,
    scroll_handler,
    select_all_handler,
    type_text_handler,
)
from backend.tools.tools.document_tools import (
    CREATE_POWERPOINT_PRESENTATION_SCHEMA,
    CREATE_WORD_DOCUMENT_SCHEMA,
    POWERPOINT_ADD_SLIDE_SCHEMA,
    POWERPOINT_DELETE_SLIDE_SCHEMA,
    POWERPOINT_EDIT_SLIDE_SCHEMA,
    POWERPOINT_SAVE_PRESENTATION_SCHEMA,
    POWERPOINT_SELECT_SLIDE_SCHEMA,
    WORD_INSERT_TEXT_SCHEMA,
    WORD_REPLACE_TEXT_SCHEMA,
    WORD_SAVE_DOCUMENT_SCHEMA,
    WORD_SELECT_TEXT_SCHEMA,
    create_powerpoint_presentation_handler,
    create_word_document_handler,
    powerpoint_add_slide_handler,
    powerpoint_delete_slide_handler,
    powerpoint_edit_slide_handler,
    powerpoint_save_presentation_handler,
    powerpoint_select_slide_handler,
    word_insert_text_handler,
    word_replace_text_handler,
    word_save_document_handler,
    word_select_text_handler,
)
from backend.tools.tools.file_tools import (
    CREATE_DIRECTORY_SCHEMA,
    CREATE_FILE_SCHEMA,
    DELETE_FILE_SCHEMA,
    LIST_FILES_SCHEMA,
    READ_FILE_SCHEMA,
    create_directory_handler,
    create_file_handler,
    delete_file_handler,
    list_files_handler,
    read_file_handler,
)
from backend.tools.tools.reminder_tools import (
    CANCEL_REMINDER_SCHEMA,
    CREATE_REMINDER_SCHEMA,
    LIST_REMINDERS_SCHEMA,
    cancel_reminder_handler,
    create_reminder_handler,
    list_reminders_handler,
)
from backend.tools.tools.system_tools import (
    CALCULATE_SCHEMA,
    CLOSE_APPLICATION_SCHEMA,
    GET_DATE_SCHEMA,
    GET_SYSTEM_INFO_SCHEMA,
    GET_TIME_SCHEMA,
    OPEN_APPLICATION_SCHEMA,
    OPEN_FILE_OR_DOCUMENT_SCHEMA,
    calculate_handler,
    close_application_handler,
    get_date_handler,
    get_system_info_handler,
    get_time_handler,
    open_application_handler,
    open_file_or_document_handler,
)


def register_default_tools(registry: ToolRegistry) -> ToolRegistry:
    """Registers built-in tools into the provided registry dynamically based on platform capabilities."""
    from backend.platform.manager import get_platform_manager
    from backend.platform.types import PlatformCapability

    pm = get_platform_manager()

    # Core System & Calculation Tools (Always available)
    registry.register(GET_TIME_SCHEMA, get_time_handler, allow_override=True)
    registry.register(GET_DATE_SCHEMA, get_date_handler, allow_override=True)
    registry.register(CALCULATE_SCHEMA, calculate_handler, allow_override=True)
    registry.register(GET_SYSTEM_INFO_SCHEMA, get_system_info_handler, allow_override=True)

    # Desktop Automation Tools (Only when DESKTOP_INPUT / WINDOW_MANAGEMENT capability exists)
    if pm.has_capability(PlatformCapability.DESKTOP_INPUT) or pm.has_capability(PlatformCapability.WINDOW_MANAGEMENT):
        registry.register(OPEN_APPLICATION_SCHEMA, open_application_handler, allow_override=True)
        registry.register(CLOSE_APPLICATION_SCHEMA, close_application_handler, allow_override=True)
        registry.register(OPEN_FILE_OR_DOCUMENT_SCHEMA, open_file_or_document_handler, allow_override=True)
        registry.register(FOCUS_WINDOW_SCHEMA, focus_window_handler, allow_override=True)
        registry.register(TYPE_TEXT_SCHEMA, type_text_handler, allow_override=True)
        registry.register(PRESS_KEY_SCHEMA, press_key_handler, allow_override=True)
        registry.register(PRESS_HOTKEY_SCHEMA, press_hotkey_handler, allow_override=True)
        registry.register(MOUSE_CLICK_SCHEMA, mouse_click_handler, allow_override=True)
        registry.register(CLICK_ELEMENT_SCHEMA, click_element_handler, allow_override=True)
        registry.register(DOUBLE_CLICK_SCHEMA, double_click_handler, allow_override=True)
        registry.register(SELECT_ALL_SCHEMA, select_all_handler, allow_override=True)
        registry.register(COPY_TO_CLIPBOARD_SCHEMA, copy_to_clipboard_handler, allow_override=True)
        registry.register(PASTE_FROM_CLIPBOARD_SCHEMA, paste_from_clipboard_handler, allow_override=True)
        registry.register(SAVE_FILE_SCHEMA, save_file_handler, allow_override=True)
        registry.register(SCROLL_SCHEMA, scroll_handler, allow_override=True)
        registry.register(PLAY_MEDIA_SCHEMA, play_media_handler, allow_override=True)
        registry.register(EXECUTE_TERMINAL_COMMAND_SCHEMA, execute_terminal_command_handler, allow_override=True)

    # Document Tools (Word & PowerPoint) (Only when DESKTOP_OFFICE capability exists)
    if pm.has_capability(PlatformCapability.DESKTOP_OFFICE):
        registry.register(CREATE_WORD_DOCUMENT_SCHEMA, create_word_document_handler, allow_override=True)
        registry.register(WORD_INSERT_TEXT_SCHEMA, word_insert_text_handler, allow_override=True)
        registry.register(WORD_SELECT_TEXT_SCHEMA, word_select_text_handler, allow_override=True)
        registry.register(WORD_REPLACE_TEXT_SCHEMA, word_replace_text_handler, allow_override=True)
        registry.register(WORD_SAVE_DOCUMENT_SCHEMA, word_save_document_handler, allow_override=True)

        registry.register(CREATE_POWERPOINT_PRESENTATION_SCHEMA, create_powerpoint_presentation_handler, allow_override=True)
        registry.register(POWERPOINT_ADD_SLIDE_SCHEMA, powerpoint_add_slide_handler, allow_override=True)
        registry.register(POWERPOINT_SELECT_SLIDE_SCHEMA, powerpoint_select_slide_handler, allow_override=True)
        registry.register(POWERPOINT_EDIT_SLIDE_SCHEMA, powerpoint_edit_slide_handler, allow_override=True)
        registry.register(POWERPOINT_DELETE_SLIDE_SCHEMA, powerpoint_delete_slide_handler, allow_override=True)
        registry.register(POWERPOINT_SAVE_PRESENTATION_SCHEMA, powerpoint_save_presentation_handler, allow_override=True)

    # Mobile Tools (Only when MOBILE capabilities exist)
    if pm.has_capability(PlatformCapability.MOBILE_SENSORS) or pm.has_capability(PlatformCapability.MOBILE_CONTACTS):
        from backend.tools.tools.mobile_tools import (
            GET_CURRENT_LOCATION_SCHEMA,
            SEARCH_CONTACTS_SCHEMA,
            SEND_MOBILE_NOTIFICATION_SCHEMA,
            get_current_location_handler,
            search_contacts_handler,
            send_mobile_notification_handler,
        )
        if pm.has_capability(PlatformCapability.MOBILE_SENSORS):
            registry.register(GET_CURRENT_LOCATION_SCHEMA, get_current_location_handler, allow_override=True)
        if pm.has_capability(PlatformCapability.MOBILE_CONTACTS):
            registry.register(SEARCH_CONTACTS_SCHEMA, search_contacts_handler, allow_override=True)
        registry.register(SEND_MOBILE_NOTIFICATION_SCHEMA, send_mobile_notification_handler, allow_override=True)

    # Browser Tools (Always available)
    registry.register(OPEN_WEBSITE_SCHEMA, open_website_handler, allow_override=True)
    registry.register(SEARCH_WEB_SCHEMA, search_web_handler, allow_override=True)
    registry.register(RESEARCH_WEB_SCHEMA, research_web_handler, allow_override=True)
    registry.register(OPEN_BROWSER_SCHEMA, open_browser_handler, allow_override=True)
    registry.register(NAVIGATE_BROWSER_SCHEMA, navigate_browser_handler, allow_override=True)
    registry.register(SEARCH_YOUTUBE_AND_PLAY_SCHEMA, search_youtube_and_play_handler, allow_override=True)
    registry.register(OPEN_GOOGLE_MAPS_DIRECTIONS_SCHEMA, open_google_maps_directions_handler, allow_override=True)
    registry.register(SEARCH_AMAZON_SCHEMA, search_amazon_handler, allow_override=True)

    # Persistent Goal-Driven Browser Automation Tools
    from backend.tools.tools.persistent_browser_tools import (
        BROWSER_BACK_SCHEMA,
        BROWSER_CLICK_SCHEMA,
        BROWSER_CONFIRM_SUBMIT_SCHEMA,
        BROWSER_INSPECT_SCHEMA,
        BROWSER_OPEN_SCHEMA,
        BROWSER_SCREENSHOT_SCHEMA,
        BROWSER_SCROLL_SCHEMA,
        BROWSER_SELECT_OPTION_SCHEMA,
        BROWSER_SELECT_RESULT_SCHEMA,
        BROWSER_TABS_SCHEMA,
        BROWSER_TYPE_SCHEMA,
        BROWSER_WAIT_SCHEMA,
        browser_back_handler,
        browser_click_handler,
        browser_confirm_submit_handler,
        browser_inspect_handler,
        browser_open_handler,
        browser_screenshot_handler,
        browser_scroll_handler,
        browser_select_option_handler,
        browser_select_result_handler,
        browser_tabs_handler,
        browser_type_handler,
        browser_wait_handler,
    )
    registry.register(BROWSER_OPEN_SCHEMA, browser_open_handler, allow_override=True)
    registry.register(BROWSER_INSPECT_SCHEMA, browser_inspect_handler, allow_override=True)
    registry.register(BROWSER_SELECT_RESULT_SCHEMA, browser_select_result_handler, allow_override=True)
    registry.register(BROWSER_CLICK_SCHEMA, browser_click_handler, allow_override=True)
    registry.register(BROWSER_TYPE_SCHEMA, browser_type_handler, allow_override=True)
    registry.register(BROWSER_SELECT_OPTION_SCHEMA, browser_select_option_handler, allow_override=True)
    registry.register(BROWSER_SCROLL_SCHEMA, browser_scroll_handler, allow_override=True)
    registry.register(BROWSER_BACK_SCHEMA, browser_back_handler, allow_override=True)
    registry.register(BROWSER_TABS_SCHEMA, browser_tabs_handler, allow_override=True)
    registry.register(BROWSER_WAIT_SCHEMA, browser_wait_handler, allow_override=True)
    registry.register(BROWSER_SCREENSHOT_SCHEMA, browser_screenshot_handler, allow_override=True)
    registry.register(BROWSER_CONFIRM_SUBMIT_SCHEMA, browser_confirm_submit_handler, allow_override=True)

    # File Tools (Always available)
    registry.register(LIST_FILES_SCHEMA, list_files_handler, allow_override=True)
    registry.register(READ_FILE_SCHEMA, read_file_handler, allow_override=True)
    registry.register(CREATE_FILE_SCHEMA, create_file_handler, allow_override=True)
    registry.register(CREATE_DIRECTORY_SCHEMA, create_directory_handler, allow_override=True)
    registry.register(DELETE_FILE_SCHEMA, delete_file_handler, allow_override=True)

    # Reminder Tools (Always available)
    registry.register(CREATE_REMINDER_SCHEMA, create_reminder_handler, allow_override=True)
    registry.register(LIST_REMINDERS_SCHEMA, list_reminders_handler, allow_override=True)
    registry.register(CANCEL_REMINDER_SCHEMA, cancel_reminder_handler, allow_override=True)

    # RAG Tools (Always available)
    from backend.tools.tools.rag_tools import register_rag_tools
    register_rag_tools(registry)

    # Gmail Tools (Always available)
    from backend.tools.tools.gmail_tools import (
        SEARCH_EMAILS_SCHEMA,
        READ_EMAIL_SCHEMA,
        CREATE_EMAIL_DRAFT_SCHEMA,
        SEND_EMAIL_SCHEMA,
        MODIFY_EMAIL_LABELS_SCHEMA,
        search_emails_handler,
        read_email_handler,
        create_email_draft_handler,
        send_email_handler,
        modify_email_labels_handler,
    )
    registry.register(SEARCH_EMAILS_SCHEMA, search_emails_handler, allow_override=True)
    registry.register(READ_EMAIL_SCHEMA, read_email_handler, allow_override=True)
    registry.register(CREATE_EMAIL_DRAFT_SCHEMA, create_email_draft_handler, allow_override=True)
    registry.register(SEND_EMAIL_SCHEMA, send_email_handler, allow_override=True)
    registry.register(MODIFY_EMAIL_LABELS_SCHEMA, modify_email_labels_handler, allow_override=True)

    # Google Calendar Tools (Always available)
    from backend.tools.tools.calendar_tools import (
        LIST_CALENDAR_EVENTS_SCHEMA,
        GET_CALENDAR_EVENT_SCHEMA,
        CREATE_CALENDAR_EVENT_SCHEMA,
        UPDATE_CALENDAR_EVENT_SCHEMA,
        DELETE_CALENDAR_EVENT_SCHEMA,
        list_calendar_events_handler,
        get_calendar_event_handler,
        create_calendar_event_handler,
        update_calendar_event_handler,
        delete_calendar_event_handler,
    )
    registry.register(LIST_CALENDAR_EVENTS_SCHEMA, list_calendar_events_handler, allow_override=True)
    registry.register(GET_CALENDAR_EVENT_SCHEMA, get_calendar_event_handler, allow_override=True)
    registry.register(CREATE_CALENDAR_EVENT_SCHEMA, create_calendar_event_handler, allow_override=True)
    registry.register(UPDATE_CALENDAR_EVENT_SCHEMA, update_calendar_event_handler, allow_override=True)
    registry.register(DELETE_CALENDAR_EVENT_SCHEMA, delete_calendar_event_handler, allow_override=True)

    # Camera Tools (When camera capability exists)
    if pm.has_capability(PlatformCapability.CAMERA):
        from backend.tools.tools.camera_tools import (
            LIST_CAMERAS_SCHEMA,
            START_CAMERA_SCHEMA,
            STOP_CAMERA_SCHEMA,
            CAPTURE_CAMERA_FRAME_SCHEMA,
            ANALYZE_CAMERA_FRAME_SCHEMA,
            handle_list_cameras,
            handle_start_camera,
            handle_stop_camera,
            handle_capture_camera_frame,
            handle_analyze_camera_frame,
        )
        registry.register(LIST_CAMERAS_SCHEMA, handle_list_cameras, allow_override=True)
        registry.register(START_CAMERA_SCHEMA, handle_start_camera, allow_override=True)
        registry.register(STOP_CAMERA_SCHEMA, handle_stop_camera, allow_override=True)
        registry.register(CAPTURE_CAMERA_FRAME_SCHEMA, handle_capture_camera_frame, allow_override=True)
        registry.register(ANALYZE_CAMERA_FRAME_SCHEMA, handle_analyze_camera_frame, allow_override=True)

    # Indian Railway Train Tracking Tools (Always available)
    from backend.tools.tools.train_tools import (
        TRAIN_GET_STATUS_SCHEMA,
        TRAIN_GET_TRACKING_SCHEMA,
        TRAIN_LIST_TRACKING_SCHEMA,
        TRAIN_SEARCH_SCHEMA,
        TRAIN_START_TRACKING_SCHEMA,
        TRAIN_STOP_TRACKING_SCHEMA,
        train_get_status_handler,
        train_get_tracking_handler,
        train_list_tracking_handler,
        train_search_handler,
        train_start_tracking_handler,
        train_stop_tracking_handler,
    )
    registry.register(TRAIN_SEARCH_SCHEMA, train_search_handler, allow_override=True)
    registry.register(TRAIN_GET_STATUS_SCHEMA, train_get_status_handler, allow_override=True)
    registry.register(TRAIN_START_TRACKING_SCHEMA, train_start_tracking_handler, allow_override=True)
    registry.register(TRAIN_STOP_TRACKING_SCHEMA, train_stop_tracking_handler, allow_override=True)
    registry.register(TRAIN_GET_TRACKING_SCHEMA, train_get_tracking_handler, allow_override=True)
    registry.register(TRAIN_LIST_TRACKING_SCHEMA, train_list_tracking_handler, allow_override=True)

    return registry


