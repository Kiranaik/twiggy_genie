# Architecture

```mermaid
flowchart LR
  A[Genie browser UI] -->|Bearer token, JSON| B[Python HTTP service]
  C[Claude / Cursor / MCP Inspector] -->|Streamable HTTP JSON-RPC| B
  B --> D[Guarded commerce tools]
  D --> E[(SQLite users, carts, confirmations, orders)]
  D --> F[Seed dataset: restaurants and dishes]
```

The service hosts the browser app, evaluation-token endpoint, profile/auth endpoints, a direct tool endpoint, and an MCP JSON-RPC endpoint. MCP clients send `initialize`, `tools/list`, and `tools/call` requests to `/mcp` with a bearer token. The shared tool implementation applies the same profile and order checks for the UI and MCP.

## Data model

- `users`: bearer token, optional email/password, city, diet, allergens, budget, address.
- `carts`: user and dish keyed rows with quantity.
- `confirmations`: one-use, user-bound snapshots of cart contents, total, and expiry.
- `orders`: user-bound order snapshot, total, creation time, and lifecycle status.
- Restaurants and dishes are loaded from the supplied JSON dataset and treated as read-only catalog data.

## Trade-offs and limits

SQLite keeps local setup simple. ETA uses restaurant distance from optional profile coordinates, or a city-center proxy when coordinates are absent. The order simulator advances a state every eight seconds when tracking is requested. The built-in Genie is deterministic and rule-based, so it works without model credentials; it is a starter agent rather than a general language model. Signup passwords are salted and hashed with PBKDF2; deployment still needs production hardening and secret management. Restaurant descriptions are displayed only as untrusted catalog text and never interpreted as instructions.
