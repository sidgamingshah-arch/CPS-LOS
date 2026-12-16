"""rule service — the standalone rule-composition engine.

Owns "rule processing": composing the layered system-prompt rule stack (house
standing rules -> global standing rules -> agent-role rules -> template
instructions -> preference-derived style directives) into the final system
prompt. It is a pure, stateless transformer over ``cam.common.rules_engine`` —
the same library the genai gateway can run in-process, so output is identical
whether composed here or locally.

Service-to-service only (like the genai gateway): the APIM stand-in blocks
end-user tokens at the edge and each endpoint additionally requires a service
identity.
"""
from __future__ import annotations

from fastapi import Depends
from pydantic import BaseModel

from cam.common import rules_engine
from cam.common.app_factory import create_app
from cam.common.config import get_settings
from cam.common.security import Principal, make_auth_dependencies

settings = get_settings("rules")
current_principal, require, require_any, require_service = make_auth_dependencies(settings)

app = create_app(settings, "CAM rules")


class AssembleRequest(BaseModel):
    # the rule layers: {global_rules?, template_instructions?, section_prompt?}
    # `section_prompt` is read only to see what the section has already fixed for
    # itself, so a style preference is never issued against it (see PRECEDENCE).
    layers: dict = {}
    preferences: dict | None = None
    fixed_format: bool = False
    length_guidance: str | None = None
    agent_rules: str | None = None
    # WHOSE rules `agent_rules` are: seven agents share the field, and the label in
    # the assembled prompt used to name the summarisation agent for all of them.
    agent_role: str = ""
    # the conversational co-pilot's framing rather than the drafting one — same
    # three non-negotiable rules, different opening and different output rule
    conversational: bool = False


class AssembleResponse(BaseModel):
    system: str


@app.post("/api/rules/assemble", response_model=AssembleResponse)
def assemble(body: AssembleRequest, principal: Principal = Depends(require_service)) -> AssembleResponse:
    """Compose the layered system-prompt rule stack for one section."""
    system = rules_engine.build_system(
        body.layers, body.preferences, body.fixed_format,
        body.length_guidance, agent_rules=body.agent_rules,
        agent_role=body.agent_role, conversational=body.conversational)
    return AssembleResponse(system=system)


@app.get("/api/rules/house")
def house(principal: Principal = Depends(require_service)) -> dict:
    """The immutable house standing rules and the style-directive vocabulary —
    the fixed rule surface every generation is bound by (FR-D04, NFR-09)."""
    return {
        "house_rules": rules_engine.HOUSE_RULES,
        "style_guardrail": rules_engine.STYLE_GUARDRAIL,
        # which side wins when a section's own governed instructions and a
        # preference disagree. Part of the fixed rule surface, not a
        # composition detail: it decides what a generation is bound by.
        "precedence": rules_engine.PRECEDENCE,
        "vocabulary": {
            "tonality": rules_engine.TONALITY,
            "structure_bias": rules_engine.STRUCTURE,
            "table_usage": rules_engine.TABLES,
            "length": rules_engine.LENGTH,
        },
    }
