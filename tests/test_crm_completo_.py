import io
import os
import sys
import types
import runpy
import importlib
from pathlib import Path
import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(ROOT / "scripts"))


@pytest.fixture()
def crm_env(tmp_path, monkeypatch):
    db_path = tmp_path / "autotest_crm.db"
    monkeypatch.setenv("CRM_DB", str(db_path))
    monkeypatch.setenv("SECRET_KEY", "autotest-secret-key-9876543210")
    monkeypatch.setenv("CRM_ADMIN_EMAIL", "admin@rocal.local")
    monkeypatch.setenv("CRM_ADMIN_PASSWORD", "AdminSegura123!")
    monkeypatch.setenv("CRM_DEMO", "1")
    monkeypatch.setenv("CRM_ENTORNO", "local")
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("POSTGRES_URL", raising=False)
    monkeypatch.delenv("VERCEL", raising=False)
    monkeypatch.delenv("VERCEL_ENV", raising=False)
    monkeypatch.delenv("SMTP_HOST", raising=False)
    monkeypatch.delenv("MAIL_FROM", raising=False)
    monkeypatch.delenv("MAIL_PERMITIR_PRUEBAS", raising=False)

    real_exists = os.path.exists
    monkeypatch.setattr(
        os.path,
        "exists",
        lambda p: False if Path(p).name == ".secret" else real_exists(p),
    )

    import crm_app
    importlib.reload(crm_app)
    crm_app._ready = False
    crm_app.app.config["TESTING"] = True

    with crm_app.app.test_client() as client:
        yield client, crm_app, tmp_path


def do_login(client, email, password):
    return client.post("/api/login", json={"email": email, "password": password})


def test_salud_sesion_y_cabeceras(crm_env):
    client, _, _ = crm_env
    h = client.get("/api/health")
    assert h.status_code == 200
    assert h.get_json()["ok"] == 1
    assert h.headers.get("X-Frame-Options") == "DENY"
    assert h.headers.get("X-Content-Type-Options") == "nosniff"
    assert "Content-Security-Policy" in h.headers

    assert client.get("/api/state").status_code == 401
    assert client.get("/api/me").status_code == 401
    assert client.post("/api/contacts", json={"company": "Anon"}).status_code == 401

    ok = do_login(client, "admin@rocal.local", "AdminSegura123!")
    assert ok.status_code == 200
    assert ok.get_json()["role"] == "admin"

    me = client.get("/api/me")
    assert me.status_code == 200
    assert me.get_json()["email"] == "admin@rocal.local"
    assert me.get_json()["entorno"] == "local"

    st = client.get("/api/state")
    assert st.status_code == 200
    assert len(st.get_json()["contacts"]) >= 12


def test_restore_path_vercel():
    from api.index import RestorePath

    captured = {}

    def dummy_wsgi(environ, start_response):
        captured["PATH_INFO"] = environ.get("PATH_INFO")
        captured["QUERY_STRING"] = environ.get("QUERY_STRING")
        start_response("200 OK", [("Content-Type", "application/json")])
        return [b'{"ok":1}']

    app_wsgi = RestorePath(dummy_wsgi)
    env = {"PATH_INFO": "/api/index.py", "QUERY_STRING": "__p=/api/health&foo=bar"}
    body = b"".join(app_wsgi(env, lambda status, headers: None))
    assert body == b'{"ok":1}'
    assert captured["PATH_INFO"] == "/api/health"
    assert captured["QUERY_STRING"] == "foo=bar"


def test_freno_fuerza_bruta(crm_env):
    client, mod, _ = crm_env
    for _ in range(mod.TOPE_CORREO):
        r = do_login(client, "admin@rocal.local", "incorrecta")
        assert r.status_code == 401

    locked = do_login(client, "admin@rocal.local", "AdminSegura123!")
    assert locked.status_code == 429


def test_perfil_password_y_payloads_seguros(crm_env):
    client, _, _ = crm_env
    assert do_login(client, "admin@rocal.local", "AdminSegura123!").status_code == 200

    # Perfil inválido vs válido
    assert client.put("/api/profile", json={"name": "", "email": "correo-malo"}).status_code == 400
    assert client.put("/api/profile", json={
        "name": "Luis Romero Admin",
        "email": "admin@rocal.local",
        "phone": "2221110000",
        "cell": "2229998888",
    }).status_code == 200

    # Cambio de contraseña: falla con contraseña actual incorrecta o nueva corta
    assert client.post("/api/password", json={"old": "mal", "new": "NuevaClave123!"}).status_code == 400
    assert client.post("/api/password", json={"old": "AdminSegura123!", "new": "corta"}).status_code == 400
    assert client.post("/api/password", json={"old": "AdminSegura123!", "new": "NuevaClave123!"}).status_code == 200

    # Re-login con nueva contraseña
    assert client.post("/api/logout").status_code == 200
    assert do_login(client, "admin@rocal.local", "NuevaClave123!").status_code == 200

    # Payloads XSS y SQLi se almacenan como texto plano sin romper tablas
    sqli_name = "Robert'); drop table contacts; --"
    xss_name = "<img src=x onerror=alert(1)>"
    r1 = client.post("/api/contacts", json={"type": "prospect", "company": sqli_name})
    r2 = client.post("/api/contacts", json={"type": "prospect", "company": xss_name})
    assert r1.status_code == 200 and r2.status_code == 200

    st = client.get("/api/state").get_json()
    empresas = {c["company"] for c in st["contacts"]}
    assert sqli_name in empresas
    assert xss_name in empresas


def test_catalogos_admin_y_restriccion_etapas(crm_env):
    client, _, _ = crm_env
    assert do_login(client, "admin@rocal.local", "AdminSegura123!").status_code == 200

    # Etapa en uso por oportunidades seed no debe eliminarse
    st = client.get("/api/state").get_json()
    etapa_seguimiento = next(s for s in st["stages"] if s["name"] == "Seguimiento")
    assert client.delete(f"/api/stages/{etapa_seguimiento['id']}").status_code == 400

    # Crear, editar y borrar una etapa libre
    nueva_st = client.post("/api/stages", json={"name": "Etapa Temporal", "type": "Seguimiento", "pos": 99})
    assert nueva_st.status_code == 200
    st_id = nueva_st.get_json()["id"]
    assert client.put(f"/api/stages/{st_id}", json={"name": "Etapa Temporal Editada"}).status_code == 200
    assert client.delete(f"/api/stages/{st_id}").status_code == 200

    # Grupos, tipos de oportunidad y campos personalizados
    grp = client.post("/api/groups", json={"name": "Obra Pública", "description": "Gobierno"})
    assert grp.status_code == 200
    assert client.delete(f"/api/groups/{grp.get_json()['id']}").status_code == 200

    ot = client.post("/api/opp_types", json={"name": "Licitación", "description": "Concurso"})
    assert ot.status_code == 200
    assert client.delete(f"/api/opp_types/{ot.get_json()['id']}").status_code == 200

    fld = client.post("/api/fields", json={
        "entity": "prospect",
        "name": "RFC Obra",
        "kind": "Texto",
        "required": 0,
        "visible": 1,
        "pos": 1,
    })
    assert fld.status_code == 200
    assert client.delete(f"/api/fields/{fld.get_json()['id']}").status_code == 200


def test_roles_aislamiento_y_reasignacion(crm_env):
    client, _, _ = crm_env
    assert do_login(client, "admin@rocal.local", "AdminSegura123!").status_code == 200

    me_resp = client.get("/api/me").get_json()
    admin_id = me_resp["id"]
    assert client.delete(f"/api/users/{admin_id}").status_code == 400

    u1 = client.post("/api/users", json={
        "name": "Vendedor Uno",
        "email": "vend1@rocal.local",
        "password": "VendPassword123!",
        "role": "vendedor",
    })
    u2 = client.post("/api/users", json={
        "name": "Vendedor Dos",
        "email": "vend2@rocal.local",
        "password": "VendPassword123!",
        "role": "vendedor",
    })
    assert u1.status_code == 200
    assert u2.status_code == 200
    v1_id = u1.get_json()["id"]
    v2_id = u2.get_json()["id"]

    st = client.get("/api/state").get_json()
    cid_base = st["contacts"][0]["id"]
    assert client.put(f"/api/contacts/{cid_base}", json={"assigned": v1_id}).status_code == 200

    reass = client.post("/api/reassign", json={"from": v1_id, "to": v2_id})
    assert reass.status_code == 200

    st_after = client.get("/api/state").get_json()
    c_reass = next(x for x in st_after["contacts"] if x["id"] == cid_base)
    assert c_reass["assigned"] == v2_id

    assert client.delete(f"/api/users/{v1_id}").status_code == 200

    assert client.post("/api/logout").status_code == 200
    assert do_login(client, "vend2@rocal.local", "VendPassword123!").status_code == 200

    st_v2 = client.get("/api/state").get_json()
    assert any(x["id"] == cid_base for x in st_v2["contacts"])
    assert st_v2["log"] == []
    assert client.post("/api/reassign", json={"from": v2_id, "to": admin_id}).status_code == 403
    assert client.post("/api/products", json={"name": "Bloqueado", "price": 50}).status_code == 403


def test_cotizaciones_edicion_y_permisos(crm_env):
    client, _, _ = crm_env
    assert do_login(client, "admin@rocal.local", "AdminSegura123!").status_code == 200

    st = client.get("/api/state").get_json()
    prod_id = st["products"][0]["id"]
    contact_id = st["contacts"][0]["id"]

    # Sin cliente o sin partidas válidas -> 400
    assert client.post("/api/quotes", json={"contact_id": contact_id, "items": []}).status_code == 400

    q_zero = client.post("/api/quotes", json={
        "title": "Cotizacion Limite",
        "contact_id": contact_id,
        "tax": -100,
        "items": [{"product_id": prod_id, "price": 1, "discount": 500, "qty": 1}],
    })
    assert q_zero.status_code == 200
    assert q_zero.get_json()["total"] == 0.0

    q_iva = client.post("/api/quotes", json={
        "title": "Cotizacion IVA",
        "contact_id": contact_id,
        "tax": 16,
        "items": [{"product_id": prod_id, "price": 9999, "discount": 0, "qty": 1}],
    })
    assert q_iva.status_code == 200
    q_data = q_iva.get_json()
    qid = q_data["id"]
    assert q_data["total"] == 348.0

    tpl = client.post("/api/quote_templates", json={
        "name": "Plantilla Base",
        "header": "Encabezado prueba",
        "footer": "Pie prueba",
        "visible": 1,
    })
    assert tpl.status_code == 200
    tpl_id = tpl.get_json()["id"]
    assert client.put(f"/api/quotes/{qid}", json={"template_id": tpl_id}).status_code == 200

    ed = client.put(f"/api/quotes/{qid}", json={
        "title": "Cotizacion Editada",
        "contact_id": contact_id,
        "tax": 0,
        "items": [{"product_id": prod_id, "discount": 0, "qty": 2}],
    })
    assert ed.status_code == 200
    assert ed.get_json()["total"] == 600.0

    assert client.post(f"/api/quotes/{qid}/stage", json={"stage": "Aprobada"}).status_code == 200
    assert client.post(f"/api/quotes/{qid}/stage", json={"stage": "EtapaFalsa"}).status_code == 400

    assert client.post("/api/users", json={
        "name": "Vendedor Ajeno",
        "email": "ajeno@rocal.local",
        "password": "AjenoPassword123!",
        "role": "vendedor",
    }).status_code == 200
    assert client.post("/api/logout").status_code == 200
    assert do_login(client, "ajeno@rocal.local", "AjenoPassword123!").status_code == 200
    assert client.put(f"/api/quotes/{qid}", json={"template_id": tpl_id}).status_code == 403
    assert client.delete(f"/api/quotes/{qid}").status_code == 403

    assert client.post("/api/logout").status_code == 200
    assert do_login(client, "admin@rocal.local", "AdminSegura123!").status_code == 200
    assert client.delete(f"/api/quotes/{qid}").status_code == 200


def test_flujo_operativo_autofollow_etapa_archivos_y_correo(crm_env, monkeypatch):
    client, mod, _ = crm_env
    monkeypatch.delenv("SMTP_HOST", raising=False)
    monkeypatch.delenv("MAIL_FROM", raising=False)
    assert do_login(client, "admin@rocal.local", "AdminSegura123!").status_code == 200

    assert client.post("/api/autofollows", json={
        "name": "Auto llamada",
        "evento": "prospecto_nuevo",
        "dias": 1,
        "action_kind": "Llamada",
        "description": "Seguimiento automático",
        "active": 1,
    }).status_code == 200

    assert client.post("/api/autofollows", json={
        "name": "Auto cambio etapa",
        "evento": "cambio_etapa",
        "dias": 3,
        "action_kind": "Correo",
        "description": "Seguimiento por cambio de etapa",
        "active": 1,
    }).status_code == 200

    alta = client.post("/api/contacts", json={
        "type": "prospect",
        "company": "Constructora Alta",
        "email": "alta@prueba.mx",
        "phone": "2220001122",
        "city": "Puebla",
        "state": "Puebla",
    })
    assert alta.status_code == 200
    cid = alta.get_json()["id"]

    opp = client.post("/api/opps", json={
        "contact_id": cid,
        "name": "Oportunidad Obra",
        "stage": "Seguimiento",
        "projection": 15000,
    })
    assert opp.status_code == 200
    opp_id = opp.get_json()["id"]

    upd_opp = client.put(f"/api/opps/{opp_id}", json={"stage": "Envío de Cotización"})
    assert upd_opp.status_code == 200

    st = client.get("/api/state").get_json()
    assert any(a["contact_id"] == cid and a["kind"] == "Llamada" for a in st["actions"])
    assert any(a["opp_id"] == opp_id and a["kind"] == "Correo" for a in st["actions"])

    csv_bytes = (
        "type,company,email,phone,city,state\n"
        "prospect,Constructora Sierra,sierra@prueba.mx,2220003344,Puebla,Puebla\n"
    ).encode("utf-8")
    imp = client.post(
        "/api/import",
        data={"file": (io.BytesIO(csv_bytes), "prospectos.csv")},
        content_type="multipart/form-data",
    )
    assert imp.status_code == 200
    assert imp.get_json()["imported"] == 1

    exp = client.get("/api/export")
    assert exp.status_code == 200
    assert "Constructora Sierra" in exp.get_data(as_text=True)

    assert client.post(
        "/api/files",
        data={"contact_id": str(cid), "file": (io.BytesIO(b"MZ"), "payload.exe")},
        content_type="multipart/form-data",
    ).status_code == 400
    assert client.post(
        "/api/files",
        data={"contact_id": str(cid), "file": (io.BytesIO(b""), "vacio.pdf")},
        content_type="multipart/form-data",
    ).status_code == 400

    grande = io.BytesIO(b"a" * (mod.MAX_ARCHIVO + 10))
    too_big = client.post(
        "/api/files",
        data={"contact_id": str(cid), "file": (grande, "pesado.pdf")},
        content_type="multipart/form-data",
    )
    assert too_big.status_code == 413

    up = client.post(
        "/api/files",
        data={"contact_id": str(cid), "file": (io.BytesIO(b"%PDF-1.4 contrato"), "contrato.pdf")},
        content_type="multipart/form-data",
    )
    assert up.status_code == 200
    fid = up.get_json()["id"]
    assert client.get(f"/api/files/{fid}").get_data() == b"%PDF-1.4 contrato"

    # Vendedor sin ese contacto no puede descargar ni borrar el archivo
    assert client.post("/api/users", json={
        "name": "Vendedor Archivos",
        "email": "archivos@rocal.local",
        "password": "ArchPassword123!",
        "role": "vendedor",
    }).status_code == 200
    assert client.post("/api/logout").status_code == 200
    assert do_login(client, "archivos@rocal.local", "ArchPassword123!").status_code == 200
    assert client.get(f"/api/files/{fid}").status_code == 403
    assert client.delete(f"/api/files/{fid}").status_code == 403

    # Regresa admin y borra el archivo
    assert client.post("/api/logout").status_code == 200
    assert do_login(client, "admin@rocal.local", "AdminSegura123!").status_code == 200
    assert client.delete(f"/api/files/{fid}").status_code == 200

    mail_estado = client.get("/api/mail/estado")
    assert mail_estado.status_code == 200
    assert mail_estado.get_json()["listo"] is False

    bad_mail = client.post("/api/emails", json={
        "to": "alta@prueba.mx",
        "subject": "Prueba",
        "body": "<p>Hola</p>",
        "contact_id": cid,
    })
    assert bad_mail.status_code == 502
    st_mails = client.get("/api/state").get_json()["emails"]
    assert any(e["para"] == "alta@prueba.mx" and e["estado"] == "error" for e in st_mails)

    assert client.delete(f"/api/contacts/{cid}").status_code == 200
    assert client.post(f"/api/contacts/{cid}/restore").status_code == 200
    assert client.delete(f"/api/contacts/{cid}").status_code == 200
    assert client.delete(f"/api/contacts/{cid}/purge").status_code == 200


def test_worklists_y_mailouts_api(crm_env, monkeypatch):
    client, mod, _ = crm_env
    monkeypatch.setenv("SMTP_HOST", "smtp.prueba.local")
    monkeypatch.setenv("MAIL_FROM", "remitente@rocal.local")
    assert do_login(client, "admin@rocal.local", "AdminSegura123!").status_code == 200

    tpl = client.post("/api/mail_templates", json={
        "name": "Bienvenida Obra",
        "subject": "Hola {{nombre}} de {{empresa}}",
        "body": "<p>Saludos de {{yo}} para {{empresa}}</p>",
    })
    assert tpl.status_code == 200
    tpl_id = tpl.get_json()["id"]

    c1 = client.post("/api/contacts", json={
        "type": "client",
        "company": "Obras del Norte",
        "first": "Carlos",
        "email": "carlos@norte.mx",
        "city": "Puebla",
    })
    c2 = client.post("/api/contacts", json={
        "type": "client",
        "company": "Sin Correo SA",
        "first": "Ana",
        "email": "",
        "city": "Puebla",
    })
    assert c1.status_code == 200 and c2.status_code == 200
    id1, id2 = c1.get_json()["id"], c2.get_json()["id"]

    wl = client.post("/api/worklists", json={
        "name": "Clientes Puebla",
        "filtro": '{"tipo":"client","correo":"1"}',
    })
    assert wl.status_code == 200
    wl_id = wl.get_json()["id"]

    mo = client.post("/api/mailouts", json={
        "name": "Envío Inicial",
        "template_id": tpl_id,
        "worklist_id": wl_id,
        "estado": "Borrador",
    })
    assert mo.status_code == 200
    mo_id = mo.get_json()["id"]

    send1 = client.post(f"/api/mailouts/{mo_id}/send", json={"contact_ids": [id1, id2]})
    assert send1.status_code == 200
    d1 = send1.get_json()
    assert d1["enviados"] == 0
    assert d1["fallidos"] == 1
    assert d1["sincorreo"] == 1
    assert d1["quedan"] == 0

    send2 = client.post(f"/api/mailouts/{mo_id}/send", json={"contact_ids": [id1, id2]})
    assert send2.status_code == 200
    d2 = send2.get_json()
    assert d2["fallidos"] == 0
    assert d2["sincorreo"] == 1

    # Simula envío SMTP exitoso en entorno production con MAIL_PERMITIR_PRUEBAS=1
    class DummySMTP:
        def __init__(self, host, port, timeout=20):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def starttls(self):
            pass

        def login(self, user, pw):
            pass

        def send_message(self, msg):
            pass

    monkeypatch.setattr(mod, "ES_PRODUCCION", True)
    monkeypatch.setattr(mod.smtplib, "SMTP", DummySMTP)
    ok_mail = client.post("/api/emails", json={
        "to": "carlos@norte.mx",
        "subject": "Cotización lista",
        "body": "<p>Adjuntamos detalles</p>",
        "contact_id": id1,
    })
    assert ok_mail.status_code == 200
    assert ok_mail.get_json()["ok"] == 1

    contacto_row = {"first": "Carlos", "company": "Obras del Norte"}
    assert mod.rellenar("Hola {{nombre}} - {{empresa}}", contacto_row) == "Hola Carlos - Obras del Norte"


def test_respaldo_db_y_preparar_pruebas(tmp_path, monkeypatch):
    class FakeCopy:
        def __init__(self, rows_text):
            self._items = [rows_text.encode("utf-8")]

        def __enter__(self):
            return iter(self._items)

        def __exit__(self, *args):
            return False

    class FakeCursor:
        def __init__(self, executed_log):
            self.last_sql = ""
            self.last_params = None
            self.copied_sqls = []
            self.executed_log = executed_log
            self.rowcount = 1

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def execute(self, sql, params=None):
            self.last_sql = sql
            self.last_params = params
            self.executed_log.append(sql.strip())
            self.rowcount = 1

        def fetchone(self):
            sql = self.last_sql.lower()
            if "count(*)" in sql:
                return (1,)
            if "select data from files" in sql:
                return (b"%PDF-respaldo",)
            return None

        def fetchall(self):
            sql = self.last_sql.lower()
            if "information_schema.tables" in sql:
                return [("users",), ("files",)]
            if "information_schema.columns" in sql:
                if self.last_params and self.last_params[0] == "users":
                    return [("id",), ("name",), ("pw",)]
                return [("id",), ("name",), ("size",), ("data",)]
            if "select id,name,size from files" in sql:
                return [(1, "../../plano.pdf", 12)]
            return []

        def copy(self, sql):
            self.copied_sqls.append(sql)
            return FakeCopy("id,name\n1,Admin\n")

    executed_log = []

    class FakeConn:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def cursor(self):
            return FakeCursor(executed_log)

        def commit(self):
            pass

        def rollback(self):
            pass

    fake_psycopg = types.SimpleNamespace(connect=lambda url, **kwargs: FakeConn())
    monkeypatch.setitem(sys.modules, "psycopg", fake_psycopg)
    monkeypatch.setenv("DATABASE_URL", "postgresql://usuario:clave@localhost:5432/crm_pruebas")
    monkeypatch.chdir(tmp_path)

    import respaldo_db
    importlib.reload(respaldo_db)
    assert respaldo_db.nombre_seguro("../../etc/passwd", 7) == "00007-_.._etc_passwd"
    assert respaldo_db.nombre_seguro("", 12) == "00012-sin-nombre"

    respaldo_db.main()

    respaldo_dir = tmp_path / "respaldo"
    assert (respaldo_dir / "RESUMEN.txt").exists()
    assert (respaldo_dir / "users.csv").exists()
    assert (respaldo_dir / "files.csv").exists()
    assert (respaldo_dir / "adjuntos" / "00001-_.._plano.pdf").read_bytes() == b"%PDF-respaldo"

    # Cancelación limpia en preparar_pruebas
    monkeypatch.setattr("builtins.input", lambda _: "NO")
    with pytest.raises(SystemExit) as exc:
        runpy.run_path(str(ROOT / "scripts" / "preparar_pruebas.py"), run_name="__main__")
    assert "Cancelado" in str(exc.value)

    # Confirmación PRUEBAS ejecuta despersonalización en el servidor destino
    monkeypatch.setattr("builtins.input", lambda _: "PRUEBAS")
    runpy.run_path(str(ROOT / "scripts" / "preparar_pruebas.py"), run_name="__main__")
    sql_joined = "\n".join(executed_log).lower()
    assert "update contacts set" in sql_joined
    assert "delete from log" in sql_joined