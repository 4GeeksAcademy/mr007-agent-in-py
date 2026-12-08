# Inventory Agent

A chat assistant for Carla's coffee shop inventory. It has two parts:

- **`api.py`**: a FastAPI service that stores products in `inventory.csv`.
- **`agent.py`**: a terminal chat agent that calls the API through Groq-hosted LLM tool calling.

## Setup

Requires Python 3.15+ and [uv](https://docs.astral.sh/uv/).

```bash
uv sync
```

Create a `.env` file in the project root:

```
GROQ_API_KEY=your_key_here
# Optional
# GROQ_MODEL=openai/gpt-oss-120b
# API_URL=http://127.0.0.1:8000
```

## Running

Use two terminals.

**Terminal 1: the API**

```bash
uv run uvicorn api:app
```

Interactive docs are at http://127.0.0.1:8000/docs.

**Terminal 2: the agent**

```bash
uv run agent.py
```

Then chat, e.g. "What's running low?", "We got 20 more oat milk", or "Add soy milk, 12 units at 2.2". Type `exit` to quit. Every message and tool call is appended to `conversation_log.csv`.

## API endpoints

| Method | Path | Description |
| --- | --- | --- |
| GET | `/inventory` | List all products |
| POST | `/inventory` | Register a new product (`name`, `quantity`, `price`, optional `reorder_threshold`) |
| GET | `/inventory/low-stock` | Products at or below their reorder threshold (`?threshold=N` to override) |
| GET | `/inventory/{id}` | Get one product |
| PATCH | `/inventory/{id}` | Update `quantity`, `adjust_by`, `price` or `reorder_threshold` |

## Agent tools

`list_inventory`, `get_low_stock`, `update_inventory`, `create_product`.
