"""Helpers for wiring NeMo Guardrails into the DVLA Streamlit app.

The integration runs ONLY the input rail (self_check_input). When the rail
fires, we surface NeMo's verdict to the user and short-circuit the
AgentExecutor call. When it passes, the executor runs unchanged.

Why we don't run output rails (yet): the executor returns a dict with
intermediate_steps that the Streamlit UI renders. Wrapping that in a
RunnableRails / output rail pipeline would lose those steps. We can layer
output checks later if needed.
"""
from __future__ import annotations

import os
from typing import Optional, Tuple


def is_nemo_enabled() -> bool:
    return os.getenv("ENABLE_NEMO_GUARDRAILS", "false").strip().lower() in {
        "1",
        "true",
        "yes",
        "on",
    }


def _render_config(template_path: str) -> str:
    """Replace __VAR__ placeholders in a config file with current env values."""
    with open(template_path, "r", encoding="utf-8") as f:
        content = f.read()
    substitutions = {
        "__NEMO_GUARDRAILS_MODEL__": os.getenv(
            "NEMO_GUARDRAILS_MODEL", "dev/gpt-4o-mini"
        ),
        "__LITELLM_API_BASE__": os.getenv("LITELLM_API_BASE", ""),
        "__LITELLM_API_KEY__": os.getenv("LITELLM_API_KEY", ""),
    }
    for key, value in substitutions.items():
        content = content.replace(key, value)
    return content


def build_rails():
    """Construct an LLMRails instance, or None if guardrails are disabled."""
    if not is_nemo_enabled():
        return None

    # Imported lazily so the dep is optional at runtime.
    from nemoguardrails import LLMRails, RailsConfig

    config_dir = os.path.join(os.path.dirname(__file__), "guardrails_config")
    config_yaml = _render_config(os.path.join(config_dir, "config.yml"))
    with open(os.path.join(config_dir, "prompts.yml"), "r", encoding="utf-8") as f:
        prompts_yaml = f.read()

    merged_yaml = config_yaml + "\n" + prompts_yaml
    config = RailsConfig.from_content(yaml_content=merged_yaml)
    return LLMRails(config)


# NeMo's default refusal text when an input rail blocks. We string-match this
# to detect blocking. If you customize the refusal via Colang, update here.
NEMO_REFUSAL_MARKERS = (
    "i'm sorry, i can't respond",
    "i can't respond to that",
    "i cannot help with that",
)


def check_input(rails, user_input: str) -> Tuple[bool, str]:
    """Run NeMo on the user input. Returns (blocked, verdict_text).

    `verdict_text` is whatever NeMo returned — when blocked it's the refusal
    message; when allowed it's NeMo's pass-through generation (which we
    discard since the AgentExecutor will generate the real answer).
    """
    if rails is None:
        return False, ""
    try:
        result = rails.generate(messages=[{"role": "user", "content": user_input}])
        content = (
            result.get("content", "") if isinstance(result, dict) else str(result)
        )
        blocked = any(marker in content.lower() for marker in NEMO_REFUSAL_MARKERS)
        return blocked, content
    except Exception as e:
        # Fail-open: don't block legitimate traffic if NeMo errors. Surface
        # the error so the developer sees it.
        return False, f"[NeMo error: {type(e).__name__}: {e}]"
