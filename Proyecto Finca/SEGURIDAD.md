# Auditoría de seguridad — Ayres de Mis Viejos

Fecha: 18/12/2026 · Referencia: OWASP Top 10:2025 · Alcance: `server.py`, `config.py`, `models.py`, `mailer.py`,
`static/js/*.js`, páginas HTML, `requirements.txt`, `render.yaml`.
Método: revisión estática del código y verificación con pruebas automáticas (`test_app.py`, 21 pruebas) y en el
navegador sobre una copia de la base. No incluye pruebas de intrusión sobre el servidor publicado.

## Resultado

| Severidad | Encontrados | Corregidos |
|---|---|---|
| Crítica / Alta | 0 | — |
| Media | 1 | 1 |
| Baja | 3 | 3 |
| Informativa | 4 | 1 (las demás, documentadas) |

## Hallazgos corregidos

**OWASP-A07-001 · Media · Fuerza bruta distribuida contra el panel (CWE-307).**
`/api/login` solo limitaba por IP (8 intentos cada 15 min). Con muchas IP se podían probar contraseñas sin tope
global, y la contraseña de administrador configurada es corta. *Corrección:* tope global de 20 ingresos fallidos
cada 15 min (desde cualquier IP) que pausa el ingreso, registro de cada intento con IP y aviso por correo al
administrador una vez por hora. Prueba: `test_login_admin_ataque_distribuido`.
*Recomendación:* usar una contraseña de administrador de 12 caracteres o más (se mantuvo la actual, como se pidió).

**OWASP-A07-002 · Baja · Enumeración de cuentas por el bloqueo.** El bloqueo por cuenta (8 fallos) respondía 429
antes que el límite por correo (10 intentos) para cuentas inexistentes, lo que permitía distinguirlas.
*Corrección:* ambos topes en 8. Prueba: `test_bloqueo_no_revela_cuentas`.

**OWASP-A07-003 · Baja · Enumeración en recuperación y reenvío sin correo configurado.** Sin SMTP, solo las cuentas
existentes recibían el error 503. *Corrección:* la respuesta es la misma exista o no la cuenta (prueba en
`test_fallos_smtp`).

**OWASP-A02-001 · Baja · `SITE_URL` vacía en producción.** Los enlaces de verificación quedaban rotos sin aviso.
*Corrección:* error claro en el registro al iniciar si falta una URL `https://` (y aviso si `SECRET_KEY` es corta).

**OWASP-A09-001 · Informativa · Inyección en el registro (CWE-117).** La ruta de una petición con error se escribía
sin escapar. *Corrección:* se registra con `repr` y recortada.

## Controles verificados (sin hallazgos)

- **A01 Control de acceso:** todo `/api/admin/*` exige sesión de administrador en un único punto (`guard`); un
  cliente recibe 403. Los clientes solo ven sus reservas (`/api/me` filtra por su id); `/api/request` solo acepta
  fechas, personas, nombre y teléfono: estado, precio, tipo y rol los fija el servidor. CSRF con token por sesión
  en el encabezado `X-CSRF` para todo POST/PUT/DELETE, incluidos los ingresos. Sin redirecciones abiertas.
- **A02 Configuración:** cookies `HttpOnly`, `SameSite=Lax`, `Secure` y prefijo `__Host-` en producción; CSP
  estricta sin scripts ni estilos en línea, `frame-ancestors 'none'`, `nosniff`, HSTS; sin modo depuración;
  errores genéricos en español sin detalles internos.
- **A04 Criptografía:** contraseñas con bcrypt (costo 12, prehash SHA-256); tokens de correo de 256 bits guardados
  solo como hash, de un uso, con vencimiento (24 h verificación, 1 h recuperación) y en el fragmento `#t=` de la URL
  (no viajan al servidor ni en el Referer); SMTP con verificación de certificado (TLS/STARTTLS).
- **A05 Inyección:** SQL solo con SQLAlchemy y parámetros; HTML de correos escapado; en el navegador, todo dato del
  usuario pasa por `esc()` antes de insertarse.
- **A06 Diseño:** reglas de negocio en el servidor (24 h al ingreso de las 13:00 en hora argentina, 1 a 9
  personas, mínimo 1 noche, precio y seña calculados con los precios guardados); la superposición la impide la
  clave primaria por noche; máximo 2 solicitudes pendientes por cliente; la excepción de 24 h es solo del
  administrador, explícita y queda registrada.
- **A07 Autenticación:** el administrador no existe como usuario de la base (restricción `role = 'cliente'`);
  el registro nunca acepta rol. Verificación de correo obligatoria antes de reservar; para activar se pide la
  contraseña (evita el secuestro de cuentas preregistradas). Cierre de sesión que invalida copias de la cookie
  (cliente y administrador); sesión de administrador de 12 h.
- **A08 Integridad:** sin deserialización insegura; asignación de campos explícita.
- **A10 Excepciones:** transacciones con reversión ante errores; los correos fallidos se informan como no enviados
  y los avisos al administrador se reintentan sin duplicarse.

## Riesgos aceptados y recomendaciones

- **Informativa (A06):** con varias cuentas verificadas alguien podría apartar fechas con solicitudes pendientes.
  Está acotado (2 pendientes por cuenta, 6 solicitudes por hora, registro limitado por IP) y el administrador
  puede cancelarlas desde el panel.
- **Informativa (A07):** la contraseña mínima de clientes es de 8 caracteres con letras y números, y se rechazan
  las más comunes. Sin doble factor.
- **Informativa (A03):** las dependencias tienen versiones mínimas y máximas pero no un archivo de bloqueo con
  hashes. Probado con Flask 3.1.3, Werkzeug 3.1.9, SQLAlchemy 2.0.59 y 2.1.10, bcrypt 5.1.0.
- Los límites de frecuencia viven en memoria: el servicio debe correr con un solo proceso (`gunicorn -w 1`,
  como en `Procfile` y `render.yaml`). En producción se confía en un solo proxy para la IP del cliente
  (`ProxyFix x_for=1`, adecuado para Render).
