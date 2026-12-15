"""Respalda a CSV todas las tablas de la base del CRM.

Lo corre solo GitHub Actions todos los días (.github/workflows/respaldo.yml),
pero también sirve a mano:

    DATABASE_URL="postgresql://..." python scripts/respaldo_db.py

Deja un CSV por tabla en respaldo/, los adjuntos tal cual en respaldo/adjuntos/
y RESUMEN.txt con el conteo de filas y el esquema. Nunca imprime la cadena de
conexión ni los hashes de contraseña.

Truena con código distinto de cero si la base no responde o si no hay tablas,
para que el workflow se ponga en rojo en vez de guardar un respaldo vacío.
"""

import os
import sys
from datetime import datetime, timezone
from pathlib import Path

import psycopg

# La contraseña de los usuarios no se respalda: es un hash, no sirve para
# restaurar a nadie y es lo único que no queremos paseando en un CSV.
#
# files.data tampoco va al CSV, pero por otra razón: es el contenido binario de
# cada adjunto y dentro de un CSV quedaría ilegible. Ese se respalda aparte,
# como archivo de verdad, en respaldo/adjuntos/ (ver adjuntos()).
OCULTAR = {("users", "pw"), ("files", "data")}

# Freno por si algún día los adjuntos crecen de más: GitHub cobra el espacio de
# los artefactos y un respaldo que no termina de subir no es un respaldo. Con el
# tope de 4 MB por archivo del CRM, esto da para unos 500 adjuntos.
TOPE_ADJUNTOS = 2 * 1024 * 1024 * 1024

# Para que un nombre de archivo que subió un usuario no se convierta en una ruta
# al descomprimir el respaldo en otra máquina.
SEGUROS = set("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_. ")


def nombre_seguro(nombre, i):
    limpio = "".join(c if c in SEGUROS else "_" for c in (nombre or "")).strip(" .")
    return f"{i:05d}-{limpio[:100] or 'sin-nombre'}"


def adjuntos(con, destino):
    """Saca el contenido de cada adjunto a un archivo suelto.

    Los lee de uno en uno a propósito: traerlos todos de golpe cargaría a
    memoria hasta el último contrato escaneado de la empresa.
    """
    with con.cursor() as cur:
        cur.execute("select id,name,size from files order by id")
        lista = cur.fetchall()
    if not lista:
        return 0, 0, ["No hay adjuntos en la base."]

    carpeta = destino / "adjuntos"
    carpeta.mkdir(exist_ok=True)
    guardados = peso = 0
    avisos = []
    for i, nombre, tam in lista:
        if peso >= TOPE_ADJUNTOS:
            avisos.append(f"Se alcanzó el tope de {TOPE_ADJUNTOS // 1024 // 1024} MB: "
                          f"faltaron adjuntos desde el id {i}.")
            break
        with con.cursor() as cur:
            cur.execute("select data from files where id=%s", (i,))
            fila = cur.fetchone()
        datos = bytes(fila[0]) if fila and fila[0] is not None else b""
        if not datos:
            avisos.append(f"El adjunto {i} ({nombre}) no tiene contenido en la base.")
            continue
        if tam and len(datos) != tam:
            avisos.append(f"El adjunto {i} ({nombre}) mide {len(datos)} bytes "
                          f"y la base dice {tam}.")
        (carpeta / nombre_seguro(nombre, i)).write_bytes(datos)
        guardados += 1
        peso += len(datos)
    return guardados, peso, avisos


def main():
    url = os.environ.get("DATABASE_URL") or os.environ.get("POSTGRES_URL") or ""
    if not url.startswith("postgres"):
        sys.exit("Falta DATABASE_URL. En GitHub va como secreto del repositorio.")

    destino = Path("respaldo")
    destino.mkdir(exist_ok=True)
    sello = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    resumen, total = [], 0

    with psycopg.connect(url) as con:
        with con.cursor() as cur:
            cur.execute(
                "select table_name from information_schema.tables "
                "where table_schema='public' and table_type='BASE TABLE' order by table_name"
            )
            tablas = [t for (t,) in cur.fetchall()]

        if not tablas:
            sys.exit("La base no tiene tablas. No guardo un respaldo vacío.")

        for t in tablas:
            with con.cursor() as cur:
                cur.execute(
                    "select column_name from information_schema.columns "
                    "where table_schema='public' and table_name=%s order by ordinal_position",
                    (t,),
                )
                cols = [c for (c,) in cur.fetchall() if (t, c) not in OCULTAR]
                cur.execute(f'select count(*) from "{t}"')
                filas = cur.fetchone()[0]

            lista = ",".join(f'"{c}"' for c in cols)
            archivo = destino / f"{t}.csv"
            with con.cursor() as cur, open(archivo, "w", encoding="utf-8", newline="") as fh:
                with cur.copy(f'copy (select {lista} from "{t}") to stdout with (format csv, header true)') as copia:
                    for bloque in copia:
                        fh.write(bytes(bloque).decode("utf-8"))

            total += filas
            resumen.append((t, filas, len(cols), archivo.stat().st_size))
            print(f"  {t:<16} {filas:>7} filas  {len(cols):>2} columnas")

        n_adj, peso_adj, avisos = adjuntos(con, destino)
        print(f"  {'adjuntos':<16} {n_adj:>7} archivos  {peso_adj // 1024:>6} KB")

    with open(destino / "RESUMEN.txt", "w", encoding="utf-8") as fh:
        fh.write(f"Respaldo del CRM ROCAL — {sello}\n\n")
        for t, filas, ncols, peso in resumen:
            fh.write(f"{t:<18} {filas:>7} filas  {ncols:>2} columnas  {peso:>9} bytes\n")
        fh.write(f"\nTotal: {len(resumen)} tablas, {total} filas\n")
        fh.write(f"\nAdjuntos: {n_adj} archivos, {peso_adj} bytes, en adjuntos/\n")
        fh.write("\nNota: la columna users.pw (hash de contraseña) no se respalda a proposito.\n")
        fh.write("Nota: el contenido de los adjuntos no va en files.csv; va en adjuntos/.\n")

        if avisos:
            fh.write("\nAvisos sobre los adjuntos:\n")
            for a in avisos:
                fh.write(f"  - {a}\n")

    print(f"\nListo: {len(resumen)} tablas, {total} filas, "
          f"{n_adj} adjuntos ({peso_adj // 1024} KB). {sello}")
    for a in avisos:
        print(f"  OJO: {a}")
    if total == 0:
        print("OJO: todas las tablas están vacías.")


if __name__ == "__main__":
    main()
