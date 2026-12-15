# Inventario: qué funciona y qué es maqueta

Última revisión: **2026-12-12**, tras el ordenamiento de listas.
Fuente: `public/index.html` y `crm_app.py`, reescaneados, no de memoria.

El frontend nació como copia visual de IncrementaCRM: todas las pantallas del
menú existen y se ven terminadas, pero una parte todavía **no guarda nada**,
dibuja tablas con valores escritos en el código. Este documento dice cuál es
cuál, para no pedir lo que ya existe ni confiar en lo que es decorado.

Criterio: una pantalla es **real** si lee de `/api/state` o llama a un
endpoint; es **maqueta** si sus datos están escritos dentro del HTML.

---

## Funciona de verdad (46)

### Operación diaria

| Pantalla | Ruta | Respaldo |
|---|---|---|
| Entrar / salir | — | `POST /api/login`, `/api/logout` |
| Dashboard: calendario | `#dashboard` | semana real, actividades en su día y hora, navegación entre semanas |
| Dashboard: Eficacia / Puntualidad | `#eficacia` `#punt` | calculadas de `actions`, con desglose |
| Dashboard: contadores y montos | `#dashboard` | hoy / agendadas / vencidas, proyectado, vendido, cotizado, aprobado, progreso de hoy |
| Prospectos | `#prospects` | `contacts`, alta y edición |
| Clientes | `#clients` | `contacts` |
| Ficha de contacto | `#prospect/<id>` | contacto, oportunidades, acciones, notas |
| Oportunidades | `#projects` | `opps` |
| Acciones hoy / agendadas / vencidas | `#today` `#scheduled` `#overdue` | `actions` por fecha |
| Productos | `#products` | `products`, alta y edición |
| Metas | `#goals` | `goals` |
| Notificaciones | `#notifications` | `log` (solo admin) |
| **Búsqueda global** | `#buscar` | contactos, oportunidades, actividades, cotizaciones y productos |
| **Archivos adjuntos** | ficha del contacto, `#documents` | subir, descargar y borrar; guardados en la base |
| **Enviar correo** | `#correo/<id>` | SMTP configurable, con plantillas y variables |
| **Plantillas de correo** | `#mail_templates` | alta, edición y borrado |

### Campañas (nuevo el 2026-12-11)

| Pantalla | Ruta | Respaldo |
|---|---|---|
| **Worklists** | `#worklists` `#worklist_add` `#worklist/<id>` | filtro guardado como JSON; se evalúa en el navegador y dice cuántos contactos trae antes de guardar |
| **Campañas de Venta** | `#campaigns` `#campaign_add` | `POST /api/campaigns/<id>/run` crea una actividad por contacto de la worklist, repartidas entre las dos fechas |
| **Email Marketing** | `#email_marketing` `#mailout_add` | `POST /api/mailouts/<id>/send` en lotes de 25, sin repetir destinatario; cada correo queda en `emails` |
| **Autofollows** | `#autofollows` `#autofollow_add` | se disparan al crear prospecto, cliente u oportunidad y al cambiar de etapa; agendan la actividad N días después |
| **Follow-Ups** | `#follow_ups` | las actividades que nacieron de un autofollow o de una campaña, con su origen |

### Configuración (nuevo el 2026-12-11)

| Pantalla | Ruta | Respaldo |
|---|---|---|
| **Grupos** | `#cfg/grupos` | tabla `groups`; el grupo se elige en la ficha y se ve en la lista de prospectos |
| **Campos de Clientes / Prospectos / Oportunidades** | `#cfg/campos_cl` `#cfg/campos_pr` `#cfg/campos_op` | tabla `fields`; los valores viven en la columna `extra` (JSON) del registro |
| **Tipos de Oportunidades** | `#cfg/tipos` | tabla `opp_types`; alimenta el selector al crear una oportunidad |
| **Plantillas de Cotización** | `#cfg/plantillas` | tabla `quote_templates`; cambian el encabezado y el pie de la hoja, no el membrete |

### Cotizaciones

| Pantalla | Ruta | Respaldo |
|---|---|---|
| Listas Cotizado / Aprobado | `#quoted` `#approved` | `quotes` |
| **Editor con varias partidas** | `#coted/<id>`, `#coted/nueva` | `POST` y `PUT /api/quotes`, totales en vivo |
| **Hoja con el membrete de ROCAL** | `#cot/<id>` | imprime o guarda PDF desde el navegador |
| Cambiar etapa / eliminar | — | `POST .../stage`, `DELETE /api/quotes/<id>` |

### Reportes

`#reporting` — **7 de 8 con datos y gráfica de barras**: actividades,
oportunidades, cartera, cotizaciones, productos, vendedores y correos.

### Administración

| Pantalla | Ruta | Respaldo |
|---|---|---|
| Usuarios | `#cfg/usuarios` | alta, edición, rol, activo, baja con traspaso |
| Reasignar cartera | — | `POST /api/reassign` |
| Perfil y contraseña | `#perfil` `#pass` | `PUT /api/profile`, `POST /api/password` |
| Etapas de Venta | `#cfg/etapas` | `stages`, editable |
| Horarios | `#cfg/horarios` | `schedules`, editable |
| Fuentes | `#cfg/fuentes` | `sources`, editable |
| Cartera Eliminada | `#cfg/cartera` | listar, restaurar, borrado definitivo (admin) |
| Importar CSV | `#cfg/importar` | `POST /api/import` |
| Exportar CSV | `#cfg/exportar` | `GET /api/export` |

### Reglas que aplican a todo

- **Visibilidad:** el administrador ve y edita todo. El vendedor solo lo que
  tiene asignado: contactos, oportunidades, acciones, notas, cotizaciones y su
  papelera. No ve la bitácora ni los correos de sus compañeros. Al crear algo se
  asigna a sí mismo y no puede reasignarlo; tocar lo ajeno responde 403.
- Las cotizaciones no tienen asignado propio: cuelgan de su cliente.
- **Paginación real** en todas las listas, con selector de 20/50/100/500 que se
  recuerda. Los buscadores de lista filtran por nombre, correo, teléfonos,
  puesto, ciudad, estado, fuente y notas.

## A medias (1)

| Pantalla | Qué sí y qué no |
|---|---|
| Reportes: Autofollows | Vacío **a propósito**: depende de un módulo que el CRM no tiene. Lo dice en pantalla en vez de fingir. |
| Configuración general | El selector de administrador lee los usuarios reales; el resto del formulario es fijo y **“Guardar ajustes” no guarda**. |

## Maqueta: se ve, no guarda (1)

- **Integraciones** (Facebook, TikTok, Cliengo, API, Spumer): sigue siendo un
  catálogo de logotipos. Depende de trámites de fuera, no de código.

---

## Qué falta frente a Incrementa

Revisado contra la cuenta real de Incrementa. Lo que más cambia el plan:
**varias funciones que Incrementa ofrece, ROCAL no las usa.** Sus Campos
Personalizados, Grupos, Campañas, Autofollows y Cotizaciones están en **cero
registros**. Copiarlas sería trabajo sin destino.

1. **Integraciones de captación:** Facebook, TikTok, Cliengo, formularios web,
   API REST, **Spumer** (leads de WhatsApp) e IA. Ninguna activada allá, pero
   son la vía por la que entrarían prospectos solos.
2. **Más plantillas de cotización.** Ellos tienen 11; nosotros una, con el
   membrete real de ROCAL.

## Deuda técnica conocida

- **La paginación es del navegador.** `/api/state` sigue mandando todo lo que el
  usuario puede ver. Medido: **36 KB con 71 contactos**, ~255 KB con 500, ~1 MB
  con 2000. Alcanza de sobra por ahora; pasados unos miles habría que paginar
  en el servidor, que es un cambio de fondo.
- **Los adjuntos viven en la base** (`files.data`), lo cual sirve para
  contratos y PDFs pero no para fotos de obra: el plan gratuito de Neon tiene
  poco espacio. Límite de 4 MB por archivo, que es lo que aguanta Vercel en una
  petición. Desde el 2026-12-11 **el respaldo diario sí se lleva el contenido**,
  como archivos sueltos en `respaldo/adjuntos/`.
- **El respaldo vive en el mismo GitHub que el código** y el artefacto se borra
  a los 90 días. Hay que bajar uno cada tanto y guardarlo fuera.

## Seguridad

Ver `REPORTE-SEGURIDAD.md`: los cuatro hallazgos **están cerrados**. Impuesto
acotado, aislamiento por vendedor, freno a la fuerza bruta (8 fallos por correo
o 20 por IP en 15 minutos) y las seis cabeceras de seguridad.

## Nota sobre los datos

Los 27 contactos vinieron de Incrementa el 2026-12-09. **No se migraron las
oportunidades, las acciones ni el historial**, que siguen allá. Mientras se
capture en los dos sistemas habrá dos verdades distintas.
