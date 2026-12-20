"""Modelos de datos y migraciones del esquema.

Las migraciones son aditivas e idempotentes: nunca borran tablas ni datos. Antes de
modificar una base SQLite existente se guarda una copia de respaldo junto al archivo.
"""
import re
import shutil
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

from sqlalchemy import (Boolean, CheckConstraint, ForeignKey, Integer, Numeric, String, Text,
                        create_engine, inspect, select, text)
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column

from config import BASE, DATABASE_URL, log, utcnow

url = DATABASE_URL or f"sqlite:///{BASE / 'ayres.db'}"
url = re.sub(r"^postgres(ql)?://", "postgresql+psycopg://", url)
engine = create_engine(url, pool_pre_ping=True)
money = Numeric(14, 2)
DEFAULT_PRICES = [75000, 110000, 125000, 147500, 162500, 180000, 210000, 240000, 270000]


class Base(DeclarativeBase):
    pass


class Price(Base):
    __tablename__ = "prices"
    people: Mapped[int] = mapped_column(primary_key=True)
    amount: Mapped[Decimal] = mapped_column(money)


class User(Base):
    """Cuenta de cliente. El administrador NO vive en esta tabla: la restricción
    impide a nivel de base que exista una cuenta con un rol distinto de 'cliente'."""
    __tablename__ = "users"
    __table_args__ = (CheckConstraint("role = 'cliente'", name="ck_users_role_cliente"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    email: Mapped[str] = mapped_column(String(254), unique=True)
    first_name: Mapped[str] = mapped_column(String(60))
    last_name: Mapped[str] = mapped_column(String(60))
    phone: Mapped[str] = mapped_column(String(30), default="")
    password_hash: Mapped[str] = mapped_column(String(100))
    role: Mapped[str] = mapped_column(String(10), default="cliente")
    created: Mapped[datetime]
    verified_at: Mapped[datetime | None]
    session_version: Mapped[int] = mapped_column(default=1)
    failed_logins: Mapped[int] = mapped_column(default=0)
    locked_until: Mapped[datetime | None]

    @property
    def full_name(self):
        return f"{self.first_name} {self.last_name}".strip()


class EmailToken(Base):
    """Tokens de un solo uso para verificar el correo o restablecer la contraseña.
    Solo se guarda el hash SHA-256 del token, nunca el token en sí."""
    __tablename__ = "email_tokens"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    purpose: Mapped[str] = mapped_column(String(10))  # verify | reset
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    created: Mapped[datetime]
    expires: Mapped[datetime]
    used: Mapped[datetime | None]


class Booking(Base):
    __tablename__ = "bookings"
    id: Mapped[int] = mapped_column(primary_key=True)
    kind: Mapped[str]; status: Mapped[str]; name: Mapped[str]; phone: Mapped[str]; notes: Mapped[str]
    start: Mapped[date]; end: Mapped[date]; people: Mapped[int]; created: Mapped[datetime]
    price: Mapped[Decimal] = mapped_column(money)
    total: Mapped[Decimal] = mapped_column(money)
    deposit: Mapped[Decimal] = mapped_column(money)
    balance: Mapped[Decimal] = mapped_column(money)
    # Agregados por la migración 1 (las reservas anteriores quedan sin cliente asociado).
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), index=True, nullable=True)
    revision: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    notice_override: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("FALSE"))


class Night(Base):  # la clave única por noche impide superposiciones en la base
    __tablename__ = "nights"
    day: Mapped[date] = mapped_column(primary_key=True)
    booking_id: Mapped[int] = mapped_column(ForeignKey("bookings.id"), index=True)


class Notification(Base):
    """Bandeja de salida de correos. `dedupe_key` única evita avisos duplicados."""
    __tablename__ = "notifications"
    id: Mapped[int] = mapped_column(primary_key=True)
    kind: Mapped[str] = mapped_column(String(20))
    dedupe_key: Mapped[str | None] = mapped_column(String(120), unique=True, nullable=True)
    recipient: Mapped[str] = mapped_column(String(254))
    subject: Mapped[str] = mapped_column(String(200))
    body_text: Mapped[str] = mapped_column(Text, default="")
    body_html: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(12), default="pendiente")  # pendiente | enviando | enviado | fallido
    attempts: Mapped[int] = mapped_column(default=0)
    last_error: Mapped[str] = mapped_column(String(300), default="")
    created: Mapped[datetime]
    next_try: Mapped[datetime]
    sent_at: Mapped[datetime | None]
    booking_id: Mapped[int | None] = mapped_column(ForeignKey("bookings.id"), nullable=True, index=True)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True, index=True)


class Event(Base):
    """Registro de eventos relevantes (auditoría). Nunca guarda contraseñas ni tokens."""
    __tablename__ = "events"
    id: Mapped[int] = mapped_column(primary_key=True)
    at: Mapped[datetime] = mapped_column(index=True)
    actor: Mapped[str] = mapped_column(String(40))
    action: Mapped[str] = mapped_column(String(40))
    ip: Mapped[str] = mapped_column(String(45), default="")
    detail: Mapped[str] = mapped_column(String(300), default="")


class AppSetting(Base):
    __tablename__ = "app_settings"
    key: Mapped[str] = mapped_column(String(40), primary_key=True)
    value: Mapped[str] = mapped_column(String(200))


class SchemaMigration(Base):
    __tablename__ = "schema_migrations"
    version: Mapped[int] = mapped_column(primary_key=True, autoincrement=False)
    name: Mapped[str] = mapped_column(String(120))
    applied: Mapped[datetime]


def _add_column(conn, table, column, ddl):
    if column not in {c["name"] for c in inspect(conn).get_columns(table)}:
        conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {ddl}"))


def _m1_cuentas(conn):
    _add_column(conn, "bookings", "user_id", "user_id INTEGER REFERENCES users(id)")
    _add_column(conn, "bookings", "revision", "revision INTEGER NOT NULL DEFAULT 0")
    _add_column(conn, "bookings", "notice_override", "notice_override BOOLEAN NOT NULL DEFAULT FALSE")
    conn.execute(text("CREATE INDEX IF NOT EXISTS ix_bookings_user_id ON bookings (user_id)"))


MIGRATIONS = [(1, "cuentas de clientes, notificaciones y auditoría", _m1_cuentas)]


def migrate():
    had_data = "bookings" in inspect(engine).get_table_names()
    Base.metadata.create_all(engine)  # crea solo las tablas que faltan
    with Session(engine) as s:
        done = set(s.scalars(select(SchemaMigration.version)))
    pending = [m for m in MIGRATIONS if m[0] not in done]
    if pending and had_data and engine.dialect.name == "sqlite" and engine.url.database not in (None, "", ":memory:"):
        src = Path(engine.url.database)
        if src.exists():
            dst = src.with_name(f"{src.stem}-respaldo-{datetime.now():%Y%m%d-%H%M%S}{src.suffix}")  # hora local
            shutil.copy2(src, dst)
            log.info("Respaldo de la base creado antes de migrar: %s", dst.name)
    for version, name, fn in pending:
        with engine.begin() as conn:
            fn(conn)
            conn.execute(SchemaMigration.__table__.insert().values(version=version, name=name, applied=utcnow()))
        log.info("Migración %s aplicada: %s", version, name)
    with Session(engine) as s:
        for i, v in enumerate(DEFAULT_PRICES, 1):
            if not s.get(Price, i):
                s.add(Price(people=i, amount=v))
        s.commit()
