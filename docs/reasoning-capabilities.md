# Reasoning capabilities

Reasoning options are resolved for the exact provider and model. Product rules
are maintained in [AGENTS.md](../AGENTS.md) and the
[Work Drive rules index](https://drive.google.com/file/d/1uJqAH2Ch7g5Wc3DOav4FcEaGTEiIR10r/view).

## Resolve an option

[osia/reasoning.py](../osia/reasoning.py) owns three public entry points:

- `get_reasoning_capability(provider, model)` returns the model contract.
- `get_reasoning_options(provider, model)` returns the selectable options.
- `build_reasoning_request(provider, model, settings)` resolves the saved choice
  and outgoing provider fields.

`auto` uses the provider default. On sticky ChatGPT Account threads OSIA
explicitly restores the advertised default when leaving Persistent. Each
other option is offered only for the exact provider and model that supports
it. Reading the catalogue never changes the user's saved choice. An unknown
or incompatible request cannot add a mode to the catalogue.

## Local settings

- [Ollama thinking metadata](https://docs.ollama.com/capabilities/thinking)
  supplies exact named values. For a boolean switch, the [compatible Chat
  endpoint](https://docs.ollama.com/api/openai-compatibility) maps `none` to
  disabled thinking and a recognized effort to enabled thinking. The existing
  reasoning menu offers the supported On and Off choices.
- [llama.cpp](https://github.com/ggml-org/llama.cpp/blob/master/tools/server/README.md)
  supplies distinct accepted and rejected template efforts in `/props`.
  OSIA only uses the reported levels for the matching loaded alias.
- The PC and phone use separate preference keys for `ollama:<id>`,
  `lmstudio:<id>`, `openrouter:<id>` and `chatgpt_account:<id>`. An identically
  named OpenAI model keeps its original bare key. When metadata is absent,
  the local runtime retains its own default.

## Shared metadata

[The PC-owned model inventory](../osia/mobile_model_catalogue.py) supplies the
Desktop picker and Mobile projection from the same discovered metadata.
[The ChatGPT Account provider](../osia/chatgpt_account/provider.py) uses Codex
`model/list` for the account-specific IDs, effort options and defaults. OpenAI
API discovery is a separate catalogue.

Catalogue visibility, configured credentials and supported option metadata are
distinct from actual request entitlement. [Provider discovery](providers.md)
explains availability, and [DeepSeek](deepseek.md) documents its exact five-mode
mapping.
