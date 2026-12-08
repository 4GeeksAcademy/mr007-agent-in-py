import csv
from pathlib import Path
from threading import Lock

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

CSV_FILE = Path(__file__).parent / "inventory.csv"
FIELDS = ["id", "name", "quantity", "price", "reorder_threshold"]
_lock = Lock()

app = FastAPI(title="Inventory API")


class Product(BaseModel):
    id: int
    name: str
    quantity: int
    price: float
    reorder_threshold: int


class ProductUpdate(BaseModel):
    quantity: int | None = Field(None, ge=0, description="Set stock to this exact number")
    adjust_by: int | None = Field(None, description="Add (or subtract if negative) from current stock")
    price: float | None = Field(None, ge=0)
    reorder_threshold: int | None = Field(None, ge=0)


class ProductCreate(BaseModel):
    name: str = Field(min_length=1)
    quantity: int = Field(ge=0)
    price: float = Field(ge=0)
    reorder_threshold: int = Field(0, ge=0)


def _load() -> list[Product]:
    if not CSV_FILE.exists():
        return []
    with CSV_FILE.open(newline="", encoding="utf-8") as f:
        return [Product(**row) for row in csv.DictReader(f)]


def _save(products: list[Product]) -> None:
    with CSV_FILE.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=FIELDS)
        writer.writeheader()
        writer.writerows(p.model_dump() for p in products)


@app.get("/inventory", response_model=list[Product])
def list_inventory():
    with _lock:
        return _load()


@app.post("/inventory", response_model=Product, status_code=201)
def create_product(new: ProductCreate):
    name = new.name.strip()
    if not name:
        raise HTTPException(400, "Product name can't be blank")
    with _lock:
        products = _load()
        if any(p.name.lower() == name.lower() for p in products):
            raise HTTPException(409, f"A product named '{name}' already exists")
        product = Product(
            id=max((p.id for p in products), default=0) + 1,
            name=name,
            quantity=new.quantity,
            price=new.price,
            reorder_threshold=new.reorder_threshold,
        )
        products.append(product)
        _save(products)
        return product


# Must be declared before /inventory/{product_id}, or "low-stock" is parsed as an id.
@app.get("/inventory/low-stock", response_model=list[Product])
def low_stock(threshold: int | None = None):
    """Products at or below their reorder threshold (or a custom threshold if given)."""
    with _lock:
        return [
            p for p in _load()
            if p.quantity <= (threshold if threshold is not None else p.reorder_threshold)
        ]


@app.get("/inventory/{product_id}", response_model=Product)
def get_product(product_id: int):
    with _lock:
        for p in _load():
            if p.id == product_id:
                return p
    raise HTTPException(404, f"Product {product_id} not found")


@app.patch("/inventory/{product_id}", response_model=Product)
def update_product(product_id: int, update: ProductUpdate):
    if update.quantity is not None and update.adjust_by is not None:
        raise HTTPException(400, "Send either quantity or adjust_by, not both")
    with _lock:
        products = _load()
        for p in products:
            if p.id == product_id:
                if update.quantity is not None:
                    p.quantity = update.quantity
                if update.adjust_by is not None:
                    if p.quantity + update.adjust_by < 0:
                        raise HTTPException(400, f"Only {p.quantity} in stock; can't remove {-update.adjust_by}")
                    p.quantity += update.adjust_by
                if update.price is not None:
                    p.price = update.price
                if update.reorder_threshold is not None:
                    p.reorder_threshold = update.reorder_threshold
                _save(products)
                return p
    raise HTTPException(404, f"Product {product_id} not found")
