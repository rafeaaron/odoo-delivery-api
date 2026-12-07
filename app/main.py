import logging
from functools import lru_cache

from fastapi import Depends, FastAPI, File, Form, HTTPException, Path, Query, Request, UploadFile
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from . import auth, confirm, deliveries
from .config import Settings, get_settings
from .odoo import OdooClient, OdooError

app = FastAPI(title="Delivery API", version="0.1.0")
log = logging.getLogger("uvicorn.error")
MAX_PHOTO_BYTES = 5 * 1024 * 1024


@lru_cache
def get_odoo() -> OdooClient:
    s = get_settings()
    return OdooClient(s.odoo_url, s.odoo_db, s.odoo_username, s.odoo_password)


@app.exception_handler(OdooError)
def odoo_failed(request: Request, exc: OdooError) -> JSONResponse:
    log.error("%s", exc)  # details stay in the server log, not in the response
    return JSONResponse({"detail": "The ERP system is unavailable"}, status_code=502)


class LoginRequest(BaseModel):
    username: str
    password: str


class Token(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_in: int


@app.get("/health")
def health() -> dict:
    return {"status": "ok"}


@app.post("/auth/login", response_model=Token)
def login(body: LoginRequest, settings: Settings = Depends(get_settings)) -> Token:
    token = auth.login(body.username, body.password, settings)
    return Token(access_token=token, expires_in=settings.token_minutes * 60)


@app.get("/deliveries", response_model=list[deliveries.Delivery])
def list_deliveries(
    limit: int = Query(20, ge=1, le=100),
    offset: int = Query(0, ge=0),
    driver: str = Depends(auth.current_driver),
    odoo: OdooClient = Depends(get_odoo),
):
    return deliveries.list_open(odoo, limit, offset)


@app.get("/deliveries/{delivery_id}", response_model=deliveries.DeliveryDetail)
def delivery_detail(
    delivery_id: int = Path(ge=1),
    driver: str = Depends(auth.current_driver),
    odoo: OdooClient = Depends(get_odoo),
):
    delivery = deliveries.get_one(odoo, delivery_id)
    if delivery is None:
        raise HTTPException(404, "Delivery not found")
    return delivery


@app.post("/deliveries/{delivery_id}/confirm", response_model=confirm.Confirmation)
def confirm_delivery(
    delivery_id: int = Path(ge=1),
    photo: UploadFile = File(),
    latitude: float = Form(ge=-90, le=90),
    longitude: float = Form(ge=-180, le=180),
    driver: str = Depends(auth.current_driver),
    odoo: OdooClient = Depends(get_odoo),
):
    data = photo.file.read(MAX_PHOTO_BYTES + 1)
    if len(data) > MAX_PHOTO_BYTES:
        raise HTTPException(413, "Photo is larger than 5 MB")
    extension = confirm.image_extension(data)
    if extension is None:
        raise HTTPException(415, "Photo must be a JPEG or PNG")
    try:
        return confirm.confirm(odoo, delivery_id, data, extension, latitude, longitude, driver)
    except confirm.NotFound:
        raise HTTPException(404, "Delivery not found")
    except confirm.Conflict as exc:
        raise HTTPException(409, str(exc))
