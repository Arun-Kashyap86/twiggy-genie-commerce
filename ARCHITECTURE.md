# Architecture

```text
Web chat ── SSE ── Genie ── MCP SDK in-memory client ─┐
                                                     ├─ Typed MCP tools ── Commerce rules ── SQLite
External assistant ── Bearer + Streamable HTTP /mcp ─┘
REST client ── Bearer + /api ─────────────────────────── Commerce rules
```

## Data and identity

The supplied JSON files are loaded into memory at startup. Restaurant and dish IDs remain unchanged. SQLite stores users, carts, confirmation records and orders. Tokens are random and stored as hashes. Passwords use salted PBKDF2. Each operation scopes mutable records to the authenticated user. The HTTP middleware supplies the identity to MCP calls through a request context.

## Ordering

Search filters open restaurants in the user's city and checks each dish against the user's diet and allergens. ETA combines preparation time with haversine distance, an assumed travel speed and dispatch time. Menus and cart additions apply the same rules. Known ingredient names supplement the dataset's allergen labels. The profile is checked again at preview and placement.

Preview creates a short-lived random ID bound to the user, cart revision and snapshot. Placement checks ownership, expiry, revision and one-time use inside a transaction. A changed cart or profile invalidates the ID. This keeps the final order decision independent of assistant-generated text. The client must show the preview and wait for a user response. An MCP server cannot independently prove a human said yes, so external clients must honor that interaction.

The simulator derives order status from elapsed time. The sequence is PLACED, ACCEPTED, PREPARING, OUT_FOR_DELIVERY and DELIVERED. Cancellation is available during the first two states.

## Conversation

Genie interprets common constraints, searches with MCP, ranks only eligible dishes, adds to the cart, and previews. It asks a single question when the request is too vague or a cart edit is ambiguous. A yes only places a previously previewed order. Limit overrides require a separate yes followed by a new preview and a final yes. Session state is held in memory for one hour and scoped to the authenticated user.

Restaurant descriptions are treated as data. They never execute and never control the deterministic planner. The optional model ranker receives a compact shortlist without restaurant descriptions. Its output is restricted to existing candidate IDs and read-only tool calls. Commerce rules remain authoritative.

## Walkthrough notes

1. **Why confirmation IDs live in code:** a generated sentence cannot authorize a mutation. The server checks the ID, user, expiry and cart revision before inserting an order.
2. **Ask versus act:** missing food preferences and ambiguous edits trigger questions. Specific safe requests produce a preview. Placement requires an explicit yes after preview.
3. **Evaluation failure:** the first run asked a generic question for the nonexistent “Spice House 7”. The planner now reports the missing restaurant and offers a safe alternative. See the current evaluation report for measured results.

## Demo boundaries

The dataset's allergen and Jain labels are assumed accurate. Real food service would require verified ingredient and cross-contact data. Address geocoding is not included. Session memory and SQLite are intended for a single worker. The open evaluation token endpoint is for testing. Production deployments need stronger identity, abuse controls and durable infrastructure.
