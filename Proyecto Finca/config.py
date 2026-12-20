"""Configuración de Ayres de Mis Viejos.

Todos los valores sensibles se leen de variables de entorno (o del archivo `.env`
local, que nunca se versiona ni se distribuye). Ver `.env.example`.
"""
import logging
import os
from datetime import datetime, time, timedelta, timezone
from pathlib import Path

BASE = Path(__file__).resolve().parent

# Mismo formato de lectura de `.env` que la versión original: no cambia cómo se
# interpretan las credenciales ya configuradas (por ejemplo, la del administrador).
if (BASE / ".env").exists():
    for line in (BASE / ".env").read_text(encoding="utf-8-sig").splitlines():
        if "=" in line and not line.startswith("#"):
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip())

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s [%(name)s] %(message)s")
log = logging.getLogger("ayres")


def env(name, default=""):
    return os.getenv(name, default).strip()


def env_flag(name, default=False):
    v = env(name)
    return default if v == "" else v.lower() in ("1", "true", "si", "sí", "yes", "on")


def required(name):
    v = os.getenv(name, "")
    if not v:
        raise RuntimeError(f"Falta la variable de entorno {name}. Revisá el archivo .env (ver .env.example).")
    return v


PROD = env("PRODUCTION") == "1"
DATABASE_URL = env("DATABASE_URL")
if PROD and not DATABASE_URL:
    raise RuntimeError("Falta DATABASE_URL (PostgreSQL)")

ADMIN_USER = required("ADMIN_USER")
ADMIN_PASSWORD = required("ADMIN_PASSWORD")
SECRET_KEY = required("SECRET_KEY")
WHATSAPP = "".join(c for c in env("WHATSAPP") if c.isdigit())

# URL pública usada en los enlaces de los correos. Nunca se toma del encabezado
# Host de la petición (evita envenenamiento de enlaces).
SITE_URL = (env("SITE_URL") or env("RENDER_EXTERNAL_URL") or ("" if PROD else "http://127.0.0.1:5000")).rstrip("/")
if PROD and not SITE_URL.startswith("https://"):
    log.error("SITE_URL debe ser la dirección pública https del sitio: sin ella, los enlaces de verificación y "
              "recuperación de los correos no funcionan.")
if PROD and len(SECRET_KEY) < 32:
    log.warning("SECRET_KEY es corta: usá un valor aleatorio de al menos 32 caracteres.")

# Correo saliente (SMTP). Con Gmail usar una contraseña de aplicación.
MAIL_SERVER = env("MAIL_SERVER")
MAIL_PORT = int(env("MAIL_PORT", "587") or 587)
MAIL_USE_TLS = env_flag("MAIL_USE_TLS", True)
MAIL_USE_SSL = env_flag("MAIL_USE_SSL", False)
MAIL_USERNAME = env("MAIL_USERNAME")
MAIL_PASSWORD = os.getenv("MAIL_PASSWORD", "").strip()
if MAIL_SERVER.lower() == "smtp.gmail.com":
    MAIL_PASSWORD = MAIL_PASSWORD.replace(" ", "")  # las contraseñas de aplicación se muestran en grupos de 4
MAIL_DEFAULT_SENDER = env("MAIL_DEFAULT_SENDER") or MAIL_USERNAME
MAIL_TIMEOUT = int(env("MAIL_TIMEOUT", "20") or 20)
# Una o varias casillas separadas por coma reciben los avisos de reservas.
ADMIN_NOTIFICATION_EMAIL = ", ".join(
    a.strip() for a in env("ADMIN_NOTIFICATION_EMAIL", "intensity.pachecot@gmail.com").replace(";", ",").split(",") if a.strip())

# Reglas de negocio
try:
    from zoneinfo import ZoneInfo

    TZ = ZoneInfo("America/Argentina/Buenos_Aires")
except Exception:  # Windows sin el paquete tzdata: Argentina no usa horario de verano (UTC-3 fijo)
    TZ = timezone(timedelta(hours=-3), "-03")
    log.warning("No se encontró la base de zonas horarias (instalá 'tzdata'). Se usa UTC-3 fijo para America/Argentina/Buenos_Aires.")

CHECKIN = time(13, 0)
CHECKOUT = time(10, 0)
MIN_NOTICE = timedelta(hours=24)
MAX_PEOPLE = 9
DEPOSIT_RATE = "0.30"
MAX_PENDING_PER_CLIENT = 2
VERIFY_TOKEN_TTL = timedelta(hours=24)
RESET_TOKEN_TTL = timedelta(hours=1)
ADMIN_SESSION_TTL = timedelta(hours=12)
CLIENT_SESSION_TTL = timedelta(days=7)
NOTICE_MESSAGE = ("Para garantizar la preparación y bienvenida en la finca, las reservas deben realizarse "
                  "con al menos 24 horas de anticipación al horario de ingreso.")


def utcnow():
    """Fecha y hora UTC sin zona (formato usado en la base)."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


def mail_configured():
    return bool(MAIL_SERVER and MAIL_DEFAULT_SENDER and (MAIL_USERNAME or not MAIL_PASSWORD))
