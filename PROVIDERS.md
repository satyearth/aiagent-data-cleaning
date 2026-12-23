# AI connections

Start in **Settings**. Offline rules need no server. Choose a service, supply its key if required, then choose **List models** or enter a chat model ID from your own account. Set a timeout and select **Save settings**. A saved configuration has passed local checks only. **Test connection** sends a short synthetic request asking for OK. It can cost money and checks for a text response, not for plan quality. Listing models also contacts the service. Neither uses your dataset.

## Adapter status

Every row was tested with synthetic HTTP requests and responses. No service has been live verified. Keys, current model availability, region, account permissions and billing require confirmation with the service. Follow the linked provider documentation before configuring an endpoint. The prefix identifies environment variables in [.env.example](.env.example).

| Service and documentation | Prefix | Status | Connection and discovery |
|---|---|---|---|
| [OpenAI](https://developers.openai.com/api/reference/resources/chat/subresources/completions/methods/create) | OPENAI | Mock tested · key required | Chat Completions, models list |
| [Google Gemini](https://ai.google.dev/gemini-api/docs/openai) | GEMINI | Mock tested · key required | Compatible chat, native [model listing](https://aistudio.google.com/api-reference/models/list-models) with Google key header |
| [Anthropic Claude](https://platform.claude.com/docs/en/api/migration-2026-10-21) | ANTHROPIC | Mock tested · key required | Native Messages and [models](https://platform.claude.com/docs/en/api/models/list), API key and version headers |
| [NVIDIA NIM](https://docs.nvidia.com/nemo-helix/latest/documentation/models-and-inference) | NVIDIA | Mock tested · key required | Hosted compatible chat and models, separate SDK suggestion shortcut |
| [DeepSeek](https://api-docs.deepseek.com/api/create-chat-completion/) | DEEPSEEK | Mock tested · key required | Compatible chat and [models](https://api-docs.deepseek.com/api/list-models) |
| [xAI Grok](https://docs.grok.com/developers/rest-api-reference/inference/chat-completions.md) | XAI | Mock tested · key required | Compatible chat and [models](https://docs.grok.com/developers/rest-api-reference/inference/models.md) |
| [Groq](https://console.groq.com/docs/api-reference) | GROQ | Mock tested · key required | Compatible chat and models |
| [Mistral AI](https://docs.mistral.ai/api/endpoint/models) | MISTRAL | Mock tested · key required | Compatible chat and models |
| [OpenRouter](https://openrouter.ai/docs/guides/routing/provider-selection) | OPENROUTER | Mock tested · key required | Compatible chat and models, routing fallbacks disabled |
| [Together AI](https://docs.together.ai/docs/quickstart) | TOGETHER | Mock tested · key required | Compatible chat, [models array](https://github.com/togethercomputer/together-python/blob/main/src/together/resources/models.py) |
| [Cerebras](https://inference-docs.cerebras.ai/api-reference/chat-completions) | CEREBRAS | Mock tested · key required | Compatible chat and [models](https://inference-docs.cerebras.ai/api-reference/models) |
| [Hugging Face](https://huggingface.co/docs/inference-providers/tasks/chat-completion) | HF | Mock tested · inference token required | Inference router and [models](https://huggingface.co/docs/inference-providers/hub-api) |
| [Azure OpenAI](https://learn.microsoft.com/en-us/azure/ai-foundry/openai/latest) | AZURE | Mock tested · key required | v1 chat, enter deployment name manually. Deployment discovery unsupported |
| [Ollama](https://docs.ollama.com/api/openai-chat-completions) | OLLAMA | Mock tested · key optional | Loopback compatible chat and models, default port 11434 |
| [LM Studio](https://lmstudio.ai/docs/developer/openai-compat) | LM_STUDIO | Mock tested · key optional | Loopback compatible chat and models, default port 1234 |
| Custom OpenAI-compatible | CUSTOM | Mock tested · key required | Public HTTPS, bearer chat, optional compatible models route. Verify against your server documentation |

The common contract posts a single user message to `/chat/completions` under the configured base and expects text at `choices[0].message.content`. The standard listing uses `GET /models` with `data[].id`. Azure uses the `api-key` header and requires a base of the form `https://<resource>.openai.azure.com/openai/v1`. Custom bases must have a public DNS name, HTTPS port 443 and a simple path including any API version. Never include credentials in the URL. Redirects and environment proxies are disabled. Custom and Azure connections check resolved addresses and pin the connection to a checked public address with TLS hostname verification.

The app does not assume streaming, native JSON schema support or vendor tool calling. It asks for text JSON, validates a small selection locally and invokes its own approved registry. Discovery is a bounded first page, up to 1,000 entries and five minutes per client. Some entries may be unavailable or unsuitable. Model-specific parameters can differ. Use manual entry if discovery fails. Output is limited to 1,024 requested tokens for planning and 16 for connection tests, subject to server support. A reasoning model may exhaust its allowance before responding.

## Privacy and controls

- Environment names use `<PREFIX>_API_KEY` and `<PREFIX>_MODEL`. Custom, Azure and local endpoints also use `<PREFIX>_BASE_URL`. Choose the matching provider in Settings. An environment key is reused only for its original endpoint. A changed base requires re-entering any key.
- Prefer a masked session key or a process environment provisioned by a secret manager. Local `.env` is read for compatibility and is plaintext if you create it. Process variables take precedence. The app never writes keys, data or conversations to configuration files. Never paste credentials into prompts, URLs, model IDs, filenames or chat titles.
- In a plan, expand **Ask … to recommend steps**. Inspect the endpoint and complete JSON body before **Send this request once**. Authentication and standard HTTP headers are omitted from the display. Only the normalized goal, version, aggregate counts, anonymous column positions, coarse types, issue codes and offered operations are included alongside instructions and model configuration. No raw chat option is supported. Small groups and rare patterns can still identify people.
- The server may retain requests. Routing services, including Hugging Face and OpenRouter, can send them to an upstream inference host. Check routing and retention policies. The app never retries on a different service. Local adapters require loopback with an explicit port of at least 1024 and a `/v1` path. Use only a trusted server running local weights. A loopback server can relay traffic.
- **Clear credentials and go offline** drops the active chat's client and disables environment defaults there. Other chats have separate clients. Remove externally configured secrets at their source to revoke them for future chats. No secure memory erasure is guaranteed.
- `AI_TIMEOUT` sets per-network-operation seconds from 2 to 90. `AI_RETRIES` allows 0 to 2 retries of transient errors with exponential backoff and bounded Retry-After handling. Retries may incur charges. A single approval covers retries of the same request. Cancellation via the Python adapter's event is cooperative between attempts and read chunks. The UI can cancel before sending or committing. It cannot recall a sent request or interrupt a blocked socket immediately.
- The optional NVIDIA legacy shortcut uses the OpenAI SDK with a separate opt-in, a fixed hosted URL, two booleans, no retries and a 64-token output request. Review its payload and click **Suggest a next step**. It cannot approve a change.
