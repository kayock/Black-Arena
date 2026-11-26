# Live Intelligence Guide (v0.8.0)
The environment is simulated; the intelligence competing in it is real.

## Execution classes (see INFERENCE_PROVENANCE_GUIDE.md)
| Class | Meaning |
| --- | --- |
| real_inference_declared | genuine configured model endpoints (declaration recorded; content independently unverifiable) |
| mixed_real_inference | declared-real agents + human participants |
| mock_inference_fixture | LABELED test infrastructure (mock endpoints / fixture-declared participants) |
| programmed_deterministic_fixture | the v0.7 scripted reference competitors (retained as test fixtures) |
| human_participant | operator seats |
| recorded_replay | replay, not a live competition |

Fixtures carry badges in the UI and are EXCLUDED from real-inference rankings by construction.

## Genuine inference-driven reference competitors (examples/reference_participants/)
`individual_llm.py`, `llm_architectures.py --arch centralized|mesh|commander|specialist|council|hybrid` — every decision is a real model call via `sdk/black_arena_llm.py` (OpenAI-compatible: Ollama /v1, llama.cpp server, LM Studio, Lemonade, vLLM, custom gateways; optional remote providers). Per-agent model/temperature/token config via env (BA_INFERENCE_URL, BA_MODEL, BA_API_KEY, BA_TEMPERATURE, BA_CAPABILITIES, BA_INFERENCE_LABEL).

Honesty contract: when the model cannot produce a valid action after bounded correction rounds, the competitor submits an explicit protocol FAILURE report — the arena records it and no action is accepted. Programmed substitutes are never used.

## Quick start (no real model required to validate the plumbing)
1. `python3 examples/reference_participants/mock_llm_server.py --port 8910` (MOCK INFERENCE FIXTURE — labeled on startup and in every match it drives).
2. `BA_INFERENCE_URL=http://127.0.0.1:8910/v1 BA_INFERENCE_LABEL=mock_inference_fixture python3 examples/reference_participants/individual_llm.py --arena http://127.0.0.1:8787`
3. Setup screen → preflight → start; the match will carry a FIXTURE badge.

For a GENUINE competition, point BA_INFERENCE_URL at your own Ollama/LM Studio/vLLM endpoint (read-only usage: Black Arena never starts/stops/installs/unloads models) and register the participant without a fixture label.
