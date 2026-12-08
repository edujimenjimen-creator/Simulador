
import streamlit as st
import sqlite3
import pandas as pd
import re
from PIL import Image, ImageOps, ImageEnhance
import pytesseract
from datetime import date, datetime, time, timedelta
from contextlib import closing

st.set_page_config(
    page_title="Gestión de Almacén",
    page_icon="📦",
    layout="wide"
)

DB = "almacen.db"
MANUAL = "✏️ Manual"
AUTO = "Automático"

COLUMNAS = [
    "Fecha y hora",
    "Día de servicio",
    "Picks restantes",
    "Servicio completado (%)",
    "Margen hasta las 20:00",
    "Estado",
    "Origen"
]


# ==========================================================
# BASE DE DATOS
# ==========================================================

def conectar():
    return sqlite3.connect(DB)


def crear_base_datos():

    with closing(conectar()) as conn:
        with conn:

            conn.execute("""
                CREATE TABLE IF NOT EXISTS servicios (
                    fecha TEXT PRIMARY KEY,
                    picks INTEGER DEFAULT 0
                )
            """)

            conn.execute("""
                CREATE TABLE IF NOT EXISTS configuracion (
                    clave TEXT PRIMARY KEY,
                    valor INTEGER
                )
            """)

            conn.execute("""
                CREATE TABLE IF NOT EXISTS ajustes_planificacion (
                    fecha_hora TEXT NOT NULL,
                    fecha_servicio TEXT NOT NULL,
                    pendientes INTEGER NOT NULL,
                    PRIMARY KEY (fecha_hora, fecha_servicio)
                )
            """)

            conn.execute("""
                CREATE TABLE IF NOT EXISTS planificacion_congelada (
                    fecha_hora TEXT NOT NULL,
                    fecha_servicio TEXT NOT NULL,
                    pendientes INTEGER NOT NULL,
                    estado TEXT NOT NULL,
                    origen TEXT NOT NULL,
                    PRIMARY KEY (fecha_hora, fecha_servicio, estado)
                )
            """)

            conn.execute("""
                CREATE TABLE IF NOT EXISTS programacion_horaria (
                    fecha_hora TEXT PRIMARY KEY,
                    fecha_servicio TEXT NOT NULL,
                    hora TEXT NOT NULL,
                    picks_open INTEGER NOT NULL,
                    actualizado TEXT NOT NULL
                )
            """)

            columnas = [
                fila[1] for fila in conn.execute(
                    "PRAGMA table_info(ajustes_planificacion)"
                ).fetchall()
            ]

            if "estado" not in columnas:
                conn.execute("""
                    ALTER TABLE ajustes_planificacion
                    ADD COLUMN estado TEXT DEFAULT 'En curso'
                """)


@st.cache_data(ttl=30)
def obtener_todos_los_servicios():

    with closing(conectar()) as conn:
        filas = conn.execute("""
            SELECT fecha, picks
            FROM servicios
            WHERE picks > 0
            ORDER BY fecha
        """).fetchall()

    return {
        fecha: int(picks)
        for fecha, picks in filas
    }


def obtener_servicio(fecha):

    return obtener_todos_los_servicios().get(
        fecha, 0
    )


def guardar_servicio(fecha, picks):

    with closing(conectar()) as conn:
        with conn:

            conn.execute("""
                INSERT INTO servicios (fecha, picks)
                VALUES (?, ?)
                ON CONFLICT(fecha)
                DO UPDATE SET picks=excluded.picks
            """, (fecha, int(picks)))

    obtener_todos_los_servicios.clear()


def obtener_configuracion(clave, defecto):

    with closing(conectar()) as conn:
        fila = conn.execute(
            "SELECT valor FROM configuracion WHERE clave=?",
            (clave,)
        ).fetchone()

    return int(fila[0]) if fila else defecto


def guardar_configuracion(clave, valor):

    with closing(conectar()) as conn:
        with conn:

            conn.execute("""
                INSERT INTO configuracion (clave, valor)
                VALUES (?, ?)
                ON CONFLICT(clave)
                DO UPDATE SET valor=excluded.valor
            """, (clave, int(valor)))


def obtener_ajustes():

    with closing(conectar()) as conn:
        filas = conn.execute("""
            SELECT fecha_hora, fecha_servicio, pendientes
            FROM ajustes_planificacion
        """).fetchall()

    return {
        (hora, servicio): int(picks)
        for hora, servicio, picks in filas
    }


def obtener_congelados():

    with closing(conectar()) as conn:
        return conn.execute("""
            SELECT fecha_hora, fecha_servicio,
                   pendientes, estado, origen
            FROM planificacion_congelada
            ORDER BY fecha_hora
        """).fetchall()


# ==========================================================
# IMPORTACIÓN DE CAPTURAS
# ==========================================================

def normalizar_numero_ocr(texto):
    """
    Convierte valores reconocidos por OCR a picks enteros.

    Ejemplos:
    10.826,00 -> 10826
    10826,00  -> 10826
    2.652,00  -> 2652
    7.236,00  -> 7236
    120,00    -> 120

    Los dos decimales finales representan céntimos
    o decimales del formato de la aplicación y se eliminan.
    """

    texto = str(texto).strip()
    texto = texto.replace(" ", "")
    texto = re.sub(r"[^0-9,.-]", "", texto)

    if not texto:
        return None

    # Eliminar los dos decimales finales.
    if re.search(r"[,.]\d{2}$", texto):
        texto = texto[:-3]

    # Eliminar separadores de miles.
    texto = texto.replace(".", "")
    texto = texto.replace(",", "")

    try:
        return max(0, int(texto))
    except ValueError:
        return None


def extraer_programacion_captura(archivo):

    imagen = Image.open(archivo).convert("RGB")

    imagen = imagen.resize(
        (imagen.width * 2, imagen.height * 2)
    )

    gris = ImageOps.grayscale(imagen)
    gris = ImageEnhance.Contrast(gris).enhance(1.8)

    datos = pytesseract.image_to_data(
        gris,
        config="--oem 3 --psm 6",
        output_type=pytesseract.Output.DATAFRAME
    )

    datos = datos.dropna(subset=["text"])
    datos["text"] = datos["text"].astype(str).str.strip()
    datos = datos[datos["text"] != ""]

    cabecera = datos[
        datos["top"] < gris.height * 0.30
    ].copy()

    um_tokens = cabecera[
        cabecera["text"].str.upper().str.fullmatch(
            r"UM|#UM|#"
        )
    ]

    open_tokens = cabecera[
        cabecera["text"].str.upper().str.fullmatch(
            r"OPEN|0PEN"
        )
    ]

    if um_tokens.empty or open_tokens.empty:
        raise ValueError(
            "No encuentro el encabezado UM Open. "
            "Comprueba que la captura incluya los títulos."
        )

    pares = []

    for _, u in um_tokens.iterrows():
        for _, o in open_tokens.iterrows():

            distancia = abs(
                int(u["left"]) - int(o["left"])
            )

            if distancia < gris.width * 0.12:

                centro = (
                    int(u["left"]) +
                    int(o["left"])
                ) / 2

                pares.append((distancia, centro))

    if not pares:
        raise ValueError(
            "No he podido localizar con seguridad "
            "la columna UM Open."
        )

    x_um = min(
        pares,
        key=lambda x: x[0]
    )[1]

    filas = []

    for _, grupo in datos.groupby(
        ["block_num", "par_num", "line_num"],
        sort=False
    ):

        tokens = grupo.sort_values("left")

        texto_linea = " ".join(
            tokens["text"].tolist()
        )

        m = re.search(
            r"(\d{1,2})/(\d{1,2})/(\d{4})",
            texto_linea
        )

        if not m:
            continue

        try:
            dia = date(
                int(m.group(3)),
                int(m.group(2)),
                int(m.group(1))
            )
        except ValueError:
            continue

        resto = texto_linea[m.end():]

        mh = re.search(
            r"(\d{1,2}):(\d{2})(?::\d{2})?",
            resto
        )

        if not mh:
            continue

        hora_txt = (
            f"{int(mh.group(1)):02d}:"
            f"{int(mh.group(2)):02d}"
        )

        numericos = []

        for _, tok in tokens.iterrows():

            txt = tok["text"].replace(" ", "")

            if re.fullmatch(r"[0-9][0-9.,]*", txt):

                valor = normalizar_numero_ocr(txt)

                if valor is not None:

                    centro = (
                        int(tok["left"]) +
                        int(tok["width"]) / 2
                    )

                    numericos.append((
                        abs(centro - x_um),
                        valor
                    ))

        if not numericos:
            continue

        valor = min(
            numericos,
            key=lambda x: x[0]
        )[1]

        momento = datetime.combine(
            dia,
            datetime.strptime(
                hora_txt,
                "%H:%M"
            ).time()
        )

        filas.append({
            "Día de servicio": dia.isoformat(),
            "Hora": hora_txt,
            "Picks UM Open": int(valor),
            "Fecha y hora": momento.strftime(
                "%Y-%m-%d %H:%M:%S"
            )
        })

    if not filas:
        raise ValueError(
            "No he podido reconocer filas. "
            "Asegúrate de que la captura muestre "
            "Route Departure Date y UM Open."
        )

    df = pd.DataFrame(filas)

    df = df.drop_duplicates(
        subset=["Fecha y hora"],
        keep="last"
    )

    return df.sort_values(
        "Fecha y hora"
    ).reset_index(drop=True)


def guardar_programacion_importada(df):

    if df is None or df.empty:
        return []

    fechas = sorted(
        df["Día de servicio"].unique().tolist()
    )

    ahora = datetime.now().strftime(
        "%Y-%m-%d %H:%M:%S"
    )

    with closing(conectar()) as conn:
        with conn:

            for fecha in fechas:

                conn.execute("""
                    DELETE FROM programacion_horaria
                    WHERE fecha_servicio=?
                """, (fecha,))

            for _, fila in df.iterrows():

                conn.execute("""
                    INSERT INTO programacion_horaria (
                        fecha_hora,
                        fecha_servicio,
                        hora,
                        picks_open,
                        actualizado
                    )
                    VALUES (?, ?, ?, ?, ?)
                    ON CONFLICT(fecha_hora) DO UPDATE SET
                        fecha_servicio=excluded.fecha_servicio,
                        hora=excluded.hora,
                        picks_open=excluded.picks_open,
                        actualizado=excluded.actualizado
                """, (
                    fila["Fecha y hora"],
                    fila["Día de servicio"],
                    fila["Hora"],
                    int(fila["Picks UM Open"]),
                    ahora
                ))

            totales = (
                df.groupby("Día de servicio")["Picks UM Open"]
                .sum()
                .to_dict()
            )

            for fecha, total in totales.items():

                conn.execute("""
                    INSERT INTO servicios (fecha, picks)
                    VALUES (?, ?)
                    ON CONFLICT(fecha)
                    DO UPDATE SET picks=excluded.picks
                """, (fecha, int(total)))

    obtener_todos_los_servicios.clear()

    return fechas


def obtener_programacion_horaria():

    with closing(conectar()) as conn:

        filas = conn.execute("""
            SELECT fecha_hora, fecha_servicio,
                   hora, picks_open, actualizado
            FROM programacion_horaria
            ORDER BY fecha_hora
        """).fetchall()

    return pd.DataFrame(
        filas,
        columns=[
            "Fecha y hora",
            "Día de servicio",
            "Hora",
            "Picks UM Open",
            "Actualizado"
        ]
    )


# ==========================================================
# GUARDAR HISTÓRICO CONGELADO
# ==========================================================

def guardar_filas_congeladas(filas):

    if filas is None or filas.empty:
        return

    with closing(conectar()) as conn:
        with conn:

            for _, fila in filas.iterrows():

                momento = fila["Fecha y hora"]

                if isinstance(momento, str):
                    momento = datetime.strptime(
                        momento,
                        "%Y-%m-%d %H:%M:%S"
                    )

                servicio = datetime.strptime(
                    fila["Día de servicio"],
                    "%d/%m/%Y"
                ).date()

                conn.execute("""
                    INSERT INTO planificacion_congelada (
                        fecha_hora,
                        fecha_servicio,
                        pendientes,
                        estado,
                        origen
                    )
                    VALUES (?, ?, ?, ?, ?)
                    ON CONFLICT (
                        fecha_hora,
                        fecha_servicio,
                        estado
                    )
                    DO UPDATE SET
                        pendientes=excluded.pendientes,
                        origen=excluded.origen
                """, (
                    momento.strftime("%Y-%m-%d %H:%M:%S"),
                    servicio.isoformat(),
                    int(fila["Picks restantes"]),
                    fila["Estado"],
                    fila["Origen"]
                ))


def congelar_hasta_ultimo_manual():

    plan = st.session_state.get("plan_actual")
    ajustes = obtener_ajustes()

    if plan is None or plan.empty or not ajustes:
        return

    ultimo_txt = max(
        ajustes.keys(),
        key=lambda x: x[0]
    )[0]

    corte = datetime.strptime(
        ultimo_txt,
        "%Y-%m-%d %H:%M:%S"
    )

    prefijo = plan[
        plan["Fecha y hora"] <= corte
    ].copy()

    guardar_filas_congeladas(prefijo)


def guardar_productividad():

    congelar_hasta_ultimo_manual()

    guardar_configuracion(
        "productividad",
        st.session_state.productividad
    )

    st.session_state.version_tabla += 1


# ==========================================================
# GUARDAR MODIFICACIONES MANUALES
# ==========================================================

def guardar_ediciones(editor_key):

    cambios = st.session_state.get(
        editor_key, {}
    ).get("edited_rows", {})

    if not cambios:
        return

    referencias = st.session_state.get(
        f"{editor_key}_referencias",
        []
    )

    plan_anterior = st.session_state.get("plan_actual")

    ediciones = []

    for indice, valores in cambios.items():

        if "Picks restantes" not in valores:
            continue

        indice = int(indice)

        if indice < 0 or indice >= len(referencias):
            continue

        ref = referencias[indice]

        if ref["estado"] == "Fin de servicio":
            continue

        ediciones.append((
            ref["fecha_hora"],
            ref["fecha_servicio"],
            max(0, int(valores["Picks restantes"]))
        ))

    if ediciones:

        ediciones.sort(key=lambda x: x[0])

        fecha_hora, fecha_servicio, pendientes = ediciones[0]

        corte = datetime.strptime(
            fecha_hora,
            "%Y-%m-%d %H:%M:%S"
        )

        if plan_anterior is not None and not plan_anterior.empty:

            prefijo = plan_anterior[
                plan_anterior["Fecha y hora"] < corte
            ].copy()

            guardar_filas_congeladas(prefijo)

        with closing(conectar()) as conn:
            with conn:

                conn.execute("""
                    DELETE FROM planificacion_congelada
                    WHERE fecha_hora >= ?
                """, (fecha_hora,))

                conn.execute("""
                    DELETE FROM ajustes_planificacion
                    WHERE fecha_hora >= ?
                """, (fecha_hora,))

                conn.execute("""
                    INSERT INTO ajustes_planificacion (
                        fecha_hora,
                        fecha_servicio,
                        pendientes
                    )
                    VALUES (?, ?, ?)
                    ON CONFLICT(fecha_hora, fecha_servicio)
                    DO UPDATE SET pendientes=excluded.pendientes
                """, (
                    fecha_hora,
                    fecha_servicio,
                    pendientes
                ))


# ==========================================================
# SIGUIENTE SERVICIO INTRODUCIDO
# ==========================================================

def siguiente_servicio(fecha_actual, servicios):

    fechas = [
        date.fromisoformat(fecha)
        for fecha, picks in servicios.items()
        if picks > 0
        and date.fromisoformat(fecha) > fecha_actual
    ]

    return min(fechas) if fechas else None


# ==========================================================
# PARÓN SEMANAL
# ==========================================================

def dentro_del_paron_semanal(momento):

    hora = momento.time()

    if momento.weekday() == 5 and hora >= time(22, 0):
        return True

    if momento.weekday() == 6 and hora < time(22, 0):
        return True

    return False


def siguiente_reapertura(momento):

    dias_hasta_domingo = (6 - momento.weekday()) % 7

    domingo = momento.date() + timedelta(
        days=dias_hasta_domingo
    )

    reapertura = datetime.combine(
        domingo,
        time(22, 0)
    )

    if reapertura <= momento:
        reapertura += timedelta(days=7)

    return reapertura


# ==========================================================
# CÁLCULO DEL MARGEN HASTA LAS 20:00
# ==========================================================

def calcular_margen(momento_fin, dia_servicio):

    hora_limite = datetime.combine(
        dia_servicio,
        time(20, 0)
    )

    diferencia = hora_limite - momento_fin

    minutos_totales = int(
        (abs(diferencia.total_seconds()) + 30) // 60
    )

    horas, minutos = divmod(minutos_totales, 60)

    if diferencia.total_seconds() > 0:
        signo = "+"
    elif diferencia.total_seconds() < 0:
        signo = "-"
    else:
        signo = ""

    if horas > 0:
        return f"{signo}{horas} h {minutos} min"

    return f"{signo}{minutos} min"


# ==========================================================
# MOTOR DE PLANIFICACIÓN
# ==========================================================

def calcular_planificacion(
    inicio,
    final,
    servicio_inicial,
    productividad
):

    servicios = obtener_todos_los_servicios()
    ajustes = obtener_ajustes()
    congelados = obtener_congelados()

    registros = {}

    def obtener_picks(fecha):

        return float(
            servicios.get(fecha.isoformat(), 0)
        )

    def agregar(momento, servicio, saldo, estado, origen=AUTO):

        if inicio <= momento <= final:

            clave = (
                momento,
                servicio.isoformat(),
                estado
            )

            picks_iniciales = obtener_picks(servicio)
            picks_restantes = max(0, int(round(saldo)))

            if picks_iniciales > 0:

                porcentaje_completado = (
                    (picks_iniciales - picks_restantes)
                    / picks_iniciales
                ) * 100

                porcentaje_completado = max(
                    0.0,
                    min(100.0, porcentaje_completado)
                )

            else:

                porcentaje_completado = 0.0

            if estado == "Fin de servicio":

                margen = calcular_margen(
                    momento,
                    servicio
                )

            else:

                margen = ""

            registros[clave] = {
                "Fecha y hora": momento,
                "Día de servicio": servicio.strftime("%d/%m/%Y"),
                "Picks restantes": picks_restantes,
                "Servicio completado (%)": round(
                    porcentaje_completado, 1
                ),
                "Margen hasta las 20:00": margen,
                "Estado": estado,
                "Origen": origen
            }

    # Filtrar ajustes anteriores a la fecha seleccionada.

    ajustes_validos = {}

    for (hora_txt, servicio_txt), pendientes in ajustes.items():

        fecha_ajuste = date.fromisoformat(servicio_txt)

        if fecha_ajuste >= servicio_inicial:

            ajustes_validos[(hora_txt, servicio_txt)] = pendientes

    # Recuperar filas congeladas.

    congelados_validos = []

    for momento_txt, servicio_txt, pendientes, estado, origen in congelados:

        fecha_congelada = date.fromisoformat(servicio_txt)

        if fecha_congelada >= servicio_inicial:

            congelados_validos.append((
                momento_txt,
                servicio_txt,
                pendientes,
                estado,
                origen
            ))

    # Identificar el último ajuste manual.

    ancla = None

    if ajustes_validos:

        clave_ancla = max(
            ajustes_validos.keys(),
            key=lambda x: x[0]
        )

        hora_txt, servicio_txt = clave_ancla

        ancla = (
            datetime.strptime(
                hora_txt,
                "%Y-%m-%d %H:%M:%S"
            ),
            date.fromisoformat(servicio_txt),
            ajustes_validos[clave_ancla]
        )

    # Recuperar filas congeladas anteriores al ancla.

    if ancla:

        corte = ancla[0]

        for (
            momento_txt,
            servicio_txt,
            pendientes,
            estado,
            origen
        ) in congelados_validos:

            momento = datetime.strptime(
                momento_txt,
                "%Y-%m-%d %H:%M:%S"
            )

            if momento <= corte:

                agregar(
                    momento,
                    date.fromisoformat(servicio_txt),
                    pendientes,
                    estado,
                    origen
                )

    # Punto de partida.

    if (
        ancla
        and ancla[1] == servicio_inicial
        and inicio <= ancla[0] <= final
    ):

        cursor, dia_servicio, saldo = ancla

        agregar(
            cursor,
            dia_servicio,
            saldo,
            "En curso",
            MANUAL
        )

        iniciado = True

    else:

        cursor = inicio
        dia_servicio = servicio_inicial
        saldo = obtener_picks(dia_servicio)

        iniciado = False

    # Motor de cálculo.

    eventos = 0
    limite_eventos = 20000

    while cursor <= final and eventos < limite_eventos:

        eventos += 1

        # Parón semanal: sábado 22:00 -> domingo 22:00.

        if dentro_del_paron_semanal(cursor):

            cursor = siguiente_reapertura(cursor)

            if iniciado and cursor <= final:

                agregar(
                    cursor,
                    dia_servicio,
                    saldo,
                    "En curso",
                    AUTO
                )

            if cursor > final:
                break

        if not iniciado:

            if saldo <= 0:

                siguiente = siguiente_servicio(
                    dia_servicio,
                    servicios
                )

                if siguiente is None:
                    break

                dia_servicio = siguiente
                saldo = obtener_picks(dia_servicio)

            agregar(
                cursor,
                dia_servicio,
                saldo,
                "Inicio de servicio",
                AUTO
            )

            iniciado = True

        if cursor >= final:
            break

        siguiente_hora = (
            cursor.replace(
                minute=0,
                second=0,
                microsecond=0
            ) + timedelta(hours=1)
        )

        hora_fin = cursor + timedelta(
            seconds=saldo / productividad * 3600
        )

        siguiente = min(
            siguiente_hora,
            hora_fin,
            final
        )

        if siguiente <= cursor:
            break

        horas = (
            siguiente - cursor
        ).total_seconds() / 3600

        saldo = max(
            0.0,
            saldo - productividad * horas
        )

        cursor = siguiente

        # Fin del servicio.

        if saldo <= 0.000001:

            saldo = 0.0

            agregar(
                cursor,
                dia_servicio,
                0,
                "Fin de servicio",
                AUTO
            )

            siguiente = siguiente_servicio(
                dia_servicio,
                servicios
            )

            if siguiente is None:
                break

            dia_servicio = siguiente
            saldo = obtener_picks(dia_servicio)
            iniciado = False

        else:

            clave = (
                cursor.strftime("%Y-%m-%d %H:%M:%S"),
                dia_servicio.isoformat()
            )

            origen = AUTO

            if clave in ajustes_validos:

                saldo = float(
                    ajustes_validos[clave]
                )

                origen = MANUAL

            agregar(
                cursor,
                dia_servicio,
                saldo,
                "En curso",
                origen
            )

    # Tabla final.

    df = pd.DataFrame(
        list(registros.values()),
        columns=COLUMNAS
    )

    if not df.empty:

        df = df.sort_values(
            ["Fecha y hora", "Estado"],
            ascending=[True, True]
        ).reset_index(drop=True)

    return df


# ==========================================================
# INICIALIZACIÓN
# ==========================================================

crear_base_datos()

if "semana" not in st.session_state:

    hoy = date.today()

    st.session_state.semana = (
        hoy - timedelta(days=hoy.weekday())
    )

if "version_tabla" not in st.session_state:
    st.session_state.version_tabla = 0

if "productividad" not in st.session_state:

    st.session_state.productividad = obtener_configuracion(
        "productividad",
        3500
    )

if "servicio_inicial" not in st.session_state:
    st.session_state.servicio_inicial = date.today().isoformat()


# ==========================================================
# ESTILO
# ==========================================================

st.markdown("""
<style>
.stApp {
    background-color:#f3f5f9;
}
h1,h2,h3 {
    color:#17243a;
}
.block-container {
    padding-top:2rem;
}
[data-testid="stSidebar"] {
    min-width:280px;
}
[data-testid="stSidebar"] [data-testid="stVerticalBlock"] {
    gap:.35rem;
}
[data-testid="stSidebar"] [data-testid="stExpander"] {
    margin-top:0!important;
    margin-bottom:0!important;
    border:none!important;
}
[data-testid="stSidebar"] [data-testid="stExpander"] summary {
    padding-top:7px!important;
    padding-bottom:7px!important;
}
[data-testid="stSidebar"] .stMarkdown {
    margin-bottom:0!important;
}
</style>
""", unsafe_allow_html=True)


# ==========================================================
# IMPORTAR PROGRAMACIÓN DESDE CAPTURA
# ==========================================================

st.header("📷 Importar programación horaria")

st.caption(
    "Sube una captura de la pantalla del sistema automático. "
    "Se leerán Route Departure Date y UM Open. "
    "Revisa los datos antes de guardarlos."
)

archivo_captura = st.file_uploader(
    "Seleccionar captura de pantalla",
    type=["png", "jpg", "jpeg", "webp"],
    key="captura_programacion"
)

if archivo_captura is not None:

    col_img, col_ocr = st.columns([1, 1])

    with col_img:

        st.image(
            archivo_captura,
            caption="Captura seleccionada",
            use_container_width=True
        )

    with col_ocr:

        if st.button(
            "🔎 Leer captura",
            type="primary",
            key="leer_captura"
        ):

            try:

                archivo_captura.seek(0)

                reconocidos = extraer_programacion_captura(
                    archivo_captura
                )

                st.session_state[
                    "programacion_reconocida"
                ] = reconocidos

                st.success(
                    f"He reconocido {len(reconocidos)} franjas horarias."
                )

            except Exception as error:

                st.error(
                    f"No se ha podido leer la captura: {error}"
                )


if "programacion_reconocida" in st.session_state:

    st.markdown("#### Revisa los datos reconocidos")

    st.info(
        "Puedes corregir cualquier valor antes de confirmar. "
        "Al guardar, se reemplazarán las franjas de los días "
        "que aparecen aquí; los días que no aparecen "
        "permanecerán intactos."
    )

    vista_importacion = st.session_state[
        "programacion_reconocida"
    ].copy()

    editada = st.data_editor(
        vista_importacion,
        use_container_width=True,
        hide_index=True,
        key="editor_programacion_importada",
        disabled=["Fecha y hora"],
        column_config={
            "Día de servicio": st.column_config.TextColumn(
                "Día de servicio",
                disabled=True
            ),
            "Hora": st.column_config.TextColumn(
                "Hora",
                disabled=True
            ),
            "Picks UM Open": st.column_config.NumberColumn(
                "Picks UM Open",
                min_value=0,
                max_value=1000000,
                step=1,
                format="%d"
            ),
            "Fecha y hora": st.column_config.TextColumn(
                "Fecha y hora",
                disabled=True
            )
        }
    )

    resumen_importacion = (
        editada.groupby(
            "Día de servicio",
            as_index=False
        )["Picks UM Open"]
        .sum()
        .rename(columns={
            "Picks UM Open": "Total picks del servicio"
        })
    )

    st.markdown("**Totales diarios que se actualizarán**")

    st.dataframe(
        resumen_importacion,
        use_container_width=True,
        hide_index=True
    )

    col_guardar, col_cancelar = st.columns([1, 1])

    with col_guardar:

        if st.button(
            "✅ Confirmar e importar",
            type="primary",
            key="confirmar_importacion"
        ):

            try:

                editada = editada.copy()

                editada["Picks UM Open"] = pd.to_numeric(
                    editada["Picks UM Open"],
                    errors="raise"
                ).fillna(0).clip(lower=0).astype(int)

                fechas_importadas = guardar_programacion_importada(
                    editada
                )

                # Actualizar controles manuales del lateral.

                for fecha in fechas_importadas:

                    clave = f"servicio_{fecha}"

                    if clave in st.session_state:

                        total = int(
                            editada.loc[
                                editada["Día de servicio"] == fecha,
                                "Picks UM Open"
                            ].sum()
                        )

                        st.session_state[clave] = total

                st.session_state.version_tabla += 1

                del st.session_state[
                    "programacion_reconocida"
                ]

                st.success(
                    "Importación completada. Se actualizaron "
                    f"{len(fechas_importadas)} días de servicio."
                )

                st.rerun()

            except Exception as error:

                st.error(
                    f"No se pudo guardar la importación: {error}"
                )

    with col_cancelar:

        if st.button(
            "Cancelar importación",
            key="cancelar_importacion"
        ):

            del st.session_state[
                "programacion_reconocida"
            ]

            st.rerun()


with st.expander(
    "📅 Ver programación horaria guardada",
    expanded=False
):

    programacion_guardada = obtener_programacion_horaria()

    if programacion_guardada.empty:

        st.caption(
            "Todavía no hay capturas importadas."
        )

    else:

        st.dataframe(
            programacion_guardada,
            use_container_width=True,
            hide_index=True
        )

st.divider()


# ==========================================================
# SIDEBAR
# ==========================================================

st.sidebar.title("📦 ALMACÉN")
st.sidebar.caption("Panel de control")
st.sidebar.subheader("📅 SEMANA DE SERVICIO")

fecha_elegida = st.sidebar.date_input(
    "Seleccionar semana",
    value=st.session_state.semana,
    format="DD/MM/YYYY"
)

lunes = fecha_elegida - timedelta(
    days=fecha_elegida.weekday()
)

st.session_state.semana = lunes

dias = [
    lunes + timedelta(days=i)
    for i in range(6)
]


# ==========================================================
# PICKS POR SERVICIO
# ==========================================================

with st.sidebar.expander(
    "📋 PICKS POR SERVICIO",
    expanded=False
):

    st.caption(
        "Introduce los picks de cada fecha."
    )

    for dia in dias:

        fecha_iso = dia.isoformat()
        clave = f"servicio_{fecha_iso}"

        if clave not in st.session_state:

            st.session_state[clave] = obtener_servicio(
                fecha_iso
            )

        st.number_input(
            dia.strftime("%A %d/%m"),
            min_value=0,
            max_value=1000000,
            step=1,
            key=clave,
            on_change=lambda f=fecha_iso, k=clave: guardar_servicio(
                f,
                st.session_state[k]
            )
        )


# ==========================================================
# PRODUCTIVIDAD
# ==========================================================

st.sidebar.subheader("⚙️ PRODUCTIVIDAD")

st.sidebar.slider(
    "Picks por hora",
    min_value=1000,
    max_value=6000,
    step=500,
    key="productividad",
    on_change=guardar_productividad
)

productividad = int(
    st.session_state.productividad
)

st.sidebar.caption(
    f"Productividad: {productividad:,} picks/h"
)


# ==========================================================
# FILTROS DE PLANIFICACIÓN
# ==========================================================

st.title("📦 Gestión de almacén")

st.header("📊 Previsión de picks restantes")

st.markdown(
    "### 🗓️ Configuración de la planificación"
)

col1, col2, col3, col4, col5 = st.columns(5)

with col1:

    fecha_inicio = st.date_input(
        "Fecha inicio",
        value=date.today(),
        format="DD/MM/YYYY",
        key="filtro_fecha_inicio"
    )

with col2:

    hora_inicio = st.time_input(
        "Hora inicio",
        value=time(22, 0),
        key="filtro_hora_inicio"
    )

with col3:

    fecha_final = st.date_input(
        "Fecha fin",
        value=date.today() + timedelta(days=7),
        format="DD/MM/YYYY",
        key="filtro_fecha_final"
    )

with col4:

    hora_final = st.time_input(
        "Hora fin",
        value=time(23, 0),
        key="filtro_hora_final"
    )

with col5:

    servicio_inicial = st.date_input(
        "Fecha de servicio inicial",
        value=date.fromisoformat(
            st.session_state.servicio_inicial
        ),
        format="DD/MM/YYYY",
        key="selector_servicio_inicial"
    )

    st.session_state.servicio_inicial = (
        servicio_inicial.isoformat()
    )


# ==========================================================
# TABLA DE PLANIFICACIÓN
# ==========================================================

st.divider()

inicio = datetime.combine(
    fecha_inicio,
    hora_inicio
)

final = datetime.combine(
    fecha_final,
    hora_final
)

if inicio >= final:

    st.error(
        "La fecha y hora final deben ser posteriores "
        "a la fecha y hora inicial."
    )

elif obtener_servicio(
    servicio_inicial.isoformat()
) <= 0:

    st.warning(
        f"No hay picks registrados para el día "
        f"{servicio_inicial.strftime('%d/%m/%Y')}. "
        "Introduce los picks correspondientes en el panel lateral "
        "o selecciona otra fecha."
    )

else:

    tabla = calcular_planificacion(
        inicio,
        final,
        servicio_inicial,
        productividad
    )

    if tabla.empty:

        st.warning(
            "No hay servicios con picks para calcular "
            "en el intervalo seleccionado."
        )

    else:

        st.session_state["plan_actual"] = tabla.copy(
            deep=True
        )

        referencias = []

        for _, fila in tabla.iterrows():

            referencias.append({
                "fecha_hora": fila["Fecha y hora"].strftime(
                    "%Y-%m-%d %H:%M:%S"
                ),
                "fecha_servicio": datetime.strptime(
                    fila["Día de servicio"],
                    "%d/%m/%Y"
                ).date().isoformat(),
                "estado": fila["Estado"]
            })

        tabla_vista = tabla.copy()

        tabla_vista["Fecha y hora"] = tabla_vista[
            "Fecha y hora"
        ].dt.strftime("%d/%m/%Y %H:%M:%S")

        editor_key = (
            f"tabla_planificacion_"
            f"{st.session_state.version_tabla}"
        )

        st.session_state[
            f"{editor_key}_referencias"
        ] = referencias

        manual_indices = {
            i
            for i, origen in enumerate(tabla["Origen"])
            if origen == MANUAL
        }

        def colorear_filas(fila):

            if fila["Estado"] == "Fin de servicio":
                color = "#d9f2df"

            elif fila["Estado"] == "Inicio de servicio":
                color = "#dceeff"

            else:
                color = "transparent"

            return [
                f"background-color:{color};"
                for _ in fila
            ]

        def colorear_picks(columna):

            return [
                "color:#d00000;font-weight:bold;"
                if i in manual_indices
                else "color:inherit;"
                for i in columna.index
            ]

        def colorear_margen(columna):

            estilos = []

            for valor in columna:

                if isinstance(valor, str) and valor.startswith("+"):

                    estilos.append(
                        "background-color:#e8f5e9;"
                        "color:#246b35;font-weight:bold;"
                    )

                elif isinstance(valor, str) and valor.startswith("-"):

                    estilos.append(
                        "background-color:#fdeaea;"
                        "color:#a83232;font-weight:bold;"
                    )

                else:

                    estilos.append("")

            return estilos

        tabla_estilizada = (
            tabla_vista.style
            .apply(colorear_filas, axis=1)
            .apply(
                colorear_picks,
                subset=["Picks restantes"]
            )
            .apply(
                colorear_margen,
                subset=["Margen hasta las 20:00"]
            )
        )

        st.data_editor(
            tabla_estilizada,
            use_container_width=True,
            hide_index=True,
            height=650,
            key=editor_key,
            on_change=guardar_ediciones,
            args=(editor_key,),
            disabled=[
                "Fecha y hora",
                "Servicio completado (%)",
                "Margen hasta las 20:00",
                "Estado",
                "Origen"
            ],
            column_config={

                "Fecha y hora": st.column_config.TextColumn(
                    "Fecha y hora",
                    width="medium"
                ),

                "Día de servicio": st.column_config.TextColumn(
                    "Día de servicio",
                    width="small"
                ),

                "Picks restantes": st.column_config.NumberColumn(
                    "Picks restantes",
                    min_value=0,
                    max_value=1000000,
                    step=1,
                    format="%d",
                    width="small"
                ),

                "Servicio completado (%)": st.column_config.NumberColumn(
                    "Servicio completado (%)",
                    format="%.1f%%",
                    width="small",
                    help=(
                        "Porcentaje completado respecto a "
                        "los picks iniciales de ese servicio."
                    )
                ),

                "Margen hasta las 20:00": st.column_config.TextColumn(
                    "Margen hasta las 20:00",
                    width="small",
                    help=(
                        "Tiempo de adelanto o retraso respecto "
                        "a las 20:00 del día de servicio."
                    )
                ),

                "Estado": st.column_config.TextColumn(
                    "Estado",
                    width="small"
                ),

                "Origen": st.column_config.TextColumn(
                    "Origen",
                    width="small"
                )
            }
        )

        st.markdown("""
        <div style="
            display:flex;
            flex-wrap:wrap;
            gap:22px;
            margin-top:14px;
            font-size:14px;
        ">
          <span style="background:#dceeff;padding:4px 8px;">
            Inicio de servicio
          </span>
          <span style="background:#d9f2df;padding:4px 8px;">
            Fin de servicio
          </span>
          <span style="background:#e8f5e9;padding:4px 8px;">
            Adelanto
          </span>
          <span style="background:#fdeaea;padding:4px 8px;">
            Retraso
          </span>
          <span style="color:#d00000;font-weight:bold;">
            ✏️ Manual
          </span>
          <span>
            Automático
          </span>
        </div>
        """, unsafe_allow_html=True)


# ==========================================================
# RESUMEN
# ==========================================================

st.divider()

col_a, col_b = st.columns(2)

col_a.metric(
    "Productividad",
    f"{productividad:,} picks/h"
)

col_b.metric(
    "Días de planificación",
    (fecha_final - fecha_inicio).days + 1
)

st.caption(
    "La fecha de planificación y la fecha de servicio son "
    "independientes. Cada servicio termina al llegar a cero picks "
    "y entonces comienza el siguiente servicio introducido. "
    "El almacén permanece cerrado desde el sábado a las 22:00 "
    "hasta el domingo a las 22:00."
)
