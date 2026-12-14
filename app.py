import datetime
from time import time

from flask import Flask, render_template, request, redirect, url_for, flash, send_file, session
from database import init_db, guardar_armado, guardar_cambio, obtener_registros, obtener_tendencias, guardar_DB
from word_generator import generar_word_armado, generar_word_cambio
from email_sender import enviar_correo
import os
import json
import uuid
import threading
import psycopg2
from decimal import Decimal, InvalidOperation
import cloudinary
import cloudinary.uploader
from cloudinary.exceptions import Error as CloudinaryError
from werkzeug.utils import secure_filename
from reportlab.graphics.widgets.markers import makeMarker

# cloudinary.config(
#     cloud_name=os.environ.get('CLOUDINARY_CLOUD_NAME'),
#     api_key=os.environ.get('CLOUDINARY_API_KEY'),
#     api_secret=os.environ.get('CLOUDINARY_API_SECRET')
# )

app = Flask(__name__)
app.secret_key = 'metso1250secretkey'

EXTENSIONES_PERMITIDAS = {
    "jpg",
    "jpeg",
    "png",
    "webp",
    "mp4",
    "mov",
    "webm"
}

MAXIMO_ARCHIVOS = 10
MAXIMO_BYTES_POR_ARCHIVO = 50 * 1024 * 1024


def extension_archivo(nombre):
    if "." not in nombre:
        return ""

    return nombre.rsplit(".", 1)[1].lower()

def obtener_archivos_validos():
    """
    Recoge todos los archivos enviados como 'archivos'
    y valida cantidad, extensión y tamaño.
    """

    archivos = [
        archivo
        for archivo in request.files.getlist("archivos")
        if archivo and archivo.filename
    ]

    if len(archivos) > MAXIMO_ARCHIVOS:
        raise ValueError(
            f"Solo se permiten {MAXIMO_ARCHIVOS} archivos por registro."
        )

    for archivo in archivos:

        extension = extension_archivo(archivo.filename)

        if extension not in EXTENSIONES_PERMITIDAS:
            raise ValueError(
                f"El archivo '{archivo.filename}' "
                "no tiene un formato permitido."
            )

        # Determinar tamaño sin consumir permanentemente el stream.
        posicion_actual = archivo.stream.tell()

        archivo.stream.seek(0, 2)
        tamano = archivo.stream.tell()
        archivo.stream.seek(posicion_actual)

        if tamano > MAXIMO_BYTES_POR_ARCHIVO:
            raise ValueError(
                f"El archivo '{archivo.filename}' supera 50 MB."
            )

    return archivos

def subir_archivos_cloudinary(
    cursor,
    archivos,
    etapa,
    registro_id,
    equipo
):
    """
    Sube fotos y videos a Cloudinary y registra sus datos
    en chinalco_hp_archivos.

    Devuelve la lista de assets subidos para poder borrarlos
    si posteriormente falla la transacción.
    """

    assets_subidos = []

    for archivo in archivos:

        nombre_seguro = secure_filename(archivo.filename)

        identificador = uuid.uuid4().hex

        # No incluir extensión en public_id.
        public_id = (
            f"etapa_{etapa}/"
            f"{equipo}/"
            f"registro_{registro_id}/"
            f"{identificador}"
        )

        resultado = cloudinary.uploader.upload(
            archivo,
            resource_type="auto",
            folder="chinalco/hp400",
            public_id=public_id,
            overwrite=False,
            unique_filename=False,
            use_filename=False,
            tags=[
                "chinalco",
                "hp400",
                f"etapa_{etapa}",
                equipo,
                f"registro_{registro_id}"
            ]
        )

        asset = {
            "asset_id": resultado.get("asset_id"),
            "public_id": resultado["public_id"],
            "secure_url": resultado["secure_url"],
            "resource_type": resultado["resource_type"],
            "format": resultado.get("format"),
            "bytes": resultado.get("bytes"),
            "width": resultado.get("width"),
            "height": resultado.get("height"),
            "duration": resultado.get("duration"),
            "nombre_original": nombre_seguro
        }

        assets_subidos.append(asset)

        cursor.execute("""
            INSERT INTO chinalco_hp_archivos (
                etapa,
                registro_id,
                asset_id,
                public_id,
                secure_url,
                resource_type,
                formato,
                nombre_original,
                bytes,
                ancho,
                alto,
                duracion
            )
            VALUES (
                %s, %s, %s, %s, %s, %s,
                %s, %s, %s, %s, %s, %s
            );
        """, (
            etapa,
            registro_id,
            asset["asset_id"],
            asset["public_id"],
            asset["secure_url"],
            asset["resource_type"],
            asset["format"],
            asset["nombre_original"],
            asset["bytes"],
            asset["width"],
            asset["height"],
            asset["duration"]
        ))

    return assets_subidos

def eliminar_assets_cloudinary(assets):
    """
    Compensación: elimina de Cloudinary los assets que se
    subieron si luego falla PostgreSQL.
    """

    for asset in reversed(assets):

        try:
            cloudinary.uploader.destroy(
                asset["public_id"],
                resource_type=asset["resource_type"],
                invalidate=True
            )

        except Exception:
            app.logger.exception(
                "No se pudo eliminar de Cloudinary el asset %s",
                asset.get("public_id")
            )


def get_db_connection():
    return psycopg2.connect(
        os.environ.get("DATABASE_URL"),
        connect_timeout=10
    )


def texto_o_none(nombre):
    """
    Devuelve None si el campo está vacío.
    En caso contrario devuelve el texto sin espacios extremos.
    """
    valor = request.form.get(nombre, "").strip()
    return valor if valor else None


def decimal_o_none(nombre):
    """
    Convierte un campo del formulario a Decimal.
    Devuelve None si está vacío.
    """
    valor = request.form.get(nombre, "").strip()

    if not valor:
        return None

    try:
        return Decimal(valor.replace(",", "."))
    except InvalidOperation:
        raise ValueError(
            f"El valor ingresado en '{nombre}' no es un número válido."
        )


def checkbox_marcado(nombre):
    """
    Detecta checkboxes cuyos valores pueden ser:
    true, on, 1, yes o si.
    """
    valor = request.form.get(nombre)

    return valor is not None and valor.lower() in {
        "true",
        "on",
        "1",
        "yes",
        "si",
        "sí"
    }

def obtener_numero(campo):
    valor = request.form.get(campo, '').strip()

    if valor == '':
        return None

    return float(valor)

with app.app_context():
    init_db()


@app.route('/')
def home():
    return render_template('home.html')

#Chinalco comienzo

@app.route('/chinalco')
def chinalco():
    return render_template('chinalco.html')

@app.route('/chinalco_chancadora')
def chinalco_chancadora():
    return render_template('chinalco_chancadora.html')

@app.route('/manual_html_guia_rapida_hp400')
def manual_html_guia_rapida_hp400():
    return render_template('manual_html_guia_rapida_hp400.html')

@app.route('/manual_html_setting_plomo_hp400')
def manual_html_setting_plomo_hp400():
    return render_template('manual_html_setting_plomo_hp400.html')

@app.route("/chinalco_chancadora/2/guardar", methods=["POST"])
def guardar_chinalco_hp_monitoreo():

    conn = None
    cursor = None

    assets_subidos = []
    archivos = obtener_archivos_validos()

    try:
        fecha = texto_o_none("fecha")
        equipo = texto_o_none("equipo")
        supervisor = texto_o_none("supervisor")

        if not fecha:
            raise ValueError("La fecha es obligatoria.")

        if equipo not in ("BR-01", "BR-02"):
            raise ValueError("El equipo seleccionado no es válido.")

        if not supervisor:
            raise ValueError("El supervisor es obligatorio.")

        setting_actual = decimal_o_none("setting_actual")
        alimentacion = texto_o_none("alimentacion")
        nivel_aceite = decimal_o_none("nivel_aceite")
        temperatura_aceite = decimal_o_none("temperatura_aceite")
        presion_aceite = decimal_o_none("presion_aceite")
        corriente_motor = decimal_o_none("corriente_motor")
        potencia_motor = decimal_o_none("potencia_motor")
        vibracion_nde = decimal_o_none("vibracion_nde")
        vibracion_de = decimal_o_none("vibracion_de")
        observaciones = texto_o_none("observaciones")

        if nivel_aceite is not None and not (
            Decimal("0") <= nivel_aceite <= Decimal("100")
        ):
            raise ValueError(
                "El nivel de aceite debe estar entre 0 y 100 %."
            )

        # Usa estos valores si conservaste Correcta/Incorrecta en PostgreSQL.
        alimentaciones_validas = {
            "Correcta",
            "Incorrecta"
        }

        if (
            alimentacion is not None
            and alimentacion not in alimentaciones_validas
        ):
            raise ValueError(
                "La alimentación debe ser Correcta o Incorrecta."
            )

        conn = get_db_connection()
        cursor = conn.cursor()

        cursor.execute("""
            INSERT INTO chinalco_hp_monitoreo (
                fecha,
                equipo,
                supervisor,
                setting_actual,
                alimentacion,
                nivel_aceite,
                temperatura_aceite,
                presion_aceite,
                corriente_motor,
                potencia_motor,
                vibracion_nde,
                vibracion_de,
                observaciones
            )
            VALUES (
                %s, %s, %s, %s, %s, %s, %s,
                %s, %s, %s, %s, %s, %s
            )
            RETURNING id;
        """, (
            fecha,
            equipo,
            supervisor,
            setting_actual,
            alimentacion,
            nivel_aceite,
            temperatura_aceite,
            presion_aceite,
            corriente_motor,
            potencia_motor,
            vibracion_nde,
            vibracion_de,
            observaciones
        ))

        registro_id = cursor.fetchone()[0]

        assets_subidos = subir_archivos_cloudinary(
            cursor=cursor,
            archivos=archivos,
            etapa=2,
            registro_id=registro_id,
            equipo=equipo
        )

        conn.commit()

        flash(
            f"Monitoreo #{registro_id} guardado correctamente.",
            "success"
        )

    except (ValueError, psycopg2.Error) as error:

        if conn:
            conn.rollback()
            eliminar_assets_cloudinary(assets_subidos)

        app.logger.exception(
            "Error al guardar monitoreo de chancadora"
        )

        flash(
            f"No se pudo guardar el monitoreo: {error}",
            "error"
        )

    finally:

        if cursor:
            cursor.close()

        if conn:
            conn.close()

    return redirect(
        url_for("chinalco_chancadora") + "#form-monitoreo"
    )

@app.route("/chinalco_chancadora/3/guardar", methods=["POST"])
def guardar_chinalco_hp_manto():

    conn = None
    cursor = None
    assets_subidos = []

    try:

        # ============================================
        # DATOS GENERALES
        # ============================================

        fecha = texto_o_none("fecha")
        equipo = texto_o_none("equipo")
        supervisor = texto_o_none("supervisor")

        if not fecha:
            raise ValueError("La fecha es obligatoria.")

        if equipo not in ("BR-01", "BR-02"):
            raise ValueError("Equipo no válido.")

        if not supervisor:
            raise ValueError("El supervisor es obligatorio.")

        # ============================================
        # NUEVAS MEDICIONES
        # ============================================

        tolerancia_hilos_ajuste = decimal_o_none(
            "tolerancia_hilos_ajuste"
        )

        espesor_fulcrum = decimal_o_none(
            "espesor_fulcrum"
        )

        espesor_seat = decimal_o_none(
            "espesor_seat"
        )

        tolerancia_hilos_bowl = decimal_o_none(
            "tolerancia_hilos_bowl"
        )

        # Validar valores negativos
        mediciones = {
            "Tolerancia hilos ajuste": tolerancia_hilos_ajuste,
            "Espesor Fulcrum": espesor_fulcrum,
            "Espesor Seat": espesor_seat,
            "Tolerancia hilos Bowl": tolerancia_hilos_bowl
        }

        for nombre, valor in mediciones.items():

            if valor is not None and valor < 0:
                raise ValueError(
                    f"{nombre} no puede ser negativo."
                )

        # ============================================
        # ARCHIVOS CLOUDINARY
        # ============================================

        archivos = obtener_archivos_validos()

        # ============================================
        # CONEXIÓN POSTGRESQL
        # ============================================

        conn = get_db_connection()
        cursor = conn.cursor()

        cursor.execute("""
            INSERT INTO chinalco_hp_manto (

                fecha,
                equipo,
                supervisor,

                anillo_ajuste_estado,
                main_frame_pin_estado,
                fulcrum_liner_estado,
                seat_liner_estado,

                bowl_estado,
                manto_bowl_estado,
                head_estado,
                manto_head_estado,
                feed_plate_estado,

                tolerancia_hilos_ajuste,
                espesor_fulcrum,
                espesor_seat,
                tolerancia_hilos_bowl,

                observaciones

            )
            VALUES (
                %s, %s, %s,
                %s, %s, %s, %s,
                %s, %s, %s, %s, %s,
                %s, %s, %s, %s,
                %s
            )
            RETURNING id;
        """, (

            fecha,
            equipo,
            supervisor,

            texto_o_none("anillo_ajuste_estado"),
            texto_o_none("main_frame_pin_estado"),
            texto_o_none("fulcrum_liner_estado"),
            texto_o_none("seat_liner_estado"),

            texto_o_none("bowl_estado"),
            texto_o_none("manto_bowl_estado"),
            texto_o_none("head_estado"),
            texto_o_none("manto_head_estado"),
            texto_o_none("feed_plate_estado"),

            tolerancia_hilos_ajuste,
            espesor_fulcrum,
            espesor_seat,
            tolerancia_hilos_bowl,

            texto_o_none("observaciones")

        ))

        registro_id = cursor.fetchone()[0]

        # ============================================
        # SUBIR EVIDENCIAS A CLOUDINARY
        # ============================================

        assets_subidos = subir_archivos_cloudinary(
            cursor=cursor,
            archivos=archivos,
            etapa=3,
            registro_id=registro_id,
            equipo=equipo
        )

        # ============================================
        # CONFIRMAR TRANSACCIÓN
        # ============================================

        conn.commit()

        flash(
            f"Inspección #{registro_id} guardada "
            f"correctamente con {len(assets_subidos)} archivos.",
            "success"
        )

    except Exception as error:

        if conn:
            conn.rollback()

        if assets_subidos:
            eliminar_assets_cloudinary(assets_subidos)

        app.logger.exception(
            "Error al guardar inspección Head y Bowl"
        )

        flash(
            f"No se pudo guardar la inspección: {error}",
            "error"
        )

    finally:

        if cursor:
            cursor.close()

        if conn:
            conn.close()

    return redirect(
        url_for("chinalco_chancadora") + "#form-manto"
    )

@app.route("/chinalco_chancadora/4/guardar", methods=["POST"])
def guardar_chinalco_hp_head():

    conn = None
    cursor = None

    assets_subidos = []
    archivos = obtener_archivos_validos()

    try:
        fecha = texto_o_none("fecha")
        equipo = texto_o_none("equipo")
        supervisor = texto_o_none("supervisor")

        if not fecha:
            raise ValueError("La fecha es obligatoria.")

        if equipo not in ("BR-01", "BR-02"):
            raise ValueError("El equipo seleccionado no es válido.")

        if not supervisor:
            raise ValueError("El supervisor es obligatorio.")

        # Un checkbox desmarcado no llega en request.form.
        upper_registrado = checkbox_marcado("registrar_upper")
        lower_registrado = checkbox_marcado("registrar_lower")
        ranuras_registradas = checkbox_marcado("registrar_ranuras")
        asentamiento_registrado = checkbox_marcado(
            "registrar_asentamiento"
        )
        mainframe_registrado = checkbox_marcado(
            "registrar_mainframe"
        )

        # Compatibilidad con el HTML actual, cuyos checkboxes
        # todavía no tienen name. Se detecta si al menos una medida llegó.
        if not upper_registrado:
            upper_registrado = any(
                texto_o_none(f"upper_a_{i}") is not None
                or texto_o_none(f"upper_b_{i}") is not None
                for i in range(1, 4)
            )

        if not lower_registrado:
            lower_registrado = any(
                texto_o_none(f"lower_a_{i}") is not None
                or texto_o_none(f"lower_b_{i}") is not None
                for i in range(1, 9)
            )

        if not ranuras_registradas:
            ranuras_registradas = any(
                texto_o_none(f"ranura_a_{i}") is not None
                or texto_o_none(f"ranura_b_{i}") is not None
                for i in range(1, 9)
            )

        if not asentamiento_registrado:
            asentamiento_registrado = any(
                texto_o_none(nombre) is not None
                for nombre in (
                    "asent_int_0",
                    "asent_int_90",
                    "asent_int_180",
                    "asent_int_270",
                    "asent_ext_0",
                    "asent_ext_90",
                    "asent_ext_180",
                    "asent_ext_270"
                )
            )

        if not mainframe_registrado:
            mainframe_registrado = any(
                texto_o_none(nombre) is not None
                for nombre in (
                    "mainframe_a1",
                    "mainframe_a2",
                    "mainframe_b1",
                    "mainframe_b2",
                    "mainframe_c1",
                    "mainframe_c2"
                )
            )

        conn = get_db_connection()
        cursor = conn.cursor()

        # ------------------------------------------------------
        # REGISTRO PRINCIPAL
        # ------------------------------------------------------

        cursor.execute("""
            INSERT INTO chinalco_hp_head (
                fecha,
                equipo,
                supervisor,

                socket_estado,
                socket_liner_estado,
                guarda_dinamica_estado,
                main_frame_liners_estado,
                excentrica_estado,
                monturas_estado,
                sello_u_estado,
                sello_t_estado,
                contrapeso_estado,

                upper_bushing_registrado,
                lower_bushing_registrado,
                ranuras_registradas,
                asentamiento_registrado,
                mainframe_mediciones_registradas,

                asent_int_0,
                asent_int_90,
                asent_int_180,
                asent_int_270,

                asent_ext_0,
                asent_ext_90,
                asent_ext_180,
                asent_ext_270,

                mainframe_a1,
                mainframe_a2,
                mainframe_b1,
                mainframe_b2,
                mainframe_c1,
                mainframe_c2,

                observaciones
            )
            VALUES (
                %s, %s, %s,
                %s, %s, %s, %s, %s, %s, %s, %s, %s,
                %s, %s, %s, %s, %s,
                %s, %s, %s, %s,
                %s, %s, %s, %s,
                %s, %s, %s, %s, %s, %s,
                %s
            )
            RETURNING id;
        """, (
            fecha,
            equipo,
            supervisor,

            texto_o_none("socket_estado"),
            texto_o_none("socket_liner_estado"),
            texto_o_none("guarda_dinamica_estado"),
            texto_o_none("main_frame_liners_estado"),
            texto_o_none("excentrica_estado"),
            texto_o_none("monturas_estado"),
            texto_o_none("sello_u_estado"),
            texto_o_none("sello_t_estado"),
            texto_o_none("contrapeso_estado"),

            upper_registrado,
            lower_registrado,
            ranuras_registradas,
            asentamiento_registrado,
            mainframe_registrado,

            decimal_o_none("asent_int_0"),
            decimal_o_none("asent_int_90"),
            decimal_o_none("asent_int_180"),
            decimal_o_none("asent_int_270"),

            decimal_o_none("asent_ext_0"),
            decimal_o_none("asent_ext_90"),
            decimal_o_none("asent_ext_180"),
            decimal_o_none("asent_ext_270"),

            decimal_o_none("mainframe_a1"),
            decimal_o_none("mainframe_a2"),
            decimal_o_none("mainframe_b1"),
            decimal_o_none("mainframe_b2"),
            decimal_o_none("mainframe_c1"),
            decimal_o_none("mainframe_c2"),

            texto_o_none("observaciones")
        ))

        head_id = cursor.fetchone()[0]

        # ------------------------------------------------------
        # UPPER BUSHING: 3 PUNTOS
        # ------------------------------------------------------

        if upper_registrado:

            for punto in range(1, 4):

                medida_a = decimal_o_none(f"upper_a_{punto}")
                medida_b = decimal_o_none(f"upper_b_{punto}")

                # No insertar filas totalmente vacías.
                if medida_a is None and medida_b is None:
                    continue

                cursor.execute("""
                    INSERT INTO chinalco_hp_head_bujes (
                        head_id,
                        tipo_buje,
                        punto,
                        medida_a,
                        medida_b
                    )
                    VALUES (%s, 'UPPER', %s, %s, %s);
                """, (
                    head_id,
                    punto,
                    medida_a,
                    medida_b
                ))

        # ------------------------------------------------------
        # LOWER BUSHING: 8 PUNTOS
        # ------------------------------------------------------

        if lower_registrado:

            for punto in range(1, 9):

                medida_a = decimal_o_none(f"lower_a_{punto}")
                medida_b = decimal_o_none(f"lower_b_{punto}")

                if medida_a is None and medida_b is None:
                    continue

                cursor.execute("""
                    INSERT INTO chinalco_hp_head_bujes (
                        head_id,
                        tipo_buje,
                        punto,
                        medida_a,
                        medida_b
                    )
                    VALUES (%s, 'LOWER', %s, %s, %s);
                """, (
                    head_id,
                    punto,
                    medida_a,
                    medida_b
                ))

        # ------------------------------------------------------
        # RANURAS SOCKET LINER: 8 PUNTOS
        # ------------------------------------------------------

        if ranuras_registradas:

            for punto in range(1, 9):

                medida_a = decimal_o_none(f"ranura_a_{punto}")
                medida_b = decimal_o_none(f"ranura_b_{punto}")

                if medida_a is None and medida_b is None:
                    continue

                cursor.execute("""
                    INSERT INTO chinalco_hp_head_ranuras (
                        head_id,
                        punto,
                        medida_a,
                        medida_b
                    )
                    VALUES (%s, %s, %s, %s);
                """, (
                    head_id,
                    punto,
                    medida_a,
                    medida_b
                ))

        assets_subidos = subir_archivos_cloudinary(
            cursor=cursor,
            archivos=archivos,
            etapa=4,
            registro_id=head_id,
            equipo=equipo
        )

                
        conn.commit()

        flash(
            f"Inspección de Socket y Main Frame #{head_id} "
            "guardada correctamente.",
            "success"
        )

    except (ValueError, psycopg2.Error) as error:

        if conn:
            conn.rollback()
            eliminar_assets_cloudinary(assets_subidos)

        app.logger.exception(
            "Error al guardar inspección de Socket y Main Frame"
        )

        flash(
            f"No se pudo guardar la inspección: {error}",
            "error"
        )

    finally:

        if cursor:
            cursor.close()

        if conn:
            conn.close()

    return redirect(
        url_for("chinalco_chancadora") + "#form-socket"
    )

@app.route("/chinalco_chancadora/5/guardar", methods=["POST"])
def guardar_chinalco_hp_excentrica():

    conn = None
    cursor = None

    try:
        fecha = texto_o_none("fecha")
        equipo = texto_o_none("equipo")
        supervisor = texto_o_none("supervisor")

        if not fecha:
            raise ValueError("La fecha es obligatoria.")

        if equipo not in ("BR-01", "BR-02"):
            raise ValueError("El equipo seleccionado no es válido.")

        if not supervisor:
            raise ValueError("El supervisor es obligatorio.")

        conn = get_db_connection()
        cursor = conn.cursor()

        cursor.execute("""
            INSERT INTO chinalco_hp_excentrica (
                fecha,
                equipo,
                supervisor,
                eje_central_estado,
                eccentric_bushing_estado,
                engranaje_corona_estado,
                pinon_contraeje_estado,
                lower_thrust_bearing_estado,
                upper_thrust_bearing_estado,
                observaciones
            )
            VALUES (
                %s, %s, %s, %s, %s,
                %s, %s, %s, %s, %s
            )
            RETURNING id;
        """, (
            fecha,
            equipo,
            supervisor,
            texto_o_none("eje_central_estado"),
            texto_o_none("eccentric_bushing_estado"),
            texto_o_none("engranaje_corona_estado"),
            texto_o_none("pinon_contraeje_estado"),
            texto_o_none("lower_thrust_bearing_estado"),
            texto_o_none("upper_thrust_bearing_estado"),
            texto_o_none("observaciones")
        ))

        registro_id = cursor.fetchone()[0]

        assets_subidos = subir_archivos_cloudinary(
            cursor=cursor,
            archivos=archivos,
            etapa=5,
            registro_id=registro_id,
            equipo=equipo
        )

        conn.commit()

        flash(
            f"Inspección de excéntrica #{registro_id} "
            "guardada correctamente.",
            "success"
        )

    except (ValueError, psycopg2.Error) as error:

        if conn:
            conn.rollback()
            eliminar_assets_cloudinary(assets_subidos)

        app.logger.exception(
            "Error al guardar inspección de excéntrica"
        )

        flash(
            f"No se pudo guardar la inspección: {error}",
            "error"
        )

    finally:

        if cursor:
            cursor.close()

        if conn:
            conn.close()

    return redirect(
        url_for("chinalco_chancadora") + "#form-excentrica"
    )


@app.route('/chinalco_altura', methods=['GET', 'POST'])
def chinalco_altura():
    import psycopg2
    conn = psycopg2.connect(os.environ.get('DATABASE_URL'))
    c = conn.cursor()
    
    sel = request.args.get('equipo', request.form.get('equipo', 'BR-01'))

    c.execute('SELECT * FROM chinalco_altura WHERE equipo = %s ORDER BY fecha_ini ASC;', (sel,))
    registros = c.fetchall()    
    temp = 0
    for i in registros:
        if i[8] is not None:
            temp += i[8]

    promedio = round(temp / len(registros), 10) if len(registros) > 0 else None

    if registros[len(registros)-1][10]:
        camp = registros[len(registros)-1][1] 
    else:
        camp = 1

    c.execute('SELECT tons_acum, alt FROM chinalco_altura_med WHERE equipo = %s AND id_camp = %s ORDER BY tons_acum DESC LIMIT 1;', (sel, camp))
    data = c.fetchone()

    if request.method == 'POST':
        fecha = request.form.get('fecha')
        equipo = request.form.get('equipo')
        altura_actual = request.form.get('alt')
        toneladas_acumuladas = request.form.get('tons_acum')

        c.execute('INSERT INTO chinalco_altura_med ( id_camp, fecha, equipo, alt, tons_acum) VALUES (%s, %s, %s, %s, %s);', (camp, fecha, equipo, altura_actual, toneladas_acumuladas))
        conn.commit()
        flash('✅ Registro guardado!')

        if request.form.get('newCycle'):
            c.execute('UPDATE chinalco_altura SET fecha_fin = %s, actual = FALSE, alt_fin = %s WHERE equipo = %s AND id_camp = %s;', (fecha, altura_actual, equipo, camp))
            conn.commit()
            flash('✅ Campaña finalizada!')

            newalt = request.form.get('newAlt')

            # Calcular avg_tons

            # c.execute('SELECT tons_acum, alt FROM chinalco_altura_med WHERE equipo = %s AND id_camp = %s;', (sel, camp))
            # datos_med = c.fetchall()
    
            # c.execute('SELECT AVG(tons_acum) FROM chinalco_altura WHERE equipo = %s;', (sel,))
            # his_avg_tons = c.fetchone()[0]

            c.execute("""
                SELECT tons_acum, alt
                FROM chinalco_altura_med
                WHERE equipo = %s AND id_camp = %s;
            """, (sel, camp))

            datos_med = c.fetchall()

            if len(datos_med) >= 2:
                # Separar los valores X e Y
                xs = [float(row[0]) for row in datos_med]
                ys = [float(row[1]) for row in datos_med]

                n = len(datos_med)

                # Aplicar la fórmula de regresión lineal
                numerador = (
                    n * sum(x * y for x, y in zip(xs, ys))
                    - sum(xs) * sum(ys)
                )

                denominador = (
                    n * sum(x ** 2 for x in xs)
                    - sum(xs) ** 2
                )

                if denominador != 0:
                    pendiente = numerador / denominador
                else:
                    pendiente = 0  # Todos los valores X son iguales

            else:
                # Menos de 2 mediciones: obtener el promedio histórico
                c.execute("""
                    SELECT AVG(tons_acum)
                    FROM chinalco_altura
                    WHERE equipo = %s;
                """, (sel,))

                pendiente = c.fetchone()[0]


            c.execute('INSERT INTO chinalco_altura (id_camp, equipo, fecha_ini, actual, alt_ini, avg_tons) VALUES (%s, %s, %s, TRUE, %s, %s);', (camp+1, equipo, fecha, newalt, pendiente))
            conn.commit()

            c.execute('INSERT INTO chinalco_altura_med ( id_camp, fecha, equipo, alt, tons_acum) VALUES (%s, %s, %s, %s, %s);', (camp+1, fecha, equipo, newalt, toneladas_acumuladas))
            conn.commit()

            flash('✅ Nueva campaña iniciada!')

        conn.close()



        return redirect(url_for('chinalco'))

    conn.close()

    return render_template('chinalco_altura.html', registros=registros, promedio=promedio, sel=sel, camp=camp, data=data)

@app.route('/chinalco_graf_BR', methods=['GET'])
def chinalco_graf_br():
    import os
    import psycopg2

    ALTURA_MINIMA = 80.0

    conn = psycopg2.connect(os.environ.get('DATABASE_URL'))
    c = conn.cursor()

    try:
        # 1. Obtener campañas
        c.execute("""
            SELECT equipo, id_camp, alt_ini, alt_fin,
                   actual, tons_prod, tons_acum, fecha_fin
            FROM chinalco_altura
            ORDER BY fecha_ini ASC
        """)
        campañas = c.fetchall()

        equipos = sorted(set(r[0] for r in campañas if r[0]))
        graficos = {}

        for equipo in equipos:

            # 2. Encontrar la campaña actual del equipo
            campañas_actuales = [
                r for r in campañas
                if r[0] == equipo and r[4] is True
            ]

            campaña_actual = (
                campañas_actuales[-1]
                if campañas_actuales else None
            )

            if campaña_actual is None:
                graficos[equipo] = {
                    'puntos': [],
                    'pendiente': None,
                    'tasa_historica': None,
                    'toneladas_actuales': None,
                    'altura_actual': None,
                    'toneladas_objetivo': None,
                    'toneladas_objetivo_historico': None,
                    'altura_minima': ALTURA_MINIMA,
                    'linea_proyectada': [],
                    'linea_historica': []
                }
                continue

            id_camp_actual = campaña_actual[1]

            # 3. Obtener SOLO las mediciones de la campaña actual
            c.execute("""
                SELECT alt, tons_acum, fecha
                FROM chinalco_altura_med
                WHERE equipo = %s
                  AND id_camp = %s
                  AND alt IS NOT NULL
                  AND tons_acum IS NOT NULL
                ORDER BY tons_acum ASC, fecha ASC
            """, (equipo, id_camp_actual))

            mediciones = c.fetchall()
            puntos = []

            for alt, tons, fecha in mediciones:
                try:
                    x = float(tons)
                    y = float(alt)

                    if x >= 0 and y > 0:
                        puntos.append([x, y])
                except (TypeError, ValueError):
                    continue

            puntos.sort(key=lambda p: p[0])

            # 4. Calcular desgaste promedio de campañas históricas
            historico = []

            for r in campañas:
                eq, id_camp, alt_ini, alt_fin, actual, tons_prod, tons_acum, fecha_fin = r

                if eq != equipo or actual or fecha_fin is None:
                    continue

                try:
                    ai = float(alt_ini)
                    af = float(alt_fin)
                    tp = float(tons_prod)

                    if tp > 0 and ai > af:
                        tasa = (ai - af) / tp * 1000
                        historico.append(tasa)

                except (TypeError, ValueError):
                    continue

            tasa_historica = (
                sum(historico) / len(historico)
                if historico else None
            )

            toneladas_ultima_medicion = (
                puntos[-1][0] if puntos else 0
            )

            # Valores de salida
            pendiente = None
            toneladas_inicial = None
            altura_inicial = None
            toneladas_objetivo = None
            toneladas_objetivo_historico = None

            linea_proyectada = []
            linea_historica = []

            # 5. Punto de referencia: última medición actual
            if puntos:
                toneladas_inicial, altura_inicial = puntos[0]
                toneladas_actual, altura_actual = puntos[-1]
                  
            else:
                # Si aún no hay mediciones, usar el inicio
                # de la campaña actual como referencia
                try:
                    altura_inicial = float(campaña_actual[2])
                    toneladas_inicial = (
                        float(campaña_actual[6])
                        if campaña_actual[6] is not None
                        else None
                    )
                except (TypeError, ValueError):
                    altura_inicial = None
                    toneladas_inicial = None

            # 6. Proyección por regresión lineal
            # Utiliza exclusivamente los puntos de la campaña actual
            if len(puntos) >= 2:
                xs = [p[0] for p in puntos]
                ys = [p[1] for p in puntos]

                x_prom = sum(xs) / len(xs)
                y_prom = sum(ys) / len(ys)

                denominador = sum(
                    (x - x_prom) ** 2 for x in xs
                )

                if denominador > 0:
                    m = sum(
                        (xs[i] - x_prom) * (ys[i] - y_prom)
                        for i in range(len(puntos))
                    ) / denominador

                    b = y_prom - m * x_prom

                    # Desgaste en mm por cada 1000 toneladas
                    pendiente = m * 1000

                    # Proyectar solo si existe desgaste
                    if (
                        m < 0
                        and altura_inicial is not None
                        and toneladas_inicial is not None
                        and altura_inicial > ALTURA_MINIMA
                    ):
                        x_objetivo = (
                            ALTURA_MINIMA - b
                        ) / m

                        if x_objetivo >= toneladas_inicial:
                            toneladas_objetivo = x_objetivo

                            linea_proyectada = [
                                [toneladas_inicial, altura_inicial],
                                [toneladas_objetivo, ALTURA_MINIMA]
                            ]

            # 7. Proyección independiente por promedio histórico
            # Se calcula aunque también exista la regresión
            if (
                tasa_historica is not None
                # and tasa_historica > 0
                and toneladas_inicial is not None
                and altura_inicial is not None
                and altura_inicial > ALTURA_MINIMA
            ):
                toneladas_objetivo_historico = (
                    toneladas_inicial
                    + (altura_inicial - ALTURA_MINIMA)
                    / tasa_historica * 1000
                )

                linea_historica = [
                    [toneladas_inicial, altura_inicial],
                    [toneladas_objetivo_historico, ALTURA_MINIMA]
                ]

            # 8. Guardar datos para la plantilla
            graficos[equipo] = {
                'puntos': puntos,
                'pendiente': pendiente,
                'tasa_historica': tasa_historica,
                'toneladas_inicial': toneladas_inicial,
                'altura_inicial': altura_inicial,
                'toneladas_objetivo': toneladas_objetivo,
                'toneladas_objetivo_historico': toneladas_objetivo_historico,
                'altura_minima': ALTURA_MINIMA,
                'linea_proyectada': linea_proyectada,
                'linea_historica': linea_historica,
                'toneladas_actual': toneladas_actual,
                'altura_actual': altura_actual,
                'toneladas_ultima_medicion': toneladas_ultima_medicion
            }

    finally:
        c.close()
        conn.close()

    return render_template(
        'chinalco_graf_BR.html',
        graficos=graficos
    )

@app.route('/chinalco_graf', methods=['GET', 'POST'])
def chinalco_graf():
    # with open('static/data/fajatest.json', 'r', encoding='utf-8') as archivo:
    #     registros = json.load(archivo)
    import psycopg2
    from datetime import datetime
    conn = psycopg2.connect(os.environ.get('DATABASE_URL'))
    c = conn.cursor()
    
    sel = request.args.get('equipo', request.form.get('equipo', 'TC-01'))
    c.execute('SELECT equipo, fecha, obs, supervisor, temp_mtr_rdc, temp_pol_cab_lf, temp_pol_cab_ll, temp_pol_col_lf, temp_pol_col_ll, vbcn_cab, vbcn_cent, vbcn_col, temp_pol_cps_lf, temp_pol_cps_ll, temp_ten_cab_lf, temp_ten_cab_ll, temp_ten_col_lf, temp_ten_col_ll FROM chinalco_faja WHERE equipo = %s ORDER BY fecha ASC', (sel,))
    registros = c.fetchall()
    c.execute('select distinct equipo from chinalco_faja order by equipo')
    equipos = c.fetchall()
    conn.close()

    ttdt = 8
    if sel in ["TC-02","TC-04"]:
        ttdt = 14

    nombres_variables = {
    0: "Temperatura moto reductor",
    1: "Temperatura polea de cabeza lado fijo",
    2: "Temperatura polea de cabeza lado libre",
    3: "Temperatura polea de cola lado fijo",
    4: "Temperatura polea de cola lado libre",
    5: "Vibraciones lado cabeza",
    6: "Vibraciones lado central",
    7: "Vibraciones lado cola",
    8: "Temperatura polea contrapeso lado fijo",
    9: "Temperatura polea contrapeso lado libre",
    10: "Temperatura tensor - lado cabeza lado fijo",
    11: "Temperatura tensor - lado cabeza lado libre",
    12: "Temperatura tensor - lado cola lado fijo",
    13: "Temperatura tensor - lado cola lado libre"
    }

    return render_template('chinalco_graf.html', registros=registros, equipos=equipos, sel=sel, ttdt=ttdt, title=nombres_variables)

@app.route('/chinalco_faja')
def chinalco_faja():
    return render_template('chinalco_faja.html')

@app.route('/chinalco_faja/guardar', methods=['POST'])
def guardar_chinalco_faja():
    tabla = str('chinalco_faja')
    datos = {}
    campos = ['equipo','supervisor','obs','temp_pol_cab_ll','temp_pol_cab_lf','temp_pol_col_ll','temp_pol_col_lf','temp_ten_cab_ll','temp_ten_cab_lf','temp_ten_col_ll','temp_ten_col_lf','temp_pol_cps_ll','temp_pol_cps_lf','temp_mtr_rdc','vbcn_cab','vbcn_col','vbcn_cent']
    for campo in campos:
        valor = request.form.get(campo, '')
        try:
            if valor == '':
                datos[campo] = None
            elif '.' in str(valor):
                datos[campo] = float(valor)
            else:
                try:
                    datos[campo] = int(valor)
                except:
                    datos[campo] = valor
        except:
            datos[campo] = valor

    fotos_paths = {}
    for key in request.files:
        foto = request.files[key]
        if foto and foto.filename:
            try:
                resultado = cloudinary.uploader.upload(
                    foto,
                    folder='protocolos',
                    transformation=[{'width': 800, 'height': 600, 'crop': 'limit', 'quality': 60}]
                )
                fotos_paths[f'foto_path_{key.replace("foto_", "")}'] = resultado['secure_url']
            except Exception as e:
                print(f'Error subiendo foto {key}: {e}')

    guardar_DB(datos, tabla)
    flash('✅ Protocolo guardado!')
    return redirect(url_for('chinalco'))

@app.route('/chinalco_tareo', methods=['GET'])
def chinalco_tareo():
    import os
    import psycopg2

    conn = psycopg2.connect(os.environ.get('DATABASE_URL'))
    c = conn.cursor()

    c.execute("""
        SELECT codigo, descripcion
        FROM chinalco_equipos
        ORDER BY codigo;
    """)

    equipos = c.fetchall()

    c.execute("""
        SELECT dni, nombre, cargo
        FROM chinalco_personal
        WHERE tipo = 'Worker'
        ORDER BY nombre;
    """)

    workers = c.fetchall()

    conn.close()

    return render_template('chinalco_tareo.html', equipos=equipos, workers=workers)

@app.route('/chinalco_tareo/guardar', methods=['POST'])
def chinalco_tareo_guardar():

    import os
    import psycopg2

    conn = psycopg2.connect(os.environ.get('DATABASE_URL'))
    c = conn.cursor()

    fecha = request.form.get('fecha')
    equipo = request.form.get('equipo')

    descripcion_actividad = request.form.get('descripcion_actividad')
    procedimiento_detallado = request.form.get('procedimiento_detallado')
    recursos_utilizados = request.form.get('recursos_utilizados')

    hora_inicio = request.form.get('hora_inicio') or None
    hora_fin = request.form.get('hora_fin') or None
    horas_trabajadas = request.form.get('horas_trabajadas') or None

    estado_equipo = request.form.get('estado_equipo')

    inicio_parada = request.form.get('inicio_parada') or None
    fin_parada = request.form.get('fin_parada') or None
    horas_parada = request.form.get('horas_parada') or None

    numero_personas = request.form.get('numero_personas') or None
    horas_hombre = request.form.get('horas_hombre') or None

    supervisor = request.form.get('supervisor')

    # CHECKBOXES MULTIPLES
    ejecutores = request.form.getlist('ejecutores')

    tipo_mantenimiento = request.form.get('tipo_mantenimiento')
    estatus = request.form.get('estatus')

    avance = request.form.get('avance') or None

    condicion_final = request.form.get('condicion_final')

    c.execute("""
        INSERT INTO chinalco_tareo (

            fecha,
            equipo,

            descripcion_actividad,
            procedimiento_detallado,
            recursos_utilizados,

            hora_inicio,
            hora_fin,
            horas_trabajadas,

            estado_equipo,

            inicio_parada,
            fin_parada,
            horas_parada,

            numero_personas,
            horas_hombre,

            supervisor,
            ejecutores,

            tipo_mantenimiento,
            estatus,
            avance,

            condicion_final

        )
        VALUES (
            %s,%s,
            %s,%s,%s,
            %s,%s,%s,
            %s,
            %s,%s,%s,
            %s,%s,
            %s,%s,
            %s,%s,%s,
            %s
        )
    """,
    (
        fecha,
        equipo,

        descripcion_actividad,
        procedimiento_detallado,
        recursos_utilizados,

        hora_inicio,
        hora_fin,
        horas_trabajadas,

        estado_equipo,

        inicio_parada,
        fin_parada,
        horas_parada,

        numero_personas,
        horas_hombre,

        supervisor,
        ejecutores,

        tipo_mantenimiento,
        estatus,
        avance,

        condicion_final
    ))

    conn.commit()
    conn.close()

    return redirect('/chinalco_tareo')

@app.route('/chinalco_tareo_reg')
def chinalco_tareo_reg():
    import psycopg2
    import os
    import json
    from datetime import date, timedelta

    conn = psycopg2.connect(os.environ.get('DATABASE_URL'))
    c = conn.cursor()

    # Registros para tabla
    c.execute("""
        SELECT
            id,
            fecha,
            equipo,
            descripcion_actividad,
            supervisor,
            ejecutores,
            tipo_mantenimiento,
            estatus,
            horas_hombre,
            condicion_final,
            cmms
        FROM chinalco_tareo
        ORDER BY id DESC;
    """)

    registros = c.fetchall()

    # Para Graf #1
    c.execute("""
        SELECT
            TO_CHAR(fecha, 'YYYY-MM') as mes,
            COUNT(*) as total
        FROM chinalco_tareo
        GROUP BY 1
        ORDER BY 1
    """)

    ots_mes = c.fetchall()

    meses = [r[0] for r in ots_mes]
    totales_mes = [r[1] for r in ots_mes]

    # Para Graf #2 
    c.execute("""
        SELECT
            fecha,
            COUNT(*) as total
        FROM chinalco_tareo
        WHERE fecha >= CURRENT_DATE - INTERVAL '30 days'
        GROUP BY fecha
        ORDER BY fecha
    """)

    ots_dia = c.fetchall()

    #Calc
    inicio = date.today() - timedelta(days=30)
    fin = date.today()

    dic_ots = {
        r[0]: r[1]
        for r in ots_dia
    }

    dias = []
    totales_dia = []

    actual = inicio

    while actual <= fin:

        dias.append(actual.strftime('%d-%m'))

        totales_dia.append(
            dic_ots.get(actual, 0)
        )

        actual += timedelta(days=1)

    conn.close()

    return render_template(
        'chinalco_tareo_reg.html',
        registros=registros,

        meses=json.dumps(meses),
        totales_mes=json.dumps(totales_mes),

        dias=json.dumps(dias),
        totales_dia=json.dumps(totales_dia),

        hoy=date.today().strftime('%d-%m')
    )

@app.route('/chinalco_reporte/cerrar/<int:id>', methods=['POST'])
def chinalco_reporte_cerrar(id):
    import psycopg2
    import os
    conn = psycopg2.connect(os.environ.get('DATABASE_URL'))
    c = conn.cursor()

    c.execute("""
        UPDATE chinalco_tareo
        SET cmms = TRUE
        WHERE id = %s
          AND cmms = FALSE
    """, (id,))

    conn.commit()
    conn.close()

    return redirect('/chinalco_tareo_reg')

@app.route('/chinalco_reporte/<int:id>', methods=['GET'])
def chinalco_reporte(id):
    import psycopg2
    import os
    
    conn = psycopg2.connect(os.environ.get('DATABASE_URL'))
    c = conn.cursor()

    c.execute("""
        SELECT *
        FROM chinalco_tareo
        WHERE id = %s
    """, (id,))

    registro = c.fetchone()

    conn.close()

    return render_template(
        'chinalco_reporte.html',
        registro=registro
    )

@app.route('/chinalco_checklist')
def Chinalco_checklist():
    return render_template('chinalco_checklist.html')

@app.route('/chinalco_checklist/guardar', methods=['POST'])
def guardar_chinalco_checklist():
    tabla = str('chinalco_checklist')
    datos = {}
    campos = ['supervisor','equipo','param_set_act','param_alt_bowl','param_dist_alim','param_obs','lub_lvl_oil','lub_temp_oil','lub_ceje_bar','lub_temp_sum','lub_temp_ret','lub_oil_sts','lub_filtros','lub_extras','lub_malla','lub_obs','hyd_lvl_oil','hyd_clam_bar','hyd_trmp_bar','hyd_extras','hyd_obs','trt_vibracion','trt_uniones','trt_obs','tms_faja_pole','tms_sts','tms_obs','mot_current','mot_kw','mot_vb_nde','mot_vb_de','mot_temp_mtll','mot_temp_mtla','mot_obs','other_general','other_extras','other_obs']
    for campo in campos:
        valor = request.form.get(campo, '')
        try:
            if valor == '':
                datos[campo] = None
            elif '.' in str(valor):
                datos[campo] = float(valor)
            else:
                try:
                    datos[campo] = int(valor)
                except:
                    datos[campo] = valor
        except:
            datos[campo] = valor

    fotos_paths = {}
    for key in request.files:
        foto = request.files[key]
        if foto and foto.filename:
            try:
                resultado = cloudinary.uploader.upload(
                    foto,
                    folder='protocolos',
                    transformation=[{'width': 800, 'height': 600, 'crop': 'limit', 'quality': 60}]
                )
                fotos_paths[f'foto_path_{key.replace("foto_", "")}'] = resultado['secure_url']
            except Exception as e:
                print(f'Error subiendo foto {key}: {e}')

    guardar_DB(datos, tabla)
    flash('✅ Protocolo guardado!')
    return redirect(url_for('chinalco'))

@app.route('/chinalco_head_assembly')
def chinalco_head_assembly():
    return render_template('chinalco_head_assembly.html')

@app.route('/chinalco_head_assembly/guardar', methods=['POST'])
def guardar_chinalco_head():
    tabla = str('chinalco_head')
    datos = {}
    campos = ['equipo','up_a1','up_b1','up_a2','up_b2','up_a3','up_b3','low_a1','low_b1','low_a2','low_b2','low_a3','low_b3','low_a4','low_b4','low_a5','low_b5','low_a6','low_b6','low_a7','low_b7','low_a8','low_b8','obs','supervisor']
    for campo in campos:
        valor = request.form.get(campo, '')
        try:
            if valor == '':
                datos[campo] = None
            elif '.' in str(valor):
                datos[campo] = float(valor)
            else:
                try:
                    datos[campo] = int(valor)
                except:
                    datos[campo] = valor
        except:
            datos[campo] = valor

    fotos_paths = {}
    for key in request.files:
        foto = request.files[key]
        if foto and foto.filename:
            try:
                resultado = cloudinary.uploader.upload(
                    foto,
                    folder='protocolos',
                    transformation=[{'width': 800, 'height': 600, 'crop': 'limit', 'quality': 60}]
                )
                fotos_paths[f'foto_path_{key.replace("foto_", "")}'] = resultado['secure_url']
            except Exception as e:
                print(f'Error subiendo foto {key}: {e}')

    guardar_DB(datos, tabla)
    flash('✅ Protocolo guardado!')
    return redirect(url_for('chinalco'))

#Chinalco fin 

@app.route('/mantenimiento')
def mantenimiento():
    return render_template('index.html')

@app.route('/armado')
def armado():
    return render_template('armado.html')

@app.route('/resumen')
def resumen():
    return render_template('resumen.html')

@app.route('/armado/guardar', methods=['POST'])
def guardar_armado_route():
    datos = {}
    campos = ['equipo','cliente','id_bowl','id_head','id_bowl_turno','id_bowl_forro','id_head_turno','id_head_forro','supervisor_metso','supervisor_cliente','fecha_inicio','fecha_termino','hora_inicio_h','hora_inicio_m','hora_fin_h','hora_fin_m','ub_paso1_estado','ub_paso1_obs','ub_paso2_obs','ub_paso3_estado','ub_paso3_obs','ub_paso4_estado','ub_paso4_obs','ub_paso5_estado','ub_paso5_obs','upper_bushing_cambio','upper_A1','upper_B1','upper_A2','upper_B2','upper_A3','upper_B3','ub_paso7_obs','ub_paso8_obs','ub_paso9_obs','ub_paso10_obs','ub_paso11_obs','ub_paso12_obs','ub_paso13_obs','ub_paso14_obs','ub_paso15_obs','upper_nuevo_A1','upper_nuevo_B1','upper_nuevo_A2','upper_nuevo_B2','upper_nuevo_A3','upper_nuevo_B3','lb_paso16_estado','lb_paso16_obs','lb_paso161_obs','lb_paso17_estado','lb_paso17_obs','lower_bushing_cambio','lower_A1','lower_B1','lower_A2','lower_B2','lower_A3','lower_B3','lower_A4','lower_B4','lower_A5','lower_B5','lower_A6','lower_B6','lb_paso21_obs','lb_paso22_obs','lb_paso221_obs','lb_paso24_obs','lb_paso25_obs','lb_paso26_obs','lower_nuevo_A1','lower_nuevo_B1','lower_nuevo_A2','lower_nuevo_B2','lower_nuevo_A3','lower_nuevo_B3','lower_nuevo_A4','lower_nuevo_B4','lower_nuevo_A5','lower_nuevo_B5','lower_nuevo_A6','lower_nuevo_B6','hb_paso28_estado','hb_paso28_obs','hb_paso29_estado','hb_paso29_obs','head_ball_cambio','hb_paso31_real','hb_paso31_obs','hb_paso32_real','hb_paso32_obs','hb_paso33_real','hb_paso33_obs','carter_sup_estado','carter_sup_obs','carter_inf_estado','carter_inf_obs','feed_plate_estado','fp_paso36_obs','feed_plate_cambio','feed_plate_altura','feed_plate_desgaste','feed_plate_nueva_medida','fp_paso38_estado','fp_paso38_obs','fp_paso39_estado','fp_paso39_obs','fp_paso40_obs','ln_paso41_estado','ln_paso41_obs','ln_diametro','ln_espaciamiento','ln_torque50','ln_torque75','ln_torque100','ln_serial_torq','ln_gap1','ln_gap2','epoxi_cantidad','epoxi_cantidad_bowl','epoxi_venc_catalizador','epoxi_venc_epoxico','epoxi_temp_sin_cat','epoxi_temp_con_cat','gap_headcore_headliner','gap_bowl_bowlliner','bowl_paso54_estado','bowl_paso54_obs','bowl_medida_hooper','bowl_paso56_estado','bowl_paso56_obs','bowl_paso57_estado','bowl_paso57_obs','bowl_paso58_estado','bowl_paso58_obs','bowl_medida_fisuras','bowl_paso582_obs','bowl_paso60_estado','bowl_paso60_obs','bowl_paso61_estado','bowl_paso61_obs','bowl_paso62_estado','bowl_paso62_obs','bowl_medida_fisura62','bowl_paso63_estado','bowl_paso63_obs','bowl_paso64_estado','bowl_paso64_obs','bowl_paso65_obs','bowl_paso622_obs','hora_fin_h','hora_fin_m','hc_insp_estado','hc_insp_obs','hc_ndt_obs','hc_pernos_estado','hc_pernos_obs','hc_aceite_obs','hc_limpieza_estado','hc_limpieza_obs','hc_grasa_obs','hc_cambio','recomendaciones','correo_destino']
    for campo in campos:
        valor = request.form.get(campo, '')
        try:
            if valor == '':
                datos[campo] = None
            elif '.' in str(valor):
                datos[campo] = float(valor)
            else:
                try:
                    datos[campo] = int(valor)
                except:
                    datos[campo] = valor
        except:
            datos[campo] = valor

    fotos_paths = {}
    for key in request.files:
        foto = request.files[key]
        if foto and foto.filename:
            try:
                resultado = cloudinary.uploader.upload(
                    foto,
                    folder='protocolos',
                    transformation=[{'width': 800, 'height': 600, 'crop': 'limit', 'quality': 60}]
                )
                fotos_paths[f'foto_path_{key.replace("foto_", "")}'] = resultado['secure_url']
            except Exception as e:
                print(f'Error subiendo foto {key}: {e}')

    guardar_armado(datos)
    datos_word = dict(datos)
    datos_word.update(fotos_paths)
    ruta_word = generar_word_armado(datos_word)

    correos = []
    for key in ['correo_raul', 'correo_jason', 'correo_joselyn', 'correo_mauricio', 'correo_miguel', 'correo_francisco', 'correo_edgar', 'correo_juan', 'correo_marco', 'correo_luis', 'correo_jorge', 'correo_richard', 'correo_jaime', 'correo_elvis', 'correo_gabriel']:
        val = request.form.get(key, '')
        if val:
            correos.append(val)
    correo_extra = request.form.get('correo_destino', '').strip()
    if correo_extra:
        correos.append(correo_extra)
    correo_destino = ', '.join(correos)

    if correo_destino:
        try:
            ruta_correo = generar_word_armado(datos_word)
            asunto = f"Protocolo Armado H&B | {str(datos.get('fecha_termino') or '')} | {str(datos.get('equipo') or '')} | {str(datos.get('supervisor_metso') or '')}"
            enviar_correo(correo_destino, asunto, ruta_correo)
        except Exception as e:
            print(f'Error correo: {e}')
    flash('✅ Protocolo guardado y enviado por correo!')
    return redirect(url_for('mantenimiento'))

@app.route('/cambio')
def cambio():
    return render_template('cambio.html')

@app.route('/cambio/guardar', methods=['POST'])
def guardar_cambio_route():
    datos = {}
    campos = ['fecha_inicio','fecha_termino','supervisor_cliente','supervisor_metso','cliente','chancadora',
        'head_saliente','bowl_saliente','altura_bowl_saliente','hora_inicio_h','hora_inicio_m','correo_destino',
        'anillo_roscas_estado','anillo_roscas_obs','anillo_ndt_obs','anillo_gap_peineta',
        'anillo_cilindros_estado','anillo_cilindros_obs','hidraulico_nivel_estado','hidraulico_nivel_obs',
        'gap_aro_v1','gap_aro_v2','gap_aro_v3','clamping_fugas_estado','clamping_fugas_obs',
        'sl_ranuras_estado','sl_ranuras_obs','socket_B1','socket_A1','socket_B2','socket_A2',
        'socket_B3','socket_A3','socket_B4','socket_A4','socket_B5','socket_A5','socket_B6','socket_A6',
        'socket_med_a','socket_med_b','socket_med_c','socket_med_d',
        'sl_asentamiento_estado','sl_asentamiento_obs','sl_gap_interior','sl_gap_exterior',
        'sl_fisuras_estado','sl_fisuras_obs','sl_deformaciones_estado','sl_deformaciones_obs',
        'sl_canales_estado','sl_canales_obs','sl_cambio_ahora','sl_cambio_siguiente',
        'sl_ret_precalentar','sl_ret_precalentar_obs','sl_ret_tornillos','sl_ret_tornillos_obs',
        'sl_mont_precalentar','sl_mont_precalentar_obs','sl_mont_tornillos','sl_mont_tornillos_obs',
        'sl_mont_enfriamiento','sl_mont_enfriamiento_obs','sl_mont_asentamiento','sl_mont_asentamiento_obs',
        'sl_mont_gap_interno','sl_mont_gap_externo','socket_fisuras_estado','socket_fisuras_obs',
        'socket_pernos_estado','socket_pernos_obs','socket_ranuras_estado','socket_ranuras_obs',
        'socket_deform_estado','socket_deform_obs','socket_canales_estado','socket_canales_obs',
        'socket_gap_0','socket_gap_90','socket_gap_180','socket_gap_270',
        'socket_cambio_ahora','socket_cambio_siguiente','sk_ret_calentar_obs',
        'sk_sal_A1','sk_sal_A2','sk_sal_A3','sk_sal_A4','sk_sal_B1','sk_sal_B2','sk_sal_B3','sk_sal_B4',
        'sk_sal_C1','sk_sal_C2','sk_sal_C3','sk_sal_C4','sk_sal_D1','sk_sal_D2','sk_sal_D3','sk_sal_D4',
        'sk_mont_calentar_obs','sk_mont_enfriar_obs','sk_mont_gap_obs',
        'sk_new_A1','sk_new_A2','sk_new_A3','sk_new_A4','sk_new_B1','sk_new_B2','sk_new_B3','sk_new_B4',
        'sk_new_C1','sk_new_C2','sk_new_C3','sk_new_C4','sk_new_D1','sk_new_D2','sk_new_D3','sk_new_D4',
        'mainshaft_obs','ms_A1','ms_A2','ms_A3','ms_A4','ms_B1','ms_B2','ms_B3','ms_B4',
        'ms_C1','ms_C2','ms_C3','ms_C4','ms_D1','ms_D2','ms_D3','ms_D4','ms_F1','ms_F2','ms_F3','ms_F4',
        'mfl_pernos_estado','mfl_pernos_obs','mfl_medida',
        'mfl_med_A','mfl_med_B','mfl_med_C','mfl_med_D','mfl_med_E','mfl_med_F','mfl_med_G','mfl_med_H',
        'mfl_cambio_ahora','mfl_cambio_siguiente','mfl_mont_pernos','mfl_mont_pernos_obs',
        'mfl_wearing_estado','mfl_wearing_obs',
        'mfl_new_A','mfl_new_B','mfl_new_C','mfl_new_D','mfl_new_E','mfl_new_F','mfl_new_G','mfl_new_H',
        'montura_barras_estado','montura_barras_obs','montura_acumulacion_estado','montura_acumulacion_obs',
        'montura_chocky_estado','montura_chocky_obs','montura_cambio_ahora','montura_cambio_siguiente',
        'montura_brazos_estado','montura_brazos_obs','montura_caja_estado','montura_caja_obs',
        'gp1_cambio','gp1_medida','gp1_obs','gp2_cambio','gp2_medida','gp2_obs',
        'gp3_cambio','gp3_medida','gp3_obs','gp4_cambio','gp4_medida','gp4_obs',
        'gp5_cambio','gp5_medida','gp5_obs','gp6_cambio','gp6_medida','gp6_obs',
        'gp1_medida_nueva','gp2_medida_nueva','gp3_medida_nueva',
        'gp4_medida_nueva','gp5_medida_nueva','gp6_medida_nueva',
        'prot_estatico_estado','prot_estatico_obs','prot_estatico_espesor',
        'prot_dinamico_estado','prot_dinamico_obs','prot_din_fuga','prot_din_fuga_obs','prot_dinamico_desgaste',
        'contrapeso_estado','contrapeso_obs','sello_ut_estado','sello_ut_obs','excentrica_cambio',
        'exc_prot_din_estado','exc_prot_din_obs','exc_pernos_prot_estado','exc_pernos_prot_obs',
        'exc_sellos_estado','exc_sellos_obs','exc_distancia_vertical',
        'exc_bocina_estado','exc_bocina_obs',
        'exc_metro_a1','exc_metro_b1','exc_metro_c1','exc_metro_d1',
        'exc_metro_a2','exc_metro_b2','exc_metro_c2','exc_metro_d2',
        'exc_metro_a3','exc_metro_b3','exc_metro_c3','exc_metro_d3',
        'exc_lower_tb_estado','exc_lower_tb_obs','exc_pernos_lower_estado','exc_pernos_lower_obs',
        'exc_upper_tb_estado','exc_upper_tb_obs','exc_pernos_upper_estado','exc_pernos_upper_obs',
        'exc_rampas_estado','exc_rampas_obs','exc_tornillos_estado','exc_tornillos_obs',
        'exc_backlash','exc_lainas','chute_faldon_estado','chute_faldon_obs',
        'chute_liners_estado','chute_liners_obs','chute_placa_estado','chute_placa_obs',
        'mainshaft_cambio',
        'ms_sal_alt_a1','ms_sal_alt_a1_ver','ms_sal_alt_a2','ms_sal_alt_a2_ver',
        'ms_sal_alt_a3','ms_sal_alt_a3_ver','ms_sal_alt_a4','ms_sal_alt_a4_ver',
        'ms_sal_gap_sup','ms_sal_gap_sup_ver','ms_sal_gap_inf','ms_sal_gap_inf_ver',
        'ms_carga_grua','ms_presion_bomba','ms_tipo_aceite','ms_ent_serie',
        'ms_ent_metro_a1_0','ms_ent_metro_a1_90','ms_ent_metro_a1_180','ms_ent_metro_a1_270','ms_ent_metro_a1_ver',
        'ms_ent_metro_a2_0','ms_ent_metro_a2_90','ms_ent_metro_a2_180','ms_ent_metro_a2_270','ms_ent_metro_a2_ver',
        'ms_ent_metro_a3_0','ms_ent_metro_a3_90','ms_ent_metro_a3_180','ms_ent_metro_a3_270','ms_ent_metro_a3_ver',
        'ms_ent_metro_a4_0','ms_ent_metro_a4_90','ms_ent_metro_a4_180','ms_ent_metro_a4_270','ms_ent_metro_a4_ver',
        'ms_ent_metro_a5_0','ms_ent_metro_a5_90','ms_ent_metro_a5_180','ms_ent_metro_a5_270','ms_ent_metro_a5_ver',
        'ms_ent_metro_b_0','ms_ent_metro_b_90','ms_ent_metro_b_180','ms_ent_metro_b_270','ms_ent_metro_b_ver',
        'ms_ent_metro_a6_0','ms_ent_metro_a6_90','ms_ent_metro_a6_180','ms_ent_metro_a6_270','ms_ent_metro_a6_ver',
        'ms_ent_metro_a7_0','ms_ent_metro_a7_90','ms_ent_metro_a7_180','ms_ent_metro_a7_270','ms_ent_metro_a7_ver',
        'ms_ent_metro_a8_0','ms_ent_metro_a8_90','ms_ent_metro_a8_180','ms_ent_metro_a8_270','ms_ent_metro_a8_ver',
        'ms_ent_metro_c_0','ms_ent_metro_c_90','ms_ent_metro_c_180','ms_ent_metro_c_270','ms_ent_metro_c_ver',
        'ms_ent_alt_a1','ms_ent_alt_a1_ver','ms_ent_alt_a2','ms_ent_alt_a2_ver',
        'ms_ent_alt_a3','ms_ent_alt_a3_ver','ms_ent_alt_a4','ms_ent_alt_a4_ver',
        'ms_ent_alt_g1','ms_ent_alt_g1_ver','ms_ent_alt_g2','ms_ent_alt_g2_ver',
        'ms_ent_alt_g3','ms_ent_alt_g3_ver','ms_ent_alt_g4','ms_ent_alt_g4_ver',
        'ms_ent_gap_sup','ms_ent_gap_sup_ver','ms_ent_gap_inf','ms_ent_gap_inf_ver',
        'ms_ent_shims','ms_ent_contacto','ms_termas_cant','ms_termas_cap',
        'ms_diam_b_ini','ms_diam_b_fin','ms_contraccion',
        'ms_post_alt_a1','ms_post_alt_a1_ver','ms_post_alt_a2','ms_post_alt_a2_ver',
        'ms_post_alt_a3','ms_post_alt_a3_ver','ms_post_alt_a4','ms_post_alt_a4_ver',
        'ms_post_alt_g1','ms_post_alt_g1_ver','ms_post_alt_g2','ms_post_alt_g2_ver',
        'ms_post_alt_g3','ms_post_alt_g3_ver','ms_post_alt_g4','ms_post_alt_g4_ver',
        'ms_post_gap_sup','ms_post_gap_sup_ver','ms_post_gap_inf','ms_post_gap_inf_ver',
        'ms_terma1_ini','ms_terma1_fin','ms_terma2_ini','ms_terma2_fin',
        'ms_terma3_ini','ms_terma3_fin','ms_terma4_ini','ms_terma4_fin',
        'ms_terma5_ini','ms_terma5_fin','ms_terma6_ini','ms_terma6_fin',
        'ms_terma7_ini','ms_terma7_fin','ms_terma8_ini','ms_terma8_fin',
        'ms_terma9_ini','ms_terma9_fin','ms_terma10_ini','ms_terma10_fin',
        'ms_terma11_ini','ms_terma11_fin','ms_terma12_ini','ms_terma12_fin',
        'ms_terma13_ini','ms_terma13_fin','ms_terma14_ini','ms_terma14_fin',
        'ms_terma15_ini','ms_terma15_fin','ms_terma16_ini','ms_terma16_fin',
        'ms_terma17_ini','ms_terma17_fin','ms_terma18_ini','ms_terma18_fin',
        'ms_terma19_ini','ms_terma19_fin','ms_terma20_ini','ms_terma20_fin',
        'ms_terma21_ini','ms_terma21_fin','ms_terma22_ini','ms_terma22_fin',
        'ms_terma23_ini','ms_terma23_fin','ms_terma24_ini','ms_terma24_fin',
        'ms_terma25_ini','ms_terma25_fin','ms_terma26_ini','ms_terma26_fin',
        'head_entrante','bowl_entrante','altura_bowl_entrante','altura_final_bowl',
        'hora_fin_h','hora_fin_m','recomendaciones',
        'sistemas_aux_inspeccion','trans_frecuencia',
        'trans_polea_estado','trans_polea_obs','trans_radiador_estado','trans_radiador_obs',
        'acum_pres_1','acum_pres_2','acum_pres_3','acum_pres_4','acum_pres_5',
        'acum_pres_6','acum_pres_7','acum_pres_8','acum_pres_consola',
        'acum_final_1','acum_final_2','acum_final_3','acum_final_4','acum_final_5',
        'acum_final_6','acum_final_7','acum_final_8','acum_final_consola',
        'hidra_bloque_estado','hidra_bloque_obs','hidra_bomba_estado','hidra_bomba_obs',
        'hidra_motor1_estado','hidra_motor1_obs','hidra_motor2_estado','hidra_motor2_obs',
        'hidra_motor3_estado','hidra_motor3_obs',
        'blower_filtro_estado','blower_filtro_obs','blower_cambio_filtro','blower_cambio_obs',
        'lubri_cedazo_estado','lubri_cedazo_obs','lubri_junta_estado','lubri_junta_obs',
        'lubri_lineas_estado','lubri_lineas_obs','trans_inspeccion','hidra_inspeccion',
        'blower_inspeccion','lubri_inspeccion','lubri_presion_filtros']
    for campo in campos:
        valor = request.form.get(campo, '')
        try:
            if valor == '':
                datos[campo] = None
            elif '.' in str(valor):
                datos[campo] = float(valor)
            else:
                try:
                    datos[campo] = int(valor)
                except:
                    datos[campo] = valor
        except:
            datos[campo] = valor

    fotos_paths = {}
    for key in request.files:
        foto = request.files[key]
        if foto and foto.filename:
            try:
                resultado = cloudinary.uploader.upload(
                    foto,
                    folder='protocolos',
                    transformation=[{'width': 800, 'height': 600, 'crop': 'limit', 'quality': 60}]
                )
                fotos_paths[f'foto_path_{key.replace("foto_", "")}'] = resultado['secure_url']
            except Exception as e:
                print(f'Error subiendo foto {key}: {e}')

    guardar_cambio(datos)
    datos_word = dict(datos)
    datos_word.update(fotos_paths)
    ruta_word = generar_word_cambio(datos_word)

    correos = []
    for key in ['correo_raul', 'correo_jason', 'correo_joselyn', 'correo_mauricio', 'correo_miguel', 'correo_francisco', 'correo_edgar', 'correo_juan', 'correo_marco', 'correo_luis', 'correo_jorge', 'correo_richard', 'correo_jaime', 'correo_elvis', 'correo_gabriel']:
        val = request.form.get(key, '')
        if val:
            correos.append(val)
    correo_extra = request.form.get('correo_destino', '').strip()
    if correo_extra:
        correos.append(correo_extra)
    correo_destino = ', '.join(correos)

    if correo_destino:
        try:
            ruta_correo = generar_word_cambio(datos_word)
            asunto_cambio = f"Protocolo Cambio H&B | {str(datos.get('fecha_termino') or '')} | {str(datos.get('chancadora') or '')} | {str(datos.get('supervisor_metso') or '')}"
            enviar_correo(correo_destino, asunto_cambio, ruta_correo)
        except Exception as e:
            print(f'Error correo: {e}')
    flash('✅ Protocolo guardado y enviado por correo!')
    return redirect(url_for('mantenimiento'))

@app.route('/historial/<tipo>')
def historial(tipo):
    from flask import request as freq
    filtros = {}
    if tipo == 'cambio':
        filtros['chancadora'] = freq.args.get('chancadora', '')
        filtros['supervisor_metso'] = freq.args.get('supervisor_metso', '')
        filtros['fecha'] = freq.args.get('fecha', '')
    else:
        filtros['id_bowl'] = freq.args.get('id_bowl', '')
        filtros['id_head'] = freq.args.get('id_head', '')
        filtros['supervisor_metso'] = freq.args.get('supervisor_metso', '')
        filtros['fecha'] = freq.args.get('fecha', '')
    registros = obtener_registros(tipo, filtros)
    return render_template('historial.html', registros=registros, tipo=tipo, filtros=filtros)

@app.route('/tendencias')
def tendencias():
    tab = request.args.get('tab', 'armado')
    tipo_filtro = request.args.get('tipo_filtro', 'id_bowl')
    codigo = request.args.get('codigo', '').strip()

    upper = []
    fechas_armado = []
    upper_A1 = upper_B1 = upper_A2 = upper_B2 = upper_A3 = upper_B3 = []
    lower_A1 = lower_B1 = lower_A2 = lower_B2 = lower_A3 = lower_B3 = []
    lower_A4 = lower_B4 = lower_A5 = lower_B5 = lower_A6 = lower_B6 = []
    feed_medida = []

    if tab == 'armado' and codigo:
        import psycopg2
        conn = psycopg2.connect(os.environ.get('DATABASE_URL'))
        c = conn.cursor()
        campo_filtro = 'id_bowl' if tipo_filtro == 'id_bowl' else 'id_head'
        query_armado = "SELECT fecha_registro, upper_A1, upper_B1, upper_A2, upper_B2, upper_A3, upper_B3, lower_A1, lower_B1, lower_A2, lower_B2, lower_A3, lower_B3, lower_A4, lower_B4, lower_A5, lower_B5, lower_A6, lower_B6, feed_plate_altura FROM armado_hb WHERE " + campo_filtro + " = %s ORDER BY fecha_registro ASC"
        c.execute(query_armado, (codigo,))
        rows = c.fetchall()
        conn.close()
        upper = rows
        fechas_armado = [r[0] for r in rows]
        upper_A1 = [r[1] for r in rows]; upper_B1 = [r[2] for r in rows]
        upper_A2 = [r[3] for r in rows]; upper_B2 = [r[4] for r in rows]
        upper_A3 = [r[5] for r in rows]; upper_B3 = [r[6] for r in rows]
        lower_A1 = [r[7] for r in rows]; lower_B1 = [r[8] for r in rows]
        lower_A2 = [r[9] for r in rows]; lower_B2 = [r[10] for r in rows]
        lower_A3 = [r[11] for r in rows]; lower_B3 = [r[12] for r in rows]
        lower_A4 = [r[13] for r in rows]; lower_B4 = [r[14] for r in rows]
        lower_A5 = [r[15] for r in rows]; lower_B5 = [r[16] for r in rows]
        lower_A6 = [r[17] for r in rows]; lower_B6 = [r[18] for r in rows]
        feed_medida = [r[19] for r in rows]

    codigo_cambio = request.args.get('codigo_cambio', '').strip()
    cambio_data = []
    fechas_cambio = []
    sl_B1 = sl_A1 = sl_B2 = sl_A2 = sl_B3 = sl_A3 = []
    sl_B4 = sl_A4 = sl_B5 = sl_A5 = sl_B6 = sl_A6 = []
    gap_interior = gap_exterior = []
    gap_sk_0 = gap_sk_90 = gap_sk_180 = gap_sk_270 = []
    mfl_A = mfl_B = mfl_C = mfl_D = mfl_E = mfl_F = mfl_G = []
    gp1 = gp2 = gp3 = gp4 = gp5 = gp6 = []

    if tab == 'cambio' and codigo_cambio:
        import psycopg2
        conn = psycopg2.connect(os.environ.get('DATABASE_URL'))
        c = conn.cursor()
        query_cambio = "SELECT fecha_registro, socket_B1, socket_A1, socket_B2, socket_A2, socket_B3, socket_A3, socket_B4, socket_A4, socket_B5, socket_A5, socket_B6, socket_A6, sl_gap_interior, sl_gap_exterior, socket_gap_0, socket_gap_90, socket_gap_180, socket_gap_270, mfl_med_A, mfl_med_B, mfl_med_C, mfl_med_D, mfl_med_E, mfl_med_F, mfl_med_G, gp1_medida, gp2_medida, gp3_medida, gp4_medida, gp5_medida, gp6_medida FROM cambio_hb WHERE chancadora = %s ORDER BY fecha_registro ASC"
        c.execute(query_cambio, (codigo_cambio,))
        rows = c.fetchall()
        conn.close()
        cambio_data = rows
        fechas_cambio = [r[0] for r in rows]
        sl_B1=[r[1] for r in rows]; sl_A1=[r[2] for r in rows]
        sl_B2=[r[3] for r in rows]; sl_A2=[r[4] for r in rows]
        sl_B3=[r[5] for r in rows]; sl_A3=[r[6] for r in rows]
        sl_B4=[r[7] for r in rows]; sl_A4=[r[8] for r in rows]
        sl_B5=[r[9] for r in rows]; sl_A5=[r[10] for r in rows]
        sl_B6=[r[11] for r in rows]; sl_A6=[r[12] for r in rows]
        gap_interior=[r[13] for r in rows]; gap_exterior=[r[14] for r in rows]
        gap_sk_0=[r[15] for r in rows]; gap_sk_90=[r[16] for r in rows]
        gap_sk_180=[r[17] for r in rows]; gap_sk_270=[r[18] for r in rows]
        mfl_A=[r[19] for r in rows]; mfl_B=[r[20] for r in rows]
        mfl_C=[r[21] for r in rows]; mfl_D=[r[22] for r in rows]
        mfl_E=[r[23] for r in rows]; mfl_F=[r[24] for r in rows]
        mfl_G=[r[25] for r in rows]
        gp1=[r[26] for r in rows]; gp2=[r[27] for r in rows]
        gp3=[r[28] for r in rows]; gp4=[r[29] for r in rows]
        gp5=[r[30] for r in rows]; gp6=[r[31] for r in rows]

    return render_template('tendencias.html',
        tab=tab, tipo_filtro=tipo_filtro, codigo=codigo, upper=upper,
        fechas_armado=fechas_armado,
        upper_A1=upper_A1, upper_B1=upper_B1, upper_A2=upper_A2, upper_B2=upper_B2,
        upper_A3=upper_A3, upper_B3=upper_B3,
        lower_A1=lower_A1, lower_B1=lower_B1, lower_A2=lower_A2, lower_B2=lower_B2,
        lower_A3=lower_A3, lower_B3=lower_B3, lower_A4=lower_A4, lower_B4=lower_B4,
        lower_A5=lower_A5, lower_B5=lower_B5, lower_A6=lower_A6, lower_B6=lower_B6,
        feed_medida=feed_medida, codigo_cambio=codigo_cambio, cambio_data=cambio_data,
        fechas_cambio=fechas_cambio,
        sl_B1=sl_B1, sl_A1=sl_A1, sl_B2=sl_B2, sl_A2=sl_A2,
        sl_B3=sl_B3, sl_A3=sl_A3, sl_B4=sl_B4, sl_A4=sl_A4,
        sl_B5=sl_B5, sl_A5=sl_A5, sl_B6=sl_B6, sl_A6=sl_A6,
        gap_interior=gap_interior, gap_exterior=gap_exterior,
        gap_sk_0=gap_sk_0, gap_sk_90=gap_sk_90, gap_sk_180=gap_sk_180, gap_sk_270=gap_sk_270,
        mfl_A=mfl_A, mfl_B=mfl_B, mfl_C=mfl_C, mfl_D=mfl_D, mfl_E=mfl_E, mfl_F=mfl_F, mfl_G=mfl_G,
        gp1=gp1, gp2=gp2, gp3=gp3, gp4=gp4, gp5=gp5, gp6=gp6)

@app.route('/descargar/<tipo>/<int:id>')
def descargar_reporte(tipo, id):
    import psycopg2
    from psycopg2.extras import RealDictCursor
    database_url = os.environ.get('DATABASE_URL')
    tabla = 'armado_hb' if tipo == 'armado' else 'cambio_hb'
    conn = psycopg2.connect(database_url, cursor_factory=RealDictCursor)
    c = conn.cursor()
    c.execute(f'SELECT * FROM {tabla} WHERE id = %s', (id,))
    registro = c.fetchone()
    conn.close()
    if not registro:
        return 'No encontrado', 404
    datos = dict(registro)
    datos_norm = {}
    for k, v in datos.items():
        datos_norm[k] = v
        datos_norm[k.lower()] = v
        partes = k.split('_')
        clave_mixed = partes[0] + '_' + '_'.join(p[0].upper() + p[1:] if len(p) > 1 else p.upper() for p in partes[1:]) if len(partes) > 1 else k
        datos_norm[clave_mixed] = v
    datos = datos_norm
    if tipo == 'armado':
        ruta = generar_word_armado(datos)
        fecha = str(datos.get('fecha_inicio','') or '').replace('-','')[:8]
        nombre = f"{fecha}_ArmadoHB_{datos.get('id_head','X')}_{datos.get('id_bowl','X')}.docx"
    else:
        ruta = generar_word_cambio(datos)
        fecha = str(datos.get('fecha_inicio','') or '').replace('-','')[:8]
        nombre = f"{fecha}_CambioHB_{datos.get('chancadora','X')}.docx"
    return send_file(ruta, as_attachment=True, download_name=nombre)

@app.route('/dashboard')
def dashboard():
    import psycopg2
    conn = psycopg2.connect(os.environ.get('DATABASE_URL'))
    c = conn.cursor()
    c.execute("SELECT COUNT(*) FROM armado_hb")
    total_armado = c.fetchone()[0]
    c.execute("SELECT COUNT(*) FROM cambio_hb")
    total_cambio = c.fetchone()[0]
    c.execute("SELECT COUNT(*) FROM armado_hb WHERE upper_bushing_cambio = 'SI'")
    ub_cambio = c.fetchone()[0]
    c.execute("SELECT COUNT(*) FROM cambio_hb WHERE sl_cambio_ahora = 'SI'")
    sl_cambio = c.fetchone()[0]
    c.execute("SELECT cliente, COUNT(*) as total FROM armado_hb GROUP BY cliente ORDER BY total DESC")
    clientes = c.fetchall()
    c.execute("SELECT chancadora, COUNT(*) as total FROM cambio_hb GROUP BY chancadora ORDER BY total DESC")
    chancadoras = c.fetchall()
    conn.close()
    return render_template('dashboard.html',
        total_armado=total_armado, total_cambio=total_cambio,
        ub_cambio=ub_cambio, sl_cambio=sl_cambio,
        clientes=clientes, chancadoras=chancadoras)

@app.route('/informe')
def informe():
    return render_template('informe.html')

@app.route('/informe/descargar/<chancadora>')
def descargar_informe(chancadora):
    import psycopg2
    from reportlab.lib.pagesizes import A4
    from reportlab.lib import colors
    from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
    from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle
    from reportlab.graphics.shapes import Drawing, String, Line
    from reportlab.graphics.charts.lineplots import LinePlot
    from reportlab.lib.units import cm
    import io

    conn = psycopg2.connect(os.environ.get('DATABASE_URL'))
    c = conn.cursor()
    c.execute('SELECT * FROM cambio_hb WHERE chancadora = %s ORDER BY fecha_inicio DESC LIMIT 1', (chancadora,))
    cols = [desc[0] for desc in c.description]
    row = c.fetchone()
    c.execute('''SELECT fecha_inicio,
                 socket_b1, socket_a1, socket_b2, socket_a2, socket_b3, socket_a3,
                 socket_b4, socket_a4, socket_b5, socket_a5, socket_b6, socket_a6,
                 sl_gap_interior, sl_gap_exterior,
                 socket_gap_0, socket_gap_90, socket_gap_180, socket_gap_270,
                 mfl_med_a, mfl_med_b, mfl_med_c, mfl_med_d, mfl_med_e, mfl_med_f, mfl_med_g,
                 gp1_medida, gp2_medida, gp3_medida, gp4_medida, gp5_medida, gp6_medida,
                 altura_bowl_saliente, altura_bowl_entrante, altura_final_bowl,
                 sl_cambio_ahora, socket_cambio_ahora, mfl_cambio_ahora, montura_cambio_ahora
                 FROM cambio_hb WHERE chancadora = %s ORDER BY fecha_inicio ASC''', (chancadora,))
    historial = c.fetchall()
    conn.close()
    if not row:
        return f'No hay registros para {chancadora}', 404
    d = dict(zip(cols, row))
    fechas = [str(h[0])[:10] for h in historial]
    buffer = io.BytesIO()
    doc = SimpleDocTemplate(buffer, pagesize=A4, leftMargin=2*cm, rightMargin=2*cm, topMargin=2*cm, bottomMargin=2*cm)
    styles = getSampleStyleSheet()
    titulo_style = ParagraphStyle('titulo', parent=styles['Heading1'], fontSize=16, fontName='Helvetica-Bold', spaceAfter=6)
    subtitulo_style = ParagraphStyle('subtitulo', parent=styles['Heading2'], fontSize=12, fontName='Helvetica-Bold', textColor=colors.HexColor('#0f5132'), spaceBefore=12, spaceAfter=6)
    normal_style = ParagraphStyle('normal', parent=styles['Normal'], fontSize=10, spaceAfter=4)

    def tabla_datos(datos_tabla):
        t = Table(datos_tabla, colWidths=[10*cm, 7*cm])
        t.setStyle(TableStyle([
            ('FONTSIZE', (0,0), (-1,-1), 9), ('GRID', (0,0), (-1,-1), 0.5, colors.grey),
            ('ROWBACKGROUNDS', (0,0), (-1,-1), [colors.white, colors.HexColor('#f9f9f9')]),
            ('PADDING', (0,0), (-1,-1), 6), ('FONTNAME', (0,0), (0,-1), 'Helvetica-Bold'),
        ]))
        return t

    story = []
    story.append(Paragraph('METSO', ParagraphStyle('metso', parent=styles['Normal'], fontSize=20, fontName='Helvetica-Bold', spaceAfter=4)))
    story.append(Paragraph(f'Informe Estado Chancadora {chancadora}', titulo_style))
    story.append(Paragraph(f'Ultima intervencion: {d.get("fecha_registro", "-")} | Supervisor: {d.get("supervisor_metso", "-")}', normal_style))
    story.append(tabla_datos([
        ['Altura Bowl Saliente', str(d.get('altura_bowl_saliente') or '-') + ' pulg'],
        ['Altura Final Bowl', str(d.get('altura_final_bowl') or '-') + ' pulg'],
    ]))
    story.append(Paragraph('Recomendaciones', subtitulo_style))
    story.append(Paragraph(str(d.get('recomendaciones') or 'Sin recomendaciones.'), normal_style))
    doc.build(story)
    buffer.seek(0)
    return send_file(buffer, as_attachment=True,
                     download_name=f'Informe_{chancadora}_{str(d.get("fecha_registro",""))[:10]}.pdf',
                     mimetype='application/pdf')

@app.route('/alturas', methods=['GET', 'POST'])
def alturas():
    import psycopg2
    from datetime import datetime
    conn = psycopg2.connect(os.environ.get('DATABASE_URL'))
    c = conn.cursor()
    if request.method == 'POST':
        chancadora = request.form.get('chancadora')
        fecha = request.form.get('fecha')
        altura = request.form.get('altura')
        operador = request.form.get('operador')
        dias_parada = int(request.form.get('dias_parada') or 0)
        fecha_registro = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
        c.execute('INSERT INTO altura_bowl (chancadora, fecha, altura, operador, dias_parada, fecha_registro) VALUES (%s, %s, %s, %s, %s, %s)',
                  (chancadora, fecha, altura, operador, dias_parada, fecha_registro))
        conn.commit()
    chancadoras = ['CR011','CR012','CR013','CR014','CR021','CR022','CR023','CR024']
    chancadora_sel = request.args.get('chancadora', request.form.get('chancadora', 'CR011'))
    c.execute('SELECT id, fecha, altura, operador, dias_parada FROM altura_bowl WHERE chancadora = %s AND (ciclo_cerrado = FALSE OR ciclo_cerrado IS NULL) ORDER BY fecha ASC', (chancadora_sel,))
    registros = c.fetchall()
    conn.close()
    return render_template('alturas.html', registros=registros, chancadora_sel=chancadora_sel, chancadoras=chancadoras)

@app.route('/alturas/editar/<int:id>', methods=['POST'])
def alturas_editar(id):
    import psycopg2
    fecha = request.form.get('fecha')
    altura = request.form.get('altura')
    operador = request.form.get('operador')
    dias_parada = request.form.get('dias_parada', 0)
    chancadora = request.form.get('chancadora')
    conn = psycopg2.connect(os.environ.get('DATABASE_URL'))
    c = conn.cursor()
    c.execute('UPDATE altura_bowl SET fecha=%s, altura=%s, operador=%s, dias_parada=%s WHERE id=%s', (fecha, altura, operador, dias_parada, id))
    conn.commit()
    conn.close()
    return redirect(f'/alturas?chancadora={chancadora}')

@app.route('/alturas/eliminar/<int:id>', methods=['POST'])
def alturas_eliminar(id):
    import psycopg2
    chancadora = request.form.get('chancadora')
    conn = psycopg2.connect(os.environ.get('DATABASE_URL'))
    c = conn.cursor()
    c.execute('DELETE FROM altura_bowl WHERE id=%s', (id,))
    conn.commit()
    conn.close()
    return redirect(f'/alturas?chancadora={chancadora}')

@app.route('/alturas/nuevo_ciclo', methods=['POST'])
def alturas_nuevo_ciclo():
    import psycopg2
    chancadora = request.form.get('chancadora')
    conn = psycopg2.connect(os.environ.get('DATABASE_URL'))
    c = conn.cursor()
    c.execute('UPDATE altura_bowl SET ciclo_cerrado = TRUE WHERE chancadora = %s AND (ciclo_cerrado = FALSE OR ciclo_cerrado IS NULL)', (chancadora,))
    conn.commit()
    conn.close()
    return redirect(f'/alturas?chancadora={chancadora}')

@app.route('/proyecciones')
def proyecciones():
    import psycopg2
    from datetime import datetime
    conn = psycopg2.connect(os.environ.get('DATABASE_URL'))
    c = conn.cursor()
    chancadoras = ['CR011','CR012','CR013','CR014','CR021','CR022','CR023','CR024']
    proyecciones = {}
    for ch in chancadoras:
        c.execute('SELECT fecha, altura FROM altura_bowl WHERE chancadora = %s AND (ciclo_cerrado = FALSE OR ciclo_cerrado IS NULL) ORDER BY fecha ASC', (ch,))
        registros = c.fetchall()
        if len(registros) >= 2:
            fechas = [r[0] for r in registros]
            alturas = [float(r[1]) for r in registros]
            t0 = datetime.strptime(str(fechas[0]), '%Y-%m-%d')
            dias = [(datetime.strptime(str(f), '%Y-%m-%d') - t0).days for f in fechas]
            n = len(dias)
            sumX = sum(dias); sumY = sum(alturas)
            sumXY = sum(dias[i]*alturas[i] for i in range(n))
            sumX2 = sum(x*x for x in dias)
            m = (n*sumXY - sumX*sumY) / (n*sumX2 - sumX*sumX)
            b_val = (sumY - m*sumX) / n
            if m < 0:
                import math
                dia_limite = (9.0 - b_val) / m
                fecha_cambio = t0 + __import__('datetime').timedelta(days=math.floor(dia_limite))
                proyecciones[ch] = fecha_cambio.strftime('%Y-%m-%d')
    conn.close()
    return render_template('proyecciones.html', proyecciones=proyecciones)

@app.route('/informe/metso/<int:id>')
def descargar_informe_metso(id):
    import psycopg2
    from psycopg2.extras import RealDictCursor
    conn = psycopg2.connect(os.environ.get('DATABASE_URL'), cursor_factory=RealDictCursor)
    c = conn.cursor()
    c.execute('SELECT * FROM cambio_hb WHERE id = %s', (id,))
    registro = c.fetchone()
    conn.close()
    if not registro:
        return 'No encontrado', 404
    datos = dict(registro)
    from word_generator import generar_informe_metso
    ruta = generar_informe_metso(datos)
    nombre = f"InformeMetso_{datos.get('chancadora','X')}_{datos.get('fecha_inicio','')}.docx"
    return send_file(ruta, as_attachment=True, download_name=nombre)

@app.route('/planificacion')
def planificacion():
    import psycopg2
    from datetime import datetime, timedelta
    conn = psycopg2.connect(os.environ.get('DATABASE_URL'))
    c = conn.cursor()
    chancadoras = ['CR011','CR012','CR013','CR014','CR021','CR022','CR023','CR024']
    L1 = ['CR011','CR012','CR013','CR014']
    L2 = ['CR021','CR022','CR023','CR024']
    datos_plan = {}
    hoy = datetime.now()
    fin = hoy + timedelta(days=150)
    for ch in chancadoras:
        c.execute('SELECT fecha_inicio FROM cambio_hb WHERE chancadora = %s AND fecha_inicio IS NOT NULL ORDER BY fecha_inicio ASC', (ch,))
        fechas = [r[0] for r in c.fetchall()]
        ultimo_cambio = None
        duracion_promedio = None
        fechas_cambio_proyectadas = []
        if len(fechas) >= 2:
            duraciones = []
            for i in range(1, len(fechas)):
                d1 = datetime.combine(fechas[i-1], datetime.min.time()) if hasattr(fechas[i-1], 'year') else datetime.strptime(str(fechas[i-1]), '%Y-%m-%d')
                d2 = datetime.combine(fechas[i], datetime.min.time()) if hasattr(fechas[i], 'year') else datetime.strptime(str(fechas[i]), '%Y-%m-%d')
                duraciones.append((d2 - d1).days)
            duracion_promedio = round(sum(duraciones) / len(duraciones))
            ultimo_cambio = fechas[-1]
            ul = datetime.combine(ultimo_cambio, datetime.min.time()) if hasattr(ultimo_cambio, 'year') else datetime.strptime(str(ultimo_cambio), '%Y-%m-%d')
            proxima = ul + timedelta(days=duracion_promedio)
            while proxima <= fin:
                if proxima >= hoy:
                    fechas_cambio_proyectadas.append(proxima.strftime('%Y-%m-%d'))
                proxima += timedelta(days=duracion_promedio)
        elif len(fechas) == 1:
            ultimo_cambio = fechas[-1]
        datos_plan[ch] = {'ultimo_cambio': str(ultimo_cambio) if ultimo_cambio else '-', 'duracion_promedio': duracion_promedio, 'fechas_cambio': fechas_cambio_proyectadas}
    conn.close()
    correcciones = {'CR021': '2026-07-01', 'CR024': '2026-07-06'}
    for ch, fecha_corr in correcciones.items():
        if ch in datos_plan and datos_plan[ch]['fechas_cambio']:
            datos_plan[ch]['fechas_cambio'][0] = fecha_corr
        elif ch in datos_plan:
            datos_plan[ch]['fechas_cambio'] = [fecha_corr]
    dias = {}
    for ch, d in datos_plan.items():
        for fecha_str in d['fechas_cambio']:
            if fecha_str not in dias:
                dias[fecha_str] = {'cambios': []}
            dias[fecha_str]['cambios'].append(ch)
    for fecha_str, data in dias.items():
        tiene_l1 = any(ch in L1 for ch in data['cambios'])
        tiene_l2 = any(ch in L2 for ch in data['cambios'])
        data['armados_lineas'] = []
        if tiene_l1: data['armados_lineas'].append('L1')
        if tiene_l2: data['armados_lineas'].append('L2')
    semanas = {}
    for fecha_str, data in dias.items():
        fecha = datetime.strptime(fecha_str, '%Y-%m-%d')
        semana = fecha.strftime('%Y-W%W')
        if semana not in semanas:
            semanas[semana] = {'cambios': [], 'dias': {}}
        for ch in data['cambios']:
            if ch not in semanas[semana]['cambios']:
                semanas[semana]['cambios'].append(ch)
        if fecha_str not in semanas[semana]['dias']:
            semanas[semana]['dias'][fecha_str] = {'cambios': [], 'armados_lineas': []}
        semanas[semana]['dias'][fecha_str]['cambios'] += data['cambios']
        semanas[semana]['dias'][fecha_str]['armados_lineas'] = data['armados_lineas']
    for semana, data in semanas.items():
        n_c = len(data['cambios'])
        tiene_l1 = any(ch in L1 for ch in data['cambios'])
        tiene_l2 = any(ch in L2 for ch in data['cambios'])
        n_a = (1 if tiene_l1 else 0) + (1 if tiene_l2 else 0)
        data['armados_lineas'] = []
        if tiene_l1: data['armados_lineas'].append('L1')
        if tiene_l2: data['armados_lineas'].append('L2')
        data['personal_cambio'] = n_c * 12
        data['personal_armado'] = n_a * 9
        data['personal_total'] = data['personal_cambio'] + data['personal_armado']
        data['detalle_cambio'] = f"{n_c*3} soldadores, {n_c} riggers, {n_c} op. grua, {n_c*7} mecanicos" if n_c else '-'
        data['detalle_armado'] = f"{n_a*2} soldadores, {n_a} op. grua, {n_a} riggers, {n_a*5} mecanicos" if n_a else '-'
    semanas_sorted = dict(sorted(semanas.items()))
    dias_sorted = dict(sorted(dias.items()))
    return render_template('planificacion.html', datos_plan=datos_plan, chancadoras=chancadoras,
                           semanas=semanas_sorted, dias=dias_sorted, hoy=hoy.strftime('%Y-%m-%d'))

@app.route('/editar/cambio/<int:id>', methods=['GET'])
def editar_cambio(id):
    import psycopg2
    conn = psycopg2.connect(os.environ.get('DATABASE_URL'))
    c = conn.cursor()
    c.execute('SELECT * FROM cambio_hb WHERE id = %s', (id,))
    registro = c.fetchone()
    cols = [desc[0] for desc in c.description]
    conn.close()
    datos = dict(zip(cols, registro))
    return render_template('editar_cambio.html', datos=datos)

@app.route('/editar/cambio/<int:id>/guardar', methods=['POST'])
def editar_cambio_guardar(id):
    import psycopg2
    conn = psycopg2.connect(os.environ.get('DATABASE_URL'))
    c = conn.cursor()
    campos = request.form.keys()
    sets = ', '.join([f'{campo} = %s' for campo in campos])
    valores = [request.form.get(campo) for campo in campos]
    valores.append(id)
    c.execute(f'UPDATE cambio_hb SET {sets} WHERE id = %s', valores)
    conn.commit()
    conn.close()
    return redirect('/historial/cambio')

@app.route('/editar/armado/<int:id>', methods=['GET'])
def editar_armado(id):
    import psycopg2
    conn = psycopg2.connect(os.environ.get('DATABASE_URL'))
    c = conn.cursor()
    c.execute('SELECT * FROM armado_hb WHERE id = %s', (id,))
    registro = c.fetchone()
    cols = [desc[0] for desc in c.description]
    conn.close()
    datos = dict(zip(cols, registro))
    return render_template('editar_armado.html', datos=datos)

@app.route('/editar/armado/<int:id>/guardar', methods=['POST'])
def editar_armado_guardar(id):
    import psycopg2
    conn = psycopg2.connect(os.environ.get('DATABASE_URL'))
    c = conn.cursor()
    campos = request.form.keys()
    sets = ', '.join([f'{campo} = %s' for campo in campos])
    valores = [request.form.get(campo) for campo in campos]
    valores.append(id)
    c.execute(f'UPDATE armado_hb SET {sets} WHERE id = %s', valores)
    conn.commit()
    conn.close()
    return redirect('/historial/armado')

if __name__ == '__main__':
    #port = int(os.environ.get('PORT', 5000))
    #app.run(host='0.0.0.0', port=port)
    app.run(debug=True)