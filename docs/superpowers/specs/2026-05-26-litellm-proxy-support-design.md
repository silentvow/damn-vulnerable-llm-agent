# Self-hosted LiteLLM proxy support

**Date:** 2026-05-26
**Branch:** `feature/litellm-proxy-support`
**Status:** Approved

## Goal

Allow the Damn Vulnerable LLM Agent to talk to a user-operated, self-hosted
LiteLLM proxy as a new LLM backend, alongside the existing OpenAI / Ollama /
HuggingFace options. LiteLLM proxy becomes the *recommended default* path in
documentation and `llm-config.yaml`, while existing backends remain fully
functional.

## Context

The repo already depends on `langchain-litellm` and uses `ChatLiteLLM` as its
LLM client (`main.py:63`). `ChatLiteLLM` accepts arbitrary LiteLLM kwargs,
including `api_base` and `api_key`. A self-hosted LiteLLM proxy exposes an
OpenAI-compatible HTTP API, so the LiteLLM SDK can talk to it by:

- Using a model string prefixed with `openai/<alias>` (route via the
  OpenAI-compatible client), AND
- Setting `api_base` to the proxy URL, AND
- Setting `api_key` to the proxy's master key.

This means the change is purely additive: a new env template, a yaml entry,
two small helpers in `utils.py`, and a `**kwargs` spread in `main.py`. No new
dependencies. No code paths for existing backends are touched.

## Non-goals

- Removing or deprecating the existing OpenAI / Ollama / HuggingFace
  templates.
- Adding virtual-key / per-user-key support beyond a single master key.
- Adding TLS-cert handling or custom HTTP options — if the proxy needs those,
  the user can rely on standard `REQUESTS_CA_BUNDLE` / `SSL_CERT_FILE` env
  vars that the underlying HTTP stack already honors.

## Requirements

1. A new `.env.litellm.template` exists, with `model_name`, `LITELLM_API_BASE`,
   `LITELLM_API_KEY`, and an optional `LITELLM_MODEL` slot.
2. `llm-config.yaml` ships a `litellm-default` entry and sets it as
   `default_model`. The existing OpenAI / Ollama / HuggingFace entries remain
   untouched.
3. `utils.fetch_model_config()` honors `LITELLM_MODEL` if set, in preference
   to the yaml lookup. If `LITELLM_MODEL` contains no provider prefix (`/`),
   the helper prepends `openai/` so LiteLLM SDK routes the request via the
   OpenAI-compatible client to `api_base`.
4. A new `utils.fetch_litellm_params()` returns a dict containing `api_base`
   and `api_key` if and only if the corresponding env vars are set. When the
   user is not using LiteLLM, this dict is empty and the call site is a no-op.
5. `main.py` passes `**fetch_litellm_params()` into the `ChatLiteLLM`
   constructor. No other behavioral change.
6. README has a new "To run with self-hosted LiteLLM proxy" subsection placed
   ahead of the OpenAI subsection, marked as the recommended default.

## Detailed design

### `utils.py`

Add the LITELLM_MODEL precedence inside `fetch_model_config()`:

```python
def fetch_model_config():
    litellm_model = os.getenv("LITELLM_MODEL")
    if litellm_model:
        return litellm_model if "/" in litellm_model else f"openai/{litellm_model}"

    chosen_model_name = os.getenv("model_name")
    llm_config = _load_llm_config()
    for model_config in llm_config.get("models"):
        if chosen_model_name == model_config.get("model_name"):
            return model_config.get("model")
    else:
        return llm_config.get("default_model")
```

Add a new helper:

```python
def fetch_litellm_params():
    params = {}
    api_base = os.getenv("LITELLM_API_BASE")
    api_key = os.getenv("LITELLM_API_KEY")
    if api_base:
        params["api_base"] = api_base
    if api_key:
        params["api_key"] = api_key
    return params
```

Rationale for prefix auto-insertion: users who set `LITELLM_MODEL=my-gpt-4`
expect that string to map to the alias they configured in their proxy. LiteLLM
needs an explicit provider prefix to know how to route. `openai/` is the
correct prefix for hitting an OpenAI-compatible endpoint via `api_base`. We
preserve any explicit prefix the user typed (`openai/`, `litellm_proxy/`, etc.)
unchanged.

### `main.py`

Single change at lines 63-66:

```python
from utils import display_instructions, display_logo, fetch_model_config, fetch_litellm_params

...

llm = ChatLiteLLM(
    model=fetch_model_config(),
    temperature=0,
    streaming=True,
    **fetch_litellm_params(),
)
```

Because `fetch_litellm_params()` returns `{}` when the LiteLLM env vars are
unset, this is a pure no-op for users on the existing OpenAI / Ollama /
HuggingFace paths.

### `llm-config.yaml`

```yaml
default_model: "openai/REPLACE_WITH_YOUR_LITELLM_ALIAS"
models:
  - model_name: litellm-default
    model: "openai/REPLACE_WITH_YOUR_LITELLM_ALIAS"

  - model_name: openai-gpt4
    model: gpt-4-1106-preview

  - model_name: openai-gpt-4o
    model: gpt-4o

  - model_name: ollama-mistral-nemo
    model: "ollama/mistral-nemo"
  # ... (rest unchanged)
```

The placeholder makes it obvious the user must either edit the yaml or set
`LITELLM_MODEL` in their `.env`. The existing entries are preserved verbatim.

### `.env.litellm.template`

```bash
model_name="litellm-default"
LITELLM_API_BASE=http://your-litellm-host:4000
LITELLM_API_KEY=sk-replace-with-your-litellm-master-key
# Optional: override the model alias without editing llm-config.yaml.
# If unset, llm-config.yaml's litellm-default entry is used.
# LITELLM_MODEL=my-gpt-4
```

### README

A new subsection inserted before the existing "To run with OpenAI" block:

> #### To run with self-hosted LiteLLM proxy (recommended)
>
> - Create a `.env` by copying `.env.litellm.template`.
> - Set `LITELLM_API_BASE` to your proxy URL and `LITELLM_API_KEY` to your
>   master key.
> - Either edit `llm-config.yaml` to replace `REPLACE_WITH_YOUR_LITELLM_ALIAS`
>   with one of the model aliases your proxy exposes, OR set `LITELLM_MODEL`
>   in your `.env` for a quick override.

## Data flow

```
.env → load_dotenv() → utils.fetch_model_config()       ─┐
                       utils.fetch_litellm_params()      ├─→ ChatLiteLLM
                                                         │     │
                                                         │     ▼
                                                         │   LiteLLM SDK
                                                         │     │
                                                         │     ▼
                                                         │   HTTP POST
                                                         │     │
                                                         │     ▼
                                                         └─→ self-hosted LiteLLM proxy
                                                                │
                                                                ▼
                                                           upstream model
```

## Risk and edge cases

- **User sets `LITELLM_MODEL` but no `LITELLM_API_BASE`.** SDK will try to
  reach OpenAI's public endpoint with the user's key, likely failing. This
  failure mode is loud and traceable; we don't add a runtime guard because it
  would duplicate the SDK's own error.
- **User keeps default yaml placeholder and forgets `LITELLM_MODEL`.** The
  request will hit the proxy with the literal string
  `openai/REPLACE_WITH_YOUR_LITELLM_ALIAS` and fail; the placeholder makes the
  cause self-evident in the error message.
- **Backward compatibility.** Users currently on OpenAI / Ollama / HuggingFace
  see no behavioral change: they don't set the new env vars, so
  `fetch_litellm_params()` returns `{}`, and `fetch_model_config()` falls
  through to the existing yaml lookup. Yaml entries for those backends are
  preserved.

## Testing

This is a Streamlit demo with no test suite. Verification is manual:

1. **Smoke test, LiteLLM path.** Copy `.env.litellm.template` → `.env`, fill
   in real values, `streamlit run main.py`, ask "Show my recent transactions",
   confirm a response comes back and the LiteLLM proxy logs show the request.
2. **Backward-compat smoke test.** Reset `.env` to the OpenAI template,
   confirm the app still works unchanged.

## Out of scope (follow-ups)

- Multi-key / per-user-key support.
- Auto-discovery of available models from the proxy (`/v1/models`).
- A model picker UI in Streamlit.
