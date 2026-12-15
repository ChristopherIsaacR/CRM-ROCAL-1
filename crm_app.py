"""CRM ROCAL - backend Flask + SQLite. Uso: python app.py  ->  http://localhost:8000"""
import os, io, re, csv, json, smtplib, sqlite3, secrets
from email.message import EmailMessage
from datetime import datetime, timedelta
from flask import Flask, request, jsonify, session, g, send_from_directory, Response
from werkzeug.security import generate_password_hash, check_password_hash

BASE = os.path.dirname(os.path.abspath(__file__))
DB = os.environ.get("CRM_DB", os.path.join(BASE, "crm.db"))
DATABASE_URL = next((os.environ[k] for k in ("DATABASE_URL", "POSTGRES_URL", "POSTGRES_URL_NON_POOLING", "POSTGRES_PRISMA_URL", "DATABASE_URL_UNPOOLED") if os.environ.get(k)), None)
PG = bool(DATABASE_URL)          # Postgres (Vercel/Neon) si hay URL; si no, SQLite local
ON_VERCEL = bool(os.environ.get("VERCEL"))
# Vercel pone VERCEL_ENV solo: production, preview o development. Con eso basta
# para saber si esto es la instalacion de verdad o una copia de pruebas, sin
# tener que acordarse de configurar nada en cada despliegue.
ENTORNO = (os.environ.get("CRM_ENTORNO") or os.environ.get("VERCEL_ENV")
           or ("production" if ON_VERCEL else "local")).strip().lower()
ES_PRODUCCION = ENTORNO in ("production", "produccion")
if PG:
    import psycopg
    from psycopg.rows import dict_row
    IntegrityErr = psycopg.IntegrityError
else:
    IntegrityErr = sqlite3.IntegrityError


def secret_key():
    k = os.environ.get("SECRET_KEY")
    if k:
        return k
    if ON_VERCEL:
        raise RuntimeError("Falta la variable de entorno SECRET_KEY")
    f = os.path.join(BASE, ".secret")
    if not os.path.exists(f):
        with open(f, "w") as fh:
            fh.write(secrets.token_hex(32))
    return open(f).read().strip()


app = Flask(__name__, static_folder=os.path.join(BASE, "public"), static_url_path="")
app.secret_key = secret_key()
app.config.update(SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Lax", SESSION_COOKIE_SECURE=ON_VERCEL,
                  PERMANENT_SESSION_LIFETIME=timedelta(days=int(os.environ.get("CRM_SESION_DIAS", "365"))), MAX_CONTENT_LENGTH=4 * 1024 * 1024)


class Conn:
    """Envoltorio mínimo: mismas consultas con '?' para SQLite y Postgres."""
    def __init__(s):
        if PG:
            s.c = psycopg.connect(DATABASE_URL, row_factory=dict_row, prepare_threshold=None)
        else:
            s.c = sqlite3.connect(DB)
            s.c.row_factory = sqlite3.Row
            s.c.execute("pragma foreign_keys=on")

    def x(s, sql, a=()):
        return s.c.execute(sql.replace("?", "%s") if PG else sql, tuple(a))

    def ins(s, sql, a=()):
        if PG:
            return s.x(sql + " returning id", a).fetchone()["id"]
        return s.x(sql, a).lastrowid

    def many(s, sql, rs):
        if PG:
            with s.c.cursor() as cur:
                cur.executemany(sql.replace("?", "%s"), rs)
        else:
            s.c.executemany(sql, rs)

    def one(s, sql, a=()):
        r = s.x(sql, a).fetchone()
        return dict(r) if r else None

    def all(s, sql, a=()):
        return [dict(r) for r in s.x(sql, a).fetchall()]

    def commit(s):
        s.c.commit()

    def close(s):
        s.c.close()


# tabla -> columnas editables (lista blanca)
T = {
    "contacts": "type company first last email phone cell position address cp country state city notes source assigned group_id extra".split(),
    "opps": "contact_id name kind stage projection currency assigned description priority expected prob extra".split(),
    "actions": "opp_id contact_id kind scheduled description assigned done result".split(),
    "notes": "contact_id text".split(),
    "products": "sku name line description price stock active".split(),
    "stages": "name type pos".split(),
    "sources": ["name"],
    "goals": "name start end target progress".split(),
    "schedules": "name start end days".split(),
    "mail_templates": "name subject body".split(),
    "groups": "name description".split(),
    "opp_types": "name description".split(),
    "fields": "entity name kind options required visible pos".split(),
    "quote_templates": "name header footer visible".split(),
    "worklists": "name filtro".split(),
    "campaigns": "name worklist_id kind action_kind description start end assigned status".split(),
    "autofollows": "name evento dias action_kind description template_id active".split(),
    "mailouts": "name template_id worklist_id estado".split(),
}
ADMIN_ONLY = {"stages", "sources", "schedules", "products", "goals", "mail_templates",
              "groups", "opp_types", "fields", "quote_templates", "campaigns",
              "autofollows", "mailouts"}
COLS = {"contacts": "type text default 'prospect',company,first,last,email,phone,cell,position,address,cp,country default 'México',state,city,notes,source,assigned integer,deleted integer default 0",
        "opps": "contact_id integer,name,kind default 'Venta',stage,projection real default 0,currency default 'MXN',assigned integer,description,priority default 'Normal',expected,prob",
        "actions": "opp_id integer,contact_id integer,kind,scheduled,description,assigned integer,done integer default 0,result",
        "notes": "contact_id integer,text,user_name",
        "products": "sku,name,line,description,price real default 0,stock integer default 0,active integer default 1",
        "stages": "name,type,pos integer",
        "sources": "name",
        "goals": "name,start,end,target real default 0,progress real default 0",
        "mail_templates": "name,subject,body",
        "schedules": "name,start,end,days",
        "quotes": "folio integer,title,contact_id integer,opp_id integer,stage default 'Enviada',total real,tax real default 0,currency default 'MXN',views integer default 0,template_id integer",
        "groups": "name,description",
        "opp_types": "name,description",
        # entity: client | prospect | opp. options: opciones separadas por salto de linea.
        "fields": "entity,name,kind default 'Texto',options,required integer default 0,visible integer default 1,pos integer default 0",
        "quote_templates": "name,header,footer,visible integer default 1",
        # filtro: JSON con los criterios; se evalua en el navegador, que ya tiene los contactos.
        "worklists": "name,filtro",
        "campaigns": "name,worklist_id integer,kind,action_kind,description,start,end,assigned integer,status default 'Borrador'",
        "autofollows": "name,evento,dias integer default 1,action_kind,description,template_id integer,active integer default 1",
        "mailouts": "name,template_id integer,worklist_id integer,estado default 'Borrador'"}


def now():
    return datetime.now().strftime("%Y-%m-%dT%H:%M:%S")


def db():
    if "db" not in g:
        g.db = Conn()
    return g.db


@app.teardown_appcontext
def close(_):
    d = g.pop("db", None)
    if d:
        d.close()


# Cabeceras de seguridad. En Vercel tambien van en vercel.json, porque los
# archivos estaticos no pasan por Flask; aqui cubren la API y el modo local.
# La CSP permite inline porque toda la app es un solo HTML con <script> y
# manejadores onclick; lo que bloquea es traer codigo de fuera y el iframe.
CSP = ("default-src 'self'; script-src 'self' 'unsafe-inline'; "
       "style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
       "connect-src 'self'; font-src 'self' data:; object-src 'none'; "
       "base-uri 'self'; form-action 'self'; frame-ancestors 'none'")


@app.errorhandler(413)
def muy_grande(_):
    """Sin esto el navegador recibe un HTML de Werkzeug y la app muestra "413"."""
    return jsonify(error="El archivo pasa de 4 MB. Comprímelo o súbelo en partes."), 413


@app.errorhandler(Exception)
def falla(e):
    from werkzeug.exceptions import HTTPException
    if isinstance(e, HTTPException):
        return e
    import traceback
    traceback.print_exc()
    if request.path.startswith("/api/"):
        return jsonify(error=f"Error interno del servidor ({type(e).__name__}): {str(e)[:120]}"), 500
    return "Error interno del servidor", 500


@app.after_request
def cabeceras(r):
    r.headers.setdefault("Content-Security-Policy", CSP)
    r.headers.setdefault("X-Content-Type-Options", "nosniff")
    r.headers.setdefault("X-Frame-Options", "DENY")
    r.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    r.headers.setdefault("Permissions-Policy", "geolocation=(), microphone=(), camera=()")
    if ON_VERCEL:
        r.headers.setdefault("Strict-Transport-Security", "max-age=63072000; includeSubDomains")
    return r


def rows(sql, *a):
    return db().all(sql, a)


def log(text):
    db().x("insert into log(text,created) values(?,?)", (text, now()))


def ddl(spec):
    out = []
    for col in spec.split(","):
        tk = col.split()
        n, r = tk[0], tk[1:]
        if not r or r[0] == "default":
            r = ["text"] + r
        if r[0] == "real":
            r[0] = "double precision"
        out.append(f'"{n}" ' + " ".join(r))
    return ",".join(out)


_ready = False


def init():
    global _ready
    if _ready:
        return
    c = Conn()
    pk = "serial primary key" if PG else "integer primary key autoincrement"
    for t, cols in COLS.items():
        c.x(f"create table if not exists {t}(id {pk},{ddl(cols)},created text,updated text)")
    c.x(f"create table if not exists quote_items(id {pk},quote_id integer references quotes(id) on delete cascade,product_id integer,name text,price double precision,discount double precision,qty double precision)")
    c.x(f"create table if not exists users(id {pk},name text,email text unique,pw text,role text default 'vendedor',active integer default 1,phone text,cell text,created text)")
    c.x(f"create table if not exists log(id {pk},text text,created text)")
    c.x(f"create table if not exists login_fails(id {pk},email text,ip text,created text)")
    blob = "bytea" if PG else "blob"
    c.x(f"create table if not exists files(id {pk},contact_id integer,opp_id integer,name text,"
        f"mime text,size integer,data {blob},uploaded_by integer,created text)")
    c.x("create index if not exists i_f on files(contact_id)")
    c.x(f"create table if not exists emails(id {pk},contact_id integer,quote_id integer,para text,"
        f"asunto text,cuerpo text,estado text,error text,sent_by integer,created text)")
    c.x("create index if not exists i_e on emails(created)")
    # "create table if not exists" no agrega columnas a una tabla que ya existe.
    # Se pregunta antes de agregar, para no romper la transacción en Postgres.
    for tabla, col, tipo in [("quotes", "tax", "double precision default 0"),
                             ("quotes", "template_id", "integer"),
                             ("contacts", "group_id", "integer"),
                             ("contacts", "extra", "text"),
                             ("opps", "extra", "text"),
                             ("actions", "campaign_id", "integer"),
                             ("actions", "autofollow_id", "integer"),
                             ("emails", "mailout_id", "integer")]:
        if PG:
            hay = c.one("select 1 as n from information_schema.columns where table_name=? and column_name=?", (tabla, col))
        else:
            hay = any(r["name"] == col for r in c.all(f"pragma table_info({tabla})"))
        if not hay:
            c.x(f'alter table {tabla} add column "{col}" {tipo}')
            c.commit()
    c.x("create index if not exists i_c on contacts(type,deleted)")
    c.x("create index if not exists i_a on actions(done,scheduled)")
    c.x("create index if not exists i_lf on login_fails(created)")
    if not c.one("select 1 as n from users"):
        pw = os.environ.get("CRM_ADMIN_PASSWORD")
        if not pw:
            if PG:
                raise RuntimeError("Define CRM_ADMIN_PASSWORD (8+ caracteres) para crear el usuario inicial")
            pw = secrets.token_urlsafe(9)
            print(f"\n*** Contraseña inicial generada: {pw} ***\n")
        mail = os.environ.get("CRM_ADMIN_EMAIL", "ccrocal@gmail.com").strip().lower()
        n = now()
        c.x("insert into users(name,email,pw,role,created) values(?,?,?,?,?)", (os.environ.get("CRM_ADMIN_NAME", "LUIS ROMERO"), mail, generate_password_hash(pw), "admin", n))
        print(f"Usuario inicial: {mail}")
        for i, (s, ty) in enumerate([("Consultoría", "Seguimiento"), ("Seguimiento", "Seguimiento"), ("Envío de Cotización", "Seguimiento"), ("Anticipo y firma de contrato", "Seguimiento"), ("Ejecución del servicio", "Seguimiento"), ("Servicio Post Venta", "Seguimiento"), ("Completado", "Completado"), ("Seguimiento Largo Plazo", "Seguimiento"), ("No interesado", "Fallido"), ("Sin Contacto", "Fallido")]):
            c.x("insert into stages(name,type,pos,created,updated) values(?,?,?,?,?)", (s, ty, i, n, n))
        for s in ["Referido", "Prospectado", "Página Web", "Facebook", "Tik Tok", "Instagram", "WhatsApp", "Youtube"]:
            c.x("insert into sources(name,created,updated) values(?,?,?)", (s, n, n))
        for a in [("Matutino", "09:00:00", "14:00:00", "De Lunes a Sábado"), ("Vespertino", "15:00:00", "17:00:00", "De Lunes a Sábado")]:
            c.x('insert into schedules(name,"start","end",days,created,updated) values(?,?,?,?,?,?)', (*a, n, n))
        if os.environ.get("CRM_DEMO", "1") != "0":
            for co, ph in [("Constructora Ing. Pablo Salas", ""), ("Tecnica 52", "2462073556"), ("Jardin de niños Adolfo López Mateos", ""), ("Jardin de niños Alvaro Obregon", "221569417"), ("Reyes Monarca Zahuantitla", ""), ("Lic Alan Montes", ""), ("Maru", ""), ("lavador de gases", "2383034656")]:
                c.x("insert into contacts(type,company,phone,assigned,created,updated) values('prospect',?,?,1,?,?)", (co, ph, n, n))
            for co, em, ph in [("Cobat", "", "2481037895"), ("Carolina Hernandez", "", "2224912766"), ("INCREMENTA CRM", "clientes1@incrementacrm.com.mx", "3311331133"), ("PARTICULAR", "", "")]:
                c.x("insert into contacts(type,company,email,phone,assigned,created,updated) values('client',?,?,?,1,?,?)", (co, em, ph, n, n))
            for cid in (1, 2):
                c.x("insert into opps(contact_id,name,stage,assigned,description,created,updated) values(?,?,?,1,?,?,?)", (cid, "Seguimiento a cliente", "Seguimiento", "Contactar al prospecto para darle más información.", n, n))
                c.x("insert into actions(opp_id,contact_id,kind,scheduled,description,assigned,created,updated) values(?,?,?,?,?,1,?,?)", (cid, cid, "Llamada" if cid == 2 else "WhatsApp", (datetime.now() - timedelta(days=14)).strftime("%Y-%m-%dT09:00:00"), "Seguimiento al prospecto.", n, n))
            for p in [("BASE DE DATOS BIMSA ACTIVECOST COMPLETA", 300), ("BASE DE DATOS SCT", 300), ("BASE DE DATOS COMPLETA PRISMA MASTER", 400)]:
                c.x("insert into products(name,price,created,updated) values(?,?,?,?)", (*p, n, n))
    c.commit()
    c.close()
    _ready = True


@app.before_request
def guard():
    if request.path.startswith("/api/"):
        if ON_VERCEL and not PG:
            return jsonify(error="Falta DATABASE_URL: conecta la base Neon al proyecto o agrégala en Environment Variables y haz Redeploy"), 500
        try:
            init()
        except Exception as e:
            import traceback
            traceback.print_exc()
            return jsonify(error=f"Error de base de datos ({type(e).__name__}): {str(e)[:150]}"), 500
        if request.path not in ("/api/login", "/api/health") and "uid" not in session:
            return jsonify(error="No autenticado"), 401


def me():
    return db().one("select id,name,email,role from users where id=? and active=1", (session.get("uid"),))


def admin():
    u = me()
    return bool(u and u["role"] == "admin")


# --- Aislamiento por vendedor ---------------------------------------------
# El administrador ve y toca todo. El vendedor solo lo que tiene asignado.
# Las tablas de catálogo (productos, etapas, fuentes…) las ven todos: ya están
# protegidas para escritura por ADMIN_ONLY.
OWNED = {"contacts", "opps", "actions"}


def owner_of(t, i):
    """A quién está asignado el registro, o None si la tabla no se reparte."""
    if t not in OWNED:
        return None
    r = db().one(f"select assigned from {t} where id=?", (i,))
    return r["assigned"] if r else None


def can_touch(t, i):
    """¿El usuario de la sesión puede editar o borrar este registro?"""
    if t not in OWNED or admin():
        return True
    return owner_of(t, i) == session.get("uid")


def host_db():
    """Sólo el servidor, nunca el usuario ni la contraseña."""
    try:
        return DATABASE_URL.split("@", 1)[1].split("/", 1)[0]
    except (AttributeError, IndexError):
        return ""


@app.get("/api/health")
def health():
    d = {"ok": 1, "db": "postgres" if PG else "sqlite", "entorno": ENTORNO}
    if not ES_PRODUCCION:
        # Fuera de produccion dice a que base le esta pegando: sin esto, saber
        # si un preview quedo apuntando a la rama o a los datos reales es adivinar.
        d["host"] = host_db()
        d["pooler"] = "-pooler" in host_db()
        # Cuantos usuarios ve ESTE entorno. Sirve para saber, desde el
        # navegador y sin contrasenas, si la cuenta que acabas de crear cayo
        # en esta base o en la otra. Nunca los correos: esta direccion es
        # publica fuera de produccion.
        try:
            d["base"] = db().one("select current_database() as n")["n"] if PG else "sqlite"
            d["usuarios"] = db().one("select count(*) as n from users")["n"]
            d["ultimo_usuario"] = db().one("select max(created) as c from users")["c"]
        except Exception as e:
            d["error_base"] = type(e).__name__
    return jsonify(d)


@app.get("/")
def index():
    return send_from_directory(app.static_folder, "index.html")


# --- Freno a la fuerza bruta -----------------------------------------------
# En serverless no hay memoria entre peticiones, asi que los intentos fallidos
# se guardan en la base. La ventana se mueve sola: no hay que desbloquear nada.
VENTANA_MIN = 15      # minutos que se miran hacia atras
TOPE_CORREO = 8       # fallos por correo antes de frenar
TOPE_IP = 20          # fallos por IP antes de frenar (varios correos a la vez)


def ip_cliente():
    fwd = request.headers.get("X-Forwarded-For", "")
    return (fwd.split(",")[0].strip() if fwd else request.remote_addr or "?")[:45]


def desde():
    return (datetime.now() - timedelta(minutes=VENTANA_MIN)).strftime("%Y-%m-%dT%H:%M:%S")


def frenado(correo, ip):
    d = desde()
    if db().one("select count(*) as n from login_fails where email=? and created>=?", (correo, d))["n"] >= TOPE_CORREO:
        return True
    return db().one("select count(*) as n from login_fails where ip=? and created>=?", (ip, d))["n"] >= TOPE_IP


@app.post("/api/login")
def login():
    j = request.get_json(silent=True) or {}
    correo = (j.get("email") or "").strip().lower()
    ip = ip_cliente()
    if frenado(correo, ip):
        return jsonify(error=f"Demasiados intentos fallidos. Espera {VENTANA_MIN} minutos e intenta de nuevo."), 429
    u = db().one("select * from users where email=? and active=1", (correo,))
    if not u or not check_password_hash(u["pw"], clave_de(j)):
        db().x("insert into login_fails(email,ip,created) values(?,?,?)", (correo[:120], ip, now()))
        db().commit()
        return jsonify(error="Credenciales incorrectas"), 401
    # Entro bien: se borra su historial de fallos y de paso lo viejo de todos.
    db().x("delete from login_fails where email=? or created<?", (correo, desde()))
    db().commit()
    session.clear()
    session.permanent = True
    session["uid"] = u["id"]
    return jsonify(id=u["id"], name=u["name"], email=u["email"], role=u["role"])


@app.post("/api/logout")
def logout():
    session.clear()
    return jsonify(ok=1)


@app.get("/api/me")
def whoami():
    u = me()
    if not u:
        return jsonify(error="No autenticado"), 401
    d = dict(u)
    d["entorno"] = ENTORNO           # el aviso de "esto es pruebas" sale de aqui
    return jsonify(d)


@app.put("/api/profile")
def profile():
    j = request.get_json(silent=True) or {}
    name = (j.get("name") or "").strip()
    email = (j.get("email") or "").strip().lower()
    if not name or "@" not in email:
        return jsonify(error="Nombre y un correo válido son requeridos"), 400
    try:
        db().x("update users set name=?,email=?,phone=?,cell=? where id=?", (name, email, (j.get("phone") or "").strip(), (j.get("cell") or "").strip(), session["uid"]))
        db().commit()
    except IntegrityErr:
        return jsonify(error="Ese correo ya está en uso"), 400
    return jsonify(ok=1)


def clave_de(j):
    """La contraseña sin espacios ni saltos de línea a los lados.

    Casi siempre llega pegada desde WhatsApp, un correo o una nota, y ahí se
    cuela un espacio al final que nadie ve. Guardada con ese espacio, la cuenta
    sólo entra pegando exactamente lo mismo: tecleada a mano falla siempre, en
    cualquier aparato, y parece un problema del dispositivo o del servidor.
    Por eso se recorta igual al guardarla y al comprobarla.
    """
    return (j.get("password") or "").strip()


def admins_left(exclude=None):
    return db().one("select count(*) as n from users where role='admin' and active=1 and id<>?", (exclude or 0,))["n"]


@app.put("/api/users/<int:i>")
def user_edit(i):
    if not admin():
        return jsonify(error="Solo administradores"), 403
    j = request.get_json(silent=True) or {}
    u = db().one("select * from users where id=?", (i,))
    if not u:
        return jsonify(error="Usuario no encontrado"), 404
    name = (j.get("name") or u["name"]).strip()
    email = (j.get("email") or u["email"]).strip().lower()
    role = j.get("role") if j.get("role") in ("admin", "vendedor") else u["role"]
    active = int(j.get("active", u["active"]))
    if (role != "admin" or not active) and u["role"] == "admin" and u["active"] and admins_left(i) == 0:
        return jsonify(error="Debe quedar al menos un administrador activo"), 400
    pw = u["pw"]
    clave = clave_de(j)
    if clave:
        if len(clave) < 8:
            return jsonify(error="La contraseña debe tener 8+ caracteres"), 400
        pw = generate_password_hash(clave)
    try:
        db().x("update users set name=?,email=?,role=?,active=?,pw=? where id=?", (name, email, role, active, pw, i))
        db().commit()
    except IntegrityErr:
        return jsonify(error="Ese correo ya está en uso"), 400
    return jsonify(ok=1)


@app.delete("/api/users/<int:i>")
def user_del(i):
    if not admin():
        return jsonify(error="Solo administradores"), 403
    if i == session["uid"]:
        return jsonify(error="No puedes eliminar tu propio usuario"), 400
    u = db().one("select * from users where id=?", (i,))
    if not u:
        return jsonify(error="Usuario no encontrado"), 404
    if u["role"] == "admin" and u["active"] and admins_left(i) == 0:
        return jsonify(error="Debe quedar al menos un administrador activo"), 400
    for t in ("contacts", "opps", "actions"):
        db().x(f"update {t} set assigned=? where assigned=?", (session["uid"], i))
    db().x("delete from users where id=?", (i,))
    log(f"Usuario eliminado: {u['name']}.")
    db().commit()
    return jsonify(ok=1)


@app.post("/api/reassign")
def reassign():
    if not admin():
        return jsonify(error="Solo administradores"), 403
    j = request.get_json(silent=True) or {}
    a, b = int(j.get("from") or 0), int(j.get("to") or 0)
    if not a or not b or a == b:
        return jsonify(error="Elige dos usuarios distintos"), 400
    for t in ("contacts", "opps", "actions"):
        db().x(f"update {t} set assigned=?,updated=? where assigned=?" if t != "actions" else "update actions set assigned=?,updated=? where assigned=? and done=0", (b, now(), a))
    db().commit()
    return jsonify(ok=1)


@app.post("/api/password")
def password():
    j = request.get_json(silent=True) or {}
    u = db().one("select * from users where id=?", (session["uid"],))
    if not check_password_hash(u["pw"], j.get("old") or "") or len(j.get("new") or "") < 8:
        return jsonify(error="Contraseña actual incorrecta o nueva menor a 8 caracteres"), 400
    db().x("update users set pw=? where id=?", (generate_password_hash(j["new"]), u["id"]))
    db().commit()
    return jsonify(ok=1)


@app.get("/api/state")
def state():
    jefe, uid = admin(), session["uid"]
    # El vendedor solo recibe su cartera; el admin, todo.
    suyo = "" if jefe else " and assigned=%d" % uid

    d = {}
    for t in T:
        if t == "contacts":
            vis = "" if jefe else (" and (assigned=%d or id in (select contact_id from actions where assigned=%d and done=0))" % (uid, uid))
            d[t] = rows(f"select * from contacts where deleted=0{vis} order by updated desc")
        elif t in OWNED:
            d[t] = rows(f"select * from {t} where 1=1{suyo} order by id")
        elif t == "stages":
            d[t] = rows("select * from stages order by pos")
        elif t == "notes":
            d[t] = rows("select * from notes order by id") if jefe else rows(
                "select n.* from notes n join contacts c on c.id=n.contact_id where c.assigned=? order by n.id", uid)
        else:
            d[t] = rows(f"select * from {t} order by id")

    q = ("select q.*,coalesce(nullif(c.company,''),trim(coalesce(c.first,'')||' '||coalesce(c.last,''))) as contact_name "
         "from quotes q left join contacts c on c.id=q.contact_id")
    d["quotes"] = rows(q + " order by q.id desc") if jefe else rows(
        q + " where c.assigned=? order by q.id desc", uid)

    # Los nombres de los compañeros hacen falta para asignar; el correo no.
    d["users"] = rows("select id,name,email,role,active,phone,cell from users") if jefe else [
        {"id": u["id"], "name": u["name"], "email": "", "role": u["role"], "active": u["active"], "phone": "", "cell": ""}
        for u in rows("select id,name,role,active from users")]

    d["log"] = rows("select * from log order by id desc limit 100") if jefe else []
    d["trash"] = rows(f"select * from contacts where deleted=1{suyo} order by updated desc")
    # Partidas de cotización: hacen falta para el reporte de productos.
    qi = ("select qi.* from quote_items qi join quotes q on q.id=qi.quote_id "
          "left join contacts c on c.id=q.contact_id")
    d["quote_items"] = rows(qi + " order by qi.id") if jefe else rows(
        qi + " where c.assigned=? order by qi.id", uid)
    # Adjuntos: solo la ficha, nunca el contenido. El archivo se baja por su URL.
    fa = ("select f.id,f.contact_id,f.opp_id,f.name,f.mime,f.size,f.uploaded_by,f.created "
          "from files f left join contacts c on c.id=f.contact_id")
    d["files"] = rows(fa + " order by f.id desc") if jefe else rows(
        fa + " where c.assigned=? order by f.id desc", uid)
    # Correos: la ficha, no el cuerpo, que puede ser largo.
    em = ("select e.id,e.contact_id,e.quote_id,e.mailout_id,e.para,e.asunto,e.estado,e.error,e.sent_by,e.created "
          "from emails e left join contacts c on c.id=e.contact_id")
    d["emails"] = rows(em + " order by e.id desc limit 300") if jefe else rows(
        em + " where e.sent_by=? order by e.id desc limit 300", uid)
    return jsonify(d)


@app.post("/api/contacts/<int:i>/restore")
def contact_restore(i):
    c = db().one("select id,company,first from contacts where id=? and deleted=1", (i,))
    if not c:
        return jsonify(error="No está en la papelera"), 404
    if not can_touch("contacts", i):
        return jsonify(error="Ese registro está asignado a otro usuario"), 403
    db().x("update contacts set deleted=0,updated=? where id=?", (now(), i))
    log(f"Restaurado de la papelera: “{c['company'] or c['first']}”.")
    db().commit()
    return jsonify(ok=1)


@app.delete("/api/contacts/<int:i>/purge")
def contact_purge(i):
    if not admin():
        return jsonify(error="Solo administradores"), 403
    c = db().one("select id,company,first from contacts where id=? and deleted=1", (i,))
    if not c:
        return jsonify(error="No está en la papelera"), 404
    for t in ("actions", "opps", "notes"):
        db().x(f"delete from {t} where contact_id=?", (i,))
    db().x("delete from contacts where id=?", (i,))
    log(f"Eliminado para siempre: “{c['company'] or c['first']}”.")
    db().commit()
    return jsonify(ok=1)


@app.post("/api/users")
def user_new():
    j = request.get_json(silent=True) or {}
    if not admin():
        return jsonify(error="Solo administradores"), 403
    clave = clave_de(j)
    if not j.get("name") or not j.get("email") or len(clave) < 8:
        return jsonify(error="Nombre, correo y contraseña (8+) requeridos"), 400
    try:
        i = db().ins("insert into users(name,email,pw,role,created) values(?,?,?,?,?)", (j["name"], j["email"].strip().lower(), generate_password_hash(clave), j.get("role") if j.get("role") in ("admin", "vendedor") else "vendedor", now()))
        db().commit()
    except IntegrityErr:
        return jsonify(error="Ese correo ya existe"), 400
    return jsonify(id=i)


def clean(t, j):
    return {k: j[k] for k in T[t] if k in j}


def qcols(d):
    return ",".join(f'"{k}"' for k in d)


def _tipos():
    """tabla -> {columna: tipo}, leído de COLS. Sirve para convertir lo que manda el navegador."""
    out = {}
    for t, spec in COLS.items():
        for col in spec.split(","):
            tk = col.split()
            out.setdefault(t, {})[tk[0]] = tk[1] if len(tk) > 1 and tk[1] != "default" else "text"
    out.setdefault("contacts", {})["group_id"] = "integer"
    return out


TIPOS = _tipos()


class Dato(ValueError):
    pass


def normaliza(t, d, crear):
    """Los formularios mandan todo como texto. SQLite lo perdona; Postgres no:
    un Grupo vacio ('') en una columna integer provocaba el error 500 al crear
    clientes. Aqui '' pasa a NULL (o se omite al crear), los numeros se
    convierten y los dict/list se guardan como JSON."""
    tipos = TIPOS.get(t, {})
    for k in list(d):
        tp, v = tipos.get(k, "text"), d[k]
        if tp in ("integer", "real"):
            if v is None or (isinstance(v, str) and not v.strip()):
                if crear:
                    del d[k]
                else:
                    d[k] = None
                continue
            try:
                d[k] = int(float(v)) if tp == "integer" else float(v)
            except (TypeError, ValueError):
                raise Dato(f"El campo «{k}» debe ser un número")
        elif isinstance(v, (dict, list)):
            d[k] = json.dumps(v, ensure_ascii=False)
    return d


@app.post("/api/<t>")
def create(t):
    if t not in T or (t in ADMIN_ONLY and not admin()):
        return jsonify(error="No permitido"), 403
    d = clean(t, request.get_json(silent=True) or {})
    try:
        normaliza(t, d, True)
    except Dato as e:
        return jsonify(error=str(e)), 400
    if t == "contacts" and not (d.get("company") or d.get("first")):
        return jsonify(error="El nombre es requerido"), 400
    if t in OWNED and not admin():
        d["assigned"] = session["uid"]  # el vendedor solo se asigna a sí mismo
    elif t in OWNED and not d.get("assigned"):
        d["assigned"] = session["uid"]  # el admin que no elige a nadie se queda el registro
    if t == "opps" and not d.get("stage"):
        # Sin etapa la lista pintaba "null" y los filtros no la encontraban.
        e = db().one("select name from stages order by pos,id limit 1")
        d["stage"] = e["name"] if e else "Seguimiento"
    if t == "notes":
        d["user_name"] = me()["name"]
    d["created"] = d["updated"] = now()
    i = db().ins(f"insert into {t}({qcols(d)}) values({','.join('?' * len(d))})", list(d.values()))
    who = me()["name"]
    if t == "contacts":
        log(f"Ha creado un nuevo {'cliente' if d.get('type') == 'client' else 'prospecto'} llamado “{d.get('company') or d.get('first')}” asignado a {who}.")
    elif t == "opps":
        log(f"{who} ha creado la oportunidad “{d.get('name')}”.")
    elif t == "actions":
        log(f"Ha agendado {d.get('kind')} para la oportunidad #{d.get('opp_id')}.")
    # Autofollows: el alta agenda sola el seguimiento que esté configurado.
    if t == "contacts":
        disparar("cliente_nuevo" if d.get("type") == "client" else "prospecto_nuevo", i)
    elif t == "opps" and d.get("contact_id"):
        disparar("oportunidad_nueva", int(d["contact_id"]), i)
    db().commit()
    return jsonify(id=i)


@app.put("/api/<t>/<int:i>")
def update(t, i):
    if t not in T or (t in ADMIN_ONLY and not admin()):
        return jsonify(error="No permitido"), 403
    if not can_touch(t, i):
        return jsonify(error="Ese registro está asignado a otro usuario"), 403
    d = clean(t, request.get_json(silent=True) or {})
    try:
        normaliza(t, d, False)
    except Dato as e:
        return jsonify(error=str(e)), 400
    if t in OWNED and not admin():
        d.pop("assigned", None)  # no puede pasárselo a otro ni quitárselo
    elif t in OWNED and "assigned" in d and not d["assigned"]:
        d.pop("assigned")        # un registro no puede quedar sin responsable
    old = db().one("select name from stages where id=?", (i,)) if t == "stages" else None
    etapa_antes = db().one("select stage,contact_id from opps where id=?", (i,)) if t == "opps" else None
    d["updated"] = now()
    db().x(f"update {t} set {','.join(chr(34) + k + chr(34) + '=?' for k in d)} where id=?", [*d.values(), i])
    if old and d.get("name") and d["name"] != old["name"]:
        db().x("update opps set stage=? where stage=?", (d["name"], old["name"]))
    if t == "contacts":
        log(f"Ha editado un prospecto/cliente (#{i}).")
    if etapa_antes and d.get("stage") and d["stage"] != etapa_antes["stage"]:
        disparar("cambio_etapa", etapa_antes["contact_id"], i)
    db().commit()
    return jsonify(ok=1)


@app.delete("/api/<t>/<int:i>")
def delete(t, i):
    if t not in T or (t in ADMIN_ONLY and not admin()):
        return jsonify(error="No permitido"), 403
    if not can_touch(t, i):
        return jsonify(error="Ese registro está asignado a otro usuario"), 403
    if t == "stages":
        st = db().one("select name from stages where id=?", (i,))
        if st and db().one("select count(*) as n from opps where stage=?", (st["name"],))["n"]:
            return jsonify(error="Hay oportunidades en esta etapa; muévelas antes de eliminarla"), 400
    if t == "contacts":
        db().x("update contacts set deleted=1,updated=? where id=?", (now(), i))
        log(f"Prospecto/cliente eliminado (#{i}).")
    else:
        db().x(f"delete from {t} where id=?", (i,))
    db().commit()
    return jsonify(ok=1)


def partidas(j):
    """Valida las partidas que manda el cliente. El precio SIEMPRE sale de la
    base: lo que venga en el JSON se ignora."""
    out = []
    for it in j.get("items") or []:
        p = db().one("select * from products where id=?", (it.get("product_id"),))
        if p:
            try:
                d = float(it.get("discount") or 0)
            except (TypeError, ValueError):
                d = 0.0
            try:
                q = float(it.get("qty") or 1)
            except (TypeError, ValueError):
                q = 1.0
            out.append((p["id"], p["name"], p["price"], max(0.0, min(100.0, d)), max(0.0, q)))
    return out


def impuesto(j):
    try:
        t = float(j.get("tax") or 0)
    except (TypeError, ValueError):
        t = 0.0
    return max(0.0, min(100.0, t))  # nunca baja ni invierte el total


def cotizacion_mia(i):
    """Las cotizaciones no tienen asignado propio: cuelgan de su cliente."""
    if admin():
        return True
    r = db().one("select c.assigned as a from quotes q left join contacts c on c.id=q.contact_id where q.id=?", (i,))
    return bool(r) and r["a"] == session.get("uid")


@app.post("/api/quotes")
def quote_new():
    j = request.get_json(silent=True) or {}
    items = partidas(j)
    if not items or not j.get("contact_id"):
        return jsonify(error="Cliente y al menos un producto requeridos"), 400
    tax = impuesto(j)
    sub = sum(p * q * (1 - d / 100) for _, _, p, d, q in items)
    total = round(sub * (1 + tax / 100), 2)
    folio = db().one("select coalesce(max(folio),0)+1 as n from quotes")["n"]
    n = now()
    q = db().ins("insert into quotes(folio,title,contact_id,opp_id,total,tax,created,updated) values(?,?,?,?,?,?,?,?)", (folio, j.get("title") or f"Cotización {folio}", j["contact_id"], j.get("opp_id"), total, tax, n, n))
    db().many("insert into quote_items(quote_id,product_id,name,price,discount,qty) values(?,?,?,?,?,?)", [(q, *it) for it in items])
    log(f"Ha creado la cotización #{folio}.")
    db().commit()
    return jsonify(id=q, folio=folio, total=total)


@app.put("/api/quotes/<int:i>")
def quote_edit(i):
    q = db().one("select * from quotes where id=?", (i,))
    if not q:
        return jsonify(error="Cotización no encontrada"), 404
    if not cotizacion_mia(i):
        return jsonify(error="Esa cotización es de otro usuario"), 403
    j = request.get_json(silent=True) or {}
    # Cambiar de plantilla no toca las partidas: llega solo ese dato.
    if "template_id" in j and "items" not in j:
        t = j.get("template_id")
        db().x("update quotes set template_id=?,updated=? where id=?", (int(t) if t else None, now(), i))
        db().commit()
        return jsonify(ok=1)
    items = partidas(j)
    if not items:
        return jsonify(error="Deja al menos un producto"), 400
    tax = impuesto(j)
    sub = sum(p * c * (1 - d / 100) for _, _, p, d, c in items)
    total = round(sub * (1 + tax / 100), 2)
    db().x("update quotes set title=?,contact_id=?,opp_id=?,total=?,tax=?,updated=? where id=?",
           (j.get("title") or q["title"], j.get("contact_id") or q["contact_id"], j.get("opp_id") or q["opp_id"], total, tax, now(), i))
    db().x("delete from quote_items where quote_id=?", (i,))
    db().many("insert into quote_items(quote_id,product_id,name,price,discount,qty) values(?,?,?,?,?,?)", [(i, *it) for it in items])
    log(f"Ha editado la cotización #{q['folio']}.")
    db().commit()
    return jsonify(ok=1, total=total)


@app.delete("/api/quotes/<int:i>")
def quote_del(i):
    q = db().one("select * from quotes where id=?", (i,))
    if not q:
        return jsonify(error="Cotización no encontrada"), 404
    if not cotizacion_mia(i):
        return jsonify(error="Esa cotización es de otro usuario"), 403
    db().x("delete from quote_items where quote_id=?", (i,))
    db().x("delete from quotes where id=?", (i,))
    log(f"Ha eliminado la cotización #{q['folio']}.")
    db().commit()
    return jsonify(ok=1)


@app.post("/api/quotes/<int:i>/stage")
def quote_stage(i):
    if not cotizacion_mia(i):
        return jsonify(error="Esa cotización es de otro usuario"), 403
    st = (request.get_json(silent=True) or {}).get("stage")
    if st not in ("Enviada", "Aprobada", "Rechazada"):
        return jsonify(error="Etapa inválida"), 400
    db().x("update quotes set stage=?,updated=? where id=?", (st, now(), i))
    db().commit()
    return jsonify(ok=1)


@app.get("/api/export")
def export():
    cols = "type company first last email phone cell position address cp country state city source notes".split()
    o = io.StringIO()
    w = csv.writer(o)
    w.writerow(cols)
    for r in rows("select * from contacts where deleted=0"):
        w.writerow([r[c] for c in cols])
    return Response("\ufeff" + o.getvalue(), mimetype="text/csv", headers={"Content-Disposition": "attachment; filename=clientes_prospectos.csv"})


@app.post("/api/import")
def import_csv():
    f = request.files.get("file")
    if not f:
        return jsonify(error="Archivo requerido"), 400
    rd = csv.DictReader(io.StringIO(f.read().decode("utf-8-sig", "replace")))
    n, k = now(), 0
    for r in rd:
        d = {c: (r.get(c) or "").strip() for c in T["contacts"] if c in r}
        if not (d.get("company") or d.get("first")):
            continue
        d["type"] = "client" if d.get("type") == "client" else "prospect"
        d["assigned"] = session["uid"]
        d["created"] = d["updated"] = n
        db().x(f"insert into contacts({qcols(d)}) values({','.join('?' * len(d))})", list(d.values()))
        k += 1
        if k >= 3000:
            break
    log(f"Importación: {k} registros.")
    db().commit()
    return jsonify(imported=k)


# --- Correo -----------------------------------------------------------------
# El CRM no trae servidor de correo: se apoya en uno que ya tengas (Gmail,
# Outlook, el de tu hosting). Las credenciales van en variables de entorno,
# nunca en la base, para que ningún administrador del CRM las pueda leer.
def mail_cfg():
    return {"host": (os.environ.get("SMTP_HOST") or "").strip(),
            "port": int(os.environ.get("SMTP_PORT") or 587),
            "user": (os.environ.get("SMTP_USER") or "").strip(),
            # Se recorta porque al copiar la contrasena de aplicacion de
            # Google casi siempre se cuela un espacio al final, y ese espacio
            # daria un error de autenticacion que parece contrasena mala.
            "pw": (os.environ.get("SMTP_PASS") or "").strip(),
            "de": (os.environ.get("MAIL_FROM") or os.environ.get("SMTP_USER") or "").strip(),
            "nombre": os.environ.get("MAIL_FROM_NAME") or "CONSULTORÍA Y CONSTRUCCIONES ROCAL",
            # A donde contesta el cliente. Sirve cuando el correo sale de una
            # cuenta que no es la que la empresa quiere publicar.
            "responder": (os.environ.get("MAIL_REPLY_TO") or "").strip(),
            "tls": (os.environ.get("SMTP_TLS") or "1") != "0"}


def mandar_correo(para, asunto, cuerpo):
    """Devuelve None si salió bien, o el texto del error."""
    c = mail_cfg()
    if not c["host"] or not c["de"]:
        return "El correo no está configurado. Faltan SMTP_HOST y MAIL_FROM."
    if not ES_PRODUCCION and (os.environ.get("MAIL_PERMITIR_PRUEBAS") or "") != "1":
        return (f"Entorno de pruebas ({ENTORNO}): no se manda correo de verdad. "
                "Pon MAIL_PERMITIR_PRUEBAS=1 si de veras quieres enviarlo.")
    m = EmailMessage()
    m["From"] = f'{c["nombre"]} <{c["de"]}>'
    m["To"] = para
    m["Subject"] = asunto
    if c["responder"]:
        m["Reply-To"] = c["responder"]
    m.set_content("Este mensaje necesita un lector de correo que muestre HTML.")
    m.add_alternative(cuerpo, subtype="html")
    try:
        with smtplib.SMTP(c["host"], c["port"], timeout=20) as s:
            if c["tls"]:
                s.starttls()
            if c["user"]:
                s.login(c["user"], c["pw"])
            s.send_message(m)
        return None
    except Exception as e:                      # se guarda tal cual para poder diagnosticar
        return f"{type(e).__name__}: {str(e)[:180]}"


@app.get("/api/mail/estado")
def mail_estado():
    c = mail_cfg()
    return jsonify(listo=bool(c["host"] and c["de"]), de=c["de"], nombre=c["nombre"],
                   responder=c["responder"])


@app.post("/api/emails")
def email_send():
    j = request.get_json(silent=True) or {}
    para = (j.get("to") or "").strip()
    asunto = (j.get("subject") or "").strip()
    cuerpo = j.get("body") or ""
    cid = j.get("contact_id")
    if "@" not in para:
        return jsonify(error="Falta un correo válido del destinatario"), 400
    if not asunto:
        return jsonify(error="Ponle asunto al correo"), 400
    if cid and not can_touch("contacts", int(cid)):
        return jsonify(error="Ese contacto es de otro usuario"), 403
    err = mandar_correo(para, asunto, cuerpo)
    i = db().ins("insert into emails(contact_id,quote_id,para,asunto,cuerpo,estado,error,sent_by,created) "
                 "values(?,?,?,?,?,?,?,?,?)",
                 (int(cid) if cid else None, int(j["quote_id"]) if j.get("quote_id") else None,
                  para[:160], asunto[:200], cuerpo, "error" if err else "enviado", err,
                  session["uid"], now()))
    if err:
        db().commit()
        return jsonify(error=f"No se pudo enviar. {err}", id=i), 502
    log(f"Ha enviado un correo a {para}: “{asunto}”.")
    db().commit()
    return jsonify(id=i, ok=1)


# --- Campañas, autofollows y email marketing --------------------------------
# El filtro de una worklist se evalúa en el navegador, que ya tiene todos los
# contactos que el usuario puede ver. Aquí sólo llegan los ids ya elegidos, y
# se vuelven a revisar uno por uno: nadie toca cartera ajena mandando ids a mano.
LIMITE_LOTE = 25          # correos por petición, para no agotar el tiempo de Vercel
TOPE_ACCIONES = 500       # tope de actividades que crea una campaña de una vez


def mios(ids):
    """Deja sólo los contactos que existen y que el usuario puede tocar."""
    salida = []
    for x in ids or []:
        try:
            i = int(x)
        except (TypeError, ValueError):
            continue
        if can_touch("contacts", i) and db().one("select 1 as n from contacts where id=? and deleted=0", (i,)):
            salida.append(i)
    return salida


def rellenar(txt, c):
    """Cambia {{nombre}}, {{empresa}} y {{yo}} por lo del contacto."""
    nombre = (c["first"] or "").strip() or (c["company"] or "")
    val = {"nombre": nombre, "empresa": c["company"] or "", "yo": me()["name"]}
    out = str(txt or "")
    for k, v in val.items():
        if v:
            out = re.sub(r"\{\{\s*%s\s*\}\}" % k, v, out, flags=re.I)
    return out


@app.post("/api/campaigns/<int:i>/run")
def campaign_run(i):
    """Crea una actividad por contacto, repartidas entre las fechas de la campaña."""
    ca = db().one("select * from campaigns where id=?", (i,))
    if not ca:
        return jsonify(error="Campaña no encontrada"), 404
    ids = mios((request.get_json(silent=True) or {}).get("contact_ids"))
    if not ids:
        return jsonify(error="La worklist no trajo ningún contacto tuyo"), 400
    if len(ids) > TOPE_ACCIONES:
        return jsonify(error=f"Son {len(ids)} contactos y el tope es {TOPE_ACCIONES}. Acota la worklist."), 400
    try:
        ini = datetime.strptime((ca["start"] or "")[:10], "%Y-%m-%d")
    except ValueError:
        ini = datetime.now()
    try:
        fin = datetime.strptime((ca["end"] or "")[:10], "%Y-%m-%d")
    except ValueError:
        fin = ini + timedelta(days=7)
    dias = max(0, (fin - ini).days)
    quien = ca["assigned"] or session["uid"]
    if not admin():
        quien = session["uid"]       # el vendedor sólo se agenda a sí mismo
    n = now()
    for k, cid in enumerate(ids):
        salto = (dias * k // (len(ids) - 1)) if len(ids) > 1 else 0
        cuando = (ini + timedelta(days=salto)).strftime("%Y-%m-%dT09:00:00")
        db().x("insert into actions(contact_id,kind,scheduled,description,assigned,done,campaign_id,created,updated) "
               "values(?,?,?,?,?,0,?,?,?)",
               (cid, ca["action_kind"] or "Llamada", cuando,
                ca["description"] or ca["name"], quien, i, n, n))
    db().x("update campaigns set status=?,updated=? where id=?", ("En curso", n, i))
    log(f"Ha ejecutado la campaña “{ca['name']}”: {len(ids)} actividades.")
    db().commit()
    return jsonify(ok=1, creadas=len(ids))


@app.post("/api/mailouts/<int:i>/send")
def mailout_send(i):
    """Manda un lote. El navegador vuelve a llamar hasta que no queden pendientes."""
    mo = db().one("select * from mailouts where id=?", (i,))
    if not mo:
        return jsonify(error="Envío no encontrado"), 404
    pl = db().one("select * from mail_templates where id=?", (mo["template_id"],))
    if not pl:
        return jsonify(error="Ese envío no tiene plantilla de correo"), 400
    cfg = mail_cfg()
    if not (cfg["host"] and cfg["de"]):
        return jsonify(error="El correo no está configurado en el servidor"), 400
    ids = mios((request.get_json(silent=True) or {}).get("contact_ids"))
    hechos = {r["contact_id"] for r in rows("select distinct contact_id from emails where mailout_id=?", i)}
    pend = [c for c in ids if c not in hechos]
    enviados = fallidos = sincorreo = 0
    n = now()
    for cid in pend[:LIMITE_LOTE]:
        c = db().one("select * from contacts where id=?", (cid,))
        para = (c["email"] or "").strip()
        if "@" not in para:
            sincorreo += 1
            continue
        err = mandar_correo(para, rellenar(pl["subject"], c), rellenar(pl["body"], c))
        db().x("insert into emails(contact_id,para,asunto,cuerpo,estado,error,sent_by,mailout_id,created) "
               "values(?,?,?,?,?,?,?,?,?)",
               (cid, para[:160], rellenar(pl["subject"], c)[:200], rellenar(pl["body"], c),
                "error" if err else "enviado", err, session["uid"], i, n))
        if err:
            fallidos += 1
        else:
            enviados += 1
    quedan = max(0, len(pend) - LIMITE_LOTE)
    db().x("update mailouts set estado=?,updated=? where id=?",
           ("En curso" if quedan else "Terminado", n, i))
    if not quedan:
        log(f"Ha terminado el envío “{mo['name']}”.")
    db().commit()
    return jsonify(ok=1, enviados=enviados, fallidos=fallidos, sincorreo=sincorreo, quedan=quedan)


def disparar(evento, contact_id, opp_id=None):
    """Agenda las actividades de los autofollows activos para este evento."""
    reglas = rows("select * from autofollows where active=1 and evento=?", evento)
    n = now()
    for r in reglas:
        try:
            dias = int(r["dias"] or 0)
        except (TypeError, ValueError):
            dias = 0
        cuando = (datetime.now() + timedelta(days=dias)).strftime("%Y-%m-%dT09:00:00")
        db().x("insert into actions(opp_id,contact_id,kind,scheduled,description,assigned,done,autofollow_id,created,updated) "
               "values(?,?,?,?,?,?,0,?,?,?)",
               (opp_id, contact_id, r["action_kind"] or "Llamada", cuando,
                r["description"] or r["name"], session.get("uid"), r["id"], n, n))
    return len(reglas)


# --- Archivos adjuntos ------------------------------------------------------
# Se guardan en la base, no en disco: el disco de Vercel se borra en cada
# despliegue. Sirve para contratos y PDFs; para fotos de obra conviene un
# almacenamiento aparte, porque el plan de Neon tiene poco espacio.
MAX_ARCHIVO = 4 * 1024 * 1024          # Vercel corta el cuerpo cerca de 4.5 MB
EXT_OK = {"pdf": "application/pdf", "doc": "application/msword",
          "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
          "xls": "application/vnd.ms-excel",
          "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
          "png": "image/png", "jpg": "image/jpeg", "jpeg": "image/jpeg",
          "txt": "text/plain", "csv": "text/csv", "zip": "application/zip",
          "dwg": "application/acad"}


def archivo_mio(i):
    """Un adjunto es tuyo si su contacto es tuyo."""
    if admin():
        return True
    r = db().one("select c.assigned as a from files f left join contacts c on c.id=f.contact_id where f.id=?", (i,))
    return bool(r) and r["a"] == session.get("uid")


@app.post("/api/files")
def file_up():
    f = request.files.get("file")
    if not f or not f.filename:
        return jsonify(error="Elige un archivo"), 400
    cid = request.form.get("contact_id")
    if not cid:
        return jsonify(error="Falta a quién pertenece el archivo"), 400
    if not can_touch("contacts", int(cid)):
        return jsonify(error="Ese contacto es de otro usuario"), 403
    ext = f.filename.rsplit(".", 1)[-1].lower() if "." in f.filename else ""
    if ext not in EXT_OK:
        return jsonify(error=f"No se permiten archivos .{ext or '?'}. Sí: " + ", ".join(sorted(EXT_OK))), 400
    datos = f.read(MAX_ARCHIVO + 1)
    if len(datos) > MAX_ARCHIVO:
        return jsonify(error=f"El archivo pasa de {MAX_ARCHIVO // 1024 // 1024} MB"), 400
    if not datos:
        return jsonify(error="El archivo está vacío"), 400
    nombre = os.path.basename(f.filename)[:160]
    i = db().ins("insert into files(contact_id,opp_id,name,mime,size,data,uploaded_by,created) values(?,?,?,?,?,?,?,?)",
                 (int(cid), int(request.form.get("opp_id") or 0) or None, nombre, EXT_OK[ext],
                  len(datos), datos, session["uid"], now()))
    log(f"Ha subido el archivo “{nombre}”.")
    db().commit()
    return jsonify(id=i, name=nombre, size=len(datos))


@app.get("/api/files/<int:i>")
def file_down(i):
    if not archivo_mio(i):
        return jsonify(error="Ese archivo es de otro usuario"), 403
    r = db().one("select name,mime,data from files where id=?", (i,))
    if not r:
        return jsonify(error="Archivo no encontrado"), 404
    datos = r["data"]
    datos = bytes(datos) if datos is not None else b""
    # Siempre como descarga: asi un PDF o una imagen no se ejecutan en la pagina.
    nombre = r["name"].replace('"', "")
    return Response(datos, mimetype=r["mime"] or "application/octet-stream",
                    headers={"Content-Disposition": f'attachment; filename="{nombre}"',
                             "Cache-Control": "no-store"})


@app.delete("/api/files/<int:i>")
def file_del(i):
    if not archivo_mio(i):
        return jsonify(error="Ese archivo es de otro usuario"), 403
    r = db().one("select name from files where id=?", (i,))
    if not r:
        return jsonify(error="Archivo no encontrado"), 404
    db().x("delete from files where id=?", (i,))
    log(f"Ha eliminado el archivo “{r['name']}”.")
    db().commit()
    return jsonify(ok=1)


if __name__ == "__main__":
    app.run(host=os.environ.get("HOST", "127.0.0.1"), port=int(os.environ.get("PORT", 8000)))
