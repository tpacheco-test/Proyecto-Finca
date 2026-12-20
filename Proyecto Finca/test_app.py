"""Pruebas automáticas de Ayres de Mis Viejos.

Ejecutar:  python test_app.py
Usa una base SQLite temporal y un servidor SMTP de prueba local (no envía correos reales).
"""
import os
import re
import shutil
import socketserver
import sqlite3
import subprocess
import sys
import tempfile
import threading
import unittest
from datetime import datetime, timedelta
from email import message_from_bytes, policy
from pathlib import Path


class _SMTPHandler(socketserver.StreamRequestHandler):
    def handle(self):
        w = lambda s: (self.wfile.write((s + "\r\n").encode()), self.wfile.flush())
        w("220 sink ESMTP")
        data, buf, rcpt = False, [], []
        while True:
            line = self.rfile.readline()
            if not line:
                break
            if data:
                if line in (b".\r\n", b".\n"):
                    data = False
                    self.server.messages.append((list(rcpt), message_from_bytes(b"".join(buf), policy=policy.default)))
                    buf, rcpt = [], []
                    w("250 OK")
                else:
                    buf.append(line[1:] if line.startswith(b"..") else line)
                continue
            cmd = line.decode(errors="replace").strip()
            up = cmd.upper()
            if up.startswith(("EHLO", "HELO")):
                w("250-sink"); w("250 8BITMIME")
            elif up.startswith("MAIL FROM") or up in ("RSET", "NOOP"):
                w("250 OK")
            elif up.startswith("RCPT TO"):
                rcpt.append(cmd.split(":", 1)[1].strip(" <>")); w("250 OK")
            elif up == "DATA":
                data = True; w("354 End data with <CR><LF>.<CR><LF>")
            elif up == "QUIT":
                w("221 Bye"); break
            else:
                w("502 Not implemented")


class SMTPSink(socketserver.ThreadingTCPServer):
    daemon_threads = True
    allow_reuse_address = True


sink = SMTPSink(("127.0.0.1", 0), _SMTPHandler)
sink.messages = []
threading.Thread(target=sink.serve_forever, daemon=True).start()
TMP = tempfile.mkdtemp()
os.environ.update(DATABASE_URL=f"sqlite:///{TMP}/t.db", ADMIN_USER="u", ADMIN_PASSWORD="p", SECRET_KEY="x" * 32,
                  PRODUCTION="0", AYRES_NO_WORKER="1", MAIL_SERVER="127.0.0.1", MAIL_PORT=str(sink.server_address[1]),
                  MAIL_USE_TLS="0", MAIL_USE_SSL="0", MAIL_USERNAME="", MAIL_PASSWORD="",
                  MAIL_DEFAULT_SENDER="Ayres <reservas@ayres.test>", ADMIN_NOTIFICATION_EMAIL="admin@ayres.test",
                  SITE_URL="http://127.0.0.1:5000")
import config  # noqa: E402
import mailer  # noqa: E402
import server  # noqa: E402
from sqlalchemy import func, select, text  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402
from models import Booking, EmailToken, Event, Notification, User, engine  # noqa: E402

AR = config.TZ
PW = "Finca2030segura"


def at(y, m, d, hh=0, mm=0):
    return datetime(y, m, d, hh, mm, tzinfo=AR)


class Base(unittest.TestCase):
    def setUp(self):
        server._hits.clear()
        sink.messages.clear()
        self.clock = at(2029, 12, 1, 9, 0)
        server.now_ar = lambda: self.clock

    def client(self):
        c = server.app.test_client()
        c.h = {"X-CSRF": c.get("/api/session").json["csrf"]}
        return c

    def post(self, c, url, json=None, method="post"):
        return getattr(c, method)(url, json=json or {}, headers=c.h)

    def admin(self):
        c = self.client()
        c.h = {"X-CSRF": self.post(c, "/api/login", {"user": "u", "password": "p"}).json["csrf"]}
        return c

    def link_token(self, to, path):
        for rcpt, msg in reversed(sink.messages):
            if to in rcpt:
                body = msg.get_body(("plain",)).get_content()
                m = re.search(re.escape(path) + r"#t=([A-Za-z0-9_-]+)", body)
                if m:
                    return m.group(1)
        self.fail(f"No llegó correo con {path} a {to}")

    def register(self, c, email, pw=PW, **extra):
        d = dict(first_name="Ana", last_name="Pérez", email=email, password=pw, password2=pw) | extra
        return self.post(c, "/api/register", d)

    def verified_client(self, email):
        c = self.client()
        self.assertEqual(self.register(c, email).status_code, 201)
        tok = self.link_token(email, "/verificar")
        r = self.post(c, "/api/verify", {"token": tok, "password": PW})
        self.assertEqual(r.status_code, 200, r.json)
        c.h = {"X-CSRF": r.json["csrf"]}
        server._hits.clear()
        return c


class T1Paginas(Base):
    def test_paginas_y_cabeceras(self):
        c = server.app.test_client()
        for p in ("/", "/finca", "/admin", "/ingresar", "/registro", "/verificar", "/recuperar", "/restablecer", "/mi-cuenta"):
            r = c.get(p)
            self.assertEqual(r.status_code, 200, p)
            self.assertIn("text/html", r.content_type)
            self.assertIn("default-src 'self'", r.headers["Content-Security-Policy"])
            self.assertEqual(r.headers["X-Frame-Options"], "DENY")
        for p in ("/static/css/base.css", "/static/css/site.css", "/static/js/site.js", "/static/js/core.js",
                  "/static/img/finca-03-1600.webp", "/static/img/finca-08.jpg", "/robots.txt"):
            self.assertEqual(c.get(p).status_code, 200, p)
        r = c.get("/no-existe")
        self.assertEqual(r.status_code, 404)
        self.assertIn(b"No encontramos", r.data)
        self.assertEqual(c.get("/api/no-existe").json["error"], "No encontrado.")
        self.assertEqual(c.get("/server.py").status_code, 404)
        self.assertEqual(c.get("/.env").status_code, 404)
        self.assertEqual(c.get("/static/../server.py").status_code, 404)
        r = c.get("/api/session")
        cookie = r.headers["Set-Cookie"]
        self.assertIn("HttpOnly", cookie)
        self.assertIn("SameSite=Lax", cookie)
        self.assertEqual(r.headers["Cache-Control"], "no-store")

    def test_precios_publicos(self):
        c = server.app.test_client()
        p = c.get("/api/prices").json
        self.assertEqual(p, {"1": 75000.0, "2": 110000.0, "3": 125000.0, "4": 147500.0, "5": 162500.0,
                             "6": 180000.0, "7": 210000.0, "8": 240000.0, "9": 270000.0})

    def test_csrf(self):
        c = server.app.test_client()
        c.get("/api/session")
        r = c.post("/api/register", json={})
        self.assertEqual((r.status_code, r.json["code"]), (403, "csrf"))


class T2Cuentas(Base):
    def test_validaciones_registro(self):
        c = self.client()
        bad = [dict(first_name=""), dict(last_name="1234"), dict(email="no-es-correo"), dict(email="a@b"),
               dict(password="corta1", password2="corta1"), dict(password="sololetrasaqui", password2="sololetrasaqui"),
               dict(password2="Otra2030segura"), dict(password="12345678", password2="12345678"),
               dict(password="password123", password2="password123")]
        for extra in bad:
            server._hits.clear()
            r = self.register(c, extra.pop("email", "valid@example.com"), **extra)
            self.assertEqual(r.status_code, 400, extra)
            self.assertTrue(r.json["error"])
        with Session(engine) as s:
            self.assertIsNone(s.scalar(select(User).where(User.email == "valid@example.com")))

    def test_flujo_completo_verificacion(self):
        c = self.client()
        r = self.register(c, "  Laura.Gomez@Hotmail.com ", role="admin")
        self.assertEqual((r.status_code, r.json["sent"]), (201, True))
        email = "laura.gomez@hotmail.com"
        rcpt, msg = sink.messages[-1]
        self.assertEqual(rcpt, [email])
        self.assertIn("Verificá tu correo", msg["Subject"])
        html = msg.get_body(("html",)).get_content()
        self.assertIn("¡Bienvenido a Ayres de Mis Viejos!", html)
        self.assertIn("Verificar mi correo electrónico", html)
        self.assertIn("podés ignorar este mensaje", html)
        tok = self.link_token(email, "/verificar")
        with Session(engine) as s:
            u = s.scalar(select(User).where(User.email == email))
            self.assertEqual(u.role, "cliente")          # el rol enviado por el navegador se ignora
            self.assertIsNone(u.verified_at)
            self.assertTrue(u.password_hash.startswith("$2"))
            self.assertNotIn(PW, u.password_hash)
            stored = s.scalars(select(EmailToken.token_hash).where(EmailToken.user_id == u.id)).all()
            self.assertNotIn(tok, stored)                 # el token no se guarda en texto plano
            self.assertEqual(len(stored), 1)
        # Sin verificar no puede ingresar ni reservar
        r = self.post(c, "/api/client/login", {"email": email, "password": PW})
        self.assertEqual((r.status_code, r.json["code"]), (403, "unverified"))
        self.assertIsNone(c.get("/api/session").json["user"])
        # Reenvío: límite de 1 por minuto
        self.assertEqual(self.post(c, "/api/verify/resend", {"email": email}).status_code, 429)
        with Session(engine) as s:
            s.execute(text("UPDATE notifications SET created = :t WHERE user_id IS NOT NULL"), {"t": config.utcnow() - timedelta(minutes=5)})
            s.commit()
        r = self.post(c, "/api/verify/resend", {"email": email})
        self.assertEqual(r.status_code, 200)
        tok2 = self.link_token(email, "/verificar")
        self.assertNotEqual(tok, tok2)
        # El token anterior quedó invalidado
        self.assertEqual(self.post(c, "/api/verify/check", {"token": tok}).json["code"], "invalid")
        self.assertEqual(self.post(c, "/api/verify/check", {"token": tok2}).json["email"], email)
        # Contraseña incorrecta no verifica
        r = self.post(c, "/api/verify", {"token": tok2, "password": "otra"})
        self.assertEqual((r.status_code, r.json["code"]), (401, "password"))
        r = self.post(c, "/api/verify", {"token": tok2, "password": PW})
        self.assertEqual(r.status_code, 200)
        c.h = {"X-CSRF": r.json["csrf"]}
        self.assertEqual(c.get("/api/session").json["user"]["email"], email)
        # Token reutilizado
        r = self.post(self.client(), "/api/verify", {"token": tok2, "password": PW})
        self.assertEqual((r.status_code, r.json["code"]), (410, "used"))
        # Cerrar sesión e ingresar de nuevo
        self.assertEqual(self.post(c, "/api/logout").status_code, 200)
        self.assertEqual(c.get("/api/me").status_code, 401)
        c2 = self.client()
        r = self.post(c2, "/api/client/login", {"email": email.upper(), "password": PW})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json["user"]["first_name"], "Ana")

    def test_token_vencido(self):
        c = self.client()
        self.register(c, "vence@gmail.com")
        tok = self.link_token("vence@gmail.com", "/verificar")
        with Session(engine) as s:
            s.execute(text("UPDATE email_tokens SET expires = :t"), {"t": config.utcnow() - timedelta(seconds=1)})
            s.commit()
        r = self.post(c, "/api/verify", {"token": tok, "password": PW})
        self.assertEqual((r.status_code, r.json["code"]), (410, "expired"))
        self.assertEqual(self.post(c, "/api/verify/check", {"token": "x" * 43}).json["code"], "invalid")

    def test_correo_duplicado(self):
        self.verified_client("dup@outlook.com")
        c = self.client()
        sink.messages.clear()
        r = self.register(c, "dup@outlook.com", pw="Distinta2030x")
        self.assertEqual((r.status_code, r.json["sent"]), (201, True))  # misma respuesta: no revela si existe
        rcpt, msg = sink.messages[-1]
        self.assertIn("Ya tenés una cuenta", msg["Subject"])
        with Session(engine) as s:
            self.assertEqual(len(s.scalars(select(User).where(User.email == "dup@outlook.com")).all()), 1)
        # La contraseña original sigue siendo la válida
        self.assertEqual(self.post(c, "/api/client/login", {"email": "dup@outlook.com", "password": "Distinta2030x"}).status_code, 401)
        self.assertEqual(self.post(c, "/api/client/login", {"email": "dup@outlook.com", "password": PW}).status_code, 200)

    def test_login_fuerza_bruta(self):
        self.verified_client("bruto@example.com")
        c = self.client()
        r1 = self.post(c, "/api/client/login", {"email": "bruto@example.com", "password": "mal"})
        r2 = self.post(c, "/api/client/login", {"email": "nadie@example.com", "password": "mal"})
        self.assertEqual((r1.status_code, r1.json["error"]), (r2.status_code, r2.json["error"]))
        codes = [self.post(self.client(), "/api/client/login", {"email": "bruto@example.com", "password": "mal"}).status_code
                 for _ in range(12)]
        self.assertIn(429, codes)
        server._hits.clear()
        # Bloqueo por cuenta (persistente en la base) aunque cambie la IP
        r = self.post(self.client(), "/api/client/login", {"email": "bruto@example.com", "password": PW})
        self.assertEqual(r.status_code, 429)

    def test_recuperar_contrasena(self):
        c = self.verified_client("olvido@yahoo.com")
        cookie_vieja = c.get_cookie("ayres").value
        anon = self.client()
        r = self.post(anon, "/api/password/forgot", {"email": "noexiste@yahoo.com"})
        self.assertEqual(r.status_code, 200)
        r2 = self.post(anon, "/api/password/forgot", {"email": "olvido@yahoo.com"})
        self.assertEqual(r.json["message"], r2.json["message"])
        tok = self.link_token("olvido@yahoo.com", "/restablecer")
        self.assertEqual(self.post(anon, "/api/password/reset", {"token": tok, "password": "corta", "password2": "corta"}).status_code, 400)
        r = self.post(anon, "/api/password/reset", {"token": tok, "password": "Nueva2030clave", "password2": "Nueva2030clave"})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(self.post(self.client(), "/api/password/reset", {"token": tok, "password": "Nueva2030clave", "password2": "Nueva2030clave"}).json["code"], "used")
        # La sesión anterior quedó cerrada
        viejo = server.app.test_client()
        viejo.set_cookie("ayres", cookie_vieja)
        self.assertEqual(viejo.get("/api/me").status_code, 401)
        self.assertEqual(self.post(self.client(), "/api/client/login", {"email": "olvido@yahoo.com", "password": PW}).status_code, 401)
        self.assertEqual(self.post(self.client(), "/api/client/login", {"email": "olvido@yahoo.com", "password": "Nueva2030clave"}).status_code, 200)

    def test_rol_admin_imposible_en_base(self):
        from sqlalchemy.exc import IntegrityError
        with Session(engine) as s:
            s.add(User(email="x@x.com", first_name="X", last_name="Y", phone="", password_hash="h", role="admin",
                       created=config.utcnow(), session_version=1, failed_logins=0))
            with self.assertRaises(IntegrityError):
                s.commit()


class T3Seguridad(Base):
    def test_accesos(self):
        anon, cli = self.client(), self.verified_client("cli@example.com")
        for c, code in ((anon, 401), (cli, 403)):
            self.assertEqual(c.get("/api/admin/data").status_code, code)
            self.assertEqual(self.post(c, "/api/admin/prices", {"1": 1}, "put").status_code, code)
            self.assertEqual(self.post(c, "/api/admin/booking", {"kind": "bloqueo", "start": "2030-02-01", "end": "2030-02-02"}).status_code, code)
            self.assertEqual(self.post(c, "/api/admin/booking/1", {}, "put").status_code, code)
            self.assertEqual(self.post(c, "/api/admin/notifications/retry").status_code, code)
        self.assertFalse(cli.get("/api/session").json["admin"])
        # La cookie de sesión no se puede falsificar ni elevar
        forged = server.app.test_client()
        forged.set_cookie("ayres", "eyJyb2xlIjoiYWRtaW4ifQ.fake.sig")
        self.assertEqual(forged.get("/api/admin/data").status_code, 401)
        # Login admin original intacto
        adm = self.admin()
        self.assertEqual(adm.get("/api/admin/data").status_code, 200)
        self.assertEqual(self.post(self.client(), "/api/login", {"user": "u", "password": "no"}).status_code, 401)
        # Un cliente no puede usar el login administrativo con sus credenciales
        self.assertEqual(self.post(self.client(), "/api/login", {"user": "cli@example.com", "password": PW}).status_code, 401)
        # Cerrar sesión admin invalida copias de la cookie
        cookie = adm.get_cookie("ayres").value
        self.post(adm, "/api/logout")
        copia = server.app.test_client()
        copia.set_cookie("ayres", cookie)
        self.assertEqual(copia.get("/api/admin/data").status_code, 401)

    def intento(self, url, d, ip):
        c = server.app.test_client()
        env = {"REMOTE_ADDR": ip}
        h = {"X-CSRF": c.get("/api/session", environ_base=env).json["csrf"]}
        return c.post(url, json=d, headers=h, environ_base=env)

    def test_login_admin_fuerza_bruta(self):
        c = self.client()
        codes = [self.post(c, "/api/login", {"user": "u", "password": "x"}).status_code for _ in range(9)]
        self.assertEqual(codes[-1], 429)

    def test_login_admin_ataque_distribuido(self):
        server._hits.clear()
        mailer.process_outbox()
        sink.messages.clear()
        # 20 fallos desde IP distintas: el panel se pausa para todos y se avisa al administrador
        codes = [self.intento("/api/login", {"user": "u", "password": "x"}, f"10.9.0.{i}").status_code for i in range(20)]
        self.assertEqual(set(codes), {401})
        self.assertEqual(self.intento("/api/login", {"user": "u", "password": "p"}, "10.9.1.1").status_code, 429)
        self.assertEqual(mailer.process_outbox(), 1)
        rcpt, msg = sink.messages[-1]
        self.assertEqual((rcpt, msg["Subject"]), (["admin@ayres.test"], "Intentos fallidos en el panel — Ayres de Mis Viejos"))
        with Session(engine) as s:
            self.assertGreaterEqual(s.scalar(select(func.count()).select_from(Event).where(Event.action == "ingreso_admin_fallido")), 20)
        server._hits.clear()
        self.assertEqual(self.intento("/api/login", {"user": "u", "password": "p"}, "10.9.1.1").status_code, 200)

    def test_bloqueo_no_revela_cuentas(self):
        self.verified_client("existe@example.com")
        intentos = lambda email: [self.intento("/api/client/login", {"email": email, "password": "mal"}, f"10.8.{len(email)}.{i}").status_code
                                  for i in range(10)]
        self.assertEqual(intentos("existe@example.com"), intentos("noexiste@example.com"))

    def test_sesion_cliente_vieja_tras_logout(self):
        c = self.verified_client("replay@example.com")
        cookie = c.get_cookie("ayres").value
        self.post(c, "/api/logout")
        copia = server.app.test_client()
        copia.set_cookie("ayres", cookie)
        self.assertEqual(copia.get("/api/me").status_code, 401)

    def test_cuenta_sin_verificar_no_reserva(self):
        c = self.client()
        self.register(c, "sinverificar@example.com")
        with Session(engine) as s:
            u = s.scalar(select(User).where(User.email == "sinverificar@example.com"))
        with c.session_transaction() as sess:
            sess.update(role="cliente", uid=u.id, sv=u.session_version)
        r = self.post(c, "/api/request", dict(start="2030-03-01", end="2030-03-03", people=2, phone="3851234567", accept=True))
        self.assertEqual((r.status_code, r.json["code"]), (401, "auth"))


class T4Reservas(Base):
    def test_reservas(self):
        a = self.verified_client("a@example.com")
        b = self.verified_client("b@example.com")
        adm = self.admin()
        anon = self.client()
        d = dict(start="2030-01-10", end="2030-01-13", people=4, name="Ana Perez", phone="385 123-4567", accept=True)
        req = lambda c, **k: self.post(c, "/api/request", d | k)
        # Sin cuenta
        r = req(anon)
        self.assertEqual((r.status_code, r.json["code"]), (401, "auth"))
        # Manipulación de importes, estado y tipo: se ignoran
        r = req(a, total=1, price=1, deposit=0, status="confirmada", kind="bloqueo", user_id=999)
        self.assertEqual(r.status_code, 201, r.json)
        self.assertEqual((r.json["total"], r.json["deposit"], r.json["balance"], r.json["nights"], r.json["status"]),
                         (442500, 132750, 309750, 3, "pendiente"))
        ref_a = r.json["ref"]
        with Session(engine) as s:
            bk = s.get(Booking, ref_a)
            self.assertEqual((bk.kind, bk.user_id is not None), ("reserva", True))
        # Superposición y estadía mínima
        self.assertEqual(req(b, start="2030-01-12", end="2030-01-14").status_code, 409)
        self.assertEqual(req(b, start="2030-01-13", end="2030-01-13").status_code, 400)
        self.assertEqual(req(b, start="2030-01-14", end="2030-01-13").status_code, 400)
        self.assertEqual(req(b, start="2030-01-10", end="2030-01-11", people=10).status_code, 400)
        self.assertEqual(req(b, accept=False, start="2030-01-20", end="2030-01-21").status_code, 400)
        r = req(b, start="2030-01-13", end="2030-01-14", people=1)  # entra el día que sale otra
        self.assertEqual(r.status_code, 201)
        self.assertEqual(r.json["total"], 75000)
        # Cada cliente ve solo lo suyo y sin notas internas
        mine = a.get("/api/me").json["bookings"]
        self.assertEqual([x["ref"] for x in mine], [ref_a])
        self.assertNotIn("notes", mine[0])
        self.assertNotIn("name", mine[0])
        self.assertEqual(len(b.get("/api/me").json["bookings"]), 1)
        # Disponibilidad pública sin datos personales
        av = anon.get("/api/availability").json
        self.assertIn("2030-01-10", av)
        self.assertNotIn("2030-01-14", av)
        # Límite de solicitudes pendientes por cliente
        self.assertEqual(req(a, start="2030-02-01", end="2030-02-02").status_code, 201)
        self.assertEqual(req(a, start="2030-02-05", end="2030-02-06").status_code, 429)

    def test_anticipacion_24h(self):
        c = self.verified_client("anticipa@example.com")
        adm = self.admin()
        d = dict(end="2030-05-12", people=2, phone="3851234567", accept=True)
        # Ingreso 11/05 13:00. Límite: 10/05 13:00 exactas
        self.clock = at(2030, 5, 10, 13, 1)
        self.assertEqual(server.min_start().isoformat(), "2030-05-12")
        r = self.post(c, "/api/quote", {"start": "2030-05-11", "end": "2030-05-12", "people": 2})
        self.assertEqual((r.status_code, r.json["code"]), (400, "notice"))
        self.assertEqual(r.json["error"], config.NOTICE_MESSAGE)
        r = self.post(c, "/api/request", d | {"start": "2030-05-11"})
        self.assertEqual((r.status_code, r.json["code"]), (400, "notice"))
        self.assertEqual(self.post(c, "/api/request", d | {"start": "2030-05-10", "end": "2030-05-12"}).json["code"], "notice")
        self.assertEqual(self.post(c, "/api/request", d | {"start": "2030-05-01", "end": "2030-05-03"}).json["code"], "notice")
        self.assertEqual(c.get("/api/session").json["min_start"], "2030-05-12")
        self.clock = at(2030, 5, 10, 13, 0)
        self.assertEqual(server.min_start().isoformat(), "2030-05-11")
        self.assertEqual(self.post(c, "/api/request", d | {"start": "2030-05-11"}).status_code, 201)
        # El administrador también respeta la regla, salvo excepción explícita
        self.clock = at(2030, 5, 20, 20, 0)
        nueva = dict(kind="reserva", status="confirmada", name="Juan Paz", phone="3855555555", start="2030-05-21", end="2030-05-22", people=2)
        r = self.post(adm, "/api/admin/booking", nueva)
        self.assertEqual((r.status_code, r.json["code"]), (400, "notice"))
        r = self.post(adm, "/api/admin/booking", nueva | {"override_notice": "true"})
        self.assertEqual(r.status_code, 400)  # la excepción debe ser booleana explícita
        r = self.post(adm, "/api/admin/booking", nueva | {"override_notice": True})
        self.assertEqual(r.status_code, 201)
        self.assertTrue(r.json["notice_override"])
        # Un cliente no puede usar la excepción
        self.assertEqual(self.post(c, "/api/request", d | {"start": "2030-05-21", "end": "2030-05-23", "override_notice": True}).json["code"], "notice")
        # Los bloqueos y los cambios de estado de reservas existentes no dependen de la anticipación
        self.assertEqual(self.post(adm, "/api/admin/booking", dict(kind="bloqueo", start="2030-05-21", end="2030-05-21")).status_code, 400)
        self.assertEqual(self.post(adm, "/api/admin/booking", dict(kind="bloqueo", start="2030-05-23", end="2030-05-24")).status_code, 201)
        bk = r.json
        self.assertEqual(self.post(adm, f"/api/admin/booking/{bk['id']}", bk | {"status": "pendiente"}, "put").status_code, 200)

    def test_admin_y_avisos(self):
        mailer.process_outbox()
        sink.messages.clear()
        c = self.verified_client("avisos@example.com")
        adm = self.admin()
        r = self.post(c, "/api/request", dict(start="2030-07-01", end="2030-07-04", people=3, phone="3854000000", accept=True))
        self.assertEqual(r.status_code, 201)
        ref = r.json["ref"]
        self.assertEqual(mailer.process_outbox(), 1)
        rcpt, msg = sink.messages[-1]
        self.assertEqual(rcpt, ["admin@ayres.test"])
        self.assertEqual(msg["Subject"], "Nueva solicitud de reserva — Ayres de Mis Viejos")
        body = msg.get_body(("plain",)).get_content()
        for s in ("Ana Pérez", "avisos@example.com", "3854000000", "01/07/2030", "04/07/2030", "Noches: 3",
                  "Personas: 3", "$375.000", "$112.500", "$262.500", "Pendiente de confirmación"):
            self.assertIn(s, body)
        # La reserva aparece en el calendario administrativo
        data = adm.get("/api/admin/data").json
        bk = next(x for x in data["bookings"] if x["id"] == ref)
        self.assertEqual((bk["status"], bk["email"], bk["origin"]), ("pendiente", "avisos@example.com", "online"))
        put = lambda **k: self.post(adm, f"/api/admin/booking/{ref}", bk | k, "put")
        # Confirmar: un aviso. Guardar de nuevo sin cambios: ningún aviso duplicado
        self.assertEqual(put(status="confirmada").status_code, 200)
        self.assertEqual(put(status="confirmada").status_code, 200)
        self.assertEqual(mailer.process_outbox(), 1)
        self.assertEqual(sink.messages[-1][1]["Subject"], "Reserva confirmada — Ayres de Mis Viejos")
        self.assertEqual(c.get("/api/me").json["bookings"][0]["status"], "confirmada")
        # Modificar fechas
        self.assertEqual(put(status="confirmada", end="2030-07-05").status_code, 200)
        self.assertEqual(mailer.process_outbox(), 1)
        self.assertIn("Reserva modificada", sink.messages[-1][1]["Subject"])
        self.assertIn("salida: 04/07/2030 → 05/07/2030", sink.messages[-1][1].get_body(("plain",)).get_content())
        # Cancelar libera las fechas
        self.assertEqual(put(status="cancelada", end="2030-07-05").status_code, 200)
        self.assertEqual(mailer.process_outbox(), 1)
        self.assertIn("Reserva cancelada", sink.messages[-1][1]["Subject"])
        self.assertNotIn("2030-07-01", c.get("/api/availability").json)
        self.assertEqual(mailer.process_outbox(), 0)
        with Session(engine) as s:
            keys = s.scalars(select(Notification.dedupe_key).where(Notification.booking_id == ref)).all()
            self.assertEqual(len(keys), len(set(keys)))
            self.assertEqual(len(keys), 4)
        # Reserva manual y bloqueo del administrador (sin cuenta asociada)
        man = self.post(adm, "/api/admin/booking", dict(kind="reserva", status="confirmada", name="Cliente Telefónico",
                                                        phone="3856666666", start="2030-08-01", end="2030-08-03", people=5, notes="pagó seña"))
        self.assertEqual(man.status_code, 201)
        self.assertIsNone(man.json["user_id"])
        self.assertEqual(man.json["total"], 325000)
        # Si cambia el precio de lista, la reserva ya cargada conserva el suyo; si cambian las personas, se recalcula
        self.assertEqual(self.post(adm, "/api/admin/prices", {"5": 170000}, "put").status_code, 200)
        self.assertEqual(self.post(adm, f"/api/admin/booking/{man.json['id']}", man.json | {"notes": "llega tarde"}, "put").json["total"], 325000)
        self.assertEqual(self.post(adm, f"/api/admin/booking/{man.json['id']}", man.json | {"people": 6}, "put").json["total"], 360000)
        self.assertEqual(self.post(adm, "/api/admin/prices", {"5": 162500}, "put").status_code, 200)
        blk = self.post(adm, "/api/admin/booking", dict(kind="bloqueo", start="2030-08-10", end="2030-08-12")).json
        self.assertEqual((blk["total"], blk["deposit"], blk["name"]), (0, 0, "Bloqueo"))
        self.assertEqual(self.post(c, "/api/request", dict(start="2030-08-11", end="2030-08-13", people=2, phone="3854000000", accept=True)).status_code, 409)
        # Precios: el cambio se refleja en el sitio público; las reservas existentes conservan su precio
        self.assertEqual(self.post(adm, "/api/admin/prices", {"4": 200000}, "put").status_code, 200)
        self.assertEqual(c.get("/api/prices").json["4"], 200000)
        self.assertEqual(self.post(adm, "/api/admin/prices", {"4": -5}, "put").status_code, 400)
        self.assertEqual(self.post(adm, "/api/admin/prices", {"4": 147500}, "put").status_code, 200)

    def test_fallos_smtp(self):
        adm = self.admin()
        c = self.verified_client("smtp@example.com")
        mailer.process_outbox()
        port = config.MAIL_PORT
        try:
            config.MAIL_PORT = 1  # servidor caído
            r = self.post(c, "/api/request", dict(start="2030-09-01", end="2030-09-02", people=2, phone="3854000000", accept=True))
            self.assertEqual(r.status_code, 201)       # la reserva se guarda igual
            self.assertEqual(mailer.process_outbox(), 0)
            with Session(engine) as s:
                n = s.scalar(select(Notification).where(Notification.booking_id == r.json["ref"]))
                self.assertEqual((n.status, n.attempts), ("pendiente", 1))
                self.assertIn("No se pudo enviar", n.last_error)
                self.assertEqual(len(s.scalars(select(Booking).where(Booking.start == datetime(2030, 9, 1).date())).all()), 1)
            # Registro con el correo caído: se informa que NO se envió
            r = self.register(self.client(), "caido@example.com")
            self.assertEqual((r.status_code, r.json["sent"]), (202, False))
            with Session(engine) as s:
                s.execute(text("UPDATE notifications SET created = :t WHERE kind = 'verificacion'"), {"t": config.utcnow() - timedelta(minutes=5)})
                s.commit()
            self.assertEqual(self.post(self.client(), "/api/verify/resend", {"email": "caido@example.com"}).status_code, 503)
            # Sin configuración: queda como fallido y el panel lo informa
            config.MAIL_SERVER = ""
            # Sin correo configurado la respuesta es la misma exista o no la cuenta
            for e in ("smtp@example.com", "nadie@example.com"):
                self.assertEqual(self.post(self.client(), "/api/password/forgot", {"email": e}).status_code, 503)
                self.assertEqual(self.post(self.client(), "/api/verify/resend", {"email": e}).status_code, 503)
            with Session(engine) as s:
                s.execute(text("UPDATE notifications SET next_try = :t"), {"t": config.utcnow() - timedelta(seconds=1)})
                s.commit()
            mailer.process_outbox()
            m = adm.get("/api/admin/data").json["mail"]
            self.assertEqual((m["configured"], m["failed"]), (False, 1))
            self.assertIn("no está configurado", m["last_error"])
        finally:
            config.MAIL_PORT, config.MAIL_SERVER = port, "127.0.0.1"
        # Reintento manual desde el panel
        self.assertEqual(self.post(adm, "/api/admin/notifications/retry").json["retried"], 1)
        self.assertEqual(mailer.process_outbox(), 1)
        self.assertEqual(adm.get("/api/admin/data").json["mail"]["failed"], 0)


class T5Migracion(unittest.TestCase):
    def test_migra_base_anterior_sin_perder_datos(self):
        old = Path(TMP) / "legado.db"
        con = sqlite3.connect(old)
        con.executescript("""
        CREATE TABLE prices (people INTEGER NOT NULL, amount NUMERIC(14, 2) NOT NULL, PRIMARY KEY (people));
        CREATE TABLE bookings (id INTEGER NOT NULL, kind VARCHAR NOT NULL, status VARCHAR NOT NULL, name VARCHAR NOT NULL,
          phone VARCHAR NOT NULL, notes VARCHAR NOT NULL, start DATE NOT NULL, "end" DATE NOT NULL, people INTEGER NOT NULL,
          created DATETIME NOT NULL, price NUMERIC(14, 2) NOT NULL, total NUMERIC(14, 2) NOT NULL, deposit NUMERIC(14, 2) NOT NULL,
          balance NUMERIC(14, 2) NOT NULL, PRIMARY KEY (id));
        CREATE TABLE nights (day DATE NOT NULL, booking_id INTEGER NOT NULL, PRIMARY KEY (day), FOREIGN KEY(booking_id) REFERENCES bookings (id));
        INSERT INTO prices VALUES (1, 99999);
        INSERT INTO bookings VALUES (7,'reserva','confirmada','Viejo Cliente','3851234567','nota','2031-01-01','2031-01-03',2,'2026-01-01 10:00:00',110000,220000,66000,154000);
        INSERT INTO nights VALUES ('2031-01-01', 7), ('2031-01-02', 7);
        """)
        con.commit(); con.close()
        env = os.environ | {"DATABASE_URL": f"sqlite:///{old}", "AYRES_NO_WORKER": "1"}
        code = ("import server, json; c = server.app.test_client(); "
                "c.h={'X-CSRF': c.get('/api/session').json['csrf']}; "
                "c.h={'X-CSRF': c.post('/api/login', json={'user':'u','password':'p'}, headers=c.h).json['csrf']}; "
                "d = c.get('/api/admin/data').json; b = d['bookings'][0]; "
                "r = c.put('/api/admin/booking/7', json=b | {'status': 'pendiente'}, headers=c.h); "
                "print(json.dumps([b['name'], b['total'], b['origin'], d['prices']['1'], r.status_code]))")
        for _ in range(2):  # dos arranques: la migración es idempotente
            out = subprocess.run([sys.executable, "-c", code], env=env, cwd=Path(__file__).parent, capture_output=True, text=True, timeout=120)
            self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn('["Viejo Cliente", 220000.0, "manual", 99999.0, 200]', out.stdout)
        con = sqlite3.connect(old)
        cols = {r[1] for r in con.execute("PRAGMA table_info(bookings)")}
        self.assertTrue({"user_id", "revision", "notice_override"} <= cols)
        self.assertEqual(con.execute("SELECT count(*) FROM nights").fetchone()[0], 2)
        self.assertEqual(con.execute("SELECT version FROM schema_migrations").fetchall(), [(1,)])
        con.close()
        self.assertEqual(len(list(Path(TMP).glob("legado-respaldo-*.db"))), 1)


if __name__ == "__main__":
    try:
        unittest.main(verbosity=2)
    finally:
        shutil.rmtree(TMP, ignore_errors=True)
