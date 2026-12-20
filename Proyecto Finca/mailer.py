"""Correo saliente de Ayres de Mis Viejos.

- Correos a clientes (verificación, recuperación de contraseña): se envían en el
  momento y el resultado real se informa a quien los pidió.
- Avisos al administrador: se guardan en la bandeja `notifications` dentro de la
  misma transacción que la reserva y un proceso en segundo plano los envía con
  reintentos. Un fallo de envío nunca deshace ni duplica una reserva.
"""
import html
import re
import smtplib
import ssl
import threading
from datetime import timedelta
from decimal import Decimal
from email.message import EmailMessage
from email.utils import formatdate, make_msgid

from sqlalchemy import select, update
from sqlalchemy.orm import Session

import config as C
from config import log, utcnow
from models import Notification, engine

ADMIN_KINDS = ("nueva", "confirmada", "cancelada", "modificada", "prueba", "seguridad")
BACKOFF = [60, 300, 900, 3600, 10800]  # segundos entre reintentos
_wake = threading.Event()
_started = False


class MailError(Exception):
    pass


def mask(email):
    user, _, domain = email.partition("@")
    return (user[:2] + "***@" + domain) if domain else "***"


def deliver(to, subject, text, html_body):
    """Entrega real por SMTP. Lanza MailError con una causa clara si no se pudo."""
    if not C.mail_configured():
        raise MailError("El correo saliente no está configurado: completá MAIL_SERVER, MAIL_PORT, "
                        "MAIL_USERNAME, MAIL_PASSWORD y MAIL_DEFAULT_SENDER en el archivo .env.")
    msg = EmailMessage()
    msg["From"] = C.MAIL_DEFAULT_SENDER
    msg["To"] = to
    msg["Subject"] = subject
    msg["Date"] = formatdate(localtime=True)
    msg["Message-ID"] = make_msgid(domain=(C.MAIL_DEFAULT_SENDER.rpartition("@")[2].strip("> ") or None))
    msg.set_content(text)
    msg.add_alternative(html_body, subtype="html")
    ctx = ssl.create_default_context()
    try:
        if C.MAIL_USE_SSL:
            smtp = smtplib.SMTP_SSL(C.MAIL_SERVER, C.MAIL_PORT, timeout=C.MAIL_TIMEOUT, context=ctx)
        else:
            smtp = smtplib.SMTP(C.MAIL_SERVER, C.MAIL_PORT, timeout=C.MAIL_TIMEOUT)
        with smtp:
            if not C.MAIL_USE_SSL and C.MAIL_USE_TLS:
                smtp.starttls(context=ctx)
            if C.MAIL_USERNAME:
                smtp.login(C.MAIL_USERNAME, C.MAIL_PASSWORD)
            refused = smtp.send_message(msg)
        if refused:
            raise MailError("El servidor rechazó el destinatario.")
    except smtplib.SMTPAuthenticationError:
        raise MailError("El servidor SMTP rechazó el usuario o la contraseña. Con Gmail usá una contraseña de aplicación.")
    except (smtplib.SMTPException, OSError) as e:
        raise MailError(f"No se pudo enviar el correo ({type(e).__name__}: {e})"[:280])


def send_now(s, kind, to, subject, text, html_body, user_id=None):
    """Envía en el momento y registra el resultado (sin guardar el cuerpo, que
    puede contener un enlace de un solo uso). Devuelve True solo si se entregó."""
    n = Notification(kind=kind, recipient=to, subject=subject, body_text="", body_html="", status="enviando",
                     attempts=1, created=utcnow(), next_try=utcnow(), user_id=user_id)
    try:
        deliver(to, subject, text, html_body)
        n.status, n.sent_at = "enviado", utcnow()
    except MailError as e:
        n.status, n.last_error = "fallido", str(e)[:300]
        log.error("Correo '%s' a %s NO enviado: %s", kind, mask(to), e)
    s.add(n)
    s.commit()
    return n.status == "enviado"


def enqueue(s, kind, subject, text, html_body, dedupe_key, booking_id=None):
    """Agrega un aviso para el administrador a la transacción en curso (sin commit).
    Si ya existe un aviso con la misma clave, no se agrega otro."""
    if s.scalar(select(Notification.id).where(Notification.dedupe_key == dedupe_key)) is not None:
        return False
    s.add(Notification(kind=kind, dedupe_key=dedupe_key, recipient=C.ADMIN_NOTIFICATION_EMAIL, subject=subject,
                       body_text=text, body_html=html_body, status="pendiente", created=utcnow(),
                       next_try=utcnow(), booking_id=booking_id))
    return True


def process_outbox(limit=25):
    """Envía los avisos pendientes. Devuelve cuántos se entregaron."""
    now, sent = utcnow(), 0
    with Session(engine) as s:
        ids = s.scalars(select(Notification.id).where(Notification.status == "pendiente", Notification.next_try <= now,
                                                      Notification.kind.in_(ADMIN_KINDS)).order_by(Notification.id).limit(limit)).all()
    for nid in ids:
        with Session(engine) as s:
            claimed = s.execute(update(Notification).where(Notification.id == nid, Notification.status == "pendiente")
                                .values(status="enviando", attempts=Notification.attempts + 1, next_try=utcnow())).rowcount
            s.commit()
            if not claimed:
                continue  # otro proceso ya lo tomó
            n = s.get(Notification, nid)
            try:
                deliver(n.recipient, n.subject, n.body_text, n.body_html)
                n.status, n.sent_at, n.last_error = "enviado", utcnow(), ""
                sent += 1
            except MailError as e:
                n.last_error = str(e)[:300]
                if not C.mail_configured() or n.attempts > len(BACKOFF):
                    n.status = "fallido"
                else:
                    n.status, n.next_try = "pendiente", utcnow() + timedelta(seconds=BACKOFF[n.attempts - 1])
                log.error("Aviso #%s (%s) no enviado, intento %s: %s", n.id, n.kind, n.attempts, e)
            s.commit()
    return sent


def recover_stuck():
    """Si el proceso se detuvo mientras enviaba, vuelve a poner esos avisos en cola."""
    with Session(engine) as s:
        s.execute(update(Notification).where(Notification.status == "enviando", Notification.kind.in_(ADMIN_KINDS),
                                             Notification.next_try < utcnow() - timedelta(minutes=10))
                  .values(status="pendiente"))
        s.commit()


def retry_failed():
    with Session(engine) as s:
        n = s.execute(update(Notification).where(Notification.status == "fallido", Notification.kind.in_(ADMIN_KINDS))
                      .values(status="pendiente", next_try=utcnow(), attempts=0)).rowcount
        s.commit()
    wake()
    return n


def wake():
    _wake.set()


def _loop():
    try:
        recover_stuck()
    except Exception:
        log.exception("No se pudo revisar la bandeja de correos")
    while True:
        try:
            process_outbox()
        except Exception:
            log.exception("Error procesando la bandeja de correos")
        _wake.wait(30)
        _wake.clear()


def start_worker():
    global _started
    if not _started:
        _started = True
        threading.Thread(target=_loop, daemon=True, name="bandeja-correos").start()
    if not C.mail_configured():
        log.error("CORREO NO CONFIGURADO: no se enviarán verificaciones ni avisos hasta completar MAIL_SERVER, "
                  "MAIL_USERNAME, MAIL_PASSWORD y MAIL_DEFAULT_SENDER en .env (ver .env.example).")


# ---------------------------------------------------------------- plantillas
DAYS = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"]
GREEN, BG, INK, MUTED, SAND, SURFACE = "#263F35", "#F7F5EF", "#252A25", "#77786D", "#B58B5B", "#EAE6DA"


def fmt_money(v):
    v = Decimal(v).quantize(Decimal("0.01"))
    whole, cents = divmod(abs(v), 1)
    s = f"{int(whole):,}".replace(",", ".")
    return f"${s}" + (f",{int(cents * 100):02d}" if cents else "")


def fmt_date(d):
    return f"{DAYS[d.weekday()]} {d:%d/%m/%Y}"


def _layout(heading, paragraphs, button=None, rows=None, footnote=""):
    e = html.escape
    p_html = "".join(f'<p style="margin:0 0 16px;font-size:16px;line-height:1.6;color:{INK}">{p}</p>' for p in paragraphs)
    rows_html = ""
    if rows:
        rows_html = (f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="margin:8px 0 24px;'
                     f'border-collapse:collapse;background:{BG};border-radius:10px">'
                     + "".join(f'<tr><td style="padding:10px 16px;font-size:14px;color:{MUTED};border-bottom:1px solid {SURFACE}">{e(k)}</td>'
                               f'<td style="padding:10px 16px;font-size:15px;color:{INK};font-weight:600;text-align:right;'
                               f'border-bottom:1px solid {SURFACE}">{e(str(v))}</td></tr>' for k, v in rows)
                     + "</table>")
    btn = ""
    if button:
        label, href = button
        btn = (f'<table role="presentation" cellpadding="0" cellspacing="0" style="margin:8px 0 24px"><tr>'
               f'<td style="background:{GREEN};border-radius:999px"><a href="{e(href)}" style="display:inline-block;'
               f'padding:14px 28px;color:#FFFFFF;font-size:15px;font-weight:600;text-decoration:none;'
               f'font-family:Arial,Helvetica,sans-serif">{e(label)}</a></td></tr></table>'
               f'<p style="margin:0 0 16px;font-size:13px;line-height:1.5;color:{MUTED}">Si el botón no funciona, copiá este enlace en tu navegador:<br>'
               f'<a href="{e(href)}" style="color:{GREEN};word-break:break-all">{e(href)}</a></p>')
    foot = f'<p style="margin:16px 0 0;font-size:13px;line-height:1.5;color:{MUTED}">{footnote}</p>' if footnote else ""
    return f"""<!doctype html><html lang="es"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width"></head>
<body style="margin:0;padding:0;background:{BG};font-family:Arial,Helvetica,sans-serif">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background:{BG};padding:32px 12px"><tr><td align="center">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="max-width:560px;background:#FFFFFF;border-radius:16px;overflow:hidden">
<tr><td style="background:{GREEN};padding:28px 32px">
<div style="font-family:'Cormorant Garamond',Georgia,'Times New Roman',serif;font-size:26px;letter-spacing:2px;color:#FFFFFF">AYRES DE MIS VIEJOS</div>
<div style="margin-top:4px;font-size:13px;color:#C9D3CB">Casa finca en Santiago del Estero</div></td></tr>
<tr><td style="padding:32px">
<h1 style="margin:0 0 20px;font-family:'Cormorant Garamond',Georgia,'Times New Roman',serif;font-weight:500;font-size:28px;line-height:1.2;color:{GREEN}">{e(heading)}</h1>
{p_html}{rows_html}{btn}{foot}</td></tr>
<tr><td style="padding:18px 32px;background:{SURFACE};font-size:12px;color:{MUTED}">Ayres de Mis Viejos, Santiago del Estero, Argentina</td></tr>
</table></td></tr></table></body></html>"""


def _plain(fragment):
    return html.unescape(re.sub(r"<[^>]+>", "", fragment))


def _text(heading, paragraphs, button=None, rows=None, footnote=""):
    out = [heading, ""] + [_plain(p) for p in paragraphs]
    if rows:
        out += [""] + [f"{k}: {v}" for k, v in rows]
    if button:
        out += ["", f"{button[0]}: {button[1]}"]
    if footnote:
        out += ["", _plain(footnote)]
    return "\n".join(out) + "\n\nAyres de Mis Viejos\n"


def _mail(heading, paragraphs, button=None, rows=None, footnote=""):
    return _text(heading, paragraphs, button, rows, footnote), _layout(heading, paragraphs, button, rows, footnote)


def verification_mail(user, link):
    e = html.escape
    return ("Verificá tu correo — Ayres de Mis Viejos",) + _mail(
        "¡Bienvenido a Ayres de Mis Viejos!",
        [f"Hola, {e(user.first_name)}.",
         "Gracias por crear tu cuenta. Para activar tu acceso y poder realizar reservas online, necesitamos "
         "confirmar que tu dirección de correo electrónico es válida."],
        ("Verificar mi correo electrónico", link),
        footnote="El enlace vence en 24 horas y se puede usar una sola vez. Si no creaste una cuenta en "
                 "Ayres de Mis Viejos, podés ignorar este mensaje: no se activará ninguna cuenta.")


def existing_account_mail(user, login_link, reset_link):
    e = html.escape
    return ("Ya tenés una cuenta — Ayres de Mis Viejos",) + _mail(
        "Ya tenés una cuenta con este correo",
        [f"Hola, {e(user.first_name)}.",
         "Recibimos un pedido para crear una cuenta con esta dirección, pero ya existe una cuenta verificada. "
         "Podés ingresar directamente con tu contraseña."],
        ("Ingresar a mi cuenta", login_link),
        footnote=f'Si no recordás tu contraseña, podés crear una nueva desde <a href="{e(reset_link)}" '
                 f'style="color:{GREEN}">este enlace</a>. Si no fuiste vos, ignorá este mensaje: tu cuenta sigue segura.')


def reset_mail(user, link):
    e = html.escape
    return ("Creá una nueva contraseña — Ayres de Mis Viejos",) + _mail(
        "Creá una nueva contraseña",
        [f"Hola, {e(user.first_name)}.",
         "Recibimos un pedido para restablecer la contraseña de tu cuenta. Usá el botón para elegir una nueva."],
        ("Crear nueva contraseña", link),
        footnote="El enlace vence en 1 hora y se puede usar una sola vez. Si no lo pediste, ignorá este mensaje: "
                 "tu contraseña actual sigue funcionando.")


STATUS_LABEL = {"pendiente": "Pendiente de confirmación", "confirmada": "Confirmada", "cancelada": "Cancelada"}


def booking_rows(b, email):
    nights = (b.end - b.start).days
    return [("Cliente", b.name), ("Correo registrado", email or "Reserva cargada por la administración"),
            ("Teléfono", b.phone or "—"), ("Ingreso", f"{fmt_date(b.start)}, 13:00"),
            ("Salida", f"{fmt_date(b.end)}, 10:00"), ("Noches", nights), ("Personas", b.people),
            ("Precio total", fmt_money(b.total)), ("Seña 30 %", fmt_money(b.deposit)),
            ("Saldo 70 %", fmt_money(b.balance)), ("Estado", STATUS_LABEL.get(b.status, b.status))]


def admin_booking_mail(event, b, email, changes=()):
    admin_link = f"{C.SITE_URL}/admin" if C.SITE_URL else ""
    btn = ("Abrir el calendario", admin_link) if admin_link else None
    if event == "nueva":
        subject, heading = "Nueva solicitud de reserva — Ayres de Mis Viejos", "Nueva solicitud de reserva"
        intro = ["Un cliente con correo verificado envió una solicitud de reserva. "
                 "<strong>Está pendiente de confirmación</strong>: las fechas quedan apartadas hasta que la confirmes o la canceles.",
                 "La reserva se concreta cuando el cliente envía el comprobante de transferencia de la seña."]
    elif event == "confirmada":
        subject, heading = "Reserva confirmada — Ayres de Mis Viejos", "Reserva confirmada"
        intro = ["La reserva fue confirmada desde el panel de administración."]
    elif event == "cancelada":
        subject, heading = "Reserva cancelada — Ayres de Mis Viejos", "Reserva cancelada"
        intro = ["La reserva fue cancelada desde el panel de administración. Las fechas quedaron libres."]
    else:
        subject, heading = "Reserva modificada — Ayres de Mis Viejos", "Reserva modificada"
        intro = ["Se modificaron datos de la reserva desde el panel de administración."]
    if changes:
        intro.append("Cambios: " + html.escape("; ".join(changes)) + ".")
    return (subject,) + _mail(heading, intro, btn, booking_rows(b, email),
                              footnote=f"Reserva n.º {b.id}. Aviso automático del sistema de reservas.")


def security_mail(failures, minutes):
    return ("Intentos fallidos en el panel — Ayres de Mis Viejos",) + _mail(
        "Intentos fallidos de ingreso al panel",
        [f"Se registraron {int(failures)} intentos fallidos de ingreso al panel de administración en los últimos "
         f"{int(minutes)} minutos. Por seguridad, el ingreso queda pausado unos minutos.",
         "Si no fuiste vos, conviene cambiar la contraseña del administrador (ADMIN_PASSWORD) por una larga y única."],
        footnote="Aviso automático del sistema de reservas. El detalle de cada intento (fecha e IP) queda registrado.")


def test_mail():
    return ("Prueba de correo — Ayres de Mis Viejos",) + _mail(
        "El correo saliente funciona",
        ["Este es un mensaje de prueba. Si lo recibiste, los avisos de reservas y las verificaciones de cuentas "
         "se van a enviar correctamente."])
