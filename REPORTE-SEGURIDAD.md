# Reporte de seguridad — CRM ROCAL

Pruebas del 2026-12-09 contra una instancia local con el mismo código que
producción. No se tocó la base real.

---

## Lo que hay que arreglar

### 1. El impuesto de las cotizaciones no se valida — ALTO · CORREGIDO 2026-12-09

`crm_app.py`, al crear la cotización, toma el impuesto tal cual lo manda el
cliente y lo multiplica. Comprobado contra un producto de $300:

| Lo que se envía | Total que sale |
|---|---|
| `tax: -100` | **$0.00** |
| `tax: -1000` | **-$2,700.00** |

Cualquier vendedor podía emitir una cotización en cero o en negativo desde la
consola del navegador.

**Corregido:** el impuesto se acota entre 0 y 100, y un valor no numérico ya no
tumba la petición (antes `tax: "hola"` provocaba un error 500). Reprobado con
los mismos ataques: `-1000` y `-100` dan $300.00, `99999` da $600.00 (tope de
100%), texto da $300.00, y el caso normal de 16% sigue dando $348.00.

### 2. No hay aislamiento entre vendedores — ALTO (o decisión de diseño)

Un usuario con rol `vendedor` puede:

- `GET /api/state` → **toda** la base: todos los contactos, oportunidades,
  cotizaciones, la bitácora y los **correos de los demás usuarios**.
- `PUT /api/contacts/<id>` → editar **cualquier** contacto, incluso los
  asignados a otro vendedor. Confirmado: cambió uno ajeno sin error.
- `DELETE /api/contacts/<id>` → borrar cualquiera.

El campo "Asignado" hoy es decorativo: no restringe nada. Si el equipo es de
confianza puede quedarse así, pero hay que decidirlo a propósito.

### 3. Sin límite de intentos de login — MEDIO · CORREGIDO 2026-12-09

12 intentos fallidos seguidos: ninguno bloqueado, sin retardo, y la contraseña
correcta siguió entrando al intento 13.

**Corregido:** los fallos se guardan en la tabla `login_fails` (en serverless no
hay memoria entre peticiones). A los **8 fallos por correo** o **20 por IP** en
una ventana de **15 minutos**, el login responde 429. La ventana se mueve sola:
no hay que desbloquear nada a mano, y al entrar bien se borra el historial.
Reprobado: intentos 1-8 dan 401, del 9 en adelante 429, y tras envejecer la
ventana la contraseña correcta vuelve a entrar.

Tiene un costo que conviene conocer: durante esos 15 minutos **ni la contraseña
correcta pasa**, así que alguien puede dejar fuera a un compañero a propósito
fallando 8 veces con su correo. Es el intercambio normal de esta protección.

### 4. Sin cabeceras de seguridad — MEDIO · CORREGIDO 2026-12-09

La respuesta no traía ninguna: ni `Content-Security-Policy`, ni
`X-Frame-Options`, ni `X-Content-Type-Options`, ni `HSTS`.

**Corregido** en dos lugares, porque los archivos estáticos no pasan por Flask:
`vercel.json` para todo y un `after_request` para la API y el modo local. Van
`Content-Security-Policy`, `X-Content-Type-Options: nosniff`,
`X-Frame-Options: DENY`, `Referrer-Policy`, `Permissions-Policy` y `HSTS`.

La CSP permite `'unsafe-inline'` porque toda la app es un solo HTML con
`<script>` y enlaces `javascript:`; lo que bloquea es cargar código de fuera,
los plugins y que el CRM se meta en un iframe ajeno. Probado en ocho pantallas
sin una sola violación, y los enlaces `javascript:` siguen abriendo sus
diálogos.

---

## Lo que salió bien

- **Sin sesión no se entra a nada.** `/api/state`, `/api/me`, `/api/contacts/1`
  y el alta de contactos devuelven 401.
- **Los permisos de administrador se respetan.** Un vendedor recibe 403 al
  intentar crear o borrar usuarios, reasignar cartera o borrar productos.
- **El precio no se puede falsear.** Mandar `price: 1` en la cotización se
  ignora: el precio se lee de la base. Total correcto de $300.
- **Descuento y cantidad están acotados.** 500% se limita a 100%, el descuento
  negativo se vuelve 0, la cantidad -5 se vuelve 0, y un producto inexistente
  se rechaza.
- **Sin XSS.** Se guardó un contacto llamado `<img src=x onerror=...>` y notas
  con `<script>`. En la lista, en la ficha y en la bitácora salen como texto:
  cero elementos inyectados, cero scripts ejecutados.
- **Sin inyección SQL.** El payload `Robert'); drop table contacts; --` quedó
  guardado como texto y la tabla siguió intacta. Las consultas van
  parametrizadas y los nombres de tabla salen de una lista blanca.
- **Contraseñas con scrypt** (werkzeug), no en texto plano.
- **Cookie de sesión** con `HttpOnly`, `SameSite=Lax` y `Secure` en Vercel.
- **No se pueden enumerar usuarios:** un correo que existe y otro que no dan el
  mismo mensaje.
- **Ningún secreto versionado.** Nada de `.env`, `.secret` ni bases en el
  historial de git; los locales están ignorados.
- **Siempre queda un administrador activo:** el backend lo impide.

---

## Lo que no se probó

- **Subida de archivos:** no existe, salvo el CSV de importación. No se probó a
  fondo con archivos que no sean CSV.
- **CSRF:** no hay token, pero la API solo acepta JSON y la cookie es
  `SameSite=Lax`, lo que cubre el caso común. No se probó a fondo.
- **Producción:** todo se probó en local con el mismo código. La configuración
  de Vercel (protección de deployments, variables) no entra en estas pruebas.
