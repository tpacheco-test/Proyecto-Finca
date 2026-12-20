"""Ayres de Mis Viejos: sitio público, cuentas de clientes y administración de reservas.

Ejecutar localmente:  python server.py
Probar el correo:     python server.py --probar-correo
"""
import base64
import hashlib
import hmac
import os
import re
import secrets
import sys
import threading
import time
import webbrowser
from datetime import date, datetime, timedelta, timezone
from decimal import ROUND_HALF_UP, Decimal

import bcrypt
from flask import Flask, abort, jsonify, make_response, request, send_from_directory, session
from sqlalchemy import delete, func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from werkzeug.exceptions import HTTPException
from werkzeug.middleware.proxy_fix import ProxyFix

import config as C
import mailer
from config import BASE, PROD, log, utcnow
from models import AppSetting, Booking, EmailToken, Event, Night, Notification, Price, User, engine, migrate

migrate()


# ------------------------------------------------------------ contraseñas
def _prehash(password):
    # SHA-256 + base64 antes de bcrypt: admite contraseñas de cualquier largo sin truncarlas.
    return base64.b64encode(hashlib.sha256(password.encode("utf-8")).digest())


def hash_password(password):
    return bcrypt.hashpw(_prehash(password), bcrypt.gensalt(12)).decode()


def check_password(password, hashed):
    try:
        return bcrypt.checkpw(_prehash(password), hashed.encode())
    except (ValueError, TypeError):
        return False


ADMIN_HASH = hash_password(C.ADMIN_PASSWORD)
DUMMY_HASH = hash_password(secrets.token_urlsafe(16))  # iguala tiempos cuando el correo no existe

# ------------------------------------------------------------ aplicación
class App(Flask):
    def get_send_file_max_age(self, filename):
        # Las fotos se guardan 7 días en caché; HTML, CSS y JS se revalidan siempre (ETag),
        # así una actualización del sitio llega a todos los visitantes de inmediato.
        if filename and filename.lower().endswith((".webp", ".jpg", ".jpeg", ".png", ".svg")):
            return 7 * 86400
        return 0


app = App(__name__, static_folder=str(BASE / "static"), static_url_path="/static")
if PROD:
    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1)
app.config.update(
    SECRET_KEY=C.SECRET_KEY, SESSION_COOKIE_SECURE=PROD, SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_NAME="__Host-ayres" if PROD else "ayres", PERMANENT_SESSION_LIFETIME=C.CLIENT_SESSION_TTL,
    MAX_CONTENT_LENGTH=20000)

_hits, _hits_lock = {}, threading.Lock()


def client_ip():
    return (request.remote_addr or "?")[:45]


def limit(key, n, secs, ident=None):
    """Límite de frecuencia en memoria (por IP o por identificador)."""
    k, now = (key, ident or client_ip()), time.time()
    with _hits_lock:
        recent = [t for t in _hits.get(k, ()) if now - t < secs]
        if len(recent) >= n:
            abort(429, "Demasiados intentos. Probá de nuevo en unos minutos.")
        recent.append(now)
        _hits[k] = recent
        if len(_hits) > 20000:
            for key_ in [x for x, v in _hits.items() if now - v[-1] > 86400]:
                del _hits[key_]


def recent_hits(key, secs, ident):
    now = time.time()
    with _hits_lock:
        return sum(1 for t in _hits.get((key, ident), ()) if now - t < secs)


def record_hit(key, ident, keep=86400):
    now = time.time()
    with _hits_lock:
        _hits[(key, ident)] = [t for t in _hits.get((key, ident), ()) if now - t < keep] + [now]


def fail(status, message, code=None):
    abort(make_response(jsonify(error=message, code=code), status))


def body():
    d = request.get_json(silent=True)
    return d if isinstance(d, dict) else {}


def audit(s, action, detail="", actor=None):
    s.add(Event(at=utcnow(), actor=(actor or actor_label())[:40], action=action, ip=client_ip(), detail=str(detail)[:300]))


def audit_now(action, detail="", actor=None):
    with Session(engine) as s:
        audit(s, action, detail, actor)
        s.commit()


def actor_label():
    role = session.get("role")
    return "admin" if role == "admin" else f"cliente:{session.get('uid')}" if role == "cliente" else "visitante"


# ------------------------------------------------------------ fechas y reglas
def now_ar():
    return datetime.now(C.TZ)


def today():
    return now_ar().date()


def checkin_at(d):
    return datetime.combine(d, C.CHECKIN, tzinfo=C.TZ)


def notice_ok(d, now=None):
    """True si el ingreso (día d a las 13:00, hora argentina) está al menos 24 h en el futuro."""
    now = now or now_ar()
    return checkin_at(d).astimezone(timezone.utc) - now.astimezone(timezone.utc) >= C.MIN_NOTICE


def min_start(now=None):
    now = now or now_ar()
    d = (now + C.MIN_NOTICE).date()
    return d if notice_ok(d, now) else d + timedelta(days=1)


# ------------------------------------------------------------ sesiones y roles
def get_setting(key, default="0"):
    with Session(engine) as s:
        v = s.get(AppSetting, key)
        return v.value if v else default


def set_setting(key, value):
    with Session(engine) as s:
        row_ = s.get(AppSetting, key)
        if row_:
            row_.value = value
        else:
            s.add(AppSetting(key=key, value=value))
        s.commit()


def is_admin():
    if session.get("role") != "admin":
        return False
    if time.time() - session.get("iat", 0) > C.ADMIN_SESSION_TTL.total_seconds():
        return False
    return hmac.compare_digest(str(session.get("ae", "")), get_setting("admin_epoch"))


def current_user(s):
    """Cliente con sesión válida y correo verificado, o None."""
    if session.get("role") != "cliente" or not isinstance(session.get("uid"), int):
        return None
    u = s.get(User, session["uid"])
    if not u or u.session_version != session.get("sv") or not u.verified_at:
        return None
    return u


def login_client(u):
    session.clear()
    session.permanent = True
    session.update(role="cliente", uid=u.id, sv=u.session_version, iat=int(time.time()), csrf=secrets.token_urlsafe(32))


def user_json(u):
    return dict(first_name=u.first_name, last_name=u.last_name, email=u.email, phone=u.phone, verified=bool(u.verified_at))


@app.before_request
def guard():
    if request.method in ("POST", "PUT", "PATCH", "DELETE"):
        t = session.get("csrf", "")
        if not t or not hmac.compare_digest(t.encode(), request.headers.get("X-CSRF", "").encode()):
            fail(403, "La sesión venció. Recargá la página.", "csrf")
    if request.path.startswith("/api/admin") and not is_admin():
        if session.get("role") == "cliente":
            abort(403, "No tenés permiso para acceder a esta sección.")
        abort(401, "Iniciá sesión.")


CSP = ("default-src 'self'; script-src 'self'; style-src 'self' https://fonts.googleapis.com; "
       "font-src 'self' https://fonts.gstatic.com; img-src 'self' data:; connect-src 'self'; object-src 'none'; "
       "base-uri 'none'; form-action 'self'; frame-ancestors 'none'")


@app.after_request
def headers(r):
    r.headers["Content-Security-Policy"] = CSP
    r.headers["X-Content-Type-Options"] = "nosniff"
    r.headers["X-Frame-Options"] = "DENY"
    r.headers["Referrer-Policy"] = "same-origin"
    r.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=(), payment=()"
    r.headers["Cross-Origin-Opener-Policy"] = "same-origin"
    if PROD:
        r.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
    if request.path.startswith("/api"):
        r.headers["Cache-Control"] = "no-store"
    elif r.mimetype == "text/html":
        r.headers["Cache-Control"] = "no-cache"
    return r


ERRORS_ES = {400: "Solicitud inválida.", 401: "Iniciá sesión.", 403: "No tenés permiso.", 404: "No encontrado.",
             405: "Método no permitido.", 413: "La solicitud es demasiado grande.", 429: "Demasiados intentos."}


@app.errorhandler(HTTPException)
def error(e):
    if e.response is not None:
        return e.response
    msg = e.description if e.description != type(e).description else ERRORS_ES.get(e.code, "No se pudo completar la operación.")
    if not request.path.startswith("/api") and e.code == 404:
        return send_from_directory(BASE, "404.html"), 404
    return jsonify(error=msg), e.code


@app.errorhandler(Exception)
def crash(e):
    if isinstance(e, HTTPException):
        return error(e)
    log.exception("Error inesperado en %s %r", request.method, request.path[:200])
    return jsonify(error="Ocurrió un error inesperado. Probá de nuevo en unos minutos."), 500


# ------------------------------------------------------------ validaciones
EMAIL_RE = re.compile(r"^[a-z0-9.!#$%&'*+/=?^_`{|}~-]+@[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+$")
NAME_RE = re.compile(r"^[^\W\d_]+(?:[ '’.-]{1,2}[^\W\d_]+)*\.?$")
PHONE_RE = re.compile(r"^[0-9 +()\-.]{6,30}$")
COMMON_PASSWORDS = {"12345678", "123456789", "1234567890", "12341234", "87654321", "11111111", "00000000",
                    "password", "password1", "password123", "contraseña", "contrasena", "contraseña1", "qwerty123",
                    "qwertyui", "abcd1234", "asdf1234", "iloveyou", "admin123", "ayres123", "abc12345", "a1234567"}


def clean_email(v):
    e = str(v or "").strip().lower()
    if not (6 <= len(e) <= 254) or not EMAIL_RE.match(e):
        return None
    local, _, domain = e.partition("@")
    if len(local) > 64 or ".." in e or local.startswith(".") or local.endswith(".") or not re.fullmatch(r"[a-z]{2,24}", domain.rsplit(".", 1)[1]):
        return None
    return e


def clean_name(v, label):
    n = " ".join(str(v or "").split())
    if not (2 <= len(n) <= 60) or not NAME_RE.match(n):
        abort(400, f"Escribí {label} válido (solo letras).")
    return n


def check_new_password(p, p2, email=""):
    if not isinstance(p, str) or not isinstance(p2, str) or not p:
        abort(400, "Escribí una contraseña.")
    if len(p) < 8:
        abort(400, "La contraseña debe tener al menos 8 caracteres.")
    if len(p) > 128:
        abort(400, "La contraseña puede tener hasta 128 caracteres.")
    if not re.search(r"[^\W\d_]", p) or not re.search(r"\d", p):
        abort(400, "La contraseña debe combinar letras y números.")
    local = email.partition("@")[0]
    if p.lower() in COMMON_PASSWORDS or (len(local) >= 4 and local in p.lower()):
        abort(400, "Esa contraseña es muy fácil de adivinar. Elegí otra.")
    if p != p2:
        abort(400, "Las contraseñas no coinciden.")


# ------------------------------------------------------------ tokens de correo
def token_hash(raw):
    return hashlib.sha256(raw.encode()).hexdigest()


def issue_token(s, u, purpose):
    """Crea un token nuevo e invalida los anteriores sin usar del mismo tipo."""
    s.execute(delete(EmailToken).where(EmailToken.user_id == u.id, EmailToken.purpose == purpose, EmailToken.used.is_(None)))
    raw = secrets.token_urlsafe(32)
    ttl = C.VERIFY_TOKEN_TTL if purpose == "verify" else C.RESET_TOKEN_TTL
    s.add(EmailToken(user_id=u.id, purpose=purpose, token_hash=token_hash(raw), created=utcnow(), expires=utcnow() + ttl))
    return raw


def find_token(s, raw, purpose):
    if not isinstance(raw, str) or not (20 <= len(raw) <= 100):
        fail(400, "El enlace no es válido. Revisá que esté completo.", "invalid")
    t = s.scalar(select(EmailToken).where(EmailToken.token_hash == token_hash(raw), EmailToken.purpose == purpose))
    if not t:
        fail(400, "El enlace no es válido o fue reemplazado por uno más reciente. Pedí un nuevo correo.", "invalid")
    if t.used:
        fail(410, "Este enlace ya fue utilizado. Si ya activaste tu cuenta, ingresá con tu correo y contraseña.", "used")
    if t.expires < utcnow():
        fail(410, "El enlace venció. Pedí un nuevo correo para continuar.", "expired")
    return t


def consume(s, t):
    if s.execute(update(EmailToken).where(EmailToken.id == t.id, EmailToken.used.is_(None)).values(used=utcnow())).rowcount != 1:
        fail(410, "Este enlace ya fue utilizado.", "used")


def link(path):
    return f"{C.SITE_URL}{path}"


def send_verification(s, u, raw):
    subject, text, html_ = mailer.verification_mail(u, link(f"/verificar#t={raw}"))
    return mailer.send_now(s, "verificacion", u.email, subject, text, html_, u.id)


# ------------------------------------------------------------ reservas
def quote(s, d, old=None):
    try:
        a, b, p = date.fromisoformat(d["start"]), date.fromisoformat(d["end"]), int(d["people"])
    except (KeyError, ValueError, TypeError):
        abort(400, "Completá ingreso, salida y personas.")
    n = (b - a).days
    if n < 1:
        abort(400, "La salida debe ser posterior al ingreso (mínimo 1 noche).")
    if n > 90 or a.year < 2020 or b.year > 2100:
        abort(400, "Revisá las fechas (máximo 90 noches).")
    if not 1 <= p <= C.MAX_PEOPLE:
        abort(400, "De 1 a 9 personas.")
    keep = old and old.kind == "reserva" and old.people == p
    rate = old.price if keep else s.get(Price, p).amount
    total = rate * n
    dep = (total * Decimal(C.DEPOSIT_RATE)).quantize(Decimal("0.01"), ROUND_HALF_UP)
    return dict(start=a, end=b, people=p, nights=n, price=rate, total=total, deposit=dep, balance=total - dep)


def out(o):
    return {k: float(v) if isinstance(v, Decimal) else v.isoformat() if isinstance(v, date) else v for k, v in o.items()}


def row(b):
    d = out({c.name: getattr(b, c.name) for c in Booking.__table__.columns})
    return d | {"nights": (b.end - b.start).days}


def client_row(b):
    return out(dict(ref=b.id, start=b.start, end=b.end, nights=(b.end - b.start).days, people=b.people, status=b.status,
                    price=b.price, total=b.total, deposit=b.deposit, balance=b.balance, created=b.created))


SNAP = ("kind", "status", "name", "phone", "start", "end", "people", "total", "notes")


def snapshot(b):
    return {k: getattr(b, k) for k in SNAP}


def describe_changes(old, new):
    f = lambda d: d.strftime("%d/%m/%Y")
    labels = [("start", "ingreso", f), ("end", "salida", f), ("people", "personas", str), ("name", "nombre", str),
              ("phone", "teléfono", str), ("status", "estado", str)]
    return [f"{label}: {conv(old[k])} → {conv(new[k])}" for k, label, conv in labels if old[k] != new[k]]


def save(s, d, b=None, actor="admin", user=None):
    public = actor == "cliente"
    kind = "reserva" if public else d.get("kind", "reserva")
    status = "pendiente" if public else d.get("status", "confirmada")
    if kind not in ("reserva", "bloqueo") or status not in ("pendiente", "confirmada", "cancelada"):
        abort(400, "Tipo o estado inválido.")
    q = quote(s, d | ({"people": 1} if kind == "bloqueo" else {}), b)
    name, phone = " ".join(str(d.get("name", "")).split())[:100], str(d.get("phone", "")).strip()[:30]
    if kind == "reserva":
        if len(name) < 3:
            abort(400, "Escribí nombre y apellido.")
        if len(re.sub(r"\D", "", phone)) < 6 or (public and not PHONE_RE.match(phone)):
            abort(400, "Escribí un teléfono válido.")
    else:
        name, phone = "Bloqueo", ""
        q |= dict(people=0, price=0, total=0, deposit=0, balance=0)
    nights = q.pop("nights")

    # Anticipación mínima de 24 h al ingreso (13:00, hora argentina). Se controla al crear una
    # reserva, al cambiar su fecha de ingreso o al reactivar una cancelada. La excepción solo
    # existe para el administrador, debe pedirse de forma explícita y queda registrada.
    reactivating = b is not None and b.status == "cancelada" and status != "cancelada"
    new_dates = b is None or b.kind != "reserva" or b.start != q["start"] or reactivating
    override = False
    if kind == "reserva" and status != "cancelada" and new_dates and not notice_ok(q["start"]):
        if not public and d.get("override_notice") is True:
            override = True
        else:
            fail(400, C.NOTICE_MESSAGE, "notice")

    old = snapshot(b) if b else None
    if b:
        s.execute(delete(Night).where(Night.booking_id == b.id))
    else:
        b = Booking(created=utcnow(), revision=0, notice_override=False, user_id=user.id if user else None)
        s.add(b)
    for k, v in q.items():
        setattr(b, k, v)
    b.kind, b.status, b.name, b.phone = kind, status, name, phone
    b.notes = "" if public else str(d.get("notes", ""))[:500]
    if override:
        b.notice_override = True
    new = snapshot(b)
    if old != new:
        b.revision = (b.revision or 0) + 1

    event, changes = None, []
    if public:
        event = "nueva"
    elif old and old["kind"] == "reserva" and kind == "reserva" and old != new:
        changes = describe_changes(old, new)
        if old["status"] != status and status in ("confirmada", "cancelada"):
            event = status
        elif changes:
            event = "modificada"
    try:
        s.flush()
        if status != "cancelada":
            s.add_all(Night(day=b.start + timedelta(i), booking_id=b.id) for i in range(nights))
            s.flush()
        if event:
            email = s.get(User, b.user_id).email if b.user_id else ""
            subject, text, html_ = mailer.admin_booking_mail(event, b, email, changes)
            mailer.enqueue(s, event, subject, text, html_, f"reserva:{b.id}:r{b.revision}:{event}", b.id)
        if old != new:
            audit(s, "reserva_" + (event or ("creada" if old is None else "editada")),
                  f"#{b.id} {kind} {status} {b.start}→{b.end}" + (" excepción 24h" if override else ""))
        if public and user:
            user.phone = phone
        s.commit()
    except IntegrityError:
        s.rollback()
        abort(409, "Esas fechas ya no están disponibles. Elegí otras.")
    if event:
        mailer.wake()
    return b


# ------------------------------------------------------------ páginas
PAGES = {"/": "index.html", "/finca": "index.html", "/admin": "admin.html", "/ingresar": "cuenta.html",
         "/registro": "cuenta.html", "/verificar": "cuenta.html", "/recuperar": "cuenta.html",
         "/restablecer": "cuenta.html", "/mi-cuenta": "cuenta.html"}


def page(file):
    return send_from_directory(BASE, file)


for _path, _file in PAGES.items():
    app.add_url_rule(_path, "page" + _path.replace("/", "_").replace("-", "_"), page, defaults={"file": _file})


@app.get("/robots.txt")
def robots():
    return app.response_class("User-agent: *\nDisallow: /admin\nDisallow: /api/\nDisallow: /mi-cuenta\n", mimetype="text/plain")


# ------------------------------------------------------------ API pública
@app.get("/api/session")
def get_session():
    session.setdefault("csrf", secrets.token_urlsafe(32))
    with Session(engine) as s:
        u = current_user(s)
        user = user_json(u) if u else None
    if not u and session.get("role") == "cliente":  # sesión de cliente ya no válida
        csrf = session["csrf"]
        session.clear()
        session["csrf"] = csrf
    return jsonify(csrf=session["csrf"], admin=is_admin(), user=user, today=today().isoformat(),
                   min_start=min_start().isoformat(), now=now_ar().isoformat(timespec="minutes"),
                   checkin=C.CHECKIN.strftime("%H:%M"), checkout=C.CHECKOUT.strftime("%H:%M"),
                   whatsapp=C.WHATSAPP, notice=C.NOTICE_MESSAGE)


@app.get("/api/prices")
def public_prices():
    with Session(engine) as s:
        return jsonify({str(p.people): float(p.amount) for p in s.scalars(select(Price).order_by(Price.people))})


@app.get("/api/availability")
def availability():
    with Session(engine) as s:
        return jsonify([x.isoformat() for x in s.scalars(select(Night.day).where(Night.day >= today()))])


@app.post("/api/quote")
def get_quote():
    limit("quote", 120, 60)
    with Session(engine) as s:
        d, admin = body(), is_admin()
        old = s.get(Booking, d["id"]) if admin and isinstance(d.get("id"), int) else None
        q = quote(s, d, old)
        if not admin and not notice_ok(q["start"]):
            fail(400, C.NOTICE_MESSAGE, "notice")
        return jsonify(out(q))


@app.post("/api/request")
def public_request():
    d = body()
    with Session(engine) as s:
        u = current_user(s)
        if not u:
            fail(401, "Para realizar una reserva online, primero necesitas crear una cuenta gratuita y verificar tu "
                      "correo electrónico.", "auth")
        if d.get("accept") is not True:
            abort(400, "Tenés que aceptar las condiciones.")
        limit("request", 6, 3600, ident=f"u{u.id}")
        pending = s.scalar(select(func.count()).select_from(Booking).where(
            Booking.user_id == u.id, Booking.status == "pendiente", Booking.end >= today()))
        if pending >= C.MAX_PENDING_PER_CLIENT:
            abort(429, f"Ya tenés {pending} solicitudes pendientes de confirmación. Esperá la respuesta antes de enviar otra.")
        clean = {k: d.get(k) for k in ("start", "end", "people", "phone")} | {"name": d.get("name") or u.full_name}
        b = save(s, clean, actor="cliente", user=u)
        return jsonify(client_row(b)), 201


# ------------------------------------------------------------ cuentas de clientes
@app.post("/api/register")
def register():
    limit("register", 6, 3600)
    d = body()
    first = clean_name(d.get("first_name"), "un nombre")
    last = clean_name(d.get("last_name"), "un apellido")
    email = clean_email(d.get("email")) or abort(400, "Escribí un correo electrónico válido.")
    check_new_password(d.get("password"), d.get("password2"), email)
    limit("register-email", 3, 3600, ident=email)
    with Session(engine) as s:
        u = s.scalar(select(User).where(User.email == email))
        if u and u.verified_at:
            hash_password(d["password"])  # mismo costo que una alta nueva: no revela si la cuenta existe
            subject, text, html_ = mailer.existing_account_mail(u, link("/ingresar"), link("/recuperar"))
            audit(s, "registro_duplicado", mailer.mask(email))
            sent = mailer.send_now(s, "cuenta_existente", email, subject, text, html_, u.id)
        else:
            if u:  # pendiente de verificación: vale la registración más reciente
                u.first_name, u.last_name, u.password_hash = first, last, hash_password(d["password"])
                u.session_version += 1
            else:
                u = User(email=email, first_name=first, last_name=last, phone="", password_hash=hash_password(d["password"]),
                         role="cliente", created=utcnow(), session_version=1, failed_logins=0)
                s.add(u)
            try:
                s.flush()
            except IntegrityError:
                s.rollback()
                abort(409, "No se pudo completar el registro. Intentá de nuevo.")
            raw = issue_token(s, u, "verify")
            audit(s, "registro", mailer.mask(email))
            s.commit()
            sent = send_verification(s, u, raw)
    if not sent:
        return jsonify(ok=True, sent=False, email=email, message=(
            f"No pudimos enviar el correo a {email} en este momento. Probá reenviarlo en unos minutos.")), 202
    return jsonify(ok=True, sent=True, email=email,
                   message=f"Te enviamos un correo a {email}. Abrí el enlace para activar tu cuenta."), 201


@app.post("/api/verify/check")
def verify_check():
    limit("verify", 30, 900)
    with Session(engine) as s:
        t = find_token(s, body().get("token"), "verify")
        u = s.get(User, t.user_id)
        return jsonify(ok=True, email=u.email, first_name=u.first_name)


@app.post("/api/verify")
def verify():
    limit("verify", 30, 900)
    d = body()
    with Session(engine) as s:
        t = find_token(s, d.get("token"), "verify")
        u = s.get(User, t.user_id)
        limit("login-account", LOCK_AFTER, 900, ident=u.email)
        if not check_password(str(d.get("password", ""))[:256], u.password_hash):
            audit(s, "verificacion_fallida", mailer.mask(u.email))
            s.commit()
            fail(401, "La contraseña no coincide con la que elegiste al registrarte.", "password")
        consume(s, t)
        u.verified_at = u.verified_at or utcnow()
        u.failed_logins, u.locked_until = 0, None
        audit(s, "cuenta_verificada", mailer.mask(u.email), actor=f"cliente:{u.id}")
        s.commit()
        login_client(u)
        return jsonify(ok=True, user=user_json(u), csrf=session["csrf"])


@app.post("/api/verify/resend")
def verify_resend():
    limit("resend", 6, 3600)
    email = clean_email(body().get("email")) or abort(400, "Escribí un correo electrónico válido.")
    if not C.mail_configured():  # misma respuesta exista o no la cuenta
        log.error("Reenvío de verificación sin enviar: el correo saliente no está configurado (MAIL_* en .env).")
        abort(503, "No pudimos enviar el correo en este momento. Probá de nuevo en unos minutos.")
    with Session(engine) as s:
        u = s.scalar(select(User).where(User.email == email))
        if u and not u.verified_at:
            recent = s.scalars(select(Notification.created).where(
                Notification.user_id == u.id, Notification.kind == "verificacion",
                Notification.created > utcnow() - timedelta(days=1)).order_by(Notification.created.desc())).all()
            if recent and recent[0] > utcnow() - timedelta(seconds=60):
                abort(429, "Esperá un minuto antes de pedir otro correo.")
            if len(recent) >= 6:
                abort(429, "Ya enviamos varios correos hoy. Revisá la carpeta de spam o probá mañana.")
            raw = issue_token(s, u, "verify")
            audit(s, "verificacion_reenviada", mailer.mask(email))
            s.commit()
            if not send_verification(s, u, raw):
                abort(503, "No pudimos enviar el correo en este momento. Probá de nuevo en unos minutos.")
    return jsonify(ok=True, message="Si hay una cuenta pendiente de verificación con ese correo, te enviamos un enlace nuevo.")


LOCK_AFTER = 8  # intentos por cuenta cada 15 minutos (igual para cuentas existentes e inexistentes)


@app.post("/api/client/login")
def client_login():
    limit("client-login", 12, 900)
    d = body()
    email, password = clean_email(d.get("email")), str(d.get("password", ""))[:256]
    if email:
        limit("login-account", LOCK_AFTER, 900, ident=email)
    with Session(engine) as s:
        u = s.scalar(select(User).where(User.email == email)) if email else None
        if u and u.locked_until and u.locked_until > utcnow():
            abort(429, "Demasiados intentos. Probá de nuevo en unos minutos.")
        ok = check_password(password, u.password_hash if u else DUMMY_HASH)
        if not (u and ok):
            if u:
                u.failed_logins += 1
                if u.failed_logins >= LOCK_AFTER:
                    u.failed_logins, u.locked_until = 0, utcnow() + timedelta(minutes=15)
            audit(s, "ingreso_cliente_fallido", mailer.mask(email or ""))
            s.commit()
            abort(401, "Correo o contraseña incorrectos.")
        if not u.verified_at:
            fail(403, "Tu correo todavía no está verificado. Abrí el enlace que te enviamos o pedí uno nuevo.", "unverified")
        u.failed_logins, u.locked_until = 0, None
        audit(s, "ingreso_cliente", mailer.mask(email), actor=f"cliente:{u.id}")
        s.commit()
        login_client(u)
        return jsonify(ok=True, user=user_json(u), csrf=session["csrf"])


@app.post("/api/password/forgot")
def password_forgot():
    limit("forgot", 6, 3600)
    email = clean_email(body().get("email")) or abort(400, "Escribí un correo electrónico válido.")
    limit("forgot-email", 3, 3600, ident=email)
    if not C.mail_configured():  # misma respuesta exista o no la cuenta
        log.error("Recuperación de contraseña sin enviar: el correo saliente no está configurado (MAIL_* en .env).")
        abort(503, "No pudimos enviar el correo en este momento. Probá de nuevo en unos minutos.")
    with Session(engine) as s:
        u = s.scalar(select(User).where(User.email == email))
        if u:
            raw = issue_token(s, u, "reset")
            audit(s, "recuperacion_pedida", mailer.mask(email))
            s.commit()
            subject, text, html_ = mailer.reset_mail(u, link(f"/restablecer#t={raw}"))
            if not mailer.send_now(s, "restablecer", email, subject, text, html_, u.id):
                abort(503, "No pudimos enviar el correo en este momento. Probá de nuevo en unos minutos.")
        else:
            hash_password("x" * 12)  # tiempo de respuesta similar
    return jsonify(ok=True, message="Si existe una cuenta con ese correo, te enviamos un enlace para crear una nueva contraseña.")


@app.post("/api/password/reset")
def password_reset():
    limit("reset", 10, 900)
    d = body()
    with Session(engine) as s:
        t = find_token(s, d.get("token"), "reset")
        u = s.get(User, t.user_id)
        check_new_password(d.get("password"), d.get("password2"), u.email)
        consume(s, t)
        s.execute(delete(EmailToken).where(EmailToken.user_id == u.id, EmailToken.used.is_(None)))
        u.password_hash = hash_password(d["password"])
        u.session_version += 1  # cierra las sesiones abiertas en otros dispositivos
        u.failed_logins, u.locked_until = 0, None
        u.verified_at = u.verified_at or utcnow()  # el enlace llegó a su casilla: el correo queda verificado
        audit(s, "contrasena_restablecida", mailer.mask(u.email), actor=f"cliente:{u.id}")
        s.commit()
        login_client(u)
        return jsonify(ok=True, user=user_json(u), csrf=session["csrf"])


@app.get("/api/me")
def me():
    with Session(engine) as s:
        u = current_user(s) or abort(401, "Iniciá sesión para ver tu cuenta.")
        bookings = s.scalars(select(Booking).where(Booking.user_id == u.id).order_by(Booking.start.desc(), Booking.id.desc())).all()
        return jsonify(user=user_json(u), bookings=[client_row(b) for b in bookings])


@app.post("/api/logout")
def logout():
    role = session.get("role")
    if role == "admin" and is_admin():
        set_setting("admin_epoch", secrets.token_hex(8))  # invalida cualquier copia de la sesión
        audit_now("salida_admin")
    elif role == "cliente":
        with Session(engine) as s:
            u = current_user(s)
            if u:
                u.session_version += 1
                audit(s, "salida_cliente", actor=f"cliente:{u.id}")
                s.commit()
    session.clear()
    return jsonify(ok=True)


# ------------------------------------------------------------ administración
ADMIN_FAILS_MAX, ADMIN_FAILS_WINDOW = 20, 900  # fallos totales (de cualquier IP) cada 15 minutos


def alert_admin_attack(n):
    """Avisa por correo al administrador (una vez por hora) de muchos ingresos fallidos al panel."""
    with Session(engine) as s:
        subject, text, html_ = mailer.security_mail(n, ADMIN_FAILS_WINDOW // 60)
        if mailer.enqueue(s, "seguridad", subject, text, html_, f"seguridad:admin:{utcnow():%Y%m%d%H}"):
            s.commit()
            mailer.wake()


@app.post("/api/login")
def login():
    limit("login", 8, 900)
    # Además del límite por IP, un tope global frena ataques distribuidos desde muchas IP.
    if recent_hits("login-fail", ADMIN_FAILS_WINDOW, "admin") >= ADMIN_FAILS_MAX:
        abort(429, "Hubo demasiados intentos fallidos. Probá de nuevo en unos minutos.")
    d = body()
    ok_pass = check_password(str(d.get("password", ""))[:256], ADMIN_HASH)
    if not (hmac.compare_digest(str(d.get("user", "")).encode(), C.ADMIN_USER.encode()) and ok_pass):
        record_hit("login-fail", "admin")
        audit_now("ingreso_admin_fallido", actor="visitante")
        n = recent_hits("login-fail", ADMIN_FAILS_WINDOW, "admin")
        if n >= ADMIN_FAILS_MAX:
            alert_admin_attack(n)
        abort(401, "Usuario o contraseña incorrectos.")
    session.clear()
    session.permanent = True
    session.update(role="admin", iat=int(time.time()), ae=get_setting("admin_epoch"), csrf=secrets.token_urlsafe(32))
    audit_now("ingreso_admin", actor="admin")
    return jsonify(csrf=session["csrf"])


@app.get("/api/admin/data")
def data():
    with Session(engine) as s:
        bookings = s.scalars(select(Booking).order_by(Booking.start)).all()
        ids = {b.user_id for b in bookings if b.user_id}
        emails = dict(s.execute(select(User.id, User.email).where(User.id.in_(ids))).all()) if ids else {}
        q = lambda st: s.scalar(select(func.count()).select_from(Notification).where(
            Notification.status == st, Notification.kind.in_(mailer.ADMIN_KINDS)))
        last_error = s.scalar(select(Notification.last_error).where(
            Notification.status == "fallido", Notification.kind.in_(mailer.ADMIN_KINDS)).order_by(Notification.id.desc()).limit(1)) or ""
        return jsonify(
            bookings=[row(b) | {"email": emails.get(b.user_id, ""), "origin": "online" if b.user_id else "manual"} for b in bookings],
            prices={p.people: float(p.amount) for p in s.scalars(select(Price))},
            mail=dict(configured=C.mail_configured(), failed=q("fallido"), pending=q("pendiente"),
                      recipient=C.ADMIN_NOTIFICATION_EMAIL, last_error=last_error),
            today=today().isoformat(), min_start=min_start().isoformat())


@app.post("/api/admin/booking")
def create():
    with Session(engine) as s:
        return jsonify(row(save(s, body()))), 201


@app.put("/api/admin/booking/<int:i>")
def update_booking(i):
    with Session(engine) as s:
        b = s.get(Booking, i) or abort(404, "No existe la reserva.")
        return jsonify(row(save(s, body(), b)))


@app.put("/api/admin/prices")
def prices():
    with Session(engine) as s:
        changes = []
        for k, v in body().items():
            try:
                p, a = s.get(Price, int(k)), int(v)
            except (ValueError, TypeError):
                abort(400, "Precio inválido.")
            if not p or not 0 < a <= 100_000_000:
                abort(400, "Precio inválido.")
            if p.amount != a:
                changes.append(f"{p.people}p: {int(p.amount)}→{a}")
            p.amount = a
        if changes:
            audit(s, "precios_actualizados", ", ".join(changes))
        s.commit()
    return jsonify(ok=True)


@app.post("/api/admin/notifications/retry")
def notifications_retry():
    n = mailer.retry_failed()
    audit_now("avisos_reintentados", str(n))
    return jsonify(ok=True, retried=n)


if os.getenv("AYRES_NO_WORKER") != "1":
    mailer.start_worker()

if __name__ == "__main__":
    if "--probar-correo" in sys.argv:
        subject, text, html_ = mailer.test_mail()
        try:
            mailer.deliver(C.ADMIN_NOTIFICATION_EMAIL, subject, text, html_)
            print(f"Correo de prueba enviado a {C.ADMIN_NOTIFICATION_EMAIL}.")
        except mailer.MailError as e:
            print(f"No se pudo enviar el correo de prueba: {e}")
            sys.exit(1)
        sys.exit(0)
    addr = "http://127.0.0.1:5000"
    print("Abrí", addr)
    threading.Timer(1, webbrowser.open, [addr]).start()
    app.run(port=5000)
