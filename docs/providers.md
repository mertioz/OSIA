# Provider discovery and transport

Product/runtime authority is maintained in [AGENTS.md](../AGENTS.md) and the
[Work Drive rules index](https://drive.google.com/file/d/1uJqAH2Ch7g5Wc3DOav4FcEaGTEiIR10r/view).
This guide identifies the executable sources for model availability and requests.

## One inventory

[osia/models.py](../osia/models.py) owns cloud discovery and documented fallback
metadata. A successful complete response replaces a provider's previous list,
including an empty response. Partial/corrupt pagination is not presented as a
complete inventory. Failed or stale discovery does not turn an unverified
static fallback into an available picker entry. `_DISCOVERY_TTL` declares the
cache duration.

Credential, workspace and endpoint changes invalidate discovery. Key rotation
uses [key_chain](../osia/utils/key_chain.py) for technical failures rather than
content errors. An existing explicit model selection is preserved. Catalogue
visibility and credential presence do not establish execution entitlement.

Desktop requests the configured cloud catalogues at startup, after key changes
and every ten minutes. Opening the picker after a minute also starts a refresh.
Independent providers run concurrently. A later refresh or credential change
supersedes older results. Mobile requests a fresh PC inventory on connection
and when its selector opens. A desktop key change also invalidates the separate
server cache before a new catalogue is sent to connected phones.

## OpenAI discovery

The [Models API](https://developers.openai.com/api/reference/resources/models/methods/list)
lists account IDs but omits tool and endpoint capabilities. OSIA uses exact
bundled contracts first. For new IDs, [the discovery adapter](../osia/openai_model_discovery.py)
intersects the authenticated list with the [public model index](https://developers.openai.com/api/docs/models/all)
and checks each matching official model card for text input and output, function
calling and a compatible endpoint. The adapter sends no API credentials or
private model names to the documentation site. It caches the public documents
in memory for up to ten minutes. No inference is required for discovery.

If a card cannot be verified, the new ID waits for another refresh. Bundled
models still work when the documentation site is offline. Unverified reasoning
settings and prices are omitted. New protocols or changes to the documentation
format can require adapter changes. ChatGPT Account uses only the models
returned by its own Codex runtime. DeepSeek retains the single stable ID
`deepseek-flash`.

## Local models on the PC

Start Ollama or LM Studio and open the model picker. **Refresh local** checks
again immediately. A model found only on disk stays disabled until the server
lists its exact ID. OSIA queries the configured servers concurrently without
starting them or installing weights. Mobile uses the same IDs and capabilities.

- [Ollama](https://github.com/ollama/ollama/blob/main/docs/api.md) supplies
  local tags and model capabilities. OSIA caches capabilities by server, tag
  and digest. [Running instances](https://docs.ollama.com/api/ps) supply the
  active context length. For unloaded models OSIA checks the model parameters
  and loopback environment, then uses a conservative estimate when only a
  training maximum is available.
- [LM Studio](https://lmstudio.ai/docs/developer/rest/list) supplies instance
  IDs, context settings and capabilities. The compatible API determines which
  IDs can be selected. A configured llama.cpp server can also report its
  active window, image support and tool template for the exact loaded alias.
- For local contexts from 4,096 through 32,768 tokens, OSIA renders shorter
  tool signatures. Every available tool and top-level field remains visible.
  The selected model issues calls through the usual Chat parser and full
  schema validation. Errors include the relevant schema for correction.
  A large attachment or many connected tools may still exceed a small window.
  Increase the loaded context in the local server and refresh the picker.

## PC and Mobile

[osia/mobile_model_catalogue.py](../osia/mobile_model_catalogue.py) projects the
PC-owned identity, display name, source, availability, modalities and effort
options. Mobile does not maintain another authoritative provider/model list.

## Capability and transport locations

| Route | Implementation reference |
| --- | --- |
| OpenAI API exact contracts | [openai_model_contracts.py](../osia/openai_model_contracts.py), discovered IDs and capability intersection in models.py |
| ChatGPT Account | [chatgpt_account/provider.py](../osia/chatgpt_account/provider.py), managed authentication and Codex catalogue, independent of API-key discovery |
| Claude API | [Claude](claude.md), native Messages and optional compatibility adapter |
| Gemini / Groq / Mistral | Discovery in models.py, shared [model capabilities](../osia/model_capabilities.py) and [reasoning options](reasoning-capabilities.md) |
| DeepSeek | [Canonical model and images](deepseek.md) |
| xAI / Grok | [Grok](grok.md), separate from GroqCloud |
| Ollama and LM Studio | [Discovery](../osia/local_model_discovery.py) and [short local prompts](../osia/local_model_prompt.py) |

## Requests and provider state

[osia/responses_api.py](../osia/responses_api.py) translates supported Responses
requests and events. Tools come from OSIA's registry; their execution and
factual result reinjection remain in the selected canonical route. Opaque
provider context belongs to its exact route. A route change uses factual textual
history rather than another model's opaque state. Interrupted streams and typed
errors are not success. Public provider summaries and private reasoning remain
distinct.

ChatGPT Account uses the context capacity advertised/configured by its Codex
runtime and native compaction. [app_server_client.py](../osia/chatgpt_account/app_server_client.py)
owns that protocol and runtime compatibility; a generic API model entry does
not set the account route's context window. Effective options and capacity
depend on the selected model, not on a second documentation catalogue.

With ChatGPT Account enabled, the desktop [checks for Codex runtime updates](../osia/chatgpt_account/runtime_update.py)
every 30 minutes. Restarting OSIA preserves the time left until the next check.
A verified runtime becomes active on the next launch. Opening the model picker
refreshes the account list from the running runtime.
