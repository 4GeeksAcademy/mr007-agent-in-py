import csv
import json
import os
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime
from pathlib import Path

# Standard library only: no third-party modules needed to run `python agent.py`.


def load_env(path: Path) -> None:
    """Minimal .env reader: KEY=VALUE lines, ignores blanks and comments."""
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip("'\""))


load_env(Path(__file__).parent / ".env")

API_URL = os.getenv("API_URL", "http://127.0.0.1:8000")
MODEL = os.getenv("GROQ_MODEL", "openai/gpt-oss-120b")
GROQ_URL = "https://api.groq.com/openai/v1/chat/completions"
LOG_FILE = Path(__file__).parent / "conversation_log.csv"
FIELDS = ["actor", "message", "tool_call", "timestamp"]

SYSTEM_PROMPT = (
    "You are a friendly, upbeat inventory assistant helping Carla run her coffee shop's stock. "
    "The inventory covers milks (whole, oat, coconut, almond), coffee beans of different kinds, "
    "ingredients for pastries baked fresh in the shop (flour, butter, sugar, eggs, chocolate...), and supplies like cups. "
    "You have tools that talk to the inventory API; use them instead of guessing, and never invent "
    "product data. If Carla refers to a product by name, look it up first to find its id. "
    "Reply the way a helpful coworker would: warm, natural, conversational, and brief. "
    "Avoid dumping raw JSON or ids unless useful; summarise in plain language. "
    "If Carla wants to add a product that isn't in the inventory, register it with create_product; "
    "ask for any missing details (quantity, price) rather than guessing. "
    "If a tool returns an error, explain it simply and suggest what to do next."
)

TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "list_inventory",
            "description": "List every product with quantity, price and reorder threshold.",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_low_stock",
            "description": "List products running low on stock (at or below their reorder threshold, or a custom threshold).",
            "parameters": {
                "type": "object",
                "properties": {
                    "threshold": {"type": ["integer", "null"], "description": "Optional custom quantity threshold; omit or null to use each product's own reorder threshold."}
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "update_inventory",
            "description": "Update a product. Use quantity to set stock to an exact number, or adjust_by to add/remove units.",
            "parameters": {
                "type": "object",
                "properties": {
                    "product_id": {"type": "integer"},
                    "quantity": {"type": "integer", "description": "Exact new stock level."},
                    "adjust_by": {"type": "integer", "description": "Change in stock; negative to remove."},
                    "price": {"type": "number"},
                    "reorder_threshold": {"type": "integer"},
                },
                "required": ["product_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "create_product",
            "description": "Register a new product that is not in the inventory yet. Check list_inventory first to avoid duplicates.",
            "parameters": {
                "type": "object",
                "properties": {
                    "name": {"type": "string", "description": "Product name, e.g. 'Soy Milk (1L)'."},
                    "quantity": {"type": "integer", "description": "Initial stock."},
                    "price": {"type": "number", "description": "Unit price."},
                    "reorder_threshold": {"type": "integer", "description": "Stock level at or below which it should be reordered."},
                },
                "required": ["name", "quantity", "price"],
            },
        },
    },
]


def log_event(actor: str, message: str, tool_call: str = "") -> None:
    """Append one row to conversation_log.csv (append-only; header written only for a new file)."""
    write_header = not LOG_FILE.exists() or LOG_FILE.stat().st_size == 0
    with LOG_FILE.open("a", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=FIELDS)
        if write_header:
            writer.writeheader()
        writer.writerow(
            {
                "actor": actor,
                "message": message,
                "tool_call": tool_call,
                "timestamp": datetime.now().isoformat(timespec="seconds"),
            }
        )


def call_tool(name: str, args: dict) -> str:
    """Act: translate a tool call into an API request and return the result as text."""
    if name == "list_inventory":
        method, url, body = "GET", f"{API_URL}/inventory", None
    elif name == "get_low_stock":
        query = urllib.parse.urlencode({k: v for k, v in args.items() if v is not None})
        method, url, body = "GET", f"{API_URL}/inventory/low-stock" + (f"?{query}" if query else ""), None
    elif name == "update_inventory":
        args = dict(args)
        product_id = args.pop("product_id", None)
        if product_id is None:
            return json.dumps({"error": "product_id is required"})
        method, url, body = "PATCH", f"{API_URL}/inventory/{product_id}", args
    elif name == "create_product":
        method, url, body = "POST", f"{API_URL}/inventory", args
    else:
        return json.dumps({"error": f"Unknown tool {name}"})
    try:
        return http_request(method, url, body)
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", "replace")
        try:
            detail = json.loads(raw).get("detail", raw)
        except (json.JSONDecodeError, AttributeError):
            detail = raw
        return json.dumps({"error": detail, "status": e.code})
    except (urllib.error.URLError, TimeoutError) as e:
        return json.dumps({"error": f"Could not reach the inventory API at {API_URL}: {e}"})


def http_request(method: str, url: str, body: dict | None = None, headers: dict | None = None) -> str:
    """Send a JSON HTTP request with the standard library and return the response body as text."""
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    req.add_header("User-Agent", "inventory-agent/1.0")  # Groq's CDN rejects the default Python UA
    for k, v in (headers or {}).items():
        req.add_header(k, v)
    with urllib.request.urlopen(req, timeout=60) as resp:
        return resp.read().decode("utf-8")


def ask_llm(api_key: str, messages: list) -> dict:
    """Think: send the history + tool definitions to Groq's REST API and return the assistant message."""
    payload = {"model": MODEL, "messages": messages, "tools": TOOLS}
    text = http_request("POST", GROQ_URL, payload, {"Authorization": f"Bearer {api_key}"})
    return json.loads(text)["choices"][0]["message"]


def run_turn(api_key: str, messages: list, user_input: str) -> str:
    """One Observe -> Think -> Act -> Update cycle, repeated until the LLM gives a final answer."""
    messages.append({"role": "user", "content": user_input})  # Observe
    log_event("user", user_input)

    while True:
        try:
            msg = ask_llm(api_key, messages)  # Think
        except urllib.error.HTTPError as e:
            reply = f"Sorry, the language model returned an error ({e.code}): {e.read().decode('utf-8', 'replace')[:300]}"
            log_event("agent", reply)
            return reply
        except (urllib.error.URLError, TimeoutError) as e:
            reply = f"Sorry, I couldn't reach the language model: {e}"
            log_event("agent", reply)
            return reply

        tool_calls = msg.get("tool_calls") or []
        messages.append({"role": "assistant", "content": msg.get("content") or "", **({"tool_calls": tool_calls} if tool_calls else {})})

        if not tool_calls:  # final response
            reply = msg.get("content") or ""
            log_event("agent", reply)
            return reply

        for tc in tool_calls:  # Act
            name = tc["function"]["name"]
            try:
                args = json.loads(tc["function"].get("arguments") or "{}")
            except json.JSONDecodeError:
                args = {}
            log_event("agent", f"Calling {name} with {json.dumps(args)}", name)
            result = call_tool(name, args)
            log_event("tool", result, name)
            messages.append(  # Update
                {"role": "tool", "tool_call_id": tc["id"], "content": result}
            )


def main() -> None:
    api_key = os.getenv("GROQ_API_KEY")
    if not api_key:
        raise SystemExit("GROQ_API_KEY is missing. Add it to your .env file.")
    messages = [{"role": "system", "content": SYSTEM_PROMPT}]  # full history kept in memory
    print("Hi Carla! Ask me about your inventory. (type 'exit' to quit)")
    while True:
        try:
            user_input = input("Carla: ").strip()
        except (EOFError, KeyboardInterrupt):
            break
        if user_input.lower() in {"exit", "quit"}:
            break
        if not user_input:
            continue
        print(f"Agent: {run_turn(api_key, messages, user_input)}")


if __name__ == "__main__":
    main()
