from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.agent.service import run_agent_turn
from app.auth.deps import get_current_user
from app.core.config import get_settings
from app.core.rate_limit import ai_rate_limit
from app.db.models.device import Device
from app.db.models.user import User
from app.db.session import get_db
from app.providers.gemini import GeminiProvider, get_llm_provider
from app.schemas.agent import AgentMessageRequest, AgentMessageResponse, PendingActionOut, TraceStepOut
from app.security.signing import verify_device_signature
from app.tools import ToolContext, ToolRegistry, build_default_registry

router = APIRouter(prefix="/agent", tags=["agent"])

# Built lazily and cached per product: the tool set depends on
# get_settings().product, so it must not be frozen at import time.
_registries: dict[str, ToolRegistry] = {}


def get_tool_registry() -> ToolRegistry:
    product = get_settings().product
    registry = _registries.get(product)
    if registry is None:
        registry = build_default_registry()
        _registries[product] = registry
    return registry


@router.post("/message", response_model=AgentMessageResponse, dependencies=[Depends(ai_rate_limit)])
async def send_message(
    payload: AgentMessageRequest,
    user: User = Depends(get_current_user),
    signed_device: Device = Depends(verify_device_signature),
    db: AsyncSession = Depends(get_db),
    llm: GeminiProvider = Depends(get_llm_provider),
) -> AgentMessageResponse:
    if signed_device.user_id != user.id:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Device does not belong to the authenticated account")

    context = ToolContext(user_id=user.id, device_id=signed_device.id)
    result = await run_agent_turn(user_text=payload.text, context=context, llm=llm, tools=get_tool_registry(), db=db)
    return AgentMessageResponse(
        reply=result.reply,
        pending_action_id=result.pending_action_id,
        run_id=result.run_id,
        trace=[TraceStepOut.model_validate(step) for step in result.trace],
        pending_action=PendingActionOut.model_validate(result.pending_action) if result.pending_action else None,
    )
