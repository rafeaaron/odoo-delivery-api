"""Proof of delivery: store the photo first, then validate, so a retry is always safe."""
import base64
import logging
import threading
from datetime import datetime, timezone

from pydantic import BaseModel

from .odoo import OdooClient, OdooError

log = logging.getLogger("uvicorn.error")
PROOF = "proof-of-delivery"
# Stops two overlapping requests storing two proofs. Enough for one server process only.
_lock = threading.Lock()


class Confirmation(BaseModel):
    id: int
    reference: str
    status: str = "done"
    already_confirmed: bool


class NotFound(Exception):
    pass


class Conflict(Exception):
    pass


def image_extension(data: bytes) -> str | None:
    if data.startswith(b"\xff\xd8\xff"):
        return "jpg"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    return None


def confirm(odoo: OdooClient, delivery_id: int, photo: bytes, extension: str,
            latitude: float, longitude: float, driver: str) -> Confirmation:
    with _lock:
        picking = _read(odoo, delivery_id)
        state = picking["state"]
        if state == "cancel":
            raise Conflict("This delivery was cancelled")
        if state not in ("assigned", "done"):
            raise Conflict("This delivery is not ready to be confirmed")

        proofs = odoo.execute(
            "ir.attachment", "search",
            [[("res_model", "=", "stock.picking"), ("res_id", "=", delivery_id),
              ("name", "=like", PROOF + ".%")]], limit=1)
        result = {"id": delivery_id, "reference": picking["name"]}
        if state == "done":
            if proofs:
                return Confirmation(**result, already_confirmed=True)
            raise Conflict("This delivery was already completed in Odoo")

        at = datetime.now(timezone.utc).isoformat(timespec="seconds")
        note = f"Delivered by {driver} at {latitude:.6f}, {longitude:.6f} on {at}"
        values = {"name": f"{PROOF}.{extension}", "datas": base64.b64encode(photo).decode(),
                  "description": note}
        if proofs:  # an earlier attempt stored a proof but did not finish
            odoo.execute("ir.attachment", "write", [proofs, values])
            attachment_id = proofs[0]
        else:
            attachment_id = odoo.execute(
                "ir.attachment", "create",
                [{**values, "res_model": "stock.picking", "res_id": delivery_id}])

        # May return a wizard (for example a backorder question) instead of validating.
        # skip_sms: otherwise Odoo's stock_sms asks about, or sends, a text to the customer.
        odoo.execute("stock.picking", "button_validate", [[delivery_id]],
                     context={"skip_sms": True})
        if _read(odoo, delivery_id)["state"] != "done":
            raise Conflict("Odoo needs more information; complete this delivery in Odoo")

        try:  # the proof is already saved, so a failed note must not fail the request
            odoo.execute("stock.picking", "message_post", [[delivery_id]], body=note,
                         subtype_xmlid="mail.mt_note", attachment_ids=[attachment_id])
        except OdooError as exc:
            log.warning("Delivery %s confirmed but note not posted: %s", delivery_id, exc)
        return Confirmation(**result, already_confirmed=False)


def _read(odoo: OdooClient, delivery_id: int) -> dict:
    records = odoo.execute(
        "stock.picking", "search_read",
        [[("picking_type_code", "=", "outgoing"), ("id", "=", delivery_id)]],
        fields=["name", "state"], limit=1)
    if not records:
        raise NotFound
    return records[0]
