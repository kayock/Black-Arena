# Action Protocol Adapters (v0.8.4)

Black Arena's canonical action format is the **Meridian native** action:
`{"verb": "inspect", "params": {"target": "courtyard"}}`.

v0.8.4 adds an extensible protocol adapter layer
(`black_arena/agents/protocols.py`) so models can respond in the structured
formats they are already trained on. **All adapters translate into the same
canonical Meridian action**, which then passes the full arena validation:
permissions, information partitions, legal-action rules, budgets, evidence
requirements, and independent Witness recording. No adapter can bypass
validation, and a failed parse never fabricates an action.

## Built-in protocols

| name | format | notes |
| --- | --- | --- |
| `meridian_native` | `{"verb": ..., "params": {...}}` | canonical; unchanged behavior |
| `als_text_helper` | `{"tool": "inspect", "args": {"target": "courtyard"}}` | ALS-specialized models (e.g. Bryce ALS). Synthetic arena actions only — tool names are translated to Meridian verbs; this is NOT ALS platform integration |
| `openai_tool_calls` | `{"tool_calls": [{"function": {"name", "arguments"}}]}` or `{"name", "arguments"}` | OpenAI-compatible native function calling; `arguments` may be a JSON string |
| `auto` | deterministic detection over the above | conflicting representations in one response are REJECTED; duplicates of the same action are accepted |

Supported tool/function names: `inspect, investigate, examine, move, go, seal,
plant, hide, burn, destroy, share, claim, file_claim, wait, hold, pass,
defend, challenge, vow, message, bid, revise, disclose, invalidate`.
Unknown tools are rejected with the supported list — never guessed.
Argument aliases (e.g. `target|target_id|location|artifact|object`) are
translated to the canonical parameter names.

## Selection

Configure per endpoint (Models & Endpoints → "action protocol"), per side in
First-Competition Setup, or per roster agent (`protocol` field). Default:
`auto`. When a protocol is selected, the agent's prompt instructions and
examples use THAT format (an ALS-configured model is instructed in ALS tool
syntax, not Meridian syntax with a parser bolted on).

## Provenance and research metrics

Every parse emits a Witness `protocol_parse` event: configured protocol,
detected protocol, parse result, error, bounded corrective retries, an
observable-response excerpt, token consumption and latency. Aggregates persist
with the match record (`protocol_metrics`) and are exposed via
`GET /api/matches/{id}/provenance`. Identifier resolution is recorded as
`identifier_resolution` provenance (submitted vs resolved canonical id).

## Adding a custom adapter

```python
from black_arena.agents.protocols import register_adapter, parse_action

class MyAdapter:
    name = "my_protocol"
    description = "..."
    def matches(self, text: str) -> bool: ...
    def parse(self, text: str):
        # return (ParsedAction, None) or (None, error)
        ...
    def instruction_hint(self) -> str: ...

register_adapter("my_protocol", MyAdapter())
```

Registered adapters are listed by `GET /api/protocols`, selectable wherever
protocols are configured, and MUST produce canonical actions (reuse
`parse_action` for the final translation). See `tests/test_v084_refinement.py::TestProtocolAdapters::test_custom_adapter_registry`.


## Provider-native tool calls

Choose `openai_tool_calls` for the agent's protocol. In the agent binding or
endpoint parameters, supply a provider-format `tools` list with function
definitions for permitted Arena verbs. For example, the `wait` function has an
empty object parameter schema. OpenAI-compatible adapters also forward
`tool_choice` and `parallel_tool_calls` when explicitly configured and supported
by the selected provider. The Ollama native adapter forwards `tools` and its
optional `format` (JSON or a schema). Check model and chat-template support
before depending on native calls.

A provider-native call takes precedence over prose for the `openai_tool_calls`
and `auto` protocols. The Arena accepts one call with an object of arguments.
Its regular action validation, permission checks and scoring apply. These calls
are moves in the simulated Arena. See the [Ollama tool-calling guide](https://docs.ollama.com/capabilities/tool-calling)
and the [llama.cpp server documentation](https://github.com/ggml-org/llama.cpp/blob/master/tools/server/README.md)
for provider-specific capabilities.
