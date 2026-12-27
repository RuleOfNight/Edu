"""Loopback-only host for the synthetic accounts. No login bypass in the Core service."""
import os
import secrets
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse

from sdk.assistant_lite import Assistant
from .prepare import prepare


def resolve_access(user):
    if user == "retail":
        grants = [("revenue","branch_id",["HN","HP"]), ("inventory","branch_id",["HN"]),
                  ("policy","branch_id",["HN"])]
    elif user == "education":
        grants = [("students","class_id",["6A"])]
    else:
        raise ValueError()
    return {"sub":"sample-manager","tenant_id": "retail-a" if user=="retail" else "education-b",
            "grants":[{"action":"read","resource":n,"scope":{d:values}} for n,d,values in grants]}


def create():
    host = FastAPI(docs_url=None, openapi_url=None, redoc_url=None)
    industry = os.getenv("SAMPLE_INDUSTRY","retail")
    if industry not in ("retail","education"):
        raise ValueError("Unknown industry")
    directory = Path("data/assistant") / industry
    cfg = prepare(directory, industry)
    sdk = Assistant(resolve_access=resolve_access, private_key=(directory/"private.pem").read_bytes(),
                    kid="sample", tenant_id=cfg["tenant_id"], issuer=cfg["issuer"], audience=cfg["audience"],
                    core_url=os.getenv("SAMPLE_CORE","http://127.0.0.1:8911"))
    csrf = secrets.token_urlsafe(32)

    @host.get("/")
    def index():
        page = Path(__file__).with_name("host.html").read_text(encoding="utf-8")
        result = HTMLResponse(page.replace("{{csrf}}",csrf).replace("{{industry}}",industry),
                              headers={"Cache-Control":"no-store","X-Frame-Options":"DENY"})
        result.set_cookie("sample", csrf, httponly=True, samesite="strict")
        return result

    def current_user(req: Request):
        if req.cookies.get("sample") != csrf:
            raise HTTPException(401)
        return industry

    def verify_request(req: Request):
        if (req.headers.get("x-csrf-token") != csrf
                or req.headers.get("origin") != str(req.base_url).rstrip("/")):
            raise HTTPException(403)

    sdk.mount(host, current_user=current_user, verify_request=verify_request,
              widget_dir=Path(__file__).resolve().parents[1] / "widget")

    return host
