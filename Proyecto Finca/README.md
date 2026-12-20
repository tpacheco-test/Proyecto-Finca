# Ayres de Mis Viejos

Sitio público, cuentas de clientes con verificación por correo y panel de administración de reservas.

## Actualizar tu instalación (conservando tus datos)
1. Descomprimí el ZIP **sobre tu carpeta actual** y aceptá reemplazar archivos.
   El ZIP no trae `.env` ni `ayres.db`: tu configuración, tus reservas y tus precios quedan como estaban.
   (Si lo descomprimís en otra carpeta, copiá ahí tu `.env` y tu `ayres.db`.)
2. Instalá las dependencias (una sola vez):

       python -m pip install -r requirements.txt

3. Agregá a tu `.env` las variables de correo que figuran en `.env.example` (sección "Correo saliente").
   Con Gmail usá una **contraseña de aplicación** (https://myaccount.google.com/apppasswords), no la contraseña de la cuenta.
4. Iniciá el sitio:

       python server.py

   Al arrancar, la base se actualiza sola (agrega las tablas de cuentas sin borrar nada) y antes guarda una
   copia de respaldo `ayres-respaldo-AAAAMMDD-HHMMSS.db` en la misma carpeta.
5. Probá el correo: `python server.py --probar-correo` envía un mensaje de prueba a `ADMIN_NOTIFICATION_EMAIL`.
   Si falla, el motivo aparece en la consola y en el panel de administración.

## Direcciones
- Sitio: `/` · Crear cuenta: `/registro` · Ingresar: `/ingresar` · Mi cuenta: `/mi-cuenta`
- Administración: `/admin` (mismo usuario y contraseña de siempre, definidos en `.env`).

## Reglas que aplica el servidor
- Reservas online solo con cuenta gratuita y correo verificado. Quedan *pendientes* hasta que las confirmes.
- Anticipación mínima: 24 h antes del ingreso (13:00, hora de Argentina). Desde el panel podés registrar una
  excepción marcándola en forma explícita; queda registrada.
- Mínimo 1 noche, 1 a 9 personas, sin superposiciones. Precio, seña (30 %) y saldo (70 %) los calcula el servidor
  con los precios del panel; las reservas ya cargadas conservan su precio.
- Las solicitudes pendientes no vencen solas: confirmalas o cancelalas.

## Publicar en Render (PostgreSQL)
1. Subí la carpeta a un repositorio **privado** de GitHub (sin `.env` ni archivos `.db`; ya están en `.gitignore`).
2. En Render: New > Blueprint y elegí el repositorio (`render.yaml`).
3. Completá ADMIN_USER, ADMIN_PASSWORD, WHATSAPP, SITE_URL (`https://tu-app.onrender.com`), MAIL_USERNAME,
   MAIL_PASSWORD y MAIL_DEFAULT_SENDER.
La base PostgreSQL del blueprint es paga (la gratuita vence). Las tablas se crean y migran solas al iniciar.

## Pruebas automáticas

    python test_app.py

Usan una base temporal y un servidor de correo local de prueba: no tocan tus datos ni envían correos reales.
