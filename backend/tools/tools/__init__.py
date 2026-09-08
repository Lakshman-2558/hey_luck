"""Built-in tools registration helper."""

from backend.tools.tool_registry import ToolRegistry
from backend.tools.tools.browser_tools import (
    NAVIGATE_BROWSER_SCHEMA,
    OPEN_BROWSER_SCHEMA,
    OPEN_GOOGLE_MAPS_DIRECTIONS_SCHEMA,
    OPEN_WEBSITE_SCHEMA,
    SEARCH_AMAZON_SCHEMA,
    SEARCH_WEB_SCHEMA,
    SEARCH_YOUTUBE_AND_PLAY_SCHEMA,
    navigate_browser_handler,
    open_browser_handler,
    open_google_maps_directions_handler,
    open_website_handler,
    search_amazon_handler,
    search_web_handler,
    search_youtube_and_play_handler,
)
from backend.tools.tools.computer_tools import (
    CLICK_ELEMENT_SCHEMA,
    COPY_TO_CLIPBOARD_SCHEMA,
    DOUBLE_CLICK_SCHEMA,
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
    CREATE_FILE_SCHEMA,
    DELETE_FILE_SCHEMA,
    LIST_FILES_SCHEMA,
    READ_FILE_SCHEMA,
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
    """Registers all built-in system, computer, browser, document, file, and reminder tools into the provided registry."""
    # System & Computer Tools
    registry.register(GET_TIME_SCHEMA, get_time_handler, allow_override=True)
    registry.register(GET_DATE_SCHEMA, get_date_handler, allow_override=True)
    registry.register(CALCULATE_SCHEMA, calculate_handler, allow_override=True)
    registry.register(GET_SYSTEM_INFO_SCHEMA, get_system_info_handler, allow_override=True)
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

    # Document Tools (Word & PowerPoint)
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

    # Browser Tools
    registry.register(OPEN_WEBSITE_SCHEMA, open_website_handler, allow_override=True)
    registry.register(SEARCH_WEB_SCHEMA, search_web_handler, allow_override=True)
    registry.register(OPEN_BROWSER_SCHEMA, open_browser_handler, allow_override=True)
    registry.register(NAVIGATE_BROWSER_SCHEMA, navigate_browser_handler, allow_override=True)
    registry.register(SEARCH_YOUTUBE_AND_PLAY_SCHEMA, search_youtube_and_play_handler, allow_override=True)
    registry.register(OPEN_GOOGLE_MAPS_DIRECTIONS_SCHEMA, open_google_maps_directions_handler, allow_override=True)
    registry.register(SEARCH_AMAZON_SCHEMA, search_amazon_handler, allow_override=True)

    # File Tools
    registry.register(LIST_FILES_SCHEMA, list_files_handler, allow_override=True)
    registry.register(READ_FILE_SCHEMA, read_file_handler, allow_override=True)
    registry.register(CREATE_FILE_SCHEMA, create_file_handler, allow_override=True)
    registry.register(DELETE_FILE_SCHEMA, delete_file_handler, allow_override=True)

    # Reminder Tools
    registry.register(CREATE_REMINDER_SCHEMA, create_reminder_handler, allow_override=True)
    registry.register(LIST_REMINDERS_SCHEMA, list_reminders_handler, allow_override=True)
    registry.register(CANCEL_REMINDER_SCHEMA, cancel_reminder_handler, allow_override=True)

    return registry

