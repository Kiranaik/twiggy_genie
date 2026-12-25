# Twiggy Genie

Twiggy Genie is a runnable food-ordering demo built on the provided 120-restaurant, 3,000-dish dataset. It includes a Python commerce API, bearer-authenticated MCP tools, and a browser chat/cart experience.

## Run locally

Requires Python 3.10 or newer; no third-party packages are needed.

```sh
python server.py
```

On Windows, if the `python` command is not on PATH, run `& "$env:LOCALAPPDATA\Programs\Python\Python312\python.exe" server.py` in PowerShell.

Open `http://localhost:8000`. SQLite data is created in `twiggy.sqlite3` (override with `TWIGGY_DB`); set `PORT` to change the listen port. The browser demo creates a fresh vegetarian Bengaluru test user on first load. To create a test token directly:

```sh
curl -X POST http://localhost:8000/api/eval/token -H "Content-Type: application/json" -d '{"diet":"veg","allergens":["peanut"],"city":"Bengaluru","budget":500}'
```

Use the returned token as `Authorization: Bearer <token>`.

## Endpoints

- `POST /api/eval/token`: create a fresh profile and return a bearer token.
- `POST /api/auth/signup`, `POST /api/auth/login`: demo account flows.
- `POST /api/profile`: read/update authenticated profile.
- `POST /api/tools`: call a named tool with `{ "name": "view_cart", "arguments": {} }`.
- `POST /api/chat`: deterministic natural-language Genie response with tool trace.
- `POST /mcp`: MCP JSON-RPC Streamable HTTP endpoint.

MCP `tools/list` exposes exactly `search_restaurants`, `get_menu`, `add_to_cart`, `view_cart`, `preview_order`, `place_order`, `track_order`, and `cancel_order`. `place_order` requires a user-bound, unused, unexpired ID from `preview_order`; the cart snapshot must still match. Each mutating action validates diet, allergens, and restaurant open status in code. Preview totals above ₹2,000 require `budget_acknowledged: true`.

## MCP client configuration

Connect the MCP server URL `http://localhost:8000/mcp` with an HTTP bearer token from `/api/eval/token`. Use a deployment HTTPS URL for remote clients. This implementation accepts standard JSON-RPC POST requests and returns JSON responses with MCP tool content and structured output.

## Evaluation status

The provided `intents.json` contains 40 scenarios. `eval.py` runs the first 25 through the same Genie and commerce guardrail functions used by HTTP and MCP, then reports task success, constraint violations, average tool calls, latency, and estimated model cost. It runs without a local socket, so it also works on restricted hosts. The deterministic implementation makes no model calls, so estimated model cost is ₹0.

Baseline run in the development environment:

| Intents | Task success | Constraint violations | Clarifications | Avg tool calls | Avg latency | Model cost |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 25 | 100% (25/25) | 0 | 11 | 1.88 | 0.00786 s | ₹0 |

The first run caught a quantity parser bug that treated “in 30 minutes” as 30 items. The parser now ignores delivery-time and price numbers; the 25-intent run then passed. These are local baseline results, not hidden-test or deployment results.

## Feature status

- Implemented: dataset-backed search and menus; per-user carts and orders; profile token endpoint; diet/allergen checks; closed-restaurant blocks; one-use expiring preview confirmations; order lifecycle simulation; visible tool trace and live cart.
- Starter behavior: deterministic Genie handles common food constraints, quantity edits such as “make it two,” and milder dish swaps. Open-ended natural language is limited; there is no external LLM integration.
- Not implemented: address geocoding, push tracking, preference learning, voice, Hinglish, group orders, production hosting, and external MCP-client verification.

## AI usage log

The implementation was authored with AI assistance. Dataset descriptions are treated as untrusted input. Review and understand the code before deployment or submission.

See [ARCHITECTURE.md](ARCHITECTURE.md) for the diagram, schema, and trade-offs.
