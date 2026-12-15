r"""Deja lista una rama de Neon para que QA pruebe sin tocar a los clientes reales.

Una rama de Neon es una COPIA de producción: nace con los clientes, las
cotizaciones y los correos de verdad dentro. Este script la despersonaliza, de
modo que el equipo de pruebas trabaje con datos con la misma forma pero que ya
no son de nadie.

NO se corre contra producción. Antes de tocar nada muestra a qué servidor va a
escribir y pide que lo confirmes escribiéndolo.

Uso (PowerShell), con la cadena de la RAMA, no la de producción:

    $env:DATABASE_URL="postgresql://...rama-de-pruebas..."; C:\CRM-ROCAL\venv\Scripts\python.exe C:\CRM-ROCAL\scripts\preparar_pruebas.py

Qué hace:
  - Cambia nombres, empresas, correos, teléfonos y direcciones de los contactos
    por datos inventados, conservando ciudad y estado (sirven para filtrar).
  - Borra el cuerpo de los correos enviados y el contenido de los adjuntos.
  - Vacía la bitácora.
  - Deja intactos usuarios, productos, etapas y configuración: son los que
    hacen falta para poder entrar y probar.
"""
import os
import sys

import psycopg

URL = os.environ.get("DATABASE_URL") or os.environ.get("POSTGRES_URL")
if not URL:
    sys.exit("Falta DATABASE_URL con la cadena de la RAMA de pruebas.")


def host_de(u):
    try:
        return u.split("@", 1)[1].split("/", 1)[0]
    except IndexError:
        return "(no se entiende la cadena)"


# Si la cadena de producción está a la mano, nos negamos a correr contra ella.
CRED = r"C:\respaldo-crm\credenciales-crm.txt"
if os.path.exists(CRED):
    import re
    texto = open(CRED, encoding="utf-8", errors="replace").read()
    for prod in re.findall(r"postgres(?:ql)?://\S+", texto):
        if "..." in prod or "neon.tech" not in prod:
            continue
        if host_de(prod) == host_de(URL):
            sys.exit("ALTO: esa es la base de PRODUCCIÓN (%s). Usa la cadena de la rama."
                     % host_de(URL))

print("Servidor destino:", host_de(URL))

with psycopg.connect(URL, connect_timeout=30) as cx:
    c = cx.cursor()
    for t in ("contacts", "opps", "actions", "quotes", "emails", "files", "users"):
        try:
            c.execute("select count(*) from %s" % t)
            print("  %-10s %s" % (t, c.fetchone()[0]))
        except Exception:
            cx.rollback()
            print("  %-10s (no existe todavía)" % t)

    print()
    print("Se van a despersonalizar los contactos y a borrar cuerpos de correo,")
    print("adjuntos y bitácora EN ESE SERVIDOR.")
    if input('Escribe PRUEBAS para continuar: ').strip() != "PRUEBAS":
        sys.exit("Cancelado, no se tocó nada.")

    c.execute("""update contacts set
        company = case when coalesce(company,'')='' then '' else 'Empresa de prueba ' || id end,
        first   = case when coalesce(first,'')=''   then '' else 'Nombre' || id end,
        last    = case when coalesce(last,'')=''    then '' else 'Apellido' || id end,
        email   = case when coalesce(email,'')=''   then '' else 'prueba' || id || '@ejemplo.mx' end,
        phone   = case when coalesce(phone,'')=''   then '' else '5500000' || lpad(id::text,3,'0') end,
        cell    = case when coalesce(cell,'')=''    then '' else '5511111' || lpad(id::text,3,'0') end,
        address = case when coalesce(address,'')='' then '' else 'Calle de prueba ' || id end,
        notes   = ''""")
    print("contactos despersonalizados:", c.rowcount)

    c.execute("update emails set cuerpo='', para='prueba@ejemplo.mx'")
    print("correos limpiados:", c.rowcount)
    c.execute("update files set data=null")
    print("adjuntos vaciados:", c.rowcount)
    c.execute("delete from log")
    print("bitácora borrada:", c.rowcount)
    cx.commit()

print()
print("Listo. Esa rama ya no tiene datos de clientes reales.")
print("Falta apuntar el entorno Preview de Vercel a esta cadena (DATABASE_URL).")
