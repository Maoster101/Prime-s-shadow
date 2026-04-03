"""Context packing service — §20.4.

Assembles the prompt payload sent to GPT-OSS 20B each turn.
Budget: OLI constitutional prompt + runtime header + chat slice
must fit within a comfortable margin of the 128k context window.

We target ~32k tokens steady state, leaving headroom for long sessions.
"""
from __future__ import annotations
from typing import Optional

from ..models.schemas import (
    ChatMessage, RuntimeHeader, FrameState, FrameStateSummary, GateState,
)
from ..models.enums import OLIMode
from ..prompts.oli_constitutional import OLI_CONSTITUTIONAL_PROMPT, BMD_SCAFFOLD


# Rough token estimate: ~4 chars per token for English text
CHARS_PER_TOKEN = 4
TARGET_CONTEXT_TOKENS = 32_000
TARGET_CONTEXT_CHARS = TARGET_CONTEXT_TOKENS * CHARS_PER_TOKEN


def build_system_prompt(
    oli_mode: OLIMode = OLIMode.OFF,
    runtime_header: Optional[RuntimeHeader] = None,
) -> str:
    """Build the full system message: constitutional prompt + runtime header."""
    parts = []

    if oli_mode == OLIMode.ON:
        parts.append(OLI_CONSTITUTIONAL_PROMPT)
    else:
        # OLI OFF: still inject BMD scaffold + OLI-off rules
        parts.append(BMD_SCAFFOLD)

    parts.append(_build_base_system())

    if runtime_header:
        parts.append(_format_runtime_header(runtime_header))

    return "\n\n".join(parts)


def build_messages(
    system_prompt: str,
    chat_messages: list[ChatMessage],
    frame_state: Optional[FrameState] = None,
    max_context_chars: int = TARGET_CONTEXT_CHARS,
) -> list[dict]:
    """Assemble the messages list for the Ollama chat API.

    Trims older messages to fit the context budget.
    System prompt always included in full.
    """
    messages = [{"role": "system", "content": system_prompt}]
    system_chars = len(system_prompt)

    # Optional frame state context injection
    frame_context = ""
    if frame_state and frame_state.active_nodes:
        frame_context = _format_frame_context(frame_state)
        system_chars += len(frame_context)

    budget = max_context_chars - system_chars
    if budget < 2000:
        budget = 2000  # Minimum space for at least a few turns

    # Pack messages from most recent backward
    packed: list[dict] = []
    used = 0
    for msg in reversed(chat_messages):
        msg_chars = len(msg.content) + 20  # overhead for role/metadata
        if used + msg_chars > budget:
            break
        packed.append({"role": msg.role, "content": msg.content})
        used += msg_chars

    packed.reverse()

    if frame_context:
        messages.append({"role": "system", "content": frame_context})

    messages.extend(packed)
    return messages


def _build_base_system() -> str:
    return (
        "You are the Mirror — a semantic reasoning engine inside Prime's Shadow. "
        "You generate, interpret, propose activations, estimate salience, and suggest "
        "tentative graph structure. You do NOT own gate decisions, corpus mutation, "
        "or persistence — the application code does.\n\n"
        "When asked for structured output, return ONLY raw JSON with no markdown fences, "
        "no comments, and no explanation. Follow the exact schema provided."
    )


def _format_runtime_header(header: RuntimeHeader) -> str:
    """Format §26.3 runtime control header as structured text for the model."""
    return (
        f"[RUNTIME HEADER]\n"
        f"oli_mode: {header.oli_mode.value}\n"
        f"oli_version: {header.oli_version}\n"
        f"layer_control: max_layer={header.layer_control['max_layer']}, "
        f"l4_posture={header.layer_control['l4_posture']}\n"
        f"gate: function={header.gate_state.message_function.value}, "
        f"anchor_resolution={header.gate_state.anchor_resolution_allowed}, "
        f"confidence={header.gate_state.confidence_flag}\n"
        f"frame: active_nodes={header.frame_state_summary.active_nodes}, "
        f"tension_pairs={header.frame_state_summary.high_tension_pairs}, "
        f"mismatch={header.frame_state_summary.mismatch_score}\n"
        f"drift: affect={header.drift_estimate.affect_density}, "
        f"volatility={header.drift_estimate.claim_volatility}, "
        f"rigor_drop={header.drift_estimate.rigor_drop}, "
        f"domain={header.drift_estimate.domain_mode.value}, "
        f"composite={header.drift_estimate.window_composite}\n"
        f"enforcement: admissibility={header.enforcement_flags.claim_admissibility_required}, "
        f"degradation={header.enforcement_flags.degradation_flag}, "
        f"pushback={header.enforcement_flags.pushback_required}, "
        f"dampening={header.enforcement_flags.dampening_level.value}\n"
        f"[/RUNTIME HEADER]"
    )


def _format_frame_context(frame: FrameState) -> str:
    """Compact frame state for context injection."""
    lines = ["[ACTIVE FRAME]"]
    for node_id in frame.active_nodes[:24]:  # §21 cap
        sal = frame.salience_now.get(node_id, 0)
        lines.append(f"  {node_id}: salience={sal:.2f}")
    if frame.conflicts:
        lines.append("conflicts:")
        for c in frame.conflicts[:8]:
            lines.append(f"  {c.node_a} <-> {c.node_b}: tension={c.tension:.2f}")
    lines.append(f"mismatch_score: {frame.mismatch_score:.2f}")
    lines.append("[/ACTIVE FRAME]")
    return "\n".join(lines)
