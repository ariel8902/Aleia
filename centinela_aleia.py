from datetime import datetime
import json
import os
from pathlib import Path
import queue
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unicodedata
import urllib.request
import webbrowser
import zipfile

import sounddevice as sd
from vosk import KaldiRecognizer, Model

DIRECTORIO_BASE = Path(r"D:\Proyectos\Aleia")
CARPETA_MODELO = DIRECTORIO_BASE / "vosk-model-small-es-0.42"
ARCHIVO_HISTORIAL_VOZ = DIRECTORIO_BASE / "historial_voz.json"
ARCHIVO_SILENCIO = DIRECTORIO_BASE / "silenciar_voz.flag"
ARCHIVO_LATIDO_UI = DIRECTORIO_BASE / "latido_ui.txt"
ARCHIVO_CENTINELA_ACTIVO = DIRECTORIO_BASE / "centinela_activo.flag"
URL_MODELO_VOSK = "https://alphacephei.com/vosk/models/vosk-model-small-es-0.42.zip"

PUERTO_STREAMLIT = 8502
URL_APP = f"http://localhost:{PUERTO_STREAMLIT}"
SAMPLE_RATE = 16000

_DETENER_VOZ_EVENTO = threading.Event()
_HILO_AUDIO_ACTUAL: threading.Thread | None = None
_LOCK_AUDIO = threading.Lock()
_LOCK_WEB = threading.Lock()
_ULTIMA_APERTURA_WEB = 0.0

VARIACIONES_WAKE_WORD = [
    "aleia",
    "a leia",
    "al leia",
    "al ella",
    "a ella",
    "al eia",
    "a eia",
    "aleya",
    "a leya",
    "al leya",
    "alella",
    "aleyda",
    "aleja",
    "alexa",
    "leya",
    "leia",
]

COMANDOS_PARADA_VOZ = [
    "para",
    "callate",
    "calla",
    "silencio",
    "detente",
    "basta",
    "stop",
    "ya",
    "suficiente",
    "no hables",
    "deja de hablar",
]

COMANDOS_ABRIR_UI = [
    "abre pantalla",
    "abrir pantalla",
    "abre interfaz",
    "abrir interfaz",
    "muestra pantalla",
    "abre ventana",
    "abre navegador",
]

SALUDOS_CORTOS = [
    "hola",
    "buenos dias",
    "buen dia",
    "buenas tardes",
    "buenas noches",
    "como estas",
    "como vas",
    "que tal",
    "estas ahi",
    "me escuchas",
    "gracias",
    "muchas gracias",
]


def _centinela_habilitado() -> bool:
    """Lee si el interruptor 🎙️ Centinela está encendido en app.py (inicia activo por defecto)."""
    try:
        if ARCHIVO_CENTINELA_ACTIVO.exists():
            return ARCHIVO_CENTINELA_ACTIVO.read_text(encoding="utf-8").strip() == "1"
    except Exception:
        pass
    return True


def _normalizar_texto(texto: str) -> str:
    sin_tildes = "".join(
        c for c in unicodedata.normalize("NFD", texto.lower()) if unicodedata.category(c) != "Mn"
    )
    return " ".join(sin_tildes.strip().split())


def _es_comando_de_parada(orden: str) -> bool:
    limpio = _normalizar_texto(orden).strip(" ,.?!¿¡")
    if not limpio:
        return False
    return any(
        limpio == cmd or limpio.startswith(cmd + " ") or (" " + cmd) in limpio
        for cmd in COMANDOS_PARADA_VOZ
    )


def _es_comando_abrir_ui(orden: str) -> bool:
    limpio = _normalizar_texto(orden).strip(" ,.?!¿¡")
    return any(cmd in limpio for cmd in COMANDOS_ABRIR_UI)


def _es_saludo_simple(orden: str) -> bool:
    limpio = _normalizar_texto(orden).strip(" ,.?!¿¡")
    if not limpio:
        return False
    palabras = limpio.split()
    if len(palabras) <= 6 and any(s in limpio for s in SALUDOS_CORTOS):
        palabras_orden = ["consulta", "busca", "verifica", "dime", "analiza", "revisa", "cuanto", "quien", "que es", "articulo", "ley"]
        if not any(po in limpio for po in palabras_orden):
            return True
    return False


def detener_voz_inmediatamente() -> None:
    """Corta en seco cualquier lectura de voz activa en centinela y web."""
    _DETENER_VOZ_EVENTO.set()
    try:
        ARCHIVO_SILENCIO.write_text(str(time.time()), encoding="utf-8")
    except OSError:
        pass


def _registrar_intercambio_en_ui(
    pregunta: str,
    veredicto: str,
    ruta_usada: str = "🎙️ Comando de Voz",
    analista: str = "",
    fiscal: str = "",
    datos_vivos: str = "",
) -> None:
    """Guarda el intercambio de voz en D:\\Proyectos\\Aleia\\historial_voz.json."""
    registros = []
    if ARCHIVO_HISTORIAL_VOZ.exists():
        try:
            registros = json.loads(ARCHIVO_HISTORIAL_VOZ.read_text(encoding="utf-8"))
        except Exception:
            registros = []

    marca_tiempo = datetime.now().strftime("%Y%m%d%H%M%S%f")
    registros.append(
        {
            "id": marca_tiempo,
            "usuario": f"🎙️ {pregunta}",
            "veredicto": veredicto,
            "ruta_usada": ruta_usada,
            "analista": analista,
            "fiscal": fiscal,
            "datos_vivos": datos_vivos,
        }
    )
    registros = registros[-50:]
    ARCHIVO_HISTORIAL_VOZ.write_text(
        json.dumps(registros, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def _asegurar_modelo_vosk() -> Path:
    if CARPETA_MODELO.exists():
        return CARPETA_MODELO

    zip_destino = DIRECTORIO_BASE / "vosk-model-small-es-0.42.zip"
    urllib.request.urlretrieve(URL_MODELO_VOSK, zip_destino)
    with zipfile.ZipFile(zip_destino, "r") as zf:
        zf.extractall(DIRECTORIO_BASE)
    if zip_destino.exists():
        zip_destino.unlink()
    return CARPETA_MODELO


def _puerto_activo(puerto: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.5)
        return s.connect_ex(("127.0.0.1", puerto)) == 0


def _pestana_ui_abierta() -> bool:
    """Verifica si la pestaña de Streamlit ya está abierta y latiendo en el navegador."""
    if not ARCHIVO_LATIDO_UI.exists():
        return False
    try:
        ultimo_latido = float(ARCHIVO_LATIDO_UI.read_text(encoding="utf-8").strip())
        return (time.time() - ultimo_latido) < 12.0
    except Exception:
        return False


def _mostrar_interfaz_visual(forzar_apertura: bool = False) -> bool:
    """Levanta Streamlit solo si está apagado y abre pestaña únicamente si no hay ninguna activa."""
    global _ULTIMA_APERTURA_WEB

    with _LOCK_WEB:
        estaba_apagado = not _puerto_activo(PUERTO_STREAMLIT)
        if estaba_apagado:
            ruta_app = str(DIRECTORIO_BASE / "app.py")
            comando = [
                sys.executable,
                "-m",
                "streamlit",
                "run",
                ruta_app,
                "--server.port",
                str(PUERTO_STREAMLIT),
                "--server.headless",
                "true",
            ]
            creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            subprocess.Popen(
                comando,
                cwd=str(DIRECTORIO_BASE),
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=creationflags,
            )
            for _ in range(50):
                if _puerto_activo(PUERTO_STREAMLIT):
                    break
                time.sleep(0.25)
            time.sleep(0.6)

        ahora = time.time()
        pestana_ya_viva = _pestana_ui_abierta()

        if forzar_apertura or estaba_apagado or (not pestana_ya_viva and (ahora - _ULTIMA_APERTURA_WEB > 30)):
            webbrowser.open(URL_APP, new=2)
            _ULTIMA_APERTURA_WEB = ahora
            return True

        return False


def _reproducir_audio_worker(audio_bytes: bytes) -> None:
    """Hilo en segundo plano que reproduce MP3 y vigila cada 100 ms si pediste detener la voz."""
    ruta_tmp = ""
    proceso_ps = None
    try:
        with tempfile.NamedTemporaryFile(delete=False, suffix=".mp3") as tmp:
            tmp.write(audio_bytes)
            ruta_tmp = tmp.name

        uri = Path(ruta_tmp).as_uri()
        ruta_flag = str(ARCHIVO_SILENCIO).replace("'", "''")
        ps_script = (
            "Add-Type -AssemblyName presentationCore; "
            "$player = New-Object System.Windows.Media.MediaPlayer; "
            f"$player.Open([Uri]'{uri}'); "
            "$player.Play(); "
            "Start-Sleep -Milliseconds 300; "
            "$espera = 0; "
            "while ($player.NaturalDuration.HasTimeSpan -eq $false -and $espera -lt 3000) { "
            "  Start-Sleep -Milliseconds 60; $espera += 60 "
            "}; "
            "if ($player.NaturalDuration.HasTimeSpan) { "
            "  $dur = [int]$player.NaturalDuration.TimeSpan.TotalMilliseconds + 250; "
            "  $elapsed = 0; "
            "  while ($elapsed -lt $dur) { "
            f"    if (Test-Path '{ruta_flag}') {{ break }}; "
            "    Start-Sleep -Milliseconds 100; "
            "    $elapsed += 100; "
            "  } "
            "}; "
            "$player.Stop(); "
            "$player.Close()"
        )

        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        proceso_ps = subprocess.Popen(
            ["powershell", "-NoProfile", "-WindowStyle", "Hidden", "-Command", ps_script],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=creationflags,
        )

        while proceso_ps.poll() is None:
            if _DETENER_VOZ_EVENTO.is_set() or ARCHIVO_SILENCIO.exists():
                try:
                    proceso_ps.terminate()
                except Exception:
                    pass
                break
            time.sleep(0.1)

    except Exception:
        pass
    finally:
        if proceso_ps and proceso_ps.poll() is None:
            try:
                proceso_ps.kill()
            except Exception:
                pass
        if ruta_tmp and os.path.exists(ruta_tmp):
            try:
                os.remove(ruta_tmp)
            except OSError:
                pass


def _hablar_asincrono(texto: str) -> None:
    """Inicia la voz en paralelo sin bloquear el micrófono (permite interrumpir con 'Aleia, para')."""
    global _HILO_AUDIO_ACTUAL
    from cerebro_aleia import sintetizar_voz_aleia

    with _LOCK_AUDIO:
        if _HILO_AUDIO_ACTUAL and _HILO_AUDIO_ACTUAL.is_alive():
            _DETENER_VOZ_EVENTO.set()
            _HILO_AUDIO_ACTUAL.join(timeout=0.5)

        _DETENER_VOZ_EVENTO.clear()
        if ARCHIVO_SILENCIO.exists():
            try:
                ARCHIVO_SILENCIO.unlink()
            except OSError:
                pass

        audio = sintetizar_voz_aleia(texto)
        if not audio:
            return

        _HILO_AUDIO_ACTUAL = threading.Thread(
            target=_reproducir_audio_worker,
            args=(audio,),
            daemon=True,
        )
        _HILO_AUDIO_ACTUAL.start()


def _contiene_palabra_activacion(texto: str) -> tuple[bool, str]:
    normalizado = _normalizar_texto(texto)
    for palabra in VARIACIONES_WAKE_WORD:
        if palabra in normalizado:
            orden = normalizado.split(palabra, 1)[1].strip(" ,.?!¿¡")
            return True, orden
    return False, ""


def _vaciar_cola_audio(cola_audio: queue.Queue) -> None:
    while not cola_audio.empty():
        try:
            cola_audio.get_nowait()
        except queue.Empty:
            break


def _escuchar_orden_siguiente(reconocedor: KaldiRecognizer, cola_audio: queue.Queue, segundos_max: int = 8) -> str:
    reconocedor.Reset()
    inicio = time.time()
    texto_final = ""

    while time.time() - inicio < segundos_max:
        if not _centinela_habilitado():
            break
        try:
            datos = cola_audio.get(timeout=0.5)
        except queue.Empty:
            continue

        if reconocedor.AcceptWaveform(datos):
            res = json.loads(reconocedor.Result())
            frase = res.get("text", "").strip()
            if frase:
                texto_final = frase
                break
        else:
            parcial = json.loads(reconocedor.PartialResult()).get("partial", "").strip()
            if parcial:
                texto_final = parcial

    reconocedor.Reset()
    return texto_final.strip()


def _procesar_orden_en_segundo_plano(orden_directa: str) -> None:
    """Consulta el cerebro en paralelo para que el micrófono siga atento a 'Aleia, para'."""
    if _es_saludo_simple(orden_directa):
        saludo_resp = "Hola, Ariel. Sistemas de Aleia en línea y listos. ¿En qué te ayudo?"
        _registrar_intercambio_en_ui(
            pregunta=orden_directa.capitalize(),
            veredicto=saludo_resp,
            ruta_usada="💬 Conversación General (Voz Directa)",
        )
        _hablar_asincrono(saludo_resp)
        return

    from cerebro_aleia import ejecutar_consejo_aleia

    _hablar_asincrono("Procesando consulta.")
    respuesta = ejecutar_consejo_aleia(orden_directa)
    veredicto = respuesta.get("veredicto", "Consulta completada en pantalla.")
    _registrar_intercambio_en_ui(
        pregunta=orden_directa.capitalize(),
        veredicto=veredicto,
        ruta_usada=respuesta.get("ruta_usada", "🌐 Consulta por Voz"),
        analista=respuesta.get("analista", ""),
        fiscal=respuesta.get("fiscal", ""),
        datos_vivos=respuesta.get("datos_vivos", ""),
    )
    _hablar_asincrono(veredicto)


def iniciar_centinela() -> None:
    os.chdir(DIRECTORIO_BASE)
    ruta_modelo = _asegurar_modelo_vosk()
    modelo = Model(str(ruta_modelo))
    reconocedor = KaldiRecognizer(modelo, SAMPLE_RATE)

    cola_audio: queue.Queue[bytes] = queue.Queue()

    def _callback_microfono(indata, frames, time_info, status):
        if _centinela_habilitado():
            cola_audio.put(bytes(indata))

    with sd.RawInputStream(
        samplerate=SAMPLE_RATE,
        blocksize=8000,
        dtype="int16",
        channels=1,
        callback=_callback_microfono,
    ):
        estaba_pausado = not _centinela_habilitado()
        while True:
            if not _centinela_habilitado():
                if not estaba_pausado:
                    _vaciar_cola_audio(cola_audio)
                    reconocedor.Reset()
                    estaba_pausado = True
                time.sleep(0.35)
                continue

            if estaba_pausado:
                _vaciar_cola_audio(cola_audio)
                reconocedor.Reset()
                estaba_pausado = False

            try:
                datos = cola_audio.get(timeout=0.5)
            except queue.Empty:
                continue

            if reconocedor.AcceptWaveform(datos):
                resultado = json.loads(reconocedor.Result())
                texto = resultado.get("text", "").strip()
            else:
                parcial = json.loads(reconocedor.PartialResult()).get("partial", "").strip()
                activada_parcial, orden_parcial = _contiene_palabra_activacion(parcial)
                if activada_parcial and _es_comando_de_parada(orden_parcial):
                    detener_voz_inmediatamente()
                    reconocedor.Reset()
                continue

            if not texto:
                continue

            activada, orden_directa = _contiene_palabra_activacion(texto)
            if not activada:
                continue

            if _es_comando_de_parada(orden_directa):
                detener_voz_inmediatamente()
                reconocedor.Reset()
                continue

            if _es_comando_abrir_ui(orden_directa):
                _mostrar_interfaz_visual(forzar_apertura=True)
                _hablar_asincrono("Abriendo pantalla de Aleia.")
                reconocedor.Reset()
                continue

            se_acaba_de_abrir = _mostrar_interfaz_visual(forzar_apertura=False)

            if not orden_directa:
                _hablar_asincrono("Te escucho, Ariel.")
                time.sleep(0.35)
                _vaciar_cola_audio(cola_audio)
                orden_directa = _escuchar_orden_siguiente(reconocedor, cola_audio, segundos_max=8)

            if not orden_directa:
                if se_acaba_de_abrir:
                    _hablar_asincrono("Interfaz de Aleia lista en pantalla.")
                continue

            if _es_comando_de_parada(orden_directa):
                detener_voz_inmediatamente()
                reconocedor.Reset()
                continue

            threading.Thread(
                target=_procesar_orden_en_segundo_plano,
                args=(orden_directa,),
                daemon=True,
            ).start()

            reconocedor.Reset()


if __name__ == "__main__":
    iniciar_centinela()