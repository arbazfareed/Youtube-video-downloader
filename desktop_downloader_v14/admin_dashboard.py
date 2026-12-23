"""Private FastAPI dashboard for issuing and monitoring device-bound licenses."""
from __future__ import annotations

import hmac
import html
import os
import secrets
import time
import base64
from datetime import date
from pathlib import Path
from typing import Iterable

from fastapi import FastAPI, Form, Request, Response
from fastapi.responses import HTMLResponse, RedirectResponse
from pydantic import BaseModel, Field

from admin_store import AdminStore
from license_manager import (
    KNOWN_FEATURES,
    issue_license,
    issue_subscription,
    verify_license,
)


DEFAULT_DATABASE = Path(
    os.environ.get("SMART_DOWNLOADER_ADMIN_DB")
    or str(Path.home() / ".smart-downloader-admin" / "admin.sqlite3")
)
DEFAULT_PRIVATE_KEY = Path(
    os.environ.get("SMART_DOWNLOADER_LICENSE_PRIVATE_KEY")
    or str(Path.home() / ".smart-downloader-admin" / "license-private-key.pem")
)
ACTIVATION_TOKEN = os.environ.get("SMART_DOWNLOADER_ADMIN_ACTIVATION_TOKEN", "")


def _esc(value: object) -> str:
    return html.escape(str(value if value is not None else ""), quote=True)


def _license_status(item: dict) -> str:
    status = str(item.get("status", ""))
    if status != "active":
        return status
    expires = str(item.get("expires", "")).strip()
    if expires in {"", "On activation"}:
        return "starts on activation"
    try:
        return "active" if date.fromisoformat(expires[:10]) >= date.today() else "expired"
    except ValueError:
        return "invalid expiry"


def _signed_session(username: str, secret: str, lifetime_seconds: int = 12 * 60 * 60) -> str:
    raw = f"{int(time.time()) + lifetime_seconds}.{base64.urlsafe_b64encode(username.encode()).decode().rstrip('=')}"
    signature = hmac.new(secret.encode(), raw.encode(), __import__("hashlib").sha256).hexdigest()
    return f"{raw}.{signature}"


def _session_username(cookie: str | None, secret: str) -> str | None:
    if not cookie:
        return None
    try:
        raw, signature = cookie.rsplit(".", 1)
        expected = hmac.new(secret.encode(), raw.encode(), __import__("hashlib").sha256).hexdigest()
        if not hmac.compare_digest(signature, expected):
            return None
        expiry_text, encoded_username = raw.rsplit(".", 1)
        if int(expiry_text) < int(time.time()):
            return None
        padded = encoded_username + "=" * ((4 - len(encoded_username) % 4) % 4)
        username = base64.urlsafe_b64decode(padded).decode("utf-8")
        return username or None
    except (ValueError, UnicodeDecodeError, base64.binascii.Error):
        return None


def _csrf_token(username: str, secret: str) -> str:
    nonce = f"{int(time.time()) // 300}.{username}"
    return hmac.new(secret.encode(), nonce.encode(), __import__("hashlib").sha256).hexdigest()


def _valid_csrf(request: Request, username: str, secret: str) -> bool:
    return hmac.compare_digest(
        request.headers.get("x-csrf-token", ""),
        _csrf_token(username, secret),
    )


def _duration_seconds(amount: int, unit: str) -> int:
    multipliers = {
        "minutes": 60,
        "hours": 3600,
        "days": 86400,
        "months": 30 * 86400,
        "years": 365 * 86400,
    }
    if unit not in multipliers:
        raise ValueError("Choose a valid duration unit.")
    try:
        value = int(amount)
    except (TypeError, ValueError) as error:
        raise ValueError("Enter a whole duration amount.") from error
    if value < 1:
        raise ValueError("Duration must be at least 1.")
    seconds = value * multipliers[unit]
    if seconds > 36500 * 86400:
        raise ValueError("Duration is too large.")
    return seconds


def _page(title: str, body: str, status: int = 200) -> HTMLResponse:
    return HTMLResponse(
        (
            "<!doctype html><html><head><meta charset=\"utf-8\">"
            "<meta name=\"viewport\" content=\"width=device-width,initial-scale=1\">"
            f"<title>{_esc(title)}</title>"
            "<style>"
            ":root{font-family:Segoe UI,Arial,sans-serif;color:#172033;background:#eef3f8}"
            "*{box-sizing:border-box}body{margin:0}.nav{background:#172033;color:white;padding:16px 24px}"
            ".nav a{color:white;text-decoration:none;margin-right:14px}.wrap{max-width:1180px;margin:24px auto;padding:0 16px}"
            ".card{background:white;border:1px solid #d7e0ea;border-radius:10px;padding:18px;margin-bottom:16px}"
            ".grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(220px,1fr));gap:12px}"
            "input,textarea,select{width:100%;padding:9px;border:1px solid #b9c5d2;border-radius:6px}"
            "table{width:100%;border-collapse:collapse}th,td{text-align:left;padding:8px;border-bottom:1px solid #dfe6ee}"
            "button,.button{border:0;border-radius:6px;padding:9px 12px;background:#315eef;color:white;text-decoration:none;cursor:pointer}"
            ".danger{background:#b42318}.muted{color:#667085}.ok{color:#067647}.bad{color:#b42318}"
            ".code{overflow-wrap:anywhere;font-family:Consolas,monospace;font-size:12px}"
            "@media(max-width:700px){table{display:block;overflow-x:auto}}"
            "</style></head><body>"
            f"{body}</body></html>"
        ),
        status_code=status,
    )


def _login_page(error: str = "") -> HTMLResponse:
    body = (
        '<div class="wrap" style="max-width:440px">'
        '<div class="card"><h1>Private license administration</h1>'
        f'<p class="bad">{_esc(error)}</p>' if error else ""
    )
    body += (
        '<form method="post" action="/admin/login">'
        '<label>Username</label><input name="username" autocomplete="username" required>'
        '<label style="display:block;margin-top:10px">Password</label>'
        '<input name="password" type="password" autocomplete="current-password" required>'
        '<div style="margin-top:14px"><button type="submit">Sign in</button></div>'
        '</form></div></div>'
    )
    if error:
        body = (
            '<div class="wrap" style="max-width:440px">'
            '<div class="card"><h1>Private license administration</h1>'
            f'<p class="bad">{_esc(error)}</p>'
            '<form method="post" action="/admin/login">'
            '<label>Username</label><input name="username" autocomplete="username" required>'
            '<label style="display:block;margin-top:10px">Password</label>'
            '<input name="password" type="password" autocomplete="current-password" required>'
            '<div style="margin-top:14px"><button type="submit">Sign in</button></div>'
            '</form></div></div>'
        )
    return _page("Admin sign in", body)


def _nav(username: str) -> str:
    return (
        '<div class="nav"><strong>License administration</strong>'
        '<span style="float:right">'
        '<a href="/admin">Overview</a><a href="/admin/licenses">Licenses</a>'
        '<a href="/admin/audit">Audit</a><a href="/admin/settings">Settings</a>'
        f'<span class="muted" style="margin-right:12px">{_esc(username)}</span>'
        '<form style="display:inline" method="post" action="/admin/logout">'
        '<button type="submit">Sign out</button></form></span></div>'
    )


class ActivationRequest(BaseModel):
    code: str = Field(min_length=20, max_length=10000)
    device_id: str = Field(min_length=32, max_length=32)


def create_app(
    *,
    store: AdminStore | None = None,
    private_key_path: Path | None = None,
    activation_token: str = ACTIVATION_TOKEN,
) -> FastAPI:
    store = store or AdminStore(DEFAULT_DATABASE)
    secret = store.ensure_session_secret()
    private_key_path = Path(private_key_path or DEFAULT_PRIVATE_KEY).expanduser()
    app = FastAPI(
        title="Smart Downloader Private License Administration",
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )

    def username(request: Request) -> str | None:
        return _session_username(request.cookies.get("admin_session"), secret)

    def require_admin(request: Request) -> str:
        value = username(request)
        if value is None:
            raise ResponseRedirectLogin()
        return value

    class ResponseRedirectLogin(Exception):
        pass

    @app.exception_handler(ResponseRedirectLogin)
    async def redirect_login(_request: Request, _error: Exception):
        return RedirectResponse("/admin/login", status_code=303)

    @app.get("/", include_in_schema=False)
    async def root():
        return RedirectResponse("/admin", status_code=303)

    @app.get("/admin/login", response_class=HTMLResponse)
    async def login_get(request: Request):
        if username(request):
            return RedirectResponse("/admin", status_code=303)
        return _login_page()

    @app.post("/admin/login")
    async def login_post(request: Request, username_value: str = Form(alias="username"), password: str = Form(...)):
        if not store.authenticate(username_value, password):
            return _login_page("Invalid username or password.")
        cookie = _signed_session(username_value.strip(), secret)
        response = RedirectResponse("/admin", status_code=303)
        response.set_cookie(
            "admin_session",
            cookie,
            httponly=True,
            samesite="strict",
            secure=os.environ.get("SMART_DOWNLOADER_ADMIN_SECURE_COOKIE") == "1",
        )
        return response

    @app.post("/admin/logout")
    async def logout_post(request: Request):
        response = RedirectResponse("/admin/login", status_code=303)
        response.delete_cookie("admin_session")
        return response

    @app.get("/admin/settings", response_class=HTMLResponse)
    async def settings_page(request: Request):
        actor = username(request)
        if actor is None:
            return RedirectResponse("/admin/login", status_code=303)
        body = (
            _nav(actor)
            + '<div class="wrap"><div class="card"><h2>Administrator settings</h2>'
            '<form method="post" action="/admin/settings/password">'
            f'<input type="hidden" name="csrf" value="{_csrf_token(actor, secret)}">'
            '<label>Current password<input name="current_password" type="password" autocomplete="current-password" required></label>'
            '<label style="display:block;margin-top:10px">New password (12+ characters)'
            '<input name="new_password" type="password" autocomplete="new-password" minlength="12" required></label>'
            '<label style="display:block;margin-top:10px">Confirm new password'
            '<input name="confirm_password" type="password" autocomplete="new-password" minlength="12" required></label>'
            '<div style="margin-top:12px"><button type="submit">Change password</button></div>'
            '</form></div>'
            '<div class="card"><h2>Database</h2>'
            f'<p><strong>Location:</strong> <span class="code">{_esc(store.database_path)}</span></p>'
            '<p class="muted">Customers, licenses, activation records, and audit events are stored in this SQLite database.</p>'
            '</div></div>'
        )
        return _page("Administrator settings", body)

    @app.post("/admin/settings/password")
    async def change_password(
        request: Request,
        current_password: str = Form(...),
        new_password: str = Form(...),
        confirm_password: str = Form(...),
        csrf: str = Form(...),
    ):
        actor = username(request)
        if actor is None:
            return RedirectResponse("/admin/login", status_code=303)
        if not hmac.compare_digest(csrf, _csrf_token(actor, secret)):
            return _page(
                "CSRF rejected",
                _nav(actor) + '<div class="wrap"><div class="card bad">The form session expired.</div></div>',
                status=400,
            )
        if not store.authenticate(actor, current_password):
            return _page(
                "Password change failed",
                _nav(actor) + '<div class="wrap"><div class="card bad">The current password is incorrect.</div></div>',
                status=400,
            )
        if new_password != confirm_password:
            return _page(
                "Password change failed",
                _nav(actor) + '<div class="wrap"><div class="card bad">The new passwords do not match.</div></div>',
                status=400,
            )
        try:
            store.reset_admin_password(actor, new_password)
            store.add_audit(actor, "admin_password_changed", actor, "")
        except ValueError as error:
            return _page(
                "Password change failed",
                _nav(actor) + f'<div class="wrap"><div class="card bad">{_esc(error)}</div></div>',
                status=400,
            )
        response = RedirectResponse("/admin/settings", status_code=303)
        response.delete_cookie("admin_session")
        return response

    @app.get("/admin", response_class=HTMLResponse)
    async def overview(request: Request):
        try:
            actor = require_admin(request)
        except ResponseRedirectLogin:
            return RedirectResponse("/admin/login", status_code=303)
        customer_rows = store.customers()
        license_rows = store.licenses()
        active = sum(
            1
            for item in license_rows
            if _license_status(item) in {"active", "starts on activation"}
        )
        revoked = sum(1 for item in license_rows if item["status"] == "revoked")
        analytics = store.analytics(expiring_days=30)
        revenue_cards = "".join(
            f'<div class="card"><div class="muted">{_esc(tier)} revenue</div>'
            f'<h2>${amount:.2f}</h2></div>'
            for tier, amount in analytics["revenue_by_tier"].items()
        )
        body = _nav(actor) + (
            '<div class="wrap">'
            '<div class="grid">'
            f'<div class="card"><div class="muted">Customers</div><h2>{len(customer_rows)}</h2></div>'
            f'<div class="card"><div class="muted">Active licenses</div><h2>{active}</h2></div>'
            f'<div class="card"><div class="muted">Expiring in 30 days</div><h2>{analytics["expiring"]}</h2></div>'
            f'<div class="card"><div class="muted">Revoked</div><h2>{revoked}</h2></div>'
            f'{revenue_cards}'
            '</div>'
            '<div class="card"><h2>Add customer</h2>'
            '<form method="post" action="/admin/customers">'
            f'<input type="hidden" name="csrf" value="{_csrf_token(actor, secret)}">'
            '<div class="grid">'
            '<label>Name<input name="name" required maxlength="200"></label>'
            '<label>Email<input name="email" type="email" maxlength="300"></label>'
            '</div><label style="display:block;margin-top:10px">Notes<textarea name="notes" maxlength="4000"></textarea></label>'
            '<div style="margin-top:12px"><button type="submit">Add customer</button></div>'
            '</form></div>'
            '<div class="card"><h2>Recent customers</h2>'
            '<table><thead><tr><th>Name</th><th>Email</th><th>Licenses</th><th>Active</th></tr></thead><tbody>'
        )
        for item in customer_rows[:20]:
            body += (
                '<tr>'
                f'<td>{_esc(item["name"])}</td><td>{_esc(item["email"])}</td>'
                f'<td>{item["license_count"]}</td><td>{item["active_count"] or 0}</td>'
                '</tr>'
            )
        body += "</tbody></table></div></div>"
        return _page("License administration", body)

    @app.post("/admin/customers")
    async def create_customer(
        request: Request,
        name: str = Form(...),
        email: str = Form(default=""),
        notes: str = Form(default=""),
        csrf: str = Form(...),
    ):
        actor = username(request)
        if actor is None:
            return RedirectResponse("/admin/login", status_code=303)
        if not hmac.compare_digest(csrf, _csrf_token(actor, secret)):
            return _page("CSRF rejected", _nav(actor) + '<div class="wrap"><div class="card bad">The form session expired. Reload and try again.</div></div>', status=400)
        try:
            customer_id = store.create_customer(name, email, notes)
            store.add_audit(actor, "customer_created", str(customer_id), name)
        except ValueError as error:
            return _page("Customer error", _nav(actor) + f'<div class="wrap"><div class="card bad">{_esc(error)}</div></div>', status=400)
        return RedirectResponse("/admin/licenses", status_code=303)

    @app.get("/admin/licenses", response_class=HTMLResponse)
    async def licenses_page(request: Request, issued: str = ""):
        actor = username(request)
        if actor is None:
            return RedirectResponse("/admin/login", status_code=303)
        customers = store.customers()
        licenses = store.licenses()
        body = _nav(actor) + '<div class="wrap">'
        if issued:
            body += f'<div class="card ok">License {issued} created.</div>'
        body += (
            '<div class="card"><h2>Issue license</h2>'
            '<form method="post" action="/admin/licenses/issue">'
            f'<input type="hidden" name="csrf" value="{_csrf_token(actor, secret)}">'
            '<div class="grid">'
            '<label>Customer<select name="customer_id" required>'
        )
        if not customers:
            body += '<option value="">Add a customer first</option>'
        for customer in customers:
            body += f'<option value="{customer["id"]}">{_esc(customer["name"])}</option>'
        body += (
            '</select></label>'
            '<label>Device ID<input name="device_id" required minlength="32" maxlength="32" pattern="[0-9A-Fa-f]{32}" title="32-character device ID"></label>'
            '<label>Custom duration'
            '<div class="grid"><input name="duration_amount" type="number" min="1" max="36500" value="30" required>'
            '<select name="duration_unit" required>'
            '<option value="minutes">Minutes</option>'
            '<option value="hours">Hours</option>'
            '<option value="days" selected>Days</option>'
            '<option value="months">Months (30-day units)</option>'
            '<option value="years">Years (365-day units)</option>'
            '</select></div></label>'
            '<label>Tier<select name="tier">'
            '<option value="monthly">Monthly</option>'
            '<option value="3-month">3-month</option>'
            '<option value="6-month">6-month</option>'
            '<option value="yearly">Yearly</option>'
            '<option value="custom" selected>Custom</option>'
            '</select></label>'
            '<label>Revenue amount<input name="price" type="number" min="0" step="0.01" value="0"></label>'
            '</div><label style="display:block;margin-top:10px">Features</label>'
            '<select name="features" multiple size="5">'
            '<option value="*" selected>All premium features (*)</option>'
        )
        for feature in KNOWN_FEATURES:
            body += f'<option value="{_esc(feature)}">{_esc(feature)}</option>'
        body += (
            '</select>'
            '<div style="margin-top:12px"><button type="submit" '
            'disabled=' + ('true' if not customers else 'false') +
            '>Issue signed license</button></div>'
            '</form></div>'
            '<div class="card"><h2>Licenses</h2>'
            '<table><thead><tr><th>ID</th><th>Customer</th><th>Device</th><th>Expiry</th>'
            '<th>Status</th><th>Activations</th><th>Actions</th></tr></thead><tbody>'
        )
        for item in licenses:
            status_name = _license_status(item)
            actions = (
                f'<a class="button" href="/admin/licenses/{item["id"]}">View</a>'
                f'<form style="display:inline" method="post" action="/admin/licenses/{item["id"]}/renew">'
                f'<input type="hidden" name="csrf" value="{_csrf_token(actor, secret)}">'
                '<input type="hidden" name="duration_amount" value="30">'
                '<input type="hidden" name="duration_unit" value="days">'
                '<button type="submit" onclick="const a=prompt(\'Renew amount\', \'30\'); const u=prompt(\'Unit: minutes, hours, days, months, or years\', \'days\'); if(!a||!u)return false; this.form.elements.duration_amount.value=a; this.form.elements.duration_unit.value=u.toLowerCase()">Renew</button>'
                '</form>'
            )
            if status_name == "active":
                actions += (
                    f'<form style="display:inline" method="post" action="/admin/licenses/{item["id"]}/revoke">'
                    f'<input type="hidden" name="csrf" value="{_csrf_token(actor, secret)}">'
                    '<button class="danger" type="submit">Revoke</button></form>'
                )
            body += (
                '<tr>'
                f'<td>{item["id"]}</td><td>{_esc(item["customer_name"])}</td>'
                f'<td class="code">{_esc(item["device_id"])}</td><td>{_esc(item["expires"])}</td>'
                f'<td>{_esc(status_name)}</td><td>{item["activation_count"]}</td>'
                f'<td>{actions}</td></tr>'
            )
        body += "</tbody></table></div></div>"
        return _page("Licenses", body)

    @app.post("/admin/licenses/issue")
    async def issue_license_route(
        request: Request,
        customer_id: int = Form(...),
        device_id: str = Form(...),
        duration_amount: int = Form(...),
        duration_unit: str = Form(...),
        features: list[str] = Form(default=["*"]),
        tier: str = Form(default="custom"),
        price: float = Form(default=0),
        csrf: str = Form(...),
    ):
        actor = username(request)
        if actor is None:
            return RedirectResponse("/admin/login", status_code=303)
        if not hmac.compare_digest(csrf, _csrf_token(actor, secret)):
            return _page("CSRF rejected", _nav(actor) + '<div class="wrap"><div class="card bad">The form session expired.</div></div>', status=400)
        device_id = device_id.strip().casefold()
        if not private_key_path.is_file():
            return _page("Issuer key missing", _nav(actor) + '<div class="wrap"><div class="card bad">Configure SMART_DOWNLOADER_LICENSE_PRIVATE_KEY to a private Ed25519 PEM file.</div></div>', status=500)
        try:
            duration_seconds = _duration_seconds(duration_amount, duration_unit)
            code = issue_subscription(
                private_key_path.read_bytes(),
                target_device=device_id,
                duration_seconds=duration_seconds,
                features=features or ["*"],
                customer=str((store.customer(customer_id) or {}).get("name", "")),
            )
            license_id = store.create_license(
                customer_id=customer_id,
                device_id=device_id,
                code=code,
                expires="On activation",
                features=features or ["*"],
                issued_by=actor,
                duration_seconds=duration_seconds,
                duration_days=duration_seconds // 86400,
                tier=tier,
                price=price,
            )
            store.add_audit(
                actor,
                "license_issued",
                str(license_id),
                f"device={device_id}; starts_on_activation={duration_amount}_{duration_unit}",
            )
        except (OSError, ValueError) as error:
            return _page("License error", _nav(actor) + f'<div class="wrap"><div class="card bad">{_esc(error)}</div></div>', status=400)
        return RedirectResponse(f"/admin/licenses/{license_id}", status_code=303)

    @app.get("/admin/licenses/{license_id}", response_class=HTMLResponse)
    async def license_detail(request: Request, license_id: int):
        actor = username(request)
        if actor is None:
            return RedirectResponse("/admin/login", status_code=303)
        item = store.license(license_id)
        if item is None:
            return _page("License not found", _nav(actor) + '<div class="wrap"><div class="card bad">License not found.</div></div>', status=404)
        try:
            feature_items = __import__("json").loads(str(item["features"]))
        except (TypeError, ValueError):
            feature_items = []
        body = (
            _nav(actor)
            + '<div class="wrap"><div class="card">'
            f'<h2>License {item["id"]} — {_esc(item["customer_name"])}</h2>'
            f'<p><strong>Device:</strong> <span class="code">{_esc(item["device_id"])}</span></p>'
            f'<p><strong>Expiry:</strong> {_esc(item["expires"])}</p>'
            f'<p><strong>Duration:</strong> {_esc(item.get("duration_seconds") or item.get("duration_days") or "Fixed expiry")}</p>'
            f'<p><strong>Status:</strong> {_esc(item["status"])}</p>'
            f'<p><strong>Features:</strong> {_esc(", ".join(feature_items) or "*")}</p>'
            f'<p><strong>Activations:</strong> {item["activation_count"]}</p>'
            f'<p><strong>First activation:</strong> {_esc(item["first_activated_at"] or "Never")}</p>'
            f'<p><strong>Last activation:</strong> {_esc(item["last_activated_at"] or "Never")}</p>'
            f'<p><strong>Signed code:</strong></p><textarea readonly class="code" rows="8">{_esc(item["code"])}</textarea>'
            '<h3>Transfer / recovery</h3>'
            '<form method="post" action="/admin/licenses/' + str(item["id"]) + '/transfer">'
            f'<input type="hidden" name="csrf" value="{_csrf_token(actor, secret)}">'
            '<label>New device ID</label><input name="new_device_id" pattern="[0-9A-Fa-f]{32}" maxlength="32" required>'
            '<label style="display:block;margin-top:8px">Existing duration unit</label>'
            '<input name="duration_amount" type="number" min="1" value="30">'
            '<select name="duration_unit"><option value="days">Days</option><option value="months">Months</option><option value="years">Years</option></select>'
            '<div style="margin-top:12px"><button type="submit">Issue replacement and revoke old device</button></div>'
            '</form>'
            '</div></div>'
        )
        return _page("License detail", body)

    @app.post("/admin/licenses/{license_id}/renew")
    async def renew_license_route(
        request: Request,
        license_id: int,
        duration_amount: int = Form(...),
        duration_unit: str = Form(...),
        csrf: str = Form(...),
    ):
        actor = username(request)
        if actor is None:
            return RedirectResponse("/admin/login", status_code=303)
        if not hmac.compare_digest(csrf, _csrf_token(actor, secret)):
            return _page("CSRF rejected", _nav(actor) + '<div class="wrap"><div class="card bad">The form session expired.</div></div>', status=400)
        item = store.license(license_id)
        if item is None:
            return _page("License not found", _nav(actor) + '<div class="wrap"><div class="card bad">License not found.</div></div>', status=404)
        try:
            duration_seconds = _duration_seconds(duration_amount, duration_unit)
            features = __import__("json").loads(str(item["features"]))
            code = issue_subscription(
                private_key_path.read_bytes(),
                target_device=str(item["device_id"]),
                duration_seconds=duration_seconds,
                features=features,
                customer=str(item["customer_name"]),
            )
            new_id = store.renew_license(
                license_id,
                code=code,
                expires="On activation",
                features=features,
                issued_by=actor,
                duration_seconds=duration_seconds,
                duration_days=duration_seconds // 86400,
            )
            store.add_audit(
                actor,
                "license_renewed",
                str(new_id),
                f"supersedes={license_id}; starts_on_activation={duration_amount}_{duration_unit}",
            )
        except (OSError, ValueError) as error:
            return _page("Renewal error", _nav(actor) + f'<div class="wrap"><div class="card bad">{_esc(error)}</div></div>', status=400)
        return RedirectResponse(f"/admin/licenses/{new_id}", status_code=303)

    @app.post("/admin/licenses/{license_id}/transfer")
    async def transfer_license_route(
        request: Request,
        license_id: int,
        new_device_id: str = Form(...),
        duration_amount: int = Form(...),
        duration_unit: str = Form(...),
        csrf: str = Form(...),
    ):
        actor = username(request)
        if actor is None:
            return RedirectResponse("/admin/login", status_code=303)
        if not hmac.compare_digest(csrf, _csrf_token(actor, secret)):
            return _page("CSRF rejected", _nav(actor) + '<div class="wrap"><div class="card bad">The form session expired.</div></div>', status=400)
        item = store.license(license_id)
        if item is None:
            return _page("License not found", _nav(actor) + '<div class="wrap"><div class="card bad">License not found.</div></div>', status=404)
        try:
            duration_seconds = _duration_seconds(duration_amount, duration_unit)
            features = __import__("json").loads(str(item["features"]))
            code = issue_subscription(
                private_key_path.read_bytes(),
                target_device=new_device_id,
                duration_seconds=duration_seconds,
                features=features,
                customer=str(item["customer_name"]),
            )
            new_id = store.transfer_license(
                license_id,
                new_device_id=new_device_id,
                code=code,
                expires="On activation",
                features=features,
                issued_by=actor,
                duration_seconds=duration_seconds,
                tier=str(item.get("tier") or "standard"),
                price=float(item.get("price") or 0),
            )
        except (OSError, ValueError, __import__("json").JSONDecodeError) as error:
            return _page("Transfer error", _nav(actor) + f'<div class="wrap"><div class="card bad">{_esc(error)}</div></div>', status=400)
        return RedirectResponse(f"/admin/licenses/{new_id}", status_code=303)

    @app.post("/admin/licenses/{license_id}/revoke")
    async def revoke_license_route(request: Request, license_id: int, csrf: str = Form(...)):
        actor = username(request)
        if actor is None:
            return RedirectResponse("/admin/login", status_code=303)
        if not hmac.compare_digest(csrf, _csrf_token(actor, secret)):
            return _page("CSRF rejected", _nav(actor) + '<div class="wrap"><div class="card bad">The form session expired.</div></div>', status=400)
        try:
            store.revoke_license(license_id)
            store.add_audit(actor, "license_revoked", str(license_id), "")
        except ValueError as error:
            return _page("Revoke error", _nav(actor) + f'<div class="wrap"><div class="card bad">{_esc(error)}</div></div>', status=400)
        return RedirectResponse("/admin/licenses", status_code=303)

    @app.get("/admin/audit", response_class=HTMLResponse)
    async def audit_page(request: Request):
        actor = username(request)
        if actor is None:
            return RedirectResponse("/admin/login", status_code=303)
        body = _nav(actor) + '<div class="wrap"><div class="card"><h2>Audit log</h2><table><thead><tr><th>Time</th><th>Actor</th><th>Action</th><th>Target</th><th>Details</th></tr></thead><tbody>'
        for item in store.audit():
            body += (
                '<tr>'
                f'<td>{_esc(item["at"])}</td><td>{_esc(item["actor"])}</td>'
                f'<td>{_esc(item["action"])}</td><td>{_esc(item["target"])}</td>'
                f'<td>{_esc(item["details"])}</td></tr>'
            )
        body += "</tbody></table></div></div>"
        return _page("Audit log", body)

    @app.post("/api/v1/activations")
    async def record_activation(request: Request, activation: ActivationRequest):
        if not activation_token:
            return Response(
                content='{"detail":"Activation reporting is not enabled."}',
                status_code=503,
                media_type="application/json",
            )
        supplied = request.headers.get("x-admin-token", "")
        if not hmac.compare_digest(supplied, activation_token):
            return Response(
                content='{"detail":"Invalid activation reporting token."}',
                status_code=401,
                media_type="application/json",
            )
        status_result = verify_license(
            activation.code,
            target_device=activation.device_id,
        )
        if not status_result.valid:
            return Response(
                content='{"detail":"' + html.escape(status_result.message, quote=True) + '"}',
                status_code=400,
                media_type="application/json",
            )
        accepted = store.record_activation(
            activation.code,
            activation.device_id,
            status_result.customer,
        )
        if not accepted:
            return Response(
                content='{"detail":"License is unknown or inactive."}',
                status_code=409,
                media_type="application/json",
            )
        return Response(content='{"ok":true}', status_code=200, media_type="application/json")

    return app
