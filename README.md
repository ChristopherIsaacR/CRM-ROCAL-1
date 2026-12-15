# CRM ROCAL — PWA + Flask + Postgres (Vercel)

## Créditos

El CRM lo desarrolló originalmente **Christopher Isaac Reyes Vivanco**
(`chrisizaac1@gmail.com`): la estructura de la aplicación, el diseño de las
pantallas y el frontend salieron de su trabajo, en el repositorio
`ChristopherIsaacR/CRM-ROCAL`.

Este repositorio arrancó desde una copia de ese código, así que su historial de
commits no quedó en la rama principal. Para que no se perdiera, sus ocho
commits originales están conservados aquí en la etiqueta **`historia-original`**:

    git log historia-original

A partir de ahí, el trabajo se hizo en este repositorio, propiedad de
CONSULTORÍA Y CONSTRUCCIONES ROCAL.

## Estructura
- `public/`  frontend PWA (index.html, manifest, sw.js, íconos). Vercel lo sirve como estático.
- `api/index.py` entrada serverless de Vercel. `crm_app.py` API Flask (login, CRUD, cotizaciones, import/export).
- `vercel.json` rutas y cabeceras. `requirements.txt` dependencias.
- Sin `DATABASE_URL` usa SQLite local (`crm.db`); con `DATABASE_URL` usa Postgres.

## Desplegar en Vercel
1. Sube esta carpeta a un repositorio de GitHub (o usa `vercel` desde la terminal).
2. En vercel.com: Add New > Project > importa el repositorio (Framework: Other).
3. En el proyecto: Storage > Create Database > **Neon (Postgres)** > conéctala al proyecto.
   Esto agrega automáticamente `DATABASE_URL` / `POSTGRES_URL`.
4. Settings > Environment Variables, agrega:
   - `SECRET_KEY`  cadena larga aleatoria (`python -c "import secrets;print(secrets.token_hex(32))"`)
   - `CRM_ADMIN_EMAIL`  correo del administrador inicial
   - `CRM_ADMIN_PASSWORD`  contraseña inicial (8+ caracteres)
   - `CRM_DEMO=0`  (opcional) para no cargar datos de ejemplo

### Correo (opcional)

Para que el CRM pueda enviar correos hay que apuntarlo a un servidor SMTP que ya
tengas. Las credenciales van aquí, nunca en la base de datos:

   - `SMTP_HOST`  por ejemplo `smtp.gmail.com`
   - `SMTP_PORT`  `587` por omisión
   - `SMTP_USER`  la cuenta con la que te autenticas
   - `SMTP_PASS`  **contraseña de aplicación**, no la del correo. En Gmail se
     genera en la cuenta de Google con la verificación en dos pasos encendida.
   - `MAIL_FROM`  dirección desde la que sale el correo (si falta, usa `SMTP_USER`)
   - `MAIL_FROM_NAME`  nombre visible del remitente
   - `MAIL_REPLY_TO`  (opcional) a dónde contesta el cliente. Útil cuando el
     correo sale de una cuenta que no es la que la empresa quiere publicar:
     el destinatario ve el nombre de la empresa y su respuesta llega aquí.
   - `SMTP_TLS=0`  solo si tu servidor no usa STARTTLS

Sin estas variables el CRM funciona igual, pero la pantalla de enviar correo
avisa que no está configurado y el envío falla con un mensaje claro.
`GET /api/mail/estado` dice si quedó listo.
5. Deploy. La primera petición crea las tablas y el usuario administrador. Después del primer login
   cambia la contraseña en Mi cuenta y puedes quitar `CRM_ADMIN_PASSWORD`.
6. Abre la URL (HTTPS) y usa "Instalar app" del navegador para instalar la PWA.

## Local
    python -m venv venv && venv\Scripts\activate   (macOS/Linux: source venv/bin/activate)
    pip install -r requirements.txt
    python crm_app.py        -> http://localhost:8000   (SQLite; imprime la contraseña inicial)
Para probar contra Neon: `vercel env pull .env.local` y exporta `DATABASE_URL` antes de ejecutar.

## Entorno de pruebas

Producción y Preview comparten la base por omisión, así que probar en una rama
escribe en los datos de los clientes de verdad. Para separarlos:

1. En Neon, en el proyecto `neon-purple-button`, crea una **rama** de `main` y
   llámala `pruebas`. Copia su cadena de conexión **con `-pooler`** en el host.
2. Despersonalízala, porque una rama nace con los clientes reales dentro:

       $env:DATABASE_URL="<la cadena de la rama>"; C:\CRM-ROCAL\venv\Scripts\python.exe C:\CRM-ROCAL\scripts\preparar_pruebas.py

   El script muestra a qué servidor va a escribir, se niega a correr contra
   producción y pide confirmación antes de tocar nada.
3. En Vercel → Settings → Environment Variables, agrega `DATABASE_URL` con esa
   cadena **sólo en Preview**. El código prefiere `DATABASE_URL` sobre la
   `POSTGRES_URL` que pone la integración de Neon, así que gana la de la rama.
4. Si alguna variable ya existe, edítala con los tres puntos: el botón "Add" no
   sobreescribe.

Cómo se sabe en cuál estás:

- `GET /api/health` devuelve `entorno`.
- La aplicación pinta una **franja ámbar** arriba cuando no es producción.
- Fuera de producción **no sale ningún correo**: el envío se rechaza con un
  mensaje claro y queda registrado como error. Para mandar de verdad desde un
  entorno de pruebas hay que poner `MAIL_PERMITIR_PRUEBAS=1`.

El entorno se detecta solo con `VERCEL_ENV`, que Vercel pone en cada
despliegue; `CRM_ENTORNO` lo fuerza a mano cuando hace falta (en local, por
ejemplo).

## Respaldo
`.github/workflows/respaldo.yml` corre todos los días a las 02:00 de la Ciudad
de México, y también a mano desde la pestaña **Actions → Run workflow**. Saca
un CSV por tabla, los adjuntos tal cual en `adjuntos/` y un `RESUMEN.txt` con
los conteos, y lo deja como artefacto del repositorio.

Dos cosas que hay que saber:

- **El artefacto se borra a los 90 días** y vive en el mismo GitHub que el
  código. Un respaldo que vive junto a lo que respalda no es un respaldo: hay
  que bajar uno cada tanto y guardarlo fuera.
- **No se respaldan las contraseñas** (`users.pw` es un hash, no sirve para
  restaurar a nadie). Al restaurar, los usuarios se vuelven a dar de alta.

A mano, desde la raíz del proyecto:

```
DATABASE_URL="postgresql://..." python scripts/respaldo_db.py
```

## Límites conocidos
- Importar CSV: máx. 4 MB / 3000 filas por archivo (límite de Vercel). Sin conexión la app es de solo lectura.
- Adjuntos: máx. 4 MB por archivo, guardados dentro de la base de datos.
- `/api/state` manda todos los datos en cada carga: a miles de contactos hay que paginarlo.
