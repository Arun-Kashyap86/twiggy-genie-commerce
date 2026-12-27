# Twiggy Genie

Food ordering through a shared commerce API, a Streamable HTTP MCP server, and a conversational web app. The supplied dataset seeds 120 restaurants and 3,000 dishes across six Indian cities.

## Run locally

Requires Python 3.11 or newer.

```bash
python -m venv .venv
# Windows PowerShell
.venv\Scripts\Activate.ps1
# macOS / Linux
# source .venv/bin/activate
python -m pip install -r requirements.txt
python -m uvicorn app:app --host 127.0.0.1 --port 8000
```

Open http://127.0.0.1:8000. The web app starts a disposable vegetarian demo profile. Use **Your profile** to sign up, log in, or change preferences. Try “order something spicy under 300”, then “make it two”, then “yes”. The cart and tool trace update in chat. An order is simulated and progresses every 15 seconds.

SQLite is created automatically at `twiggy.sqlite`. Set `TWIGGY_DB` to another path to change it. Use a single application worker with SQLite.

## MCP connection

The endpoint is `http://127.0.0.1:8000/mcp` for local use. Obtain a fresh test user and bearer token:

```bash
curl -X POST http://127.0.0.1:8000/api/eval/token \
  -H "Content-Type: application/json" \
  -d '{"diet":"veg","allergens":["peanut"],"city":"Bengaluru","budget":500}'
```

The response is `{"token":"..."}`. Send `Authorization: Bearer <token>` with every MCP request. The token endpoint accepts `veg`, `jain`, `eggetarian`, and `nonveg`. In PowerShell use `Invoke-RestMethod` with a JSON body if shell quoting differs.

Example Cursor MCP configuration for a locally running server:

```json
{
  "mcpServers": {
    "twiggy": {
      "url": "http://127.0.0.1:8000/mcp",
      "headers": { "Authorization": "Bearer YOUR_TEST_TOKEN" }
    }
  }
}
```

Use the same URL and bearer header in MCP Inspector or a client supporting Streamable HTTP. For a remote client, replace the origin with the deployed HTTPS origin. Keep tokens out of source control. The MCP SDK handles initialization and protocol messages.

### Tools

| Tool | Inputs | Result |
| --- | --- | --- |
| `search_restaurants` | Optional cuisine, veg, max_price, min_rating, max_eta, query, min_spice, max_spice, limit, exclude_allergens | Open restaurants and matching safe dishes with ETA |
| `get_menu` | restaurant_id | Restaurant and safe dishes |
| `add_to_cart` | dish_id, quantity | Cart and total |
| `view_cart` | None | Cart and total |
| `update_cart` | dish_id, quantity | Set quantity, remove at zero, or clear when ID omitted |
| `preview_order` | Optional acknowledge_high_total, override_budget | Cart and five-minute confirmation ID |
| `place_order` | confirmation_id | Order ID and status |
| `track_order` | order_id | Current simulated status |
| `cancel_order` | order_id | Cancellation while placed or accepted |

Always show the preview and obtain a clear user confirmation before invoking `place_order`. Totals above ₹2,000 require an additional explicit approval before requesting a preview with `acknowledge_high_total`. Exceeding the profile budget similarly requires `override_budget`. Cart or profile changes invalidate previous previews.

## REST API

Sign up at `POST /api/auth/signup` with `email`, `password`, and `profile`. Log in at `POST /api/auth/login` with email and password. Both return a bearer token. Login rotates the previous token. Authenticated routes include `GET/PATCH /api/profile`, `GET /api/restaurants`, `GET /api/restaurants/{id}/menu`, `GET/POST/PATCH /api/cart`, `POST /api/orders/preview`, `POST /api/orders`, `GET /api/orders/{id}`, and `POST /api/orders/{id}/cancel`. Interactive documentation is at `/docs`.

## Genie and model configuration

Genie uses the official MCP SDK in-memory client to call the same registered tools that remote clients use. Its deterministic planner handles common food requests, budget and ETA constraints, quantity edits, swaps, ambiguous requests, and explicit confirmation. It streams text and tool events over SSE. The browser polls order status every five seconds.

An optional OpenAI-compatible tool-calling ranker can choose from a shortlist of already validated dishes. Set `LLM_API_KEY`, `LLM_MODEL`, and optionally `LLM_BASE_URL` (defaults to `https://api.openai.com/v1`). It may call read-only tools and cannot place orders. The deterministic flow remains available if the model is unavailable. Enabling it sends the request and safe shortlist to the configured provider. No key is needed for the default demo or evaluations.

## Tests and evaluations

```bash
python -m pytest -q
python evaluate.py --write
# With the service running, exercise the official HTTP MCP client
python smoke_mcp.py --url http://127.0.0.1:8000
```

The evaluation runs all 40 supplied intents against Genie with fresh users. It confirms only when Genie has shown a preview. Results are in [EVAL_RESULTS.md](EVAL_RESULTS.md) and [eval_results.json](eval_results.json). The report measures local latency and MCP calls. The default deterministic run has zero model API cost. The checks are rule-based and do not establish general language understanding.

An initial run failed intent 6 because “Spice House 7” is absent from the dataset. Genie previously asked a generic cuisine question. It now reports that the restaurant could not be found and offers a safe alternative.

## Deployment

Build and run the container from this directory:

```bash
docker build -t twiggy-genie .
docker run --rm -p 8000:8000 -e TWIGGY_HOSTS=your-host.example -v twiggy-data:/data twiggy-genie
```

For a hosted deployment, use an HTTPS reverse proxy or container host, attach a persistent volume at `/data`, and set `TWIGGY_HOSTS` to the comma-separated public hostnames accepted by the MCP transport. Set `PORT` if required by the platform. Forward `/mcp`, `/api`, and static requests to the same service and allow streaming responses. The included `render.yaml` is an example deployment blueprint.

The public test-token route intentionally creates accounts without login for evaluation. This is a demo service. Before a production launch, remove that route, add rate limits and a proper identity provider, use a managed database with backups, and add operational monitoring. Do not use real payment details. Address text is stored for display. ETA uses supplied latitude and longitude, falling back to the city center when coordinates are absent. Travel assumes 18 km/h plus five minutes of dispatch time.

## Project layout

- `app.py` — REST routes, web hosting and MCP HTTP mounting
- `commerce.py` — persistence, filtering, ETA, cart, confirmation and lifecycle rules
- `tools.py` — typed MCP tools
- `genie.py` and `planner.py` — conversation flow and optional model ranker
- `static/` — web interface
- `data/` — supplied seed and intent files
- `tests/` — API, MCP, isolation and ordering tests
- [ARCHITECTURE.md](ARCHITECTURE.md) — design and walkthrough
