from datetime import datetime, timedelta, timezone
from pathlib import Path
import re
import string

try:
    from pypdf import PdfReader
except ImportError:
    PdfReader = None

try:
    import docx
except ImportError:
    docx = None

try:
    import openpyxl
except ImportError:
    openpyxl = None

try:
    from pptx import Presentation
except ImportError:
    Presentation = None

ZONA_HORARIA_COLOMBIA = timezone(timedelta(hours=-5))
NOMBRE_CARPETA_DRIVE = "ALEIA_Cerebro_Drive"
SUBCARPETAS_DRIVE = [
    "01_Normatividad_y_Plantillas",
    "02_Matrices_de_Seguimiento",
    "03_Actas_y_Memoria",
]

EXTENSIONES_SOPORTADAS = {".pdf", ".docx", ".xlsx", ".xlsm", ".pptx", ".txt", ".md", ".csv"}


def _ahora_colombia() -> datetime:
    return datetime.now(ZONA_HORARIA_COLOMBIA)


def obtener_ruta_base_drive() -> Path:
    """Detecta automáticamente ALEIA_Cerebro_Drive en cualquier unidad de Windows (G:, H:, etc.)."""
    for letra in ("G", "H", "I", "D", "C") + tuple(string.ascii_uppercase):
        for sub in ("Mi unidad", "My Drive", "Google Drive", ""):
            candidata = (
                Path(f"{letra}:\\{sub}\\{NOMBRE_CARPETA_DRIVE}")
                if sub
                else Path(f"{letra}:\\{NOMBRE_CARPETA_DRIVE}")
            )
            try:
                if candidata.exists():
                    for subcarpeta in SUBCARPETAS_DRIVE:
                        (candidata / subcarpeta).mkdir(parents=True, exist_ok=True)
                    return candidata
            except Exception:
                continue

    respaldo = Path(r"D:\Proyectos\Aleia") / NOMBRE_CARPETA_DRIVE
    for subcarpeta in SUBCARPETAS_DRIVE:
        (respaldo / subcarpeta).mkdir(parents=True, exist_ok=True)
    return respaldo


def _extraer_bloques_archivo(ruta: Path) -> list[tuple[str, str]]:
    """Devuelve una lista de tuplas (etiqueta_seccion, texto) para cada página, hoja o párrafo."""
    ext = ruta.suffix.lower()
    bloques: list[tuple[str, str]] = []

    try:
        if ext == ".pdf" and PdfReader is not None:
            reader = PdfReader(str(ruta))
            for idx, page in enumerate(reader.pages, start=1):
                txt = (page.extract_text() or "").strip()
                if txt:
                    bloques.append((f"Pág. {idx}", txt))

        elif ext == ".docx" and docx is not None:
            doc = docx.Document(str(ruta))
            parrafos = [p.text.strip() for p in doc.paragraphs if p.text.strip()]
            for tabla in doc.tables:
                for fila in tabla.rows:
                    celdas = [c.text.strip() for c in fila.cells if c.text.strip()]
                    if celdas:
                        parrafos.append(" | ".join(celdas))
            texto_total = "\n".join(parrafos)
            # Divide en bloques de ~2500 caracteres para precisión en búsqueda
            for i in range(0, len(texto_total), 2500):
                trozo = texto_total[i : i + 2500].strip()
                if trozo:
                    bloques.append((f"Sección {i // 2500 + 1}", trozo))

        elif ext in {".xlsx", ".xlsm"} and openpyxl is not None:
            wb = openpyxl.load_workbook(str(ruta), data_only=True, read_only=True)
            for nombre_hoja in wb.sheetnames:
                hoja = wb[nombre_hoja]
                filas_txt = []
                for num_fila, fila in enumerate(hoja.iter_rows(values_only=True), start=1):
                    valores = [str(v).strip() for v in fila if v is not None and str(v).strip()]
                    if valores:
                        filas_txt.append(f"Fila {num_fila}: " + " | ".join(valores))
                if filas_txt:
                    texto_hoja = "\n".join(filas_txt)
                    for i in range(0, len(texto_hoja), 2500):
                        bloques.append((f"Hoja '{nombre_hoja}'", texto_hoja[i : i + 2500]))
            wb.close()

        elif ext == ".pptx" and Presentation is not None:
            prs = Presentation(str(ruta))
            for idx, slide in enumerate(prs.slides, start=1):
                textos = []
                for shape in slide.shapes:
                    if hasattr(shape, "text") and shape.text.strip():
                        textos.append(shape.text.strip())
                if textos:
                    bloques.append((f"Diapositiva {idx}", "\n".join(textos)))

        elif ext in {".txt", ".md", ".csv"}:
            contenido = ruta.read_text(encoding="utf-8", errors="ignore").strip()
            for i in range(0, len(contenido), 2500):
                trozo = contenido[i : i + 2500].strip()
                if trozo:
                    bloques.append((f"Bloque {i // 2500 + 1}", trozo))

    except Exception:
        return []

    return bloques


def buscar_en_memoria_drive(consulta: str, max_fragmentos: int = 5) -> str:
    """Busca exclusivamente dentro de ALEIA_Cerebro_Drive priorizando artículos, radicados y términos clave."""
    base = obtener_ruta_base_drive()
    if not base.exists():
        return ""

    q_lower = consulta.lower()

    # Detectar menciones explícitas de artículos (ej. "artículo 76", "art. 100")
    articulos_pedidos = re.findall(r"\bart(?:[íi]culo|\.)\s*(\d+)\b", q_lower)
    numeros_pedidos = re.findall(r"\b\d{2,}\b", q_lower)

    stopwords = {
        "para", "como", "sobre", "desde", "hasta", "entre", "según", "segun",
        "donde", "cuando", "quien", "cual", "cuál", "esta", "este", "estos",
        "estas", "tiene", "tienen", "dice", "establece", "verifica", "consulta",
        "google", "drive", "archivo", "documento", "carpeta", "vigente", "favor",
    }
    palabras_clave = [
        p for p in re.findall(r"[a-záéíóúñ0-9]{4,}", q_lower)
        if p not in stopwords
    ]

    if not palabras_clave and not articulos_pedidos and not numeros_pedidos:
        return ""

    candidatos_puntuados: list[tuple[int, str]] = []

    for ruta_archivo in base.rglob("*"):
        if not ruta_archivo.is_file():
            continue
        if ruta_archivo.suffix.lower() not in EXTENSIONES_SOPORTADAS:
            continue
        # Ignorar las bitácoras automáticas de salida para no contaminar búsquedas normativas
        if "03_Actas_y_Memoria" in ruta_archivo.parts and ruta_archivo.name.startswith("Bitacora_ALEIA_"):
            continue

        ruta_relativa = ruta_archivo.relative_to(base).as_posix()
        nombre_lower = ruta_archivo.name.lower()
        bloques = _extraer_bloques_archivo(ruta_archivo)

        for etiqueta, texto_bloque in bloques:
            texto_lower = texto_bloque.lower()
            puntaje = 0

            # Bono máximo si coincide exactamente "artículo <num>"
            for num_art in articulos_pedidos:
                if re.search(rf"\bart[íi]culo\s+{re.escape(num_art)}\b", texto_lower):
                    puntaje += 35
                elif re.search(rf"\b{re.escape(num_art)}\b", texto_lower):
                    puntaje += 8

            # Bono alto si el nombre del archivo o el texto contiene el número de ley/radicado
            for num in numeros_pedidos:
                if num in nombre_lower:
                    puntaje += 10
                if re.search(rf"\b{re.escape(num)}\b", texto_lower):
                    puntaje += 6

            # Coincidencia de palabras clave significativas
            for palabra in palabras_clave:
                if palabra in nombre_lower:
                    puntaje += 4
                ocurrencias = texto_lower.count(palabra)
                if ocurrencias > 0:
                    puntaje += min(ocurrencias, 4) * 2

            if puntaje >= 8:
                fragmento_formateado = (
                    f"📁 [Google Drive · {ruta_relativa}] ({etiqueta} | Relevancia: {puntaje})\n"
                    f"{texto_bloque[:2400]}"
                )
                candidatos_puntuados.append((puntaje, fragmento_formateado))

    if not candidatos_puntuados:
        return ""

    candidatos_puntuados.sort(key=lambda x: x[0], reverse=True)
    seleccionados = [frag for _, frag in candidatos_puntuados[:max_fragmentos]]
    return "\n\n---\n\n".join(seleccionados)


def guardar_acta_en_drive(consulta: str, veredicto: str, ruta_usada: str, fiscal: str = "") -> str:
    """Guarda automáticamente un respaldo diario en 03_Actas_y_Memoria."""
    try:
        base = obtener_ruta_base_drive()
        carpeta_actas = base / "03_Actas_y_Memoria"
        carpeta_actas.mkdir(parents=True, exist_ok=True)

        ahora = _ahora_colombia()
        fecha_archivo = ahora.strftime("%Y-%m-%d")
        hora_registro = ahora.strftime("%H:%M:%S COT")

        archivo_bitacora = carpeta_actas / f"Bitacora_ALEIA_{fecha_archivo}.md"
        entrada = (
            f"\n## 🕒 {hora_registro} — {ruta_usada}\n"
            f"**Consulta:** {consulta.strip()}\n\n"
            f"**Veredicto ALEIA:**\n{veredicto.strip()}\n\n"
            f"**Auditoría Fiscal Hostil:**\n{fiscal.strip() if fiscal else 'N/A'}\n\n"
            f"---\n"
        )
        with open(archivo_bitacora, "a", encoding="utf-8") as f:
            if archivo_bitacora.stat().st_size == 0:
                f.write(f"# Bitácora Operativa ALEIA — {fecha_archivo}\n\n")
            f.write(entrada)
        return str(archivo_bitacora)
    except Exception:
        return ""