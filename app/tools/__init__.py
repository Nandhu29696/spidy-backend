from app.tools.base import ToolContext, ToolRegistry, ToolResult
from app.tools.calculator import CALCULATOR_TOOL
from app.core.config import get_settings
from app.tools.compliance import (
    COMPLIANCE_OVERVIEW_TOOL,
    PREPARE_RENEWAL_PACK_TOOL,
    RENEWAL_PLAN_TOOL,
)
from app.tools.datetime_tool import DATETIME_NOW_TOOL
from app.tools.household import PERSONAL_READ_TOOLS, PERSONAL_WRITE_TOOLS
from app.tools.personal import PERSONAL_OVERVIEW_TOOL, PERSONAL_PACK_TOOL, PERSONAL_PLAN_TOOL
from app.tools.reminders import REMINDER_CREATE_TOOL, REMINDER_DELETE_TOOL
from app.tools.weather import WEATHER_TOOL


def build_default_registry() -> ToolRegistry:
    """The P0 tool set (§19.2), minus route_distance/route_duration/web_search/
    alarm/app_launch — not implemented yet, see backend/README.md.

    On the personal product SPIDY also gets the household read tools (the
    family's tasks, shopping, calendar and spending) and the Level-1 write tools
    (add/complete a private task, add a private event, log a private expense,
    save a consented memory)."""
    registry = ToolRegistry()
    personal = get_settings().product == "personal"
    domain = (
        (PERSONAL_OVERVIEW_TOOL, PERSONAL_PLAN_TOOL, PERSONAL_PACK_TOOL, *PERSONAL_READ_TOOLS, *PERSONAL_WRITE_TOOLS)
        if personal
        else (COMPLIANCE_OVERVIEW_TOOL, RENEWAL_PLAN_TOOL, PREPARE_RENEWAL_PACK_TOOL)
    )
    for tool in (
        DATETIME_NOW_TOOL, CALCULATOR_TOOL, WEATHER_TOOL, REMINDER_CREATE_TOOL, REMINDER_DELETE_TOOL, *domain,
    ):
        registry.register(tool)
    return registry


__all__ = ["ToolContext", "ToolRegistry", "ToolResult", "build_default_registry"]
