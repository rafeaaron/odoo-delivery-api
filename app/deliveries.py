"""Turns Odoo stock.picking records into the shapes the app uses."""
from datetime import datetime, timezone

from pydantic import BaseModel

from .odoo import OdooClient

FIELDS = ["name", "state", "partner_id", "scheduled_date"]
OUTGOING = ("picking_type_code", "=", "outgoing")


class Delivery(BaseModel):
    id: int
    reference: str
    status: str
    customer: str | None
    scheduled_at: datetime | None


class Item(BaseModel):
    product: str
    quantity: float


class DeliveryDetail(Delivery):
    address: str | None
    phone: str | None
    items: list[Item]


def _summary(record: dict) -> dict:
    # Odoo sends False for empty fields, and many2one fields as [id, name].
    scheduled = record["scheduled_date"]
    return {
        "id": record["id"],
        "reference": record["name"],
        "status": record["state"],
        "customer": record["partner_id"][1] if record["partner_id"] else None,
        "scheduled_at": datetime.fromisoformat(scheduled).replace(tzinfo=timezone.utc)
        if scheduled else None,
    }


def list_open(odoo: OdooClient, limit: int, offset: int) -> list[Delivery]:
    records = odoo.execute(
        "stock.picking", "search_read",
        [[OUTGOING, ("state", "not in", ["done", "cancel"])]],
        fields=FIELDS, limit=limit, offset=offset, order="scheduled_date asc, id asc",
    )
    return [Delivery(**_summary(r)) for r in records]


def get_one(odoo: OdooClient, delivery_id: int) -> DeliveryDetail | None:
    records = odoo.execute(
        "stock.picking", "search_read",
        [[OUTGOING, ("id", "=", delivery_id)]], fields=FIELDS, limit=1,
    )
    if not records:
        return None
    record = records[0]

    address = phone = None
    if record["partner_id"]:
        partner = odoo.execute(
            "res.partner", "read", [[record["partner_id"][0]]],
            fields=["street", "city", "phone", "mobile"],
        )[0]
        address = ", ".join(p for p in (partner["street"], partner["city"]) if p) or None
        phone = partner["mobile"] or partner["phone"] or None

    moves = odoo.execute(
        "stock.move", "search_read",
        [[("picking_id", "=", delivery_id), ("state", "!=", "cancel")]],
        fields=["product_id", "product_uom_qty"],
    )
    items = [Item(product=m["product_id"][1], quantity=m["product_uom_qty"]) for m in moves]
    return DeliveryDetail(**_summary(record), address=address, phone=phone, items=items)
