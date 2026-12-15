import io
import os
import sys
import types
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
        yield client, crm_app


def do_login(client, email, password):
    return client.post("/api/login", json={"email": email, "password": password})


def test_salud_sesion_y_cabeceras(crm_env):
    client, _ = crm_env
    h = client.get("/api/health")
    assert h.status_code == 200
    assert h.get_json()["ok"] == 1
    assert h.headers.get("X-Frame-Options") == "DENY"
    assert h.headers.get("X-Content-Type-Options") == "nosniff"
    # En test_salud_sesion_y_cabeceras:
    assert "Content-Security-Policy" in h.headers

    assert client.get("/api/state").status_code == 401
    assert client.post("/api/contacts", json={"company": "Anon"}).status_code == 401

    ok = do_login(client, "admin@rocal.local", "AdminSegura123!")
    assert ok.status_code == 200
    assert ok.get_json()["role"] == "admin"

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
    client, mod = crm_env
    for _ in range(mod.TOPE_CORREO):
        r = do_login(client, "admin@rocal.local", "incorrecta")
        assert r.status_code == 401

    locked = do_login(client, "admin@rocal.local", "AdminSegura123!")
    assert locked.status_code == 429


def test_roles_y_aislamiento_cartera(crm_env):
    client, _ = crm_env
    assert do_login(client, "admin@rocal.local", "AdminSegura123!").status_code == 200

    me_resp = client.get("/api/me").get_json()
    assert client.delete(f"/api/users/{me_resp['id']}").status_code == 400

    u = client.post("/api/users", json={
        "name": "Vendedor Pruebas",
        "email": "vend@rocal.local",
        "password": "VendPassword123!",
        "role": "vendedor",
    })
    assert u.status_code == 200
    vend_id = u.get_json()["id"]

    c_adm = client.post("/api/contacts", json={"type": "prospect", "company": "Obra Admin"})
    assert c_adm.status_code == 200
    cid_adm = c_adm.get_json()["id"]

    assert client.post("/api/logout").status_code == 200
    assert do_login(client, "vend@rocal.local", "VendPassword123!").status_code == 200

    st_v = client.get("/api/state").get_json()
    assert all(x["id"] != cid_adm for x in st_v["contacts"])
    assert st_v["log"] == []
    assert client.put(f"/api/contacts/{cid_adm}", json={"company": "Alterado"}).status_code == 403
    assert client.delete(f"/api/contacts/{cid_adm}").status_code == 403
    assert client.post("/api/products", json={"name": "Bloqueado", "price": 50}).status_code == 403

    propio = client.post("/api/contacts", json={
        "type": "client",
        "company": "Cliente Propio",
        "assigned": 1,
    })
    assert propio.status_code == 200
    pid = propio.get_json()["id"]
    creados = client.get("/api/state").get_json()["contacts"]
    obj = next(x for x in creados if x["id"] == pid)
    assert obj["assigned"] == vend_id


def test_cotizaciones_reglas_y_totales(crm_env):
    client, _ = crm_env
    assert do_login(client, "admin@rocal.local", "AdminSegura123!").status_code == 200

    st = client.get("/api/state").get_json()
    prod_id = st["products"][0]["id"]
    contact_id = st["contacts"][0]["id"]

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
    assert q_data["total"] == 348.0

    qid = q_data["id"]
    assert client.post(f"/api/quotes/{qid}/stage", json={"stage": "Aprobada"}).status_code == 200
    assert client.post(f"/api/quotes/{qid}/stage", json={"stage": "EtapaFalsa"}).status_code == 400
    assert client.delete(f"/api/quotes/{qid}").status_code == 200


def test_flujo_operativo_completo(crm_env):
    client, _ = crm_env
    assert do_login(client, "admin@rocal.local", "AdminSegura123!").status_code == 200

    # Autofollow al crear prospecto vía POST /api/contacts
    af = client.post("/api/autofollows", json={
        "name": "Auto llamada",
        "evento": "prospecto_nuevo",
        "dias": 1,
        "action_kind": "Llamada",
        "description": "Seguimiento automático",
        "active": 1,
    })
    assert af.status_code == 200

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

    st = client.get("/api/state").get_json()
    assert any(a["contact_id"] == cid and a["kind"] == "Llamada" for a in st["actions"])

    # Importar CSV y exportar CSV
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

    # Adjuntos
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

    up = client.post(
        "/api/files",
        data={"contact_id": str(cid), "file": (io.BytesIO(b"%PDF-1.4 contrato"), "contrato.pdf")},
        content_type="multipart/form-data",
    )
    assert up.status_code == 200
    fid = up.get_json()["id"]

    down = client.get(f"/api/files/{fid}")
    assert down.status_code == 200
    assert down.get_data() == b"%PDF-1.4 contrato"
    assert client.delete(f"/api/files/{fid}").status_code == 200

    # Campaña sobre contactos
    camp = client.post("/api/campaigns", json={
        "name": "Campaña Obra",
        "kind": "Prospección",
        "action_kind": "Visita",
        "description": "Visita de obra",
        "start": "2026-12-16",
        "end": "2026-12-18",
        "status": "Borrador",
    })
    assert camp.status_code == 200
    camp_id = camp.get_json()["id"]
    run = client.post(f"/api/campaigns/{camp_id}/run", json={"contact_ids": [cid]})
    assert run.status_code == 200
    assert run.get_json()["creadas"] == 1

    # Papelera
    assert client.delete(f"/api/contacts/{cid}").status_code == 200
    assert client.post(f"/api/contacts/{cid}/restore").status_code == 200
    assert client.delete(f"/api/contacts/{cid}").status_code == 200
    assert client.delete(f"/api/contacts/{cid}/purge").status_code == 200


def test_nombre_seguro_respaldo(monkeypatch):
    if "psycopg" not in sys.modules:
        monkeypatch.setitem(sys.modules, "psycopg", types.ModuleType("psycopg"))
    import respaldo_db
    importlib.reload(respaldo_db)
    assert respaldo_db.nombre_seguro("../../etc/passwd", 7) == "00007-_.._etc_passwd"
    assert respaldo_db.nombre_seguro("", 12) == "00012-sin-nombre"