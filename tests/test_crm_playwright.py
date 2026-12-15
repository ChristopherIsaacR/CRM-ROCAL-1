import sys
import socket
import threading
import importlib
from pathlib import Path
import pytest
from werkzeug.serving import make_server

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture()
def crm_live_server(tmp_path, monkeypatch):
    db_path = tmp_path / "e2e_crm.db"
    port = _free_port()
    base_url = f"http://127.0.0.1:{port}"

    monkeypatch.setenv("CRM_DB", str(db_path))
    monkeypatch.setenv("SECRET_KEY", "e2e-secret-key-9876543210")
    monkeypatch.setenv("CRM_ADMIN_EMAIL", "admin@rocal.local")
    monkeypatch.setenv("CRM_ADMIN_PASSWORD", "AdminSegura123!")
    monkeypatch.setenv("CRM_DEMO", "1")
    monkeypatch.setenv("CRM_ENTORNO", "local")
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("POSTGRES_URL", raising=False)

    import crm_app
    importlib.reload(crm_app)
    crm_app._ready = False

    server = make_server("127.0.0.1", port, crm_app.app, threaded=True)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    try:
        yield base_url
    finally:
        server.shutdown()
        thread.join(timeout=5)


def _attach_error_listeners(page):
    console_errors = []
    page_errors = []
    page.on(
        "console",
        lambda msg: console_errors.append(msg.text) if msg.type == "error" else None,
    )
    page.on("pageerror", lambda err: page_errors.append(str(err)))
    return console_errors, page_errors


def _assert_no_js_errors(console_errors, page_errors):
    unexpected = [
        err for err in console_errors if "status of 401 (UNAUTHORIZED)" not in err
    ]
    assert unexpected == []
    assert page_errors == []


def _login_ui(page, base_url):
    page.goto(base_url, wait_until="networkidle")
    page.locator("#em").fill("admin@rocal.local")
    page.locator("#pw").fill("AdminSegura123!")
    page.locator("#lg").click()
    page.locator("nav").wait_for(state="visible")


def test_login_y_navegacion_basica(page, crm_live_server):
    console_errors, page_errors = _attach_error_listeners(page)
    _login_ui(page, crm_live_server)

    body_text = page.locator("body").inner_text()
    assert "Dashboard" in body_text
    assert "CONSULTORÍA Y CONSTRUCCIONES ROCAL" in body_text
    assert "ACTIVIDADES HOY" in body_text

    page.goto(f"{crm_live_server}/#prospects")
    page.locator("h1", has_text="Prospectos").wait_for(state="visible")

    page.goto(f"{crm_live_server}/#worklists")
    page.locator("h1", has_text="Worklists").wait_for(state="visible")

    page.goto(f"{crm_live_server}/#coted/nueva")
    page.locator("h1", has_text="Nueva cotización").wait_for(state="visible")

    _assert_no_js_errors(console_errors, page_errors)


def test_crear_prospecto_y_persistencia_ui(page, crm_live_server):
    console_errors, page_errors = _attach_error_listeners(page)
    _login_ui(page, crm_live_server)

    page.goto(f"{crm_live_server}/#prospects")
    page.locator("h1", has_text="Prospectos").wait_for(state="visible")

    # Abre modal "+ Agregar Prospecto"
    page.get_by_text("+ Agregar Prospecto").click()
    modal = page.locator(".mo").last
    modal.wait_for(state="visible")

    modal.locator("input[name='company']").fill("Constructora E2E")
    modal.locator("input[name='first']").fill("Valeria")
    modal.locator("input[name='email']").fill("valeria@e2e.mx")
    modal.locator("input[name='city']").fill("Puebla")
    modal.locator("#ok").click()

    page.locator("table").get_by_text("Constructora E2E").first.wait_for(state="visible")

    # Recarga y verifica que sigue presente en la tabla
    page.reload(wait_until="networkidle")
    page.goto(f"{crm_live_server}/#prospects")
    assert "Constructora E2E" in page.locator("body").inner_text()

    _assert_no_js_errors(console_errors, page_errors)


def test_worklist_filtro_y_vistas_secundarias(page, crm_live_server):
    console_errors, page_errors = _attach_error_listeners(page)
    _login_ui(page, crm_live_server)

    # Crear prospecto con correo en Puebla para probar filtro de worklist
    page.goto(f"{crm_live_server}/#prospects")
    page.get_by_text("+ Agregar Prospecto").click()
    modal = page.locator(".mo").last
    modal.locator("input[name='company']").fill("Obras Filtro Puebla")
    modal.locator("input[name='email']").fill("filtro@puebla.mx")
    modal.locator("input[name='city']").fill("Puebla")
    modal.locator("#ok").click()
    page.locator("table").get_by_text("Obras Filtro Puebla").first.wait_for(state="visible")

    # Ir a Nueva Worklist, probar filtro y guardar
    page.goto(f"{crm_live_server}/#worklist_add")
    page.locator("#wn").wait_for(state="visible")
    page.locator("#wn").fill("Prospectos Puebla Correo")
    page.locator("#wt").select_option("prospect")
    page.locator("#wc").fill("Puebla")
    page.locator("#wm").select_option("1")

    page.locator("a[href='javascript:wlProbar()']").click()
    page.wait_for_function(
        "() => { const el = document.querySelector('#wcnt'); return el && el.innerText.includes('cumplen este filtro.'); }"
    )
    assert "cumplen este filtro." in page.locator("#wcnt").inner_text()

    page.locator("a[href='javascript:wlSave()']").click()
    page.locator("h1", has_text="Worklists").wait_for(state="visible")
    assert "Prospectos Puebla Correo" in page.locator("body").inner_text()

    # Revisar reporte de autofollows y catálogo de integraciones
    page.goto(f"{crm_live_server}/#rep/autofollows")
    page.locator("h1", has_text="Reporte de Autofollows").wait_for(state="visible")

    page.goto(f"{crm_live_server}/#cfg/integraciones")
    page.locator("h1", has_text="Integraciones").wait_for(state="visible")
    assert "Facebook" in page.locator("body").inner_text()

    _assert_no_js_errors(console_errors, page_errors)