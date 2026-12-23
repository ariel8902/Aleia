import io
import json
import os
from pathlib import Path
import re
import tempfile
import time
from datetime import datetime, timedelta, timezone
from typing import Any

import streamlit as st

DIRECTORIO_BASE = Path(__file__).resolve().parent
ARCHIVO_HISTORIAL_VOZ = DIRECTORIO_BASE / "historial_voz.json"
ARCHIVO_SILENCIO = DIRECTORIO_BASE / "silenciar_voz.flag"
ARCHIVO_LATIDO_UI = DIRECTORIO_BASE / "latido_ui.txt"
ARCHIVO_CENTINELA_ACTIVO = DIRECTORIO_BASE / "centinela_activo.flag"

st.set_page_config(
    page_title="ALEIA · Inteligencia Multi-Agente",
    page_icon="🛡️",
    layout="centered",
    initial_sidebar_state="collapsed",
)

try:
    ARCHIVO_LATIDO_UI.write_text(str(time.time()), encoding="utf-8")
except Exception:
    pass


def _inyectar_html_oculto(html_code: str) -> None:
    """Usa st.iframe cuando está disponible para evitar warnings en Streamlit >= 2026."""
    if hasattr(st, "iframe"):
        st.iframe(html_code, height=1, width=1)
    else:
        import streamlit.components.v1 as components
        components.html(html_code, height=0, width=0)


def _leer_estado_centinela_disco() -> bool:
    try:
        if ARCHIVO_CENTINELA_ACTIVO.exists():
            return ARCHIVO_CENTINELA_ACTIVO.read_text(encoding="utf-8").strip() == "1"
    except Exception:
        pass
    return True


def _guardar_estado_centinela_disco(activo: bool) -> None:
    try:
        ARCHIVO_CENTINELA_ACTIVO.write_text("1" if activo else "0", encoding="utf-8")
    except Exception:
        pass


# ==============================================================================
# ESTILOS VISUALES (MICRÓFONO INTEGRADO A LA DERECHA DE LA FLECHA ENVIAR)
# ==============================================================================
st.markdown(
    """<style>
.stApp { background-color: #0b0f19; color: #f1f5f9; }
header[data-testid="stHeader"] { background: transparent; }
.block-container { max-width: 820px; padding-top: 1.1rem; padding-bottom: 8.5rem; }
.cabecera-aleia { display: flex; align-items: center; justify-content: space-between; background: #111827; border: 1px solid #1f2937; border-radius: 14px; padding: 10px 16px; margin-bottom: 0.6rem; }
.titulo-aleia { font-size: 1.05rem; font-weight: 700; color: #f8fafc; display: flex; align-items: center; gap: 8px; }
.badge-cero { background: rgba(16, 185, 129, 0.14); color: #34d399; border: 1px solid rgba(16, 185, 129, 0.35); padding: 2px 9px; border-radius: 999px; font-size: 0.72rem; font-weight: 600; }

/* Cápsula inferior ancha y limpia */
[data-testid="stBottom"] > div {
    max-width: 820px !important;
    margin: 0 auto !important;
    padding-left: 1rem !important;
    padding-right: 1rem !important;
    box-sizing: border-box !important;
}
[data-testid="stChatInput"] {
    width: 100% !important;
}
/* Espacio interno a la derecha para alojar ambos botones (enviar + micrófono) sin chocar */
[data-testid="stChatInput"] > div {
    padding-right: 84px !important;
}
[data-testid="stChatInput"] button[data-testid="stChatInputSubmitButton"] {
    margin-right: 42px !important;
}

/* Micrófono integrado dentro de la cápsula, al lado derecho de la flecha enviar */
[data-testid="stAudioInput"] {
    position: fixed !important;
    bottom: 24px !important;
    right: max(26px, calc((100vw - 820px) / 2 + 26px)) !important;
    width: 36px !important;
    height: 36px !important;
    z-index: 1001 !important;
    margin: 0 !important;
    overflow: hidden !important;
}
[data-testid="stAudioInput"] > div {
    background: transparent !important;
    border: none !important;
    box-shadow: none !important;
    padding: 0 !important;
    min-height: 36px !important;
    height: 36px !important;
    display: flex !important;
    align-items: center !important;
    justify-content: center !important;
}
[data-testid="stAudioInput"] canvas,
[data-testid="stAudioInput"] [data-testid="stAudioInputWave"],
[data-testid="stAudioInput"] span,
[data-testid="stAudioInput"] p,
[data-testid="stAudioInput"] time {
    display: none !important;
}
[data-testid="stAudioInput"] button {
    width: 34px !important;
    height: 34px !important;
    min-width: 34px !important;
    min-height: 34px !important;
    padding: 0 !important;
    border-radius: 50% !important;
    background: rgba(255, 255, 255, 0.06) !important;
    border: 1px solid rgba(255, 255, 255, 0.10) !important;
    color: #cbd5e1 !important;
    display: flex !important;
    align-items: center !important;
    justify-content: center !important;
    transition: all 0.18s ease !important;
}
[data-testid="stAudioInput"] button:hover {
    background: rgba(56, 189, 248, 0.18) !important;
    border-color: rgba(56, 189, 248, 0.45) !important;
    color: #38bdf8 !important;
}
[data-testid="stAudioInput"] button:nth-of-type(n+2) {
    display: none !important;
}

@media (max-width: 820px) {
  [data-testid="stAudioInput"] {
      right: 26px !important;
      bottom: 24px !important;
  }
}

[data-testid="stChatMessage"] { background-color: #111827; border: 1px solid #1e293b; border-radius: 14px; padding: 12px 16px; margin-bottom: 10px; }
[data-testid="stAudio"] { margin-top: 6px; margin-bottom: 6px; }
</style>""",
    unsafe_allow_html=True,
)


# ==============================================================================
# UTILIDADES CON CARGA DIFERIDA Y CACHÉ DE AUDIO
# ==============================================================================
@st.cache_data(show_spinner=False, max_entries=40)
def _obtener_audio_cacheado(texto: str) -> bytes | None:
    if not texto or not texto.strip():
        return None
    from cerebro_aleia import sintetizar_voz_aleia

    return sintetizar_voz_aleia(texto)


def _respuesta_rapida_local(texto: str) -> str | None:
    """Fast-Path local en 0 ms (sin importar cerebro_aleia ni usar LLMs) para saludos y fecha/hora."""
    q = re.sub(r"[¿?¡!.,;:]", "", (texto or "").lower()).strip()
    if len(q) > 90:
        return None

    palabras_complejas = (
        "pdf", "archivo", "documento", "ley", "artículo", "articulo", "analiza",
        "busca", "investiga", "código", "codigo", "python", "excel", "tutela",
        "pqr", "informe", "resumen", "resume", "calcula", "compara",
    )
    if any(c in q for c in palabras_complejas):
        return None

    # Fecha / Hora local Colombia (UTC-5)
    patrones_fecha = (
        r"\b(que|qué)\s+(dia|día)\s+es\s+hoy\b",
        r"\b(que|qué)\s+fecha\s+es\b",
        r"\bfecha\s+de\s+hoy\b",
        r"\b(que|qué)\s+hora\s+es\b",
        r"\bhora\s+actual\b",
    )
    if any(re.search(p, q) for p in patrones_fecha):
        ahora = datetime.now(timezone(timedelta(hours=-5)))
        if re.search(r"\bhora\b", q) and not re.search(r"\b(dia|día|fecha)\b", q):
            return f"Son las **{ahora.strftime('%I:%M %p')}** (hora de Colombia)."
        dias = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"]
        meses = [
            "", "enero", "febrero", "marzo", "abril", "mayo", "junio",
            "julio", "agosto", "septiembre", "octubre", "noviembre", "diciembre",
        ]
        return (
            f"Hoy es **{dias[ahora.weekday()]} {ahora.day} de {meses[ahora.month]} "
            f"de {ahora.year}**, {ahora.strftime('%I:%M %p')} COT."
        )

    palabras_saludo = (
        "hola", "buenos días", "buenos dias", "buenas tardes", "buenas noches",
        "hey", "qué tal", "que tal", "cómo estás", "como estas", "como vas",
        "cómo vas", "saludos", "aleia", "leya", "aleya", "estás ahí", "estas ahi",
    )
    if any(s in q for s in palabras_saludo):
        return "¡Hola! Todo listo y en línea por aquí. ¿Qué necesitas revisar o trabajar hoy?"

    return None


def _extraer_texto_archivo(archivo) -> tuple[str, Any, str | None]:
    """Devuelve (texto_extraido, imagen_pil, ruta_temporal_video)."""
    nombre = archivo.name.lower()
    raw = archivo.getvalue()

    if nombre.endswith((".png", ".jpg", ".jpeg", ".webp")):
        from PIL import Image

        img = Image.open(io.BytesIO(raw))
        return f"[Imagen adjunta: {archivo.name}]", img, None

    if nombre.endswith((".mp4", ".mov", ".webm", ".mkv")):
        sufijo = Path(archivo.name).suffix or ".mp4"
        tmp = tempfile.NamedTemporaryFile(delete=False, suffix=sufijo)
        tmp.write(raw)
        tmp.close()
        return f"[Video adjunto: {archivo.name}]", None, tmp.name

    if nombre.endswith((".mp3", ".wav", ".ogg", ".m4a")):
        from cerebro_aleia import transcribir_audio_groq

        transcripcion = transcribir_audio_groq(raw, nombre_archivo=archivo.name)
        return f"[Archivo de audio: {archivo.name}]\nTranscripción:\n{transcripcion}", None, None

    if nombre.endswith(".pdf"):
        from pypdf import PdfReader

        lector = PdfReader(io.BytesIO(raw))
        paginas = []
        for idx, p in enumerate(lector.pages, start=1):
            txt = (p.extract_text() or "").strip()
            if txt:
                paginas.append(f"--- Página {idx} ---\n{txt}")
        return f"[Archivo PDF: {archivo.name}]\n" + "\n\n".join(paginas), None, None

    if nombre.endswith(".docx"):
        import docx

        doc = docx.Document(io.BytesIO(raw))
        parrafos = [p.text.strip() for p in doc.paragraphs if p.text.strip()]
        return f"[Documento Word: {archivo.name}]\n" + "\n".join(parrafos), None, None

    if nombre.endswith(".pptx"):
        from pptx import Presentation

        prs = Presentation(io.BytesIO(raw))
        diapos = []
        for idx, slide in enumerate(prs.slides, start=1):
            textos = []
            for shape in slide.shapes:
                if hasattr(shape, "text") and shape.text.strip():
                    textos.append(shape.text.strip())
            if textos:
                diapos.append(f"--- Diapositiva {idx} ---\n" + "\n".join(textos))
        return f"[Presentación PowerPoint: {archivo.name}]\n" + "\n\n".join(diapos), None, None

    if nombre.endswith(".xlsx"):
        import openpyxl

        wb = openpyxl.load_workbook(io.BytesIO(raw), data_only=True)
        hojas = []
        for sheet in wb.sheetnames:
            ws = wb[sheet]
            filas = []
            for row in ws.iter_rows(values_only=True):
                vals = [str(c) if c is not None else "" for c in row]
                if any(vals):
                    filas.append(" | ".join(vals))
            if filas:
                hojas.append(f"--- Hoja: {sheet} ---\n" + "\n".join(filas[:250]))
        return f"[Hoja Excel: {archivo.name}]\n" + "\n\n".join(hojas), None, None

    try:
        texto_plano = raw.decode("utf-8", errors="replace")
    except Exception:
        texto_plano = str(raw)
    return f"[Archivo: {archivo.name}]\n{texto_plano}", None, None


def _silenciar_voz_web_y_centinela() -> None:
    try:
        ARCHIVO_SILENCIO.write_text(str(time.time()), encoding="utf-8")
    except OSError:
        pass
    _inyectar_html_oculto(
        """
        <script>
            window.parent.document.querySelectorAll('audio').forEach(a => {
                a.pause();
                a.currentTime = 0;
            });
        </script>
        """
    )


def _es_repregunta_sobre_adjunto_previo(texto: str) -> bool:
    q = texto.lower()
    pistas_referencia = [
        "imagen", "captura", "pantallazo", "foto", "video", "vídeo",
        "audio", "grabación", "grabacion", "adjunto", "archivo", "documento",
        "hace un momento", "anterior", "arriba", "pronóstico", "pronostico",
        "pronósticos", "pronosticos", "cuál se ganó", "cual se gano",
        "cuál se perdió", "cual se perdio", "se cumplió", "se cumplio", "cumplieron",
    ]
    return any(p in q for p in pistas_referencia)


# ==============================================================================
# ESTADO DE SESIÓN
# ==============================================================================
if "mensajes" not in st.session_state:
    st.session_state.mensajes = []
if "ids_voz_procesados" not in st.session_state:
    st.session_state.ids_voz_procesados = set()
if "voz_activa" not in st.session_state:
    st.session_state.voz_activa = False  # Arranca en False para máxima velocidad (actívala cuando quieras)
if "forzar_web_activa" not in st.session_state:
    st.session_state.forzar_web_activa = False
if "centinela_activo" not in st.session_state:
    st.session_state.centinela_activo = _leer_estado_centinela_disco()
if "ultimo_audio_hash" not in st.session_state:
    st.session_state.ultimo_audio_hash = None
if "auto_reproducir_idx" not in st.session_state:
    st.session_state.auto_reproducir_idx = None
if "ultima_imagen_pil" not in st.session_state:
    st.session_state.ultima_imagen_pil = None
if "ultimo_contexto_docs" not in st.session_state:
    st.session_state.ultimo_contexto_docs = ""


def _cargar_mensajes_desde_centinela() -> None:
    if not ARCHIVO_HISTORIAL_VOZ.exists():
        return
    try:
        registros = json.loads(ARCHIVO_HISTORIAL_VOZ.read_text(encoding="utf-8"))
    except Exception:
        return

    ultimos = registros[-10:]
    if not st.session_state.centinela_activo:
        for reg in ultimos:
            rid = reg.get("id")
            if rid:
                st.session_state.ids_voz_procesados.add(rid)
        return

    for pos, reg in enumerate(ultimos):
        rid = reg.get("id")
        if rid and rid not in st.session_state.ids_voz_procesados:
            st.session_state.ids_voz_procesados.add(rid)
            veredicto_reg = reg.get("veredicto", "")
            audio_reg = (
                _obtener_audio_cacheado(veredicto_reg)
                if (st.session_state.voz_activa and pos == len(ultimos) - 1)
                else None
            )
            st.session_state.mensajes.append(
                {
                    "role": "user",
                    "content": reg.get("usuario", "🎙️ Consulta por voz"),
                }
            )
            st.session_state.mensajes.append(
                {
                    "role": "assistant",
                    "content": veredicto_reg,
                    "audio_bytes": audio_reg,
                    "auditoria": {
                        "ruta_usada": reg.get("ruta_usada", ""),
                        "analista": reg.get("analista", ""),
                        "fiscal": reg.get("fiscal", ""),
                        "datos_vivos": reg.get("datos_vivos", ""),
                    },
                }
            )


_cargar_mensajes_desde_centinela()

# ==============================================================================
# CABECERA Y CONTROLES SUPERIORES
# ==============================================================================
st.markdown(
    """
    <div class="cabecera-aleia notranslate">
        <div class="titulo-aleia">🛡️ ALEIA <span style="font-weight:400; color:#94a3b8; font-size:0.85rem;">Multi-Agente</span></div>
        <span class="badge-cero">● Web & Cero Alucinación</span>
    </div>
    """,
    unsafe_allow_html=True,
)

col_voz, col_web, col_centinela, col_callar, col_limpiar = st.columns(
    [1.1, 1.15, 1.55, 1.45, 1.45],
    vertical_alignment="center",
)

with col_voz:
    st.session_state.voz_activa = st.toggle("🔊 Voz", value=st.session_state.voz_activa)

with col_web:
    st.session_state.forzar_web_activa = st.toggle(
        "🌐 Web",
        value=st.session_state.forzar_web_activa,
        help="Actívalo para obligar búsqueda en tiempo real incluso en preguntas cortas.",
    )

with col_centinela:
    nuevo_estado_centinela = st.toggle(
        "🎙️ Centinela",
        value=st.session_state.centinela_activo,
        help="Activa o pausa la escucha continua por palabra clave ('Aleia').",
    )
    if nuevo_estado_centinela != st.session_state.centinela_activo:
        st.session_state.centinela_activo = nuevo_estado_centinela
        _guardar_estado_centinela_disco(nuevo_estado_centinela)

with col_callar:
    if st.button("⏹️ Silenciar", use_container_width=True):
        st.session_state.auto_reproducir_idx = None
        _silenciar_voz_web_y_centinela()

with col_limpiar:
    if st.button("🗑️ Limpiar", use_container_width=True):
        st.session_state.mensajes = []
        st.session_state.auto_reproducir_idx = None
        st.session_state.ultima_imagen_pil = None
        st.session_state.ultimo_contexto_docs = ""
        st.rerun()

# ==============================================================================
# PANTALLA DE BIENVENIDA O CONVERSACIÓN
# ==============================================================================
if not st.session_state.mensajes:
    st.markdown(
        """
        <div class="notranslate" style="text-align:center; padding: 2.8rem 1rem 2rem 1rem;">
            <div style="font-size:2.5rem; margin-bottom:0.4rem;">🛡️</div>
            <h2 style="margin:0; font-size:1.55rem; color:#f8fafc;">ALEIA en línea y lista para operar</h2>
            <p style="color:#94a3b8; font-size:0.92rem; margin-top:0.5rem;">
                Escribe abajo, usa el clip <b>+</b>, arrastra archivos (PDF, Word, Excel, MP3, MP4) o pega capturas con <b>Ctrl+V</b>.
            </p>
        </div>
        """,
        unsafe_allow_html=True,
    )

for idx, msg in enumerate(st.session_state.mensajes):
    with st.chat_message(msg["role"], avatar="👤" if msg["role"] == "user" else "🛡️"):
        st.markdown(msg["content"])

        if msg["role"] == "assistant" and msg.get("content"):
            audio_actual = msg.get("audio_bytes")
            # Solo sintetiza si el toggle de Voz está encendido
            if st.session_state.voz_activa and audio_actual is None and idx == len(st.session_state.mensajes) - 1:
                audio_actual = _obtener_audio_cacheado(msg["content"])
                st.session_state.mensajes[idx]["audio_bytes"] = audio_actual

            if audio_actual:
                debe_sonar_auto = (st.session_state.auto_reproducir_idx == idx)
                st.audio(audio_actual, format="audio/mp3", autoplay=debe_sonar_auto)
                if debe_sonar_auto:
                    st.session_state.auto_reproducir_idx = None

        aud = msg.get("auditoria")
        if aud and (aud.get("analista") or aud.get("fiscal") or aud.get("datos_vivos")):
            with st.expander("🔍 Ver Auditoría del Consejo"):
                if aud.get("ruta_usada"):
                    st.caption(f"Ruta utilizada: {aud['ruta_usada']}")
                if aud.get("datos_vivos"):
                    st.markdown("**🌐 Evidencia / Datos Recuperados:**")
                    st.text(aud["datos_vivos"][:4000])
                if aud.get("analista"):
                    st.markdown("**📊 Borrador del Analista:**")
                    st.markdown(aud["analista"])
                if aud.get("fiscal"):
                    st.markdown("**⚖️ Acta del Fiscal Hostil:**")
                    st.markdown(aud["fiscal"])

# ==============================================================================
# CÁPSULA NATIVA TODO-EN-UNO CON MICRÓFONO INTEGRADO A LA DERECHA DE ENVIAR
# ==============================================================================
audio_grabado = st.audio_input("🎤 Dictar", label_visibility="collapsed")

envio_chat = st.chat_input(
    "Escribe tu orden, arrastra archivos o pega captura con Ctrl+V...",
    accept_file="multiple",
    file_type=[
        "pdf", "docx", "xlsx", "pptx", "txt",
        "png", "jpg", "jpeg", "webp",
        "mp4", "mov", "webm", "mkv",
        "mp3", "wav", "ogg", "m4a",
    ],
)

_inyectar_html_oculto(
    """
    <script>
    (function() {
        const doc = window.parent.document;
        doc.documentElement.setAttribute('lang', 'es');
        doc.documentElement.setAttribute('translate', 'no');
        doc.body.classList.add('notranslate');

        function alinearMicrofonoEnCapsula() {
            const chatBox = doc.querySelector('[data-testid="stChatInput"] > div');
            const audioBox = doc.querySelector('[data-testid="stAudioInput"]');
            if (!chatBox || !audioBox) return;
            const rect = chatBox.getBoundingClientRect();
            if (rect.width > 0 && rect.height > 0) {
                audioBox.style.setProperty('right', (window.parent.innerWidth - rect.right + 10) + 'px', 'important');
                audioBox.style.setProperty('bottom', (window.parent.innerHeight - rect.bottom + (rect.height - 36) / 2) + 'px', 'important');
            }
        }
        alinearMicrofonoEnCapsula();
        window.parent.addEventListener('resize', alinearMicrofonoEnCapsula);
        setTimeout(alinearMicrofonoEnCapsula, 150);
    })();
    </script>
    """
)

consulta_final = ""
archivos_subidos = []

if envio_chat is not None:
    texto_limpio = (envio_chat.text or "").strip()
    archivos_subidos = list(envio_chat.files or [])
    if texto_limpio:
        consulta_final = texto_limpio
    elif archivos_subidos:
        consulta_final = "Analiza y resume detalladamente el contenido adjunto."
elif audio_grabado is not None:
    audio_bytes = audio_grabado.getvalue()
    audio_hash = hash(audio_bytes)
    if audio_hash != st.session_state.ultimo_audio_hash and len(audio_bytes) > 600:
        st.session_state.ultimo_audio_hash = audio_hash
        with st.spinner("Transcribiendo audio..."):
            from cerebro_aleia import transcribir_audio_groq

            transcripcion = transcribir_audio_groq(audio_bytes)
        if transcripcion and not transcripcion.startswith("[Error"):
            consulta_final = transcripcion

# ==============================================================================
# EJECUCIÓN CON FAST-PATH LOCAL (0 ms) Y RECORTADO DE HISTORIAL
# ==============================================================================
if consulta_final:
    contexto_docs = []
    imagen_adjunta = None
    ruta_video_temp = None
    nombres_adjuntos = []

    if archivos_subidos:
        for arch in archivos_subidos:
            nombres_adjuntos.append(arch.name)
            txt_ext, img_ext, vid_ext = _extraer_texto_archivo(arch)
            contexto_docs.append(txt_ext)
            if img_ext is not None and imagen_adjunta is None:
                imagen_adjunta = img_ext
            if vid_ext is not None and ruta_video_temp is None:
                ruta_video_temp = vid_ext

        if imagen_adjunta is not None:
            st.session_state.ultima_imagen_pil = imagen_adjunta
        st.session_state.ultimo_contexto_docs = "\n\n".join(contexto_docs)
    elif _es_repregunta_sobre_adjunto_previo(consulta_final):
        if st.session_state.ultima_imagen_pil is not None:
            imagen_adjunta = st.session_state.ultima_imagen_pil
            nombres_adjuntos.append("imagen previa en memoria")
        if st.session_state.ultimo_contexto_docs:
            contexto_docs.append(st.session_state.ultimo_contexto_docs)

    etiqueta_adjuntos = f"\n\n📎 *Adjuntos: {', '.join(nombres_adjuntos)}*" if nombres_adjuntos else ""
    st.session_state.mensajes.append(
        {
            "role": "user",
            "content": consulta_final + etiqueta_adjuntos,
        }
    )

    with st.chat_message("user", avatar="👤"):
        st.markdown(consulta_final + etiqueta_adjuntos)

    # FAST-PATH LOCAL: saludos y fecha/hora sin archivos ni web forzada -> 0 ms sin LLM
    resp_local = (
        _respuesta_rapida_local(consulta_final)
        if (
            not archivos_subidos
            and not st.session_state.forzar_web_activa
            and imagen_adjunta is None
            and not ruta_video_temp
        )
        else None
    )

    if resp_local is not None:
        t0 = time.perf_counter()
        veredicto = resp_local
        resultado = {
            "veredicto": veredicto,
            "ruta_usada": f"⚡ Sistema Local (0 ms · Sin LLM · {time.perf_counter() - t0:.2f}s)",
            "analista": "",
            "fiscal": "",
            "datos_vivos": "",
        }
        with st.chat_message("assistant", avatar="🛡️"):
            st.markdown(veredicto)
    else:
        from cerebro_aleia import ejecutar_consejo_aleia

        # Recorte de historial a los últimos 6 turnos para bajar latencia
        historial_corto = st.session_state.mensajes[:-1][-6:]

        try:
            with st.chat_message("assistant", avatar="🛡️"):
                t0 = time.perf_counter()
                with st.spinner("Procesando consulta..."):
                    resultado = ejecutar_consejo_aleia(
                        consulta=consulta_final,
                        contexto_documento="\n\n".join(contexto_docs),
                        imagen=imagen_adjunta,
                        historial=historial_corto,
                        forzar_web=st.session_state.forzar_web_activa,
                        ruta_video=ruta_video_temp,
                    )
                duracion = time.perf_counter() - t0
                veredicto = resultado.get("veredicto", "")
                st.markdown(veredicto)

                if resultado.get("contexto_video"):
                    st.session_state.ultimo_contexto_docs = (
                        st.session_state.ultimo_contexto_docs
                        + "\n\n=== ANÁLISIS AUDIOVISUAL DEL VIDEO ADJUNTO ===\n"
                        + resultado["contexto_video"]
                    ).strip()

                with st.expander("🔍 Ver Auditoría del Consejo"):
                    ruta_txt = resultado.get("ruta_usada", "")
                    st.caption(f"Ruta utilizada: {ruta_txt} · ⏱️ {duracion:.1f}s")
                    if resultado.get("datos_vivos"):
                        st.markdown("**🌐 Evidencia / Datos Recuperados:**")
                        st.text(resultado["datos_vivos"][:4000])
                    if resultado.get("analista"):
                        st.markdown("**📊 Borrador del Analista:**")
                        st.markdown(resultado["analista"])
                    if resultado.get("fiscal"):
                        st.markdown("**⚖️ Acta del Fiscal Hostil:**")
                        st.markdown(resultado["fiscal"])
        finally:
            if ruta_video_temp and os.path.exists(ruta_video_temp):
                try:
                    os.remove(ruta_video_temp)
                except OSError:
                    pass

    # Solo sintetiza voz si el botón Voz está encendido
    audio_resp = (
        _obtener_audio_cacheado(veredicto)
        if (st.session_state.voz_activa and veredicto)
        else None
    )

    st.session_state.mensajes.append(
        {
            "role": "assistant",
            "content": veredicto,
            "audio_bytes": audio_resp,
            "auditoria": {
                "ruta_usada": resultado.get("ruta_usada", ""),
                "analista": resultado.get("analista", ""),
                "fiscal": resultado.get("fiscal", ""),
                "datos_vivos": resultado.get("datos_vivos", ""),
            },
        }
    )

    if st.session_state.voz_activa and audio_resp:
        st.session_state.auto_reproducir_idx = len(st.session_state.mensajes) - 1

    st.rerun()