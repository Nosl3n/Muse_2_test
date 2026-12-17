"""MONITOR EEG (compatible con Muse 2) — panel visual en tiempo real de todas las señales de la diadema (BrainFlow + Qt).

Muestra los tres grupos de datos que manda la Muse 2 y lo que se calcula a partir de ellos:
  DEFAULT   (256 Hz)  EEG: TP9, AF7, AF8, TP10 + canal auxiliar
  AUXILIARY ( 52 Hz)  movimiento: acelerómetro y giroscopio
  ANCILLARY ( 64 Hz)  PPG óptico (pulso): ambiente, infrarrojo, rojo
  Derivados           bandas, espectro, contacto, parpadeos, mandíbula, gestos, pulso, índices

Pasa el ratón por cualquier panel y la barra de abajo explica qué es. La pestaña «Guía» lo explica todo.

Uso:
    python monitor.py                 # diadema real
    python monitor.py --sintetico     # sin diadema (señal simulada)
    python monitor.py --nombre Muse-1A2B --timeout 30

Teclas: M marcador · R grabar · C calibrar cabeza · Espacio pausa · G guía

Proyecto independiente, no afiliado ni respaldado por InteraXon Inc. Uso experimental, de entretenimiento y
biofeedback: no es un dispositivo médico ni sirve para diagnosticar o tratar nada.
"""
import argparse
import collections
import math
import os
import signal
import sys
import time
from datetime import datetime

import numpy as np
import pyqtgraph as pg
from brainflow.board_shim import BoardIds, BoardShim, BrainFlowError, BrainFlowInputParams, BrainFlowPresets
from PySide6 import QtCore, QtGui, QtWidgets
from scipy.ndimage import median_filter, uniform_filter1d
from scipy.signal import butter, find_peaks, sosfiltfilt, welch

import juegos

# ----------------------------------------------------------------------------------------------- ajustes
VENTANA_EEG = 5          # s de EEG en pantalla
VENTANA_MOV = 10         # s de movimiento en pantalla
VENTANA_PPG = 8          # s de pulso en pantalla
HISTORIA = 120           # s de historia para el río de bandas y la normalización de índices
UMBRAL_PARPADEO = 110    # µV (AF7/AF8 filtrado 0.5-8 Hz)
UMBRAL_GESTO = 70        # °/s en el giroscopio
# Ejes del giroscopio para cada gesto. COMPROBAR con la diadema puesta: mueve la cabeza y mira qué línea
# del panel «Giroscopio» se mueve más al asentir y al negar; cambia estos números si no coinciden.
EJE_ASENTIR = 1          # 0 = X, 1 = Y, 2 = Z
EJE_NEGAR = 2
SIGNO_NEGAR = -1         # el eje de «no» llega con el sentido invertido: se le cambia el signo (1 = sin cambio)

# ----------------------------------------------------------------------------------------------- estilo
C = {
    "fondo": "#0E131D", "panel": "#161D2B", "borde": "#25304A", "texto": "#E6EAF2", "suave": "#8A94A8",
    "eeg": "#4C9BE8", "mov": "#E07A1F", "ppg": "#EF5675", "der": "#3DBE7A",
    "buena": "#34D399", "regular": "#FBBF24", "mala": "#F87171", "nada": "#4B5568",
}
CANAL_COLOR = {"TP9": "#6EC1FF", "AF7": "#A78BFA", "AF8": "#F472B6", "TP10": "#34D399", "AUX": "#9CA3AF"}
BANDAS = [  # nombre, símbolo, Hz, color
    ("delta", "δ", (1, 4), "#6366F1"),
    ("theta", "θ", (4, 8), "#22D3EE"),
    ("alfa", "α", (8, 13), "#34D399"),
    ("beta", "β", (13, 30), "#FBBF24"),
    ("gamma", "γ", (30, 40), "#F87171"),
]
FILTROS = ["Ninguno (solo centrar)", "Media móvil", "Mediana móvil", "Paso banda 1–40 Hz + quitar 50 Hz",
           "Paso banda + media móvil"]
XYZ = ["#F87171", "#34D399", "#60A5FA"]
FUENTE_TIT = "Montserrat"
FUENTE_TXT = "Inter"

EXPLICA = {
    "eeg": ("EEG · grupo DEFAULT · 256 Hz", C["eeg"],
            "Actividad eléctrica del cerebro en microvoltios (µV), 256 muestras por segundo. TP9/TP10 van detrás de "
            "las orejas; AF7/AF8 en la frente. AUX es un 5.º electrodo opcional por el micro-USB (sin él, solo ruido). "
            "Prueba a parpadear (picos en AF7/AF8) o a apretar los dientes (ruido rápido en todos)."),
    "contacto": ("Contacto de los electrodos", C["der"],
                 "Vista desde arriba de la cabeza (la nariz arriba). Cada círculo es un electrodo y su color dice si "
                 "toca bien la piel, según cuánto varía su señal (SD): verde < 50 µV, amarillo < 100, rojo > 100, gris = "
                 "sin señal. FPz es la referencia: no tiene señal propia."),
    "bandas": ("Bandas de frecuencia", C["der"],
               "Reparto de la energía del EEG (media de los 4 canales, últimos 4 s) entre los cinco ritmos clásicos. "
               "δ delta 1-4 Hz · θ theta 4-8 · α alfa 8-13 (relajación, ojos cerrados) · β beta 13-30 (actividad "
               "mental) · γ gamma 30-40 (en la Muse sobre todo es músculo)."),
    "espectro": ("Espectro de potencia", C["der"],
                 "Cuánta energía hay en cada frecuencia (1-40 Hz), una línea por canal, en escala logarítmica. Con los "
                 "ojos cerrados debe aparecer una «joroba» en la zona verde (alfa, ~10 Hz)."),
    "rio": ("Río de bandas · últimos 2 min", C["der"],
            "Evolución en el tiempo del reparto entre bandas (las cinco suman 100 %). Sirve para ver cambios de estado: "
            "cierra los ojos 20 s y verás crecer la franja verde (alfa)."),
    "mov": ("Movimiento · grupo AUXILIARY · 52 Hz", C["mov"],
            "Acelerómetro (en g; mide la gravedad, así que da la inclinación de la cabeza) y giroscopio (en °/s; mide "
            "la velocidad de giro). El horizonte muestra cabeceo e inclinación lateral respecto a la postura calibrada "
            "(tecla C)."),
    "ppg": ("Pulso · grupo ANCILLARY · 64 Hz", C["ppg"],
            "Sensor óptico (PPG) en la frente: emite luz y mide cuánta vuelve; cambia con cada latido. Tres canales: "
            "ambiente, infrarrojo y rojo. De los picos se calculan las pulsaciones por minuto y la variabilidad (HRV)."),
    "der": ("Estados derivados (calculados, no medidos)", C["der"],
            "Índices calculados por este programa a partir de las señales. Relajación = alfa relativa; Atención = "
            "β/(α+θ). Ambos se comparan con TUS últimos 2 min (0 = tu mínimo, 100 = tu máximo). Orientativos: no "
            "están validados ni sirven para diagnosticar."),
    "eventos": ("Eventos detectados", C["der"],
                "Registro de lo que el programa detecta: parpadeos, mandíbula apretada, gestos de cabeza, marcadores "
                "(tecla M) y grabaciones. Los parpadeos y marcadores se dibujan también como líneas en el EEG."),
}


def color(hexa, alfa=255):
    q = QtGui.QColor(hexa)
    q.setAlpha(alfa)
    return q


def pluma(col, grosor, redonda=False):
    q = QtGui.QPen(color(col) if isinstance(col, str) else col, grosor)
    if redonda:
        q.setCapStyle(QtCore.Qt.PenCapStyle.RoundCap)
    return q


def fuente(familia, tam, negrita=False):
    f = QtGui.QFont(familia, tam)
    f.setBold(negrita)
    return f


# ----------------------------------------------------------------------------------------------- datos
class Anillo:
    """Últimos `seg` segundos de un preset de BrainFlow (todas sus filas)."""

    def __init__(self, filas, fs, seg=35):
        self.fs, self.max = fs, int(fs * seg)
        self.d = np.zeros((filas, 0))

    def anadir(self, nuevo):
        if nuevo.shape[1]:
            self.d = np.hstack([self.d, nuevo])[:, -self.max:]


class Fuente:
    """Conexión con la Muse 2 (o placa sintética) y búferes por preset."""

    NOMBRE_PRESET = {BrainFlowPresets.DEFAULT_PRESET: "eeg", BrainFlowPresets.AUXILIARY_PRESET: "movimiento",
                     BrainFlowPresets.ANCILLARY_PRESET: "pulso"}

    def __init__(self, args):
        self.sintetico = args.sintetico
        self.bid = BoardIds.SYNTHETIC_BOARD.value if args.sintetico else BoardIds.MUSE_2_BOARD.value
        BoardShim.set_log_level(3)
        p = BrainFlowInputParams()
        p.timeout = args.timeout
        if args.nombre:
            p.serial_number = args.nombre
        self.board = BoardShim(self.bid, p)
        self.board.prepare_session()
        self.ppg_activo = args.sintetico or not args.sin_ppg
        if not args.sintetico and not args.sin_ppg:
            self.board.config_board("p50")  # Muse 2: activa PPG y el canal auxiliar
        self.board.start_stream(450000)

        self.desc = {}
        for pr in (BrainFlowPresets.DEFAULT_PRESET, BrainFlowPresets.AUXILIARY_PRESET,
                   BrainFlowPresets.ANCILLARY_PRESET):
            try:
                self.desc[pr] = BoardShim.get_board_descr(self.bid, pr)
            except BrainFlowError:
                pass
        d0 = self.desc[BrainFlowPresets.DEFAULT_PRESET]
        P0 = BrainFlowPresets.DEFAULT_PRESET
        eeg = d0["eeg_channels"]
        # tipo -> (preset, filas, fs)
        self.tipos = {"eeg": (P0, eeg[:4], d0["sampling_rate"])}
        if not self.sintetico and d0.get("other_channels"):
            self.tipos["aux"] = (P0, d0["other_channels"][:1], d0["sampling_rate"])
        elif len(eeg) > 4:
            self.tipos["aux"] = (P0, eeg[4:5], d0["sampling_rate"])
        for pr, d in self.desc.items():
            for tipo, clave in (("accel", "accel_channels"), ("gyro", "gyro_channels"), ("ppg", "ppg_channels")):
                if d.get(clave) and tipo not in self.tipos:
                    self.tipos[tipo] = (pr, d[clave][:3], d["sampling_rate"])
        self.presets = sorted({t[0] for t in self.tipos.values()})
        self.buf = {pr: Anillo(self.desc[pr]["num_rows"], self.desc[pr]["sampling_rate"]) for pr in self.presets}
        self.fila_ts = {pr: self.desc[pr]["timestamp_channel"] for pr in self.presets}
        self.nombres_eeg = ["TP9", "AF7", "AF8", "TP10"]

    def fs(self, tipo):
        return self.tipos[tipo][2]

    def leer(self):
        nuevos = {}
        for pr in self.presets:
            d = self.board.get_board_data(preset=pr)
            self.buf[pr].anadir(d)
            nuevos[pr] = d
        return nuevos

    def serie(self, tipo, seg):
        """(datos [filas x n], tiempos [n]) de los últimos `seg` segundos de un tipo de señal."""
        pr, filas, fs = self.tipos[tipo]
        b = self.buf[pr].d
        n = int(seg * fs)
        d = b[filas, -n:]
        if tipo == "gyro" and SIGNO_NEGAR != 1:
            d = d.copy()
            d[EJE_NEGAR] *= SIGNO_NEGAR
        return d, b[self.fila_ts[pr], -n:]

    def ahora(self):
        b = self.buf[BrainFlowPresets.DEFAULT_PRESET].d
        return b[self.fila_ts[BrainFlowPresets.DEFAULT_PRESET], -1] if b.shape[1] else time.time()

    def cabecera(self, pr):
        d = self.desc[pr]
        cab = [f"fila{i}" for i in range(d["num_rows"])]
        for i, f in enumerate(d.get("eeg_channels", [])):
            cab[f] = self.nombres_eeg[i] if i < 4 else f"eeg{i}"
        for i, f in enumerate(d.get("other_channels", [])):
            cab[f] = "aux" if i == 0 else f"otro{i}"
        for clave, nom in (("accel_channels", "acc"), ("gyro_channels", "giro")):
            for i, f in enumerate(d.get(clave, [])[:3]):
                cab[f] = f"{nom}_{'xyz'[i]}"
        nombres_ppg = ["ppg_ambiente", "ppg_infrarrojo", "ppg_rojo"]
        for i, f in enumerate(d.get("ppg_channels", [])):
            cab[f] = nombres_ppg[i] if i < 3 else f"ppg{i}"
        for clave in ("timestamp_channel", "package_num_channel", "marker_channel", "battery_channel"):
            if clave in d:
                cab[d[clave]] = clave.replace("_channel", "")
        return cab

    def marcador(self, valor):
        self.board.insert_marker(valor)

    def cerrar(self):
        if self.board is None:
            return
        try:
            self.board.stop_stream()
        finally:
            self.board.release_session()
            self.board = None  # evita un aviso de BrainFlow al salir de Python


class Grabadora:
    """Guarda cada preset en su CSV (eeg.csv, movimiento.csv, pulso.csv) y los eventos en eventos.csv."""

    def __init__(self, fuente):
        self.carpeta = os.path.join(os.path.dirname(os.path.abspath(__file__)), "grabaciones",
                                    datetime.now().strftime("%Y-%m-%d_%H%M%S")
                                    + ("_sintetico" if fuente.sintetico else "_muse2"))
        os.makedirs(self.carpeta, exist_ok=True)
        self.ficheros = {}
        for pr in fuente.presets:
            f = open(os.path.join(self.carpeta, Fuente.NOMBRE_PRESET[pr] + ".csv"), "w")
            f.write(",".join(fuente.cabecera(pr)) + "\n")
            self.ficheros[pr] = f
        self.ev = open(os.path.join(self.carpeta, "eventos.csv"), "w")
        self.ev.write("timestamp,evento\n")
        self.inicio = time.time()

    def escribir(self, nuevos):
        for pr, d in nuevos.items():
            if d.shape[1]:
                np.savetxt(self.ficheros[pr], d.T, delimiter=",", fmt="%.6f")

    def evento(self, ts, texto):
        self.ev.write(f"{ts:.6f},{texto}\n")

    def cerrar(self):
        for f in list(self.ficheros.values()) + [self.ev]:
            f.close()


# ----------------------------------------------------------------------------------------------- análisis
class Analizador:
    def __init__(self, fuente):
        self.f = fuente
        fs = fuente.fs("eeg")
        self.fs = fs
        self.sos_eeg = [butter(4, [1, 40], "bandpass", fs=fs, output="sos"),
                        butter(4, [48, 52], "bandstop", fs=fs, output="sos")]
        self.sos_parp = butter(2, [0.5, 8], "bandpass", fs=fs, output="sos")
        self.sos_emg = butter(4, [55, min(100, fs / 2 - 5)], "bandpass", fs=fs, output="sos")
        self.sos_ppg = butter(2, [0.7, 3.5], "bandpass", fs=fuente.fs("ppg"), output="sos") \
            if "ppg" in fuente.tipos else None
        n_hist = HISTORIA * 4
        self.hist_bandas = collections.deque(maxlen=n_hist)
        self.hist_relaj = collections.deque(maxlen=n_hist)
        self.hist_aten = collections.deque(maxlen=n_hist)
        self.hist_emg = collections.deque(maxlen=60)
        self.parpadeos = collections.deque()  # tiempos
        self.ult = {"parpadeo": 0, "mandibula": 0, "asentir": 0, "negar": 0, "latido": 0}
        self.calib = (0.0, 0.0)
        self.inclinacion = (0.0, 0.0)
        self.t0 = time.time()

    def filtrar_eeg(self, x):
        if x.shape[-1] < 64:
            return np.zeros_like(x)
        x = x - x.mean(axis=-1, keepdims=True)
        for s in self.sos_eeg:
            x = sosfiltfilt(s, x, axis=-1)
        return x

    @staticmethod
    def calidad(sd):
        if sd < 1:
            return "nada", "sin señal"
        if sd < 50:
            return "buena", "buena"
        if sd < 100:
            return "regular", "regular"
        return "mala", "mala"

    @staticmethod
    def normalizar(valor, hist):
        if len(hist) < 20:
            return 50.0
        lo, hi = np.percentile(hist, 5), np.percentile(hist, 95)
        return float(np.clip((valor - lo) / max(hi - lo, 1e-9), 0, 1) * 100)

    def paso(self):
        """Se llama 4 veces por segundo. Devuelve un diccionario con resultados y una lista de eventos nuevos."""
        r, eventos = {}, []
        fs = self.fs
        x, ts = self.f.serie("eeg", 4)
        listo = x.shape[1] >= 2 * fs and time.time() - self.t0 > 3
        r["listo"] = listo
        if not listo:
            return r, eventos
        xf = self.filtrar_eeg(x)
        # contacto
        r["sd"] = [float(np.std(c[-2 * fs:])) for c in xf]
        # bandas y espectro
        frec, psd = welch(xf, fs=fs, nperseg=fs, noverlap=fs // 2, axis=-1)
        m = (frec >= 1) & (frec <= 40)
        r["frec"], r["psd"] = frec[m], np.maximum(psd[:, m], 1e-4)
        abs_b = np.array([[psd[c, (frec >= a) & (frec < b)].sum() for (_, _, (a, b), _) in BANDAS]
                          for c in range(psd.shape[0])])
        rel = abs_b / np.maximum(abs_b.sum(axis=1, keepdims=True), 1e-12)
        r["rel"] = rel.mean(axis=0)
        self.hist_bandas.append(r["rel"])
        # índices
        relaj = float(r["rel"][2])
        aten = float(abs_b[:, 3].mean() / max(abs_b[:, 2].mean() + abs_b[:, 1].mean(), 1e-12))
        self.hist_relaj.append(relaj)
        self.hist_aten.append(aten)
        r["relajacion"] = self.normalizar(relaj, self.hist_relaj)
        r["atencion"] = self.normalizar(aten, self.hist_aten)
        # parpadeos (AF7 + AF8)
        frente = sosfiltfilt(self.sos_parp, x[1:3] - x[1:3].mean(axis=1, keepdims=True), axis=-1).mean(axis=0)
        picos, _ = find_peaks(np.abs(frente), height=UMBRAL_PARPADEO, distance=int(0.3 * fs))
        for pk in picos:
            t = ts[pk]
            if pk < len(frente) - int(0.15 * fs) and t > self.ult["parpadeo"] + 0.5:
                self.ult["parpadeo"] = t
                self.parpadeos.append(t)
                eventos.append((t, "parpadeo", f"Parpadeo ({abs(frente[pk]):.0f} µV)"))
        ahora = ts[-1]
        while self.parpadeos and self.parpadeos[0] < ahora - 60:
            self.parpadeos.popleft()
        r["parpadeos_min"] = len(self.parpadeos) * 60 / min(60, max(time.time() - self.t0, 1))
        # mandíbula (EMG de alta frecuencia)
        emg = sosfiltfilt(self.sos_emg, x[:, -fs:], axis=-1)[:, fs // 2:]
        rms = float(np.sqrt((emg ** 2).mean(axis=1)).max())
        base = float(np.median(self.hist_emg)) if len(self.hist_emg) > 10 else rms
        self.hist_emg.append(rms)
        r["emg"] = rms / max(base, 1e-9)
        if len(self.hist_emg) > 10 and rms > max(4 * base, 10) and ahora > self.ult["mandibula"] + 1.5:
            self.ult["mandibula"] = ahora
            eventos.append((ahora, "mandibula", "Mandíbula apretada"))

        # movimiento
        if "accel" in self.f.tipos:
            a, ta = self.f.serie("accel", 2)
            if a.shape[1] > 5:
                ax, ay, az = a[:, -max(3, int(0.25 * self.f.fs("accel"))):].mean(axis=1)
                cab = math.degrees(math.atan2(ax, math.hypot(ay, az)))
                lat = math.degrees(math.atan2(ay, az))
                self.inclinacion = (cab, lat)
                r["cabeceo"], r["lateral"] = cab - self.calib[0], lat - self.calib[1]
                r["agitacion"] = float(np.clip(np.std(np.linalg.norm(a, axis=0)) / 0.15, 0, 1) * 100)
        if "gyro" in self.f.tipos:
            g, tg = self.f.serie("gyro", 1.2)
            if g.shape[1] > 10:
                for nombre, eje, texto in (("asentir", EJE_ASENTIR, "Gesto: asentir (sí)"),
                                           ("negar", EJE_NEGAR, "Gesto: negar (no)")):
                    s = g[eje]
                    if s.max() > UMBRAL_GESTO and s.min() < -UMBRAL_GESTO and tg[-1] > self.ult[nombre] + 1.5:
                        self.ult[nombre] = tg[-1]
                        eventos.append((tg[-1], nombre, texto))

        # pulso
        if self.sos_ppg is not None:
            r.update(self.pulso(eventos))
        return r, eventos

    def canal_pulso(self):
        filas = self.f.tipos["ppg"][1]
        return 1 if len(filas) >= 3 else 0  # infrarrojo en Muse 2

    def pulso(self, eventos):
        fs = self.f.fs("ppg")
        p, tp = self.f.serie("ppg", 30)
        out = {}
        if p.shape[1] < 6 * fs:
            return out
        y = sosfiltfilt(self.sos_ppg, p[self.canal_pulso()] - p[self.canal_pulso()].mean())
        y = -y if not self.f.sintetico else y  # en la Muse el latido baja la luz reflejada
        picos, _ = find_peaks(y, distance=int(0.33 * fs), prominence=0.4 * np.std(y))
        t = tp[picos]
        ibi = np.diff(t)
        ibi = ibi[(ibi > 0.33) & (ibi < 1.6)]
        recientes = np.diff(t[t > tp[-1] - 10])
        recientes = recientes[(recientes > 0.33) & (recientes < 1.6)]
        if len(recientes) >= 3:
            out["bpm"] = 60 / float(np.median(recientes))
            out["pulso_estable"] = float(np.std(recientes) / np.mean(recientes)) < 0.2
        if len(ibi) >= 5:
            out["hrv"] = float(np.sqrt(np.mean(np.diff(ibi) ** 2)) * 1000)
        if len(t) and t[-1] > self.ult["latido"] and t[-1] > tp[-1] - 1.5:
            self.ult["latido"] = t[-1]
            out["latido"] = True
        out["ppg_picos_t"] = t
        return out

    def calibrar(self):
        self.calib = self.inclinacion

    def movimiento_rapido(self, ctl):
        """Orientación y giro actuales para los juegos (se llama 25 veces por segundo)."""
        if "accel" in self.f.tipos:
            a, _ = self.f.serie("accel", 0.25)
            if a.shape[1] >= 3:
                ax, ay, az = a.mean(axis=1)
                cab = math.degrees(math.atan2(ax, math.hypot(ay, az)))
                lat = math.degrees(math.atan2(ay, az))
                self.inclinacion = (cab, lat)
                ctl.cabeceo, ctl.lateral = cab - self.calib[0], lat - self.calib[1]
                ctl.hay_mov = True
        if "gyro" in self.f.tipos:
            g, _ = self.f.serie("gyro", 0.08)
            if g.shape[1]:
                m = g.mean(axis=1)
                ctl.giro_si, ctl.giro_no = float(m[EJE_ASENTIR]), float(m[EJE_NEGAR])


# ----------------------------------------------------------------------------------------------- widgets
class Cabeza(QtWidgets.QWidget):
    """Vista superior de la cabeza con los electrodos coloreados según el contacto."""
    POS = {"AF7": (-0.42, -0.80), "AF8": (0.42, -0.80), "TP9": (-0.93, 0.22), "TP10": (0.93, 0.22)}

    def __init__(self):
        super().__init__()
        self.estado = {k: ("nada", 0.0) for k in self.POS}
        self.setMinimumSize(220, 200)

    def actualizar(self, sds):
        for nom, sd in zip(["TP9", "AF7", "AF8", "TP10"], sds):
            self.estado[nom] = (Analizador.calidad(sd)[0], sd)
        self.update()

    def paintEvent(self, _):
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
        w, h = self.width(), self.height()
        s = min(w / 2.7, h / 2.6)
        cx, cy = w / 2, h / 2 + s * 0.1

        def P(x, y):
            return QtCore.QPointF(cx + x * s, cy + y * s)

        p.setPen(QtGui.QPen(color("#3A4560"), 2))
        p.setBrush(color("#1C2435"))
        p.drawEllipse(P(-1.04, 0.1), s * 0.12, s * 0.25)
        p.drawEllipse(P(1.04, 0.1), s * 0.12, s * 0.25)
        p.drawPolygon(QtGui.QPolygonF([P(-0.14, -1.0), P(0, -1.22), P(0.14, -1.0)]))
        p.drawEllipse(P(0, 0), s, s * 1.05)
        # banda de la diadema
        camino = QtGui.QPainterPath(P(-0.93, 0.22))
        camino.quadTo(P(-0.85, -0.70), P(0, -0.98))
        camino.quadTo(P(0.85, -0.70), P(0.93, 0.22))
        p.setPen(pluma("#2B3550", s * 0.09, True))
        p.setBrush(QtCore.Qt.BrushStyle.NoBrush)
        p.drawPath(camino)
        # referencia
        p.setPen(QtGui.QPen(color(C["suave"]), 1.5))
        p.setBrush(color("#2B3550"))
        p.drawEllipse(P(0, -0.98), s * 0.07, s * 0.07)
        p.setFont(fuente(FUENTE_TXT, 7))
        p.drawText(QtCore.QRectF(cx - 40, cy - 0.84 * s, 80, 14), QtCore.Qt.AlignmentFlag.AlignCenter, "FPz · ref.")
        # electrodos
        for nom, (x, y) in self.POS.items():
            est, sd = self.estado[nom]
            col = C[est]
            r = s * 0.13
            for k, a in ((2.0, 40), (1.5, 70)):
                p.setPen(QtCore.Qt.PenStyle.NoPen)
                p.setBrush(color(col, a))
                p.drawEllipse(P(x, y), r * k, r * k)
            p.setBrush(color(col))
            p.setPen(QtGui.QPen(color("#0E131D"), 2))
            p.drawEllipse(P(x, y), r, r)
            p.setPen(color(C["texto"]))
            p.setFont(fuente(FUENTE_TIT, 8, True))
            dy = 0.25 if y > 0 else 0.22
            caja = QtCore.QRectF(cx + x * s - 45, cy + (y + dy) * s - 2, 90, 16)
            p.drawText(caja, QtCore.Qt.AlignmentFlag.AlignCenter, nom)
            p.setPen(color(C["suave"]))
            p.setFont(fuente(FUENTE_TXT, 7))
            p.drawText(caja.translated(0, 14), QtCore.Qt.AlignmentFlag.AlignCenter,
                       f"{sd:.0f} µV" if est != "nada" else "sin señal")
        p.setPen(color(C["suave"]))
        p.setFont(fuente(FUENTE_TXT, 7))
        p.drawText(QtCore.QRectF(0, 2, w, 14), QtCore.Qt.AlignmentFlag.AlignCenter, "▲ frente")
        p.drawText(QtCore.QRectF(4, h - 16, 60, 14), QtCore.Qt.AlignmentFlag.AlignLeft, "izquierda")
        p.drawText(QtCore.QRectF(w - 64, h - 16, 60, 14), QtCore.Qt.AlignmentFlag.AlignRight, "derecha")


class Horizonte(QtWidgets.QWidget):
    """Horizonte artificial: cabeceo (adelante/atrás) e inclinación lateral de la cabeza."""

    def __init__(self):
        super().__init__()
        self.cab, self.lat = 0.0, 0.0
        self.setMinimumSize(150, 150)

    def poner(self, cab, lat):
        self.cab, self.lat = cab, lat
        self.update()

    def paintEvent(self, _):
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
        w, h = self.width(), self.height() - 28
        r = min(w, h) / 2 - 4
        cx, cy = w / 2, h / 2 + 2
        circ = QtGui.QPainterPath()
        circ.addEllipse(QtCore.QPointF(cx, cy), r, r)
        p.setClipPath(circ)
        p.translate(cx, cy)
        p.rotate(-self.lat)
        off = np.clip(self.cab, -60, 60) / 60 * r
        p.fillRect(QtCore.QRectF(-2 * r, -2 * r + off, 4 * r, 2 * r), color("#1F4E79"))
        p.fillRect(QtCore.QRectF(-2 * r, off, 4 * r, 2 * r), color("#5A3D22"))
        p.setPen(QtGui.QPen(color("#FFFFFF"), 2))
        p.drawLine(QtCore.QPointF(-2 * r, off), QtCore.QPointF(2 * r, off))
        p.setPen(QtGui.QPen(color("#FFFFFF", 120), 1))
        for g in (-30, -15, 15, 30):
            y = off - g / 60 * r
            p.drawLine(QtCore.QPointF(-r * 0.25, y), QtCore.QPointF(r * 0.25, y))
        p.resetTransform()
        p.setClipping(False)
        p.setPen(QtGui.QPen(color(C["mov"]), 3))
        p.drawLine(QtCore.QPointF(cx - r * 0.5, cy), QtCore.QPointF(cx - r * 0.15, cy))
        p.drawLine(QtCore.QPointF(cx + r * 0.15, cy), QtCore.QPointF(cx + r * 0.5, cy))
        p.drawEllipse(QtCore.QPointF(cx, cy), 3, 3)
        p.setPen(QtGui.QPen(color(C["borde"]), 2))
        p.setBrush(QtCore.Qt.BrushStyle.NoBrush)
        p.drawEllipse(QtCore.QPointF(cx, cy), r, r)
        p.setPen(color(C["texto"]))
        p.setFont(fuente(FUENTE_TXT, 8))
        p.drawText(QtCore.QRectF(0, h + 4, w, 24), QtCore.Qt.AlignmentFlag.AlignCenter,
                   f"cabeceo {self.cab:+.0f}°   ·   lateral {self.lat:+.0f}°")


class Corazon(QtWidgets.QWidget):
    """Corazón que late con cada pico del PPG, con pulsaciones y variabilidad."""

    def __init__(self):
        super().__init__()
        self.pulso = 0.0
        self.bpm, self.hrv, self.estable, self.activo = None, None, False, True
        self.setMinimumSize(200, 110)

    def latir(self):
        self.pulso = 1.0

    def paso(self):
        if self.pulso > 0.01:
            self.pulso *= 0.85
            self.update()

    def paintEvent(self, _):
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
        h = self.height()
        s = min(h * 0.36, self.width() * 0.16) * (1 + 0.18 * self.pulso)
        cx, cy = h * 0.5 + 6, h / 2
        path = QtGui.QPainterPath(QtCore.QPointF(0, 0.9))
        path.cubicTo(-1.25, 0.0, -0.65, -1.0, 0, -0.42)
        path.cubicTo(0.65, -1.0, 1.25, 0.0, 0, 0.9)
        p.save()
        p.translate(cx, cy)
        p.scale(s, s)
        p.setPen(QtCore.Qt.PenStyle.NoPen)
        p.setBrush(color(C["ppg"], 60 + int(140 * self.pulso)))
        p.scale(1.25, 1.25)
        p.drawPath(path)
        p.scale(0.8, 0.8)
        grad = QtGui.QRadialGradient(QtCore.QPointF(-0.3, -0.4), 1.4)
        grad.setColorAt(0, color("#FF8FA3"))
        grad.setColorAt(1, color("#C9184A"))
        p.setBrush(grad if self.activo else color(C["nada"]))
        p.drawPath(path)
        p.restore()
        x0 = cx + h * 0.45
        p.setPen(color(C["texto"]))
        p.setFont(fuente(FUENTE_TIT, 30, True))
        txt = f"{self.bpm:.0f}" if self.bpm else "--"
        p.drawText(QtCore.QRectF(x0, cy - 44, 140, 50), QtCore.Qt.AlignmentFlag.AlignLeft, txt)
        p.setFont(fuente(FUENTE_TXT, 9))
        p.setPen(color(C["suave"]))
        p.drawText(QtCore.QRectF(x0, cy + 6, 220, 16), QtCore.Qt.AlignmentFlag.AlignLeft, "pulsaciones/min")
        hrv = f"HRV (RMSSD): {self.hrv:.0f} ms" if self.hrv else "HRV: calculando…"
        p.drawText(QtCore.QRectF(x0, cy + 22, 220, 16), QtCore.Qt.AlignmentFlag.AlignLeft, hrv)
        if not self.activo:
            est, col = "PPG desactivado", C["nada"]
        elif self.bpm is None:
            est, col = "buscando pulso…", C["regular"]
        else:
            est, col = ("estable", C["buena"]) if self.estable else ("inestable", C["regular"])
        p.setPen(color(col))
        p.drawText(QtCore.QRectF(x0, cy + 38, 220, 16), QtCore.Qt.AlignmentFlag.AlignLeft, "● " + est)


class Medidor(QtWidgets.QWidget):
    """Medidor semicircular 0-100."""

    def __init__(self, titulo, sub, col):
        super().__init__()
        self.titulo, self.sub, self.col = titulo, sub, col
        self.valor, self.texto = 0.0, "--"
        self.setMinimumSize(120, 120)

    def poner(self, valor, texto=None):
        self.valor = float(np.clip(valor, 0, 100))
        self.texto = texto if texto is not None else f"{self.valor:.0f}"
        self.update()

    def paintEvent(self, _):
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
        w, h = self.width(), self.height()
        r = min(w * 0.42, (h - 34) * 0.62)
        cx, cy = w / 2, r + 10
        caja = QtCore.QRectF(cx - r, cy - r, 2 * r, 2 * r)
        grosor = max(6, r * 0.16)
        p.setPen(pluma(C["borde"], grosor, True))
        p.drawArc(caja, 210 * 16, -240 * 16)
        p.setPen(pluma(self.col, grosor, True))
        p.drawArc(caja, 210 * 16, int(-240 * 16 * self.valor / 100))
        p.setPen(color(C["texto"]))
        p.setFont(fuente(FUENTE_TIT, max(10, int(r * 0.32)), True))
        p.drawText(caja, QtCore.Qt.AlignmentFlag.AlignCenter, self.texto)
        p.setFont(fuente(FUENTE_TIT, 9, True))
        p.drawText(QtCore.QRectF(0, cy + r * 0.72, w, 16), QtCore.Qt.AlignmentFlag.AlignCenter, self.titulo)
        p.setPen(color(C["suave"]))
        p.setFont(fuente(FUENTE_TXT, 7))
        p.drawText(QtCore.QRectF(0, cy + r * 0.72 + 15, w, 14), QtCore.Qt.AlignmentFlag.AlignCenter, self.sub)


class Panel(QtWidgets.QFrame):
    """Caja con cabecera de color; al pasar el ratón explica su contenido en la barra inferior."""

    def __init__(self, clave, ventana, chip=None):
        super().__init__()
        self.clave, self.ventana = clave, ventana
        titulo, col, _ = EXPLICA[clave]
        self.setObjectName("panel")
        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(10, 8, 10, 8)
        lay.setSpacing(4)
        cab = QtWidgets.QHBoxLayout()
        barra = QtWidgets.QLabel()
        barra.setFixedSize(4, 16)
        barra.setStyleSheet(f"background:{col}; border-radius:2px;")
        t = QtWidgets.QLabel(titulo.split(" · ")[0].upper())
        t.setFont(fuente(FUENTE_TIT, 9, True))
        t.setStyleSheet(f"color:{C['texto']}; letter-spacing:1px;")
        cab.addWidget(barra)
        cab.addWidget(t)
        chip = chip or (" · ".join(titulo.split(" · ")[1:]) or None)
        if chip:
            c = QtWidgets.QLabel(chip)
            c.setFont(fuente(FUENTE_TXT, 7, True))
            c.setStyleSheet(f"color:{col}; background:{color(col).name()}22; border:1px solid {col};"
                            "border-radius:8px; padding:1px 7px;")
            cab.addWidget(c)
        cab.addStretch()
        b = QtWidgets.QToolButton()
        b.setText("?")
        b.setToolTip("Abrir la explicación en la guía")
        b.setStyleSheet(f"QToolButton{{color:{C['suave']}; border:1px solid {C['borde']}; border-radius:9px;"
                        f"min-width:16px; min-height:16px; font-weight:bold;}} QToolButton:hover{{color:{col};}}")
        b.clicked.connect(lambda: ventana.abrir_guia(clave))
        cab.addWidget(b)
        lay.addLayout(cab)
        self.cuerpo = lay

    def enterEvent(self, e):
        self.ventana.explicar(self.clave)
        super().enterEvent(e)


def grafica(titulo_y=None, x=None):
    p = pg.PlotWidget()
    p.setBackground(None)
    p.showGrid(x=True, y=True, alpha=0.12)
    p.setMenuEnabled(False)
    p.setMouseEnabled(False, False)
    p.hideButtons()
    for eje in ("left", "bottom"):
        p.getAxis(eje).setTextPen(C["suave"])
        p.getAxis(eje).setPen(C["borde"])
    if titulo_y:
        p.setLabel("left", titulo_y, color=C["suave"])
    if x:
        p.setXRange(*x, padding=0)
    return p


def leyenda(items):
    w = QtWidgets.QLabel("   ".join(f"<span style='color:{c}'>━</span> {t}" for t, c in items))
    w.setStyleSheet(f"color:{C['suave']}; font-size:8pt;")
    return w


# ----------------------------------------------------------------------------------------------- ventana
class Monitor(QtWidgets.QMainWindow):
    def __init__(self, fuente_datos):
        super().__init__()
        self.f = fuente_datos
        self.an = Analizador(fuente_datos)
        self.grab_ = None
        self.pausa = False
        self.n_marcador = 0
        self.marcas = collections.deque(maxlen=40)  # (ts, color) a dibujar en el EEG
        self.tasas = {pr: collections.deque() for pr in self.f.presets}
        self.t_inicio = time.time()
        self.ctl = juegos.Controles()
        self.setWindowTitle("Monitor EEG · compatible con Muse 2")
        self.resize(1800, 1000)
        self.construir()
        self.t_rapido = QtCore.QTimer(self, interval=40, timeout=self.ciclo_rapido)
        self.t_analisis = QtCore.QTimer(self, interval=250, timeout=self.ciclo_analisis)
        self.t_rapido.start()
        self.t_analisis.start()
        self.registrar("inicio", "Conectado a " + ("la señal SINTÉTICA" if self.f.sintetico else "la Muse 2"))

    # -------------------------------------------------------------------------------- construcción
    def construir(self):
        central = QtWidgets.QWidget()
        self.setCentralWidget(central)
        raiz = QtWidgets.QVBoxLayout(central)
        raiz.setContentsMargins(12, 10, 12, 8)
        raiz.setSpacing(8)
        raiz.addLayout(self.cabecera())
        self.pestanas = QtWidgets.QTabWidget()
        self.pestanas.addTab(self.pagina_monitor(), "  Monitor  ")
        self.pag_juegos = juegos.PaginaJuegos(self.ctl, self.f.sintetico)
        self.pestanas.addTab(self.pag_juegos, "  Juegos  ")
        self.pestanas.addTab(self.pagina_guia(), "  Guía: qué es cada cosa  ")
        raiz.addWidget(self.pestanas, 1)
        self.barra = QtWidgets.QLabel()
        self.barra.setWordWrap(True)
        self.barra.setMinimumHeight(46)
        self.barra.setStyleSheet(f"background:{C['panel']}; border:1px solid {C['borde']}; border-radius:8px;"
                                 f"padding:6px 12px; color:{C['texto']}; font-size:9pt;")
        self.barra.setText(f"<b style='color:{C['der']}'>¿QUÉ ESTOY VIENDO?</b> &nbsp; Pasa el ratón por cualquier "
                           "panel y aquí aparece una explicación. Pulsa «?» o la pestaña Guía para el detalle.")
        raiz.addWidget(self.barra)
        for tecla, f in (("M", self.marcador), ("R", self.alternar_grabacion), ("C", self.calibrar),
                         ("Space", self.tecla_espacio), ("G", self.alternar_guia)):
            QtGui.QShortcut(QtGui.QKeySequence(tecla), self, activated=f)

    def boton(self, texto, f, col):
        b = QtWidgets.QPushButton(texto)
        b.clicked.connect(f)
        b.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        b.setStyleSheet(f"QPushButton{{color:{C['texto']}; background:{C['panel']}; border:1px solid {col};"
                        f"border-radius:7px; padding:6px 14px; font-weight:600;}}"
                        f"QPushButton:hover{{background:{color(col).name()}33;}}")
        return b

    def cabecera(self):
        lay = QtWidgets.QHBoxLayout()
        logo = QtWidgets.QLabel(f"<span style='color:{C['eeg']}'>◉</span> MONITOR <span style='color:{C['eeg']}'>"
                                f"EEG</span> <span style='color:{C['suave']}; font-size:9pt; font-weight:400'>"
                                "compatible con Muse 2</span>")
        logo.setFont(fuente(FUENTE_TIT, 16, True))
        lay.addWidget(logo)
        lay.addSpacing(16)
        self.lbl_estado = QtWidgets.QLabel()
        lay.addWidget(self.lbl_estado)
        self.lbl_reloj = QtWidgets.QLabel()
        self.lbl_reloj.setStyleSheet(f"color:{C['suave']};")
        lay.addWidget(self.lbl_reloj)
        lay.addSpacing(12)
        self.lbl_tasas = {}
        for pr, nom, col in ((BrainFlowPresets.DEFAULT_PRESET, "EEG", C["eeg"]),
                             (BrainFlowPresets.AUXILIARY_PRESET, "MOV", C["mov"]),
                             (BrainFlowPresets.ANCILLARY_PRESET, "PPG", C["ppg"])):
            l = QtWidgets.QLabel()
            l.setToolTip("Muestras por segundo que llegan de este grupo")
            self.lbl_tasas[(pr, nom, col)] = l
            lay.addWidget(l)
        lay.addStretch()
        self.b_pausa = self.boton("❚❚ Pausa", self.alternar_pausa, C["suave"])
        self.b_marca = self.boton("⚑ Marcador  (M)", self.marcador, C["mov"])
        self.b_calib = self.boton("⟲ Calibrar cabeza  (C)", self.calibrar, C["mov"])
        self.b_grab = self.boton("● Grabar  (R)", self.alternar_grabacion, C["mala"])
        for b in (self.b_pausa, self.b_marca, self.b_calib, self.b_grab):
            lay.addWidget(b)
        return lay

    def pagina_monitor(self):
        w = QtWidgets.QWidget()
        g = QtWidgets.QGridLayout(w)
        g.setContentsMargins(0, 8, 0, 0)
        g.setSpacing(8)
        g.addWidget(self.panel_eeg(), 0, 0, 2, 1)
        fila = QtWidgets.QHBoxLayout()
        fila.setSpacing(8)
        fila.addWidget(self.panel_contacto(), 4)
        fila.addWidget(self.panel_bandas(), 5)
        g.addLayout(fila, 0, 1)
        g.addWidget(self.panel_espectro(), 1, 1)
        g.addWidget(self.panel_mov(), 0, 2)
        g.addWidget(self.panel_ppg(), 1, 2)
        g.addWidget(self.panel_rio(), 2, 0)
        g.addWidget(self.panel_derivados(), 2, 1)
        g.addWidget(self.panel_eventos(), 2, 2)
        g.setColumnStretch(0, 10)
        g.setColumnStretch(1, 8)
        g.setColumnStretch(2, 7)
        g.setRowStretch(0, 10)
        g.setRowStretch(1, 9)
        g.setRowStretch(2, 7)
        return w

    def panel_eeg(self):
        p = Panel("eeg", self)
        ctrl = QtWidgets.QHBoxLayout()
        ctrl.addWidget(QtWidgets.QLabel("Escala:"))
        self.cb_escala = QtWidgets.QComboBox()
        self.cb_escala.addItems(["±50 µV", "±100 µV", "±200 µV", "±500 µV"])
        self.cb_escala.setCurrentIndex(1)
        self.cb_escala.currentIndexChanged.connect(self.poner_escala)
        ctrl.addWidget(self.cb_escala)
        ctrl.addSpacing(10)
        ctrl.addWidget(QtWidgets.QLabel("Filtro:"))
        self.cb_filtro = QtWidgets.QComboBox()
        self.cb_filtro.addItems(FILTROS)
        self.cb_filtro.setCurrentIndex(3)
        self.cb_filtro.setToolTip("Solo cambia lo que se DIBUJA. Bandas, contacto y detecciones usan siempre el "
                                  "paso banda 1–40 Hz.")
        ctrl.addWidget(self.cb_filtro)
        ctrl.addStretch()
        p.cuerpo.addLayout(ctrl)
        ctrl = QtWidgets.QHBoxLayout()
        ctrl.addWidget(QtWidgets.QLabel("Ventana:"))
        self.sl_ventana = QtWidgets.QSlider(QtCore.Qt.Orientation.Horizontal)
        self.sl_ventana.setRange(2, 64)
        self.sl_ventana.setValue(8)
        self.sl_ventana.setFixedWidth(110)
        ctrl.addWidget(self.sl_ventana)
        self.lbl_ventana = QtWidgets.QLabel()
        self.lbl_ventana.setStyleSheet(f"color:{C['suave']}; font-size:8pt;")
        ctrl.addWidget(self.lbl_ventana)
        ctrl.addStretch()
        ctrl.addWidget(leyenda([("marcador", C["mov"]), ("parpadeo", "#22D3EE"), ("mandíbula", C["mala"])]))
        self.cb_filtro.currentIndexChanged.connect(self.info_filtro)
        self.sl_ventana.valueChanged.connect(self.info_filtro)
        p.cuerpo.addLayout(ctrl)
        self.info_filtro()
        self.glw = pg.GraphicsLayoutWidget()
        self.glw.setBackground(None)
        self.eeg_curvas, self.eeg_plots, self.eeg_txt, self.eeg_lineas = [], [], [], []
        nombres = self.f.nombres_eeg + (["AUX"] if "aux" in self.f.tipos else [])
        for i, nom in enumerate(nombres):
            pl = self.glw.addPlot(row=i, col=0)
            pl.setMenuEnabled(False)
            pl.setMouseEnabled(False, False)
            pl.hideButtons()
            pl.showGrid(x=True, y=True, alpha=0.10)
            pl.setXRange(-VENTANA_EEG, 0, padding=0)
            pl.getAxis("left").setWidth(54)
            pl.getAxis("left").setTextPen(C["suave"])
            pl.getAxis("left").setPen(C["borde"])
            pl.getAxis("bottom").setPen(C["borde"])
            pl.getAxis("bottom").setTextPen(C["suave"])
            pl.setLabel("left", f"<b style='color:{CANAL_COLOR[nom]}'>{nom}</b>")
            if i < len(nombres) - 1:
                pl.getAxis("bottom").setStyle(showValues=False)
            else:
                pl.setLabel("bottom", "segundos", color=C["suave"])
            if i:
                pl.setXLink(self.eeg_plots[0])
            cur = pl.plot(pen=pg.mkPen(CANAL_COLOR[nom], width=1.3))
            txt = pg.TextItem(anchor=(1, 0), color=C["suave"])
            txt.setFont(fuente(FUENTE_TXT, 8))
            pl.addItem(txt)
            lineas = []
            for _ in range(12):
                ln = pg.InfiniteLine(angle=90, pen=pg.mkPen(C["mov"], width=1.5, style=QtCore.Qt.PenStyle.DashLine))
                ln.setVisible(False)
                pl.addItem(ln)
                lineas.append(ln)
            self.eeg_plots.append(pl)
            self.eeg_curvas.append(cur)
            self.eeg_txt.append(txt)
            self.eeg_lineas.append(lineas)
        self.poner_escala()
        p.cuerpo.addWidget(self.glw, 1)
        return p

    def panel_contacto(self):
        p = Panel("contacto", self, chip="DEFAULT")
        self.cabeza = Cabeza()
        p.cuerpo.addWidget(self.cabeza, 1)
        p.cuerpo.addWidget(leyenda([("buena", C["buena"]), ("regular", C["regular"]), ("mala", C["mala"]),
                                    ("sin señal", C["nada"])]), alignment=QtCore.Qt.AlignmentFlag.AlignCenter)
        return p

    def panel_bandas(self):
        p = Panel("bandas", self, chip="calculado")
        self.pl_bandas = grafica("% de la energía")
        self.pl_bandas.setYRange(0, 70, padding=0)
        self.pl_bandas.setXRange(-0.6, 4.6, padding=0)
        self.barras = pg.BarGraphItem(x=np.arange(5), height=np.zeros(5), width=0.7,
                                      brushes=[color(b[3], 210) for b in BANDAS], pens=[pg.mkPen(None)] * 5)
        self.pl_bandas.addItem(self.barras)
        ax = self.pl_bandas.getAxis("bottom")
        ax.setTicks([[(i, f"{b[1]} {b[0]}") for i, b in enumerate(BANDAS)]])
        ax.setStyle(tickFont=fuente(FUENTE_TXT, 7))
        self.txt_bandas = []
        for i in range(5):
            t = pg.TextItem(anchor=(0.5, 1), color=C["texto"])
            t.setFont(fuente(FUENTE_TIT, 8, True))
            self.pl_bandas.addItem(t)
            self.txt_bandas.append(t)
            hz = pg.TextItem(f"{BANDAS[i][2][0]}–{BANDAS[i][2][1]} Hz", anchor=(0.5, 1), color=C["suave"])
            hz.setFont(fuente(FUENTE_TXT, 7))
            hz.setPos(i, 69)
            self.pl_bandas.addItem(hz)
        p.cuerpo.addWidget(self.pl_bandas, 1)
        return p

    def panel_espectro(self):
        p = Panel("espectro", self, chip="calculado")
        self.pl_psd = grafica("µV²/Hz", x=(1, 40))
        self.pl_psd.setLogMode(y=True)
        self.pl_psd.setLabel("bottom", "frecuencia (Hz)", color=C["suave"])
        for _, sim, (a, b), col in BANDAS:
            reg = pg.LinearRegionItem(values=(a, b), movable=False, brush=color(col, 22), pen=pg.mkPen(None))
            self.pl_psd.addItem(reg)
            t = pg.TextItem(sim, anchor=(0.5, 0), color=col)
            t.setFont(fuente(FUENTE_TIT, 10, True))
            t.setPos((a + b) / 2, 3)
            self.pl_psd.addItem(t)
            self.__dict__.setdefault("txt_psd", []).append(t)
        self.psd_curvas = [self.pl_psd.plot(pen=pg.mkPen(CANAL_COLOR[n], width=1.6)) for n in self.f.nombres_eeg]
        p.cuerpo.addWidget(self.pl_psd, 1)
        p.cuerpo.addWidget(leyenda([(n, CANAL_COLOR[n]) for n in self.f.nombres_eeg]))
        return p

    def panel_rio(self):
        p = Panel("rio", self, chip="calculado")
        self.pl_rio = grafica("%", x=(-HISTORIA, 0))
        self.pl_rio.setYRange(0, 100, padding=0)
        self.pl_rio.setLabel("bottom", "segundos", color=C["suave"])
        self.rio_curvas = [self.pl_rio.plot(pen=pg.mkPen(None)) for _ in range(6)]
        for i, b in enumerate(BANDAS):
            self.pl_rio.addItem(pg.FillBetweenItem(self.rio_curvas[i], self.rio_curvas[i + 1], brush=color(b[3], 170)))
        p.cuerpo.addWidget(self.pl_rio, 1)
        p.cuerpo.addWidget(leyenda([(f"{b[1]} {b[0]}", b[3]) for b in BANDAS]))
        return p

    def panel_mov(self):
        p = Panel("mov", self)
        fila = QtWidgets.QHBoxLayout()
        self.horizonte = Horizonte()
        fila.addWidget(self.horizonte, 2)
        col = QtWidgets.QVBoxLayout()
        self.pl_acc = grafica("acelerómetro (g)", x=(-VENTANA_MOV, 0))
        self.pl_gyr = grafica("giroscopio (°/s)", x=(-VENTANA_MOV, 0))
        self.pl_gyr.setYRange(-150, 150)
        self.acc_curvas = [self.pl_acc.plot(pen=pg.mkPen(c, width=1.3)) for c in XYZ]
        self.gyr_curvas = [self.pl_gyr.plot(pen=pg.mkPen(c, width=1.3)) for c in XYZ]
        col.addWidget(self.pl_acc)
        col.addWidget(self.pl_gyr)
        col.addWidget(leyenda([("X", XYZ[0]), ("Y", XYZ[1]), ("Z", XYZ[2])]))
        fila.addLayout(col, 3)
        p.cuerpo.addLayout(fila, 1)
        if "accel" not in self.f.tipos:
            p.cuerpo.addWidget(QtWidgets.QLabel("Sin datos de movimiento en esta placa."))
        return p

    def panel_ppg(self):
        p = Panel("ppg", self)
        self.corazon = Corazon()
        self.corazon.activo = "ppg" in self.f.tipos and self.f.ppg_activo
        p.cuerpo.addWidget(self.corazon)
        self.pl_ppg = grafica("normalizado", x=(-VENTANA_PPG, 0))
        self.pl_ppg.setYRange(-3.5, 3.5)
        nombres = ["ambiente", "infrarrojo", "rojo"]
        cols = ["#6B7280", C["ppg"], "#FB923C"]
        n = len(self.f.tipos["ppg"][1]) if "ppg" in self.f.tipos else 0
        self.ppg_curvas = [self.pl_ppg.plot(pen=pg.mkPen(cols[i], width=2.2 if i == self.an.canal_pulso() else 1))
                           for i in range(n)]
        self.ppg_picos = pg.ScatterPlotItem(size=9, brush=color("#FFFFFF"), pen=pg.mkPen(C["ppg"], width=2))
        self.pl_ppg.addItem(self.ppg_picos)
        p.cuerpo.addWidget(self.pl_ppg, 1)
        p.cuerpo.addWidget(leyenda([(nombres[i], cols[i]) for i in range(n)] + [("latido detectado", "#FFFFFF")]))
        return p

    def panel_derivados(self):
        p = Panel("der", self, chip="calculado · orientativo")
        fila = QtWidgets.QHBoxLayout()
        self.m_relaj = Medidor("Relajación", "alfa vs. tus 2 min", BANDAS[2][3])
        self.m_aten = Medidor("Atención", "β/(α+θ) vs. tus 2 min", BANDAS[3][3])
        self.m_parp = Medidor("Parpadeos", "por minuto", "#22D3EE")
        self.m_mand = Medidor("Mandíbula", "tensión muscular", C["mala"])
        self.m_agit = Medidor("Movimiento", "agitación cabeza", C["mov"])
        for m in (self.m_relaj, self.m_aten, self.m_parp, self.m_mand, self.m_agit):
            fila.addWidget(m)
        p.cuerpo.addLayout(fila, 1)
        return p

    def panel_eventos(self):
        p = Panel("eventos", self)
        self.lista = QtWidgets.QListWidget()
        self.lista.setStyleSheet(f"QListWidget{{background:transparent; border:none; color:{C['texto']};"
                                 "font-size:9pt;} QListWidget::item{padding:2px;}")
        p.cuerpo.addWidget(self.lista, 1)
        return p

    def pagina_guia(self):
        self.guia = QtWidgets.QTextBrowser()
        self.guia.setOpenExternalLinks(True)
        self.guia.setStyleSheet(f"background:{C['panel']}; border:none; padding:18px;")
        self.guia.setHtml(GUIA_HTML)
        return self.guia

    # -------------------------------------------------------------------------------- acciones
    def explicar(self, clave):
        titulo, col, texto = EXPLICA[clave]
        self.barra.setText(f"<b style='color:{col}'>{titulo.upper()}</b> &nbsp; {texto}")

    def abrir_guia(self, clave):
        self.pestanas.setCurrentWidget(self.guia)
        self.guia.scrollToAnchor(clave)

    def info_filtro(self):
        modo, n = self.cb_filtro.currentIndex(), self.sl_ventana.value()
        usa_ventana = modo in (1, 2, 4)
        self.sl_ventana.setEnabled(usa_ventana)
        fs = self.f.fs("eeg")
        if not usa_ventana:
            self.lbl_ventana.setText("")
        elif modo == 2:
            self.lbl_ventana.setText(f"{n} muestras = {n / fs * 1000:.0f} ms · quita picos sueltos")
        else:
            self.lbl_ventana.setText(f"{n} muestras = {n / fs * 1000:.0f} ms · corta ≈ {0.443 * fs / n:.0f} Hz")

    def aplicar_filtro(self, x):
        """Filtro elegido para dibujar el EEG (x: canales x muestras)."""
        modo, n = self.cb_filtro.currentIndex(), self.sl_ventana.value()
        y = self.an.filtrar_eeg(x) if modo in (3, 4) else x - np.median(x, axis=1, keepdims=True)
        if modo in (1, 4):
            y = uniform_filter1d(y, n, axis=1, mode="nearest")
        elif modo == 2:
            y = median_filter(y, size=(1, n), mode="nearest")
        return y

    def tecla_espacio(self):
        if self.pestanas.currentWidget() is self.pag_juegos:
            self.pag_juegos.accion()
        else:
            self.alternar_pausa()

    def alternar_guia(self):
        self.pestanas.setCurrentWidget(self.pestanas.widget(0) if self.pestanas.currentWidget() is self.guia
                                       else self.guia)

    def poner_escala(self):
        v = [50, 100, 200, 500][self.cb_escala.currentIndex()]
        for pl, txt in zip(self.eeg_plots, self.eeg_txt):
            pl.setYRange(-v, v, padding=0)
            txt.setPos(0, v)

    def registrar(self, tipo, texto, ts=None):
        iconos = {"parpadeo": "👁", "mandibula": "😬", "asentir": "↕", "negar": "↔", "marcador": "⚑",
                  "grabar": "●", "inicio": "◉", "calibrar": "⟲"}
        cols = {"parpadeo": "#22D3EE", "mandibula": C["mala"], "asentir": C["mov"], "negar": C["mov"],
                "marcador": C["mov"], "grabar": C["mala"], "inicio": C["eeg"], "calibrar": C["mov"]}
        hora = datetime.now().strftime("%H:%M:%S")
        it = QtWidgets.QListWidgetItem(f"{hora}   {iconos.get(tipo, '•')}  {texto}")
        it.setForeground(color(cols.get(tipo, C["texto"])))
        self.lista.insertItem(0, it)
        while self.lista.count() > 200:
            self.lista.takeItem(self.lista.count() - 1)
        if self.grab_:
            self.grab_.evento(ts if ts is not None else self.f.ahora(), texto)
        if tipo in ("parpadeo", "marcador", "mandibula"):
            col = {"parpadeo": "#22D3EE", "marcador": C["mov"], "mandibula": C["mala"]}[tipo]
            self.marcas.append((ts if ts is not None else self.f.ahora(), col))

    def marcador(self):
        self.n_marcador += 1
        self.f.marcador(self.n_marcador)
        self.registrar("marcador", f"Marcador {self.n_marcador}")

    def calibrar(self):
        self.an.calibrar()
        self.ctl.n_calibracion += 1
        self.registrar("calibrar", "Cabeza calibrada: esta postura es 0°")

    def alternar_pausa(self):
        self.pausa = not self.pausa
        self.b_pausa.setText("▶ Seguir" if self.pausa else "❚❚ Pausa")

    def alternar_grabacion(self):
        if self.grab_ is None:
            self.grab_ = Grabadora(self.f)
            self.b_grab.setText("■ Parar  (R)")
            self.registrar("grabar", "Grabando en " + os.path.relpath(self.grab_.carpeta))
        else:
            carpeta = self.grab_.carpeta
            self.grab_.cerrar()
            self.grab_ = None
            self.b_grab.setText("● Grabar  (R)")
            self.registrar("grabar", "Grabación guardada en " + os.path.relpath(carpeta))

    # -------------------------------------------------------------------------------- bucles
    def ciclo_rapido(self):
        nuevos = self.f.leer()
        if self.grab_:
            self.grab_.escribir(nuevos)
        ahora = time.time()
        for pr, d in nuevos.items():
            self.tasas[pr].append((ahora, d.shape[1]))
            while self.tasas[pr] and self.tasas[pr][0][0] < ahora - 2:
                self.tasas[pr].popleft()
        self.corazon.paso()
        self.an.movimiento_rapido(self.ctl)
        if self.pausa or self.pestanas.currentIndex() != 0:
            return
        self.dibujar_eeg()
        self.dibujar_mov()
        self.dibujar_ppg()

    def dibujar_eeg(self):
        fs = self.f.fs("eeg")
        x, ts = self.f.serie("eeg", VENTANA_EEG + 1)
        if x.shape[1] < fs:
            return
        if "aux" in self.f.tipos:
            x = np.vstack([x, self.f.serie("aux", VENTANA_EEG + 1)[0]])
        y = self.aplicar_filtro(x)
        t = ts - ts[-1]
        m = t >= -VENTANA_EEG
        for i, (cur, txt) in enumerate(zip(self.eeg_curvas, self.eeg_txt)):
            cur.setData(t[m], y[i, m])
            sd = float(np.std(y[i, m][-2 * fs:]))
            est, nom = Analizador.calidad(sd)
            txt.setHtml(f"<span style='color:{C[est]}'>● {nom}</span> "
                        f"<span style='color:{C['suave']}'>SD {sd:.0f} µV</span>")
        visibles = [(mt - ts[-1], col) for mt, col in self.marcas if mt - ts[-1] >= -VENTANA_EEG]
        for lineas in self.eeg_lineas:
            for k, ln in enumerate(lineas):
                if k < len(visibles):
                    ln.setValue(visibles[k][0])
                    ln.setPen(pg.mkPen(visibles[k][1], width=1.5, style=QtCore.Qt.PenStyle.DashLine))
                    ln.setVisible(True)
                else:
                    ln.setVisible(False)

    def dibujar_mov(self):
        for tipo, curvas in (("accel", self.acc_curvas), ("gyro", self.gyr_curvas)):
            if tipo not in self.f.tipos:
                continue
            d, ts = self.f.serie(tipo, VENTANA_MOV)
            if d.shape[1] < 2:
                continue
            t = ts - self.f.ahora()
            for i, c in enumerate(curvas):
                c.setData(t, d[i])

    def dibujar_ppg(self):
        if "ppg" not in self.f.tipos or not self.ppg_curvas:
            return
        fs = self.f.fs("ppg")
        d, ts = self.f.serie("ppg", VENTANA_PPG + 4)
        if d.shape[1] < 3 * fs:
            return
        t = ts - ts[-1]
        m = t >= -VENTANA_PPG
        signo = 1 if self.f.sintetico else -1
        for i, c in enumerate(self.ppg_curvas):
            y = sosfiltfilt(self.an.sos_ppg, d[i] - d[i].mean()) * signo
            c.setData(t[m], (y[m] / (np.std(y[m]) + 1e-9)))
            if i == self.an.canal_pulso():
                self._ppg_y, self._ppg_t = y[m] / (np.std(y[m]) + 1e-9), ts[m]
        picos = getattr(self, "_picos_t", None)
        if picos is not None and len(picos):
            sel = picos[picos >= ts[m][0]]
            yy = np.interp(sel, self._ppg_t, self._ppg_y)
            self.ppg_picos.setData(sel - ts[-1], yy)

    def ciclo_analisis(self):
        self.actualizar_cabecera()
        r, eventos = self.an.paso()
        for ts, tipo, texto in eventos:
            self.registrar(tipo, texto, ts)
            self.ctl.evento(tipo, ts)
        if r.get("listo"):
            self.ctl.atencion, self.ctl.relajacion = r["atencion"], r["relajacion"]
        if not r.get("listo") or self.pausa:
            return
        self.cabeza.actualizar(r["sd"])
        alt = r["rel"] * 100
        self.barras.setOpts(height=alt)
        for i, t in enumerate(self.txt_bandas):
            t.setText(f"{alt[i]:.0f}%")
            t.setPos(i, alt[i] + 1)
        top = float(r["psd"].max()) * 3
        for t in self.txt_psd:
            t.setPos(t.pos().x(), math.log10(top))
        for c, ps in zip(self.psd_curvas, r["psd"]):
            c.setData(r["frec"], ps)
        h = np.array(self.an.hist_bandas) * 100
        if len(h) > 1:
            tx = (np.arange(len(h)) - len(h) + 1) / 4
            acum = np.hstack([np.zeros((len(h), 1)), np.cumsum(h, axis=1)])
            for i, c in enumerate(self.rio_curvas):
                c.setData(tx, acum[:, i])
        self.m_relaj.poner(r["relajacion"])
        self.m_aten.poner(r["atencion"])
        self.m_parp.poner(r["parpadeos_min"] / 40 * 100, f"{r['parpadeos_min']:.0f}")
        self.m_mand.poner((r["emg"] - 1) / 4 * 100, f"×{r['emg']:.1f}")
        if "cabeceo" in r:
            self.horizonte.poner(r["cabeceo"], r["lateral"])
            self.m_agit.poner(r["agitacion"])
        if "bpm" in r:
            self.corazon.bpm, self.corazon.estable = r["bpm"], r["pulso_estable"]
        if "hrv" in r:
            self.corazon.hrv = r["hrv"]
        if r.get("latido"):
            self.corazon.latir()
        if "ppg_picos_t" in r:
            self._picos_t = r["ppg_picos_t"]
        self.corazon.update()

    def actualizar_cabecera(self):
        if self.grab_:
            seg = int(time.time() - self.grab_.inicio)
            estado, col = f"● GRABANDO {seg // 60:02d}:{seg % 60:02d}", C["mala"]
        elif self.pausa:
            estado, col = "❚❚ EN PAUSA (se sigue recibiendo)", C["regular"]
        else:
            estado, col = ("● SEÑAL SINTÉTICA" if self.f.sintetico else "● MUSE 2 CONECTADA"), C["buena"]
        self.lbl_estado.setText(estado)
        self.lbl_estado.setStyleSheet(f"color:{col}; font-weight:700; border:1px solid {col}; border-radius:9px;"
                                      "padding:2px 10px;")
        seg = int(time.time() - self.t_inicio)
        self.lbl_reloj.setText(f"  sesión {seg // 60:02d}:{seg % 60:02d}")
        esperado = {"EEG": self.f.fs("eeg"), "MOV": self.f.fs("accel") if "accel" in self.f.tipos else 0,
                    "PPG": self.f.fs("ppg") if "ppg" in self.f.tipos else 0}
        for (pr, nom, col), l in self.lbl_tasas.items():
            if pr not in self.tasas:
                txt, c = f"{nom}: en el grupo DEFAULT" if self.f.sintetico else f"{nom}: —", C["suave"]
            else:
                tasa = sum(n for _, n in self.tasas[pr]) / 2
                ok = tasa >= 0.8 * esperado[nom] if esperado[nom] else tasa > 0
                c = C["buena"] if ok else (C["regular"] if tasa > 0 else C["mala"])
                txt = f"{nom} {tasa:.0f} Hz"
                if nom == "PPG" and not self.f.ppg_activo:
                    txt, c = "PPG apagado", C["suave"]
            l.setText(txt)
            l.setStyleSheet(f"color:{c}; background:{C['panel']}; border:1px solid {C['borde']};"
                            "border-radius:9px; padding:2px 9px; font-size:8pt;")

    def closeEvent(self, e):
        self.t_rapido.stop()
        self.t_analisis.stop()
        if self.grab_:
            self.alternar_grabacion()
        self.f.cerrar()
        super().closeEvent(e)


# ----------------------------------------------------------------------------------------------- guía
def _seccion(ancla, col, titulo, cuerpo):
    return (f"<a name='{ancla}'></a><h2 style='color:{col}; font-family:{FUENTE_TIT}; margin-top:22px;'>"
            f"{titulo}</h2>{cuerpo}")


def _tabla(filas, cab):
    th = "".join(f"<th align='left' style='padding:4px 12px; color:{C['suave']}'>{c}</th>" for c in cab)
    tr = "".join("<tr>" + "".join(f"<td style='padding:4px 12px; border-top:1px solid {C['borde']}'>{c}</td>"
                                  for c in f) + "</tr>" for f in filas)
    return f"<table cellspacing='0'>{'<tr>' + th + '</tr>'}{tr}</table>"


GUIA_HTML = f"""
<div style='color:{C['texto']}; font-family:{FUENTE_TXT}; font-size:10pt; line-height:150%;'>
<h1 style='font-family:{FUENTE_TIT}; color:{C['texto']}'>Qué mide la Muse 2 y qué ves en el monitor</h1>
<p>La diadema manda <b>tres grupos de datos</b> por Bluetooth, cada uno a su propio ritmo. BrainFlow los llama
<i>presets</i>. Todo lo demás (bandas, contacto, pulso, parpadeos…) lo <b>calcula este programa</b> a partir de esos
datos. En el monitor cada grupo tiene su color:</p>
{_tabla([
    (f"<b style='color:{C['eeg']}'>■ DEFAULT</b>", "256 Hz", "EEG: TP9, AF7, AF8, TP10 + AUX", "Cerebro (y músculos y ojos)"),
    (f"<b style='color:{C['mov']}'>■ AUXILIARY</b>", "52 Hz", "Acelerómetro X/Y/Z + giroscopio X/Y/Z", "Movimiento de la cabeza"),
    (f"<b style='color:{C['ppg']}'>■ ANCILLARY</b>", "64 Hz", "PPG: ambiente, infrarrojo, rojo", "Pulso cardíaco"),
    (f"<b style='color:{C['der']}'>■ Derivados</b>", "—", "Bandas, espectro, contacto, índices, eventos", "Calculado aquí"),
], ["Grupo", "Frecuencia", "Canales", "Para qué"])}
<p>En la cabecera, las píldoras <b>EEG / MOV / PPG</b> dicen cuántas muestras por segundo llegan de cada grupo:
verde = llega bien; amarillo = llegan menos de las esperadas; rojo = no llega nada.</p>

{_seccion("eeg", C["eeg"], "1 · EEG — grupo DEFAULT (256 Hz)", f'''
<p>El electroencefalograma mide diferencias de voltaje minúsculas (microvoltios, µV) en la piel, producidas por
millones de neuronas activándose a la vez. La Muse 2 tiene <b>4 electrodos secos</b> y uno de referencia:</p>
{_tabla([
    (f"<b style='color:{CANAL_COLOR['TP9']}'>TP9</b>", "Detrás de la oreja izquierda", "Temporal-parietal izq.", "El mejor para ver alfa (ojos cerrados). Sensible a la mandíbula."),
    (f"<b style='color:{CANAL_COLOR['AF7']}'>AF7</b>", "Frente, lado izquierdo", "Frontal izq.", "Capta muy bien parpadeos y movimientos de ojos."),
    (f"<b style='color:{CANAL_COLOR['AF8']}'>AF8</b>", "Frente, lado derecho", "Frontal der.", "Igual que AF7. AF7 vs AF8 = asimetría frontal."),
    (f"<b style='color:{CANAL_COLOR['TP10']}'>TP10</b>", "Detrás de la oreja derecha", "Temporal-parietal der.", "Como TP9, lado derecho."),
    ("<b>FPz</b>", "Centro de la frente", "Referencia", "No tiene señal propia: los demás se miden respecto a él."),
    (f"<b style='color:{CANAL_COLOR['AUX']}'>AUX</b>", "Conector micro-USB", "Opcional", "5.º electrodo externo. Sin él, solo ruido: ignóralo."),
], ["Canal", "Dónde", "Zona", "Qué capta bien"])}
<p><b>Qué probar:</b> parpadea (picos grandes en AF7/AF8), mira a izquierda y derecha (ondas lentas opuestas en
AF7/AF8), aprieta los dientes (ruido rápido en todos, sobre todo TP9/TP10), cierra los ojos 20 s (ondas de ~10 Hz en
TP9/TP10). Casi todo lo «grande» que ves en el EEG son <b>artefactos</b> de ojos y músculos: la actividad cerebral real
es pequeña (10–30 µV).</p>
<p><b>Filtro</b> (solo cambia lo que se dibuja; bandas, contacto y detecciones usan siempre el paso banda):</p>
<ul><li><b>Ninguno</b>: señal tal cual, solo centrada en 0.</li>
<li><b>Media móvil</b>: cada punto es el promedio de las N muestras de su ventana. Suaviza y quita lo rápido: con
N muestras deja pasar hasta ≈ 0,44·256/N Hz (N = 8 → ≈ 14 Hz; N = 26 → ≈ 4 Hz, solo ondas lentas y parpadeos).</li>
<li><b>Mediana móvil</b>: cada punto es la mediana de su ventana. Quita picos sueltos (chasquidos, saltos) sin
redondear tanto los cambios bruscos.</li>
<li><b>Paso banda 1–40 Hz + quitar 50 Hz</b>: el filtro estándar del EEG (por defecto).</li>
<li><b>Paso banda + media móvil</b>: los dos seguidos.</li></ul>
<p>La ventana N se elige con el deslizador (2–64 muestras = 8–250 ms); al lado se ve su duración y la frecuencia
aproximada de corte.</p>''')}

{_seccion("contacto", C["der"], "2 · Contacto de los electrodos", '''
<p>Como la Muse usa electrodos secos, el contacto con la piel es lo que más afecta a la calidad. El monitor mide la
<b>desviación típica (SD)</b> de cada canal filtrado en los últimos 2 s:</p>
<ul><li><b style="color:#34D399">verde</b> &lt; 50 µV: buen contacto.</li>
<li><b style="color:#FBBF24">amarillo</b> 50–100 µV: mejorable (o te estás moviendo/parpadeando).</li>
<li><b style="color:#F87171">rojo</b> &gt; 100 µV: mal contacto; ajusta la diadema, aparta el pelo, humedece el sensor.</li>
<li><b style="color:#8A94A8">gris</b> &lt; 1 µV: señal plana, el electrodo no mide.</li></ul>
<p>Es lo mismo que la «herradura» de la app de Muse, calculado de forma sencilla.</p>''')}

{_seccion("bandas", C["der"], "3 · Bandas de frecuencia", _tabla([
    (f"<b style='color:{b[3]}'>{b[1]} {b[0]}</b>", f"{b[2][0]}–{b[2][1]} Hz", d) for b, d in zip(BANDAS, [
        "Sueño profundo. Despierto, casi siempre son movimientos de ojos o de la diadema.",
        "Somnolencia, memoria, meditación profunda.",
        "Relajación con los ojos cerrados. La prueba clásica de que el EEG es real.",
        "Actividad mental, concentración, alerta, ansiedad.",
        "En la Muse, sobre todo actividad muscular (mandíbula, frente), no cerebral."])
], ["Banda", "Rango", "Se asocia con"]) + '''
<p>Las barras muestran la <b>potencia relativa</b>: qué porcentaje de la energía total (1–40 Hz) cae en cada banda,
media de los 4 canales en los últimos 4 s. Las cinco suman 100 %.</p>''')}

{_seccion("espectro", C["der"], "4 · Espectro de potencia", '''
<p>Descompone la señal en frecuencias (método de Welch) y dibuja cuánta energía hay en cada una, una línea por
canal. El eje vertical es logarítmico porque las frecuencias bajas tienen mucha más energía. Lo que interesa son las
<b>jorobas</b>: con ojos cerrados aparece un pico hacia 10 Hz (zona verde α). Un pico estrecho en 50 Hz sería la red
eléctrica (aquí está filtrada).</p>''')}

{_seccion("rio", C["der"], "5 · Río de bandas", '''
<p>Las bandas relativas de los últimos 2 minutos, apiladas. Sirve para ver cómo cambia tu estado: cierra los ojos y
la franja verde se ensancha; habla o mueve la cara y crecen la roja (γ) y la azul (δ).</p>''')}

{_seccion("mov", C["mov"], "6 · Movimiento — grupo AUXILIARY (52 Hz)", f'''
<p><b>Acelerómetro</b> (en <i>g</i>, 1 g = gravedad terrestre): con la cabeza quieta mide sobre todo la gravedad, así
que dice hacia dónde está inclinada la cabeza. <b>Giroscopio</b> (en grados por segundo): mide lo rápido que gira la
cabeza en cada eje; en reposo está cerca de 0.</p>
<p>El <b>horizonte</b> combina el acelerómetro en dos ángulos: <i>cabeceo</i> (adelante/atrás) e <i>inclinación
lateral</i> (oreja al hombro). Pulsa <b>C</b> con la cabeza recta para que esa postura sea 0°.</p>
<p><b>Gestos:</b> asentir o negar rápido con la cabeza se detecta en el giroscopio (eje {"XYZ"[EJE_ASENTIR]} para
asentir y {"XYZ"[EJE_NEGAR]} para negar; el eje de negar va con el signo cambiado, <code>SIGNO_NEGAR</code>). Si se
detectan al revés, cambia <code>EJE_ASENTIR</code>, <code>EJE_NEGAR</code> o <code>SIGNO_NEGAR</code> al principio
de <code>monitor.py</code>. El movimiento también ayuda a descartar trozos de EEG
con artefactos.</p>''')}

{_seccion("ppg", C["ppg"], "7 · Pulso — grupo ANCILLARY (64 Hz)", '''
<p>El <b>PPG</b> (fotopletismografía) es un sensor óptico en la frente: emite luz y mide cuánta vuelve. Con cada
latido llega más sangre a la piel, que absorbe más luz, y la señal oscila al ritmo del corazón. Tres canales:
<b>ambiente</b> (luz de fuera, sirve de control), <b>infrarrojo</b> y <b>rojo</b>. El monitor usa el infrarrojo, lo
filtra entre 0,7 y 3,5 Hz (42–210 lpm), busca los picos y calcula:</p>
<ul><li><b>Pulsaciones/min</b>: a partir de la mediana del tiempo entre latidos (últimos 10 s).</li>
<li><b>HRV (RMSSD)</b>: variabilidad entre latidos consecutivos (últimos 30 s). Más alta suele indicar más relajación.
Con este sensor es solo orientativa.</li></ul>
<p>Hay que activarlo al conectar (el monitor lo hace con el comando <code>p50</code>, que también enciende el canal
AUX). Para desactivarlo: <code>--sin-ppg</code>. Moverse o hablar estropea la señal.</p>''')}

{_seccion("der", C["der"], "8 · Estados derivados (orientativos)", '''
<ul><li><b>Relajación</b>: potencia alfa relativa.</li>
<li><b>Atención</b>: índice β/(α+θ), muy usado en estudios de implicación.</li></ul>
<p>Ninguno es una medida absoluta: cada persona tiene niveles distintos. Por eso se muestran <b>comparados con tus
propios últimos 2 minutos</b> (0 = tu valor más bajo, 100 = el más alto). Sirven para ver cambios, no para
diagnosticar, y no son los índices de la app oficial de Muse.</p>
<ul><li><b>Parpadeos/min</b>: picos de más de ''' + str(UMBRAL_PARPADEO) + ''' µV en AF7+AF8 (filtrado 0,5–8 Hz).</li>
<li><b>Mandíbula</b>: energía muscular de 55–100 Hz comparada con tu nivel normal (×1 = normal). Por encima de ×4 se
registra «mandíbula apretada».</li>
<li><b>Movimiento</b>: cuánto varía la aceleración en los últimos 2 s. Si está alto, desconfía del EEG.</li></ul>''')}

{_seccion("eventos", C["der"], "9 · Eventos, marcadores y grabación", '''
<p><b>Marcador (M)</b>: apunta un número en la señal en ese instante (columna <code>marker</code> del EEG). Sirve
para marcar «empiezo a cerrar los ojos» o «el robot habla». Se ve como línea naranja en el EEG.</p>
<p><b>Grabar (R)</b>: guarda en <code>grabaciones/&lt;fecha&gt;/</code> un CSV por grupo
(<code>eeg.csv</code>, <code>movimiento.csv</code>, <code>pulso.csv</code>) con todas las columnas, más
<code>eventos.csv</code> con lo detectado. Todos comparten la columna <code>timestamp</code> (segundos Unix) para
alinearlos.</p>''')}

{_seccion("juegos", C["mov"], "10 · Juegos", '''
<p>La pestaña <b>Juegos</b> usa las mismas señales del monitor:</p>
<ul><li><b>✈ Vuelo</b>: cabeza adelante/atrás = bajar/subir (acelerómetro), cabeza hacia un hombro = girar. La
velocidad sale del índice de <b>atención</b> (EEG) y un <b>parpadeo</b> da turbo. Hay que atravesar los aros.</li>
<li><b>🎯 Puntería</b>: el puntero se mueve con la <b>velocidad de giro</b> de la cabeza (giroscopio), como un
ratón; se dispara <b>parpadeando</b> o apretando la mandíbula. Como el parpadeo se detecta con unos 0,3 s de retraso,
el disparo va al punto donde estaba el puntero en el momento del parpadeo.</li></ul>
<p>Pulsa <b>C</b> (calibrar) con la cabeza recta antes de jugar. Si algún eje va al revés, usa las casillas
«Invertir». En modo <b>Teclado</b> se juega con las flechas y Espacio, para probar sin diadema.</p>''')}

<h2 style='color:{C['texto']}; font-family:{FUENTE_TIT}; margin-top:22px;'>Atajos y lo que no hay</h2>
<p><b>M</b> marcador · <b>R</b> grabar/parar · <b>C</b> calibrar cabeza · <b>Espacio</b> pausa (se sigue
grabando; en Juegos: turbo o disparo) · <b>G</b> cambiar entre monitor y guía · <b>Enter</b> reiniciar partida.</p>
<p><b>No disponible con BrainFlow:</b> el nivel de batería y las puntuaciones propias de la app Muse («calma»,
«activo») o de Mind Monitor. Lo equivalente lo calcula este programa a partir de las señales.</p>
<h2 style='color:{C['texto']}; font-family:{FUENTE_TIT}; margin-top:22px;'>Aviso</h2>
<p>Proyecto <b>independiente</b>, no afiliado ni respaldado por InteraXon Inc. Muse y Muse 2 son marcas de
InteraXon Inc.; aquí solo se indica que el programa es compatible con esa diadema.</p>
<p>Es un proyecto <b>experimental, de entretenimiento y de biofeedback</b>. La Muse 2 es un dispositivo de consumo,
no médico, y este programa tampoco lo es: <b>no sirve para diagnosticar, tratar ni prevenir</b> ninguna enfermedad
ni trastorno (TDAH, ansiedad, etc.). Los índices que muestra son orientativos.</p>
</div>
"""


# ----------------------------------------------------------------------------------------------- inicio
def estilo_app(app):
    """Tema oscuro común (monitor y pruebas)."""
    app.setStyle("Fusion")
    pal = app.palette()
    for rol, c in ((QtGui.QPalette.ColorRole.Window, C["fondo"]), (QtGui.QPalette.ColorRole.Base, C["panel"]),
                   (QtGui.QPalette.ColorRole.Text, C["texto"]), (QtGui.QPalette.ColorRole.WindowText, C["texto"]),
                   (QtGui.QPalette.ColorRole.Button, C["panel"]), (QtGui.QPalette.ColorRole.ButtonText, C["texto"]),
                   (QtGui.QPalette.ColorRole.ToolTipBase, C["panel"]), (QtGui.QPalette.ColorRole.ToolTipText, C["texto"]),
                   (QtGui.QPalette.ColorRole.Highlight, C["eeg"])):
        pal.setColor(rol, color(c))
    app.setPalette(pal)
    app.setFont(fuente(FUENTE_TXT, 9))
    app.setStyleSheet(f"""
        QFrame#panel {{ background:{C['panel']}; border:1px solid {C['borde']}; border-radius:10px; }}
        QTabWidget::pane {{ border:none; }}
        QTabBar::tab {{ background:transparent; color:{C['suave']}; padding:6px 14px; font-weight:600;
                        border-bottom:2px solid transparent; }}
        QTabBar::tab:selected {{ color:{C['texto']}; border-bottom:2px solid {C['eeg']}; }}
        QComboBox, QCheckBox, QLabel {{ color:{C['texto']}; }}
        QComboBox {{ background:{C['fondo']}; border:1px solid {C['borde']}; border-radius:5px; padding:2px 6px; }}
        QToolTip {{ color:{C['texto']}; background:{C['panel']}; border:1px solid {C['borde']}; }}
    """)
    pg.setConfigOptions(antialias=True, foreground=C["suave"])


def main():
    ap = argparse.ArgumentParser(description="Monitor visual de la Muse 2")
    ap.add_argument("--sintetico", action="store_true", help="señal simulada, sin diadema")
    ap.add_argument("--nombre", default="", help="nombre BLE, p. ej. Muse-1A2B")
    ap.add_argument("--timeout", type=int, default=15, help="segundos buscando la diadema")
    ap.add_argument("--sin-ppg", action="store_true", help="no activar el sensor de pulso")
    ap.add_argument("--captura", help=argparse.SUPPRESS)  # guarda una captura y sale (pruebas)
    ap.add_argument("--captura-tras", type=float, default=12, help=argparse.SUPPRESS)
    args = ap.parse_args()

    app = QtWidgets.QApplication(sys.argv)
    estilo_app(app)

    print("Conectando" + (" con la señal sintética..." if args.sintetico else
                          " con la Muse 2 (encendida, luces parpadeando, app del móvil cerrada)..."))
    try:
        fuente_datos = Fuente(args)
    except BrainFlowError as e:
        print(f"\nNo se pudo conectar: {e}\n- ¿Está encendida y con las luces parpadeando?\n"
              "- ¿Está cerrada la app Muse del móvil?\n- Prueba con --timeout 30 o --nombre Muse-XXXX")
        sys.exit(1)

    ventana = Monitor(fuente_datos)
    ventana.show()
    signal.signal(signal.SIGINT, lambda *_: ventana.close())
    latido = QtCore.QTimer(interval=200, timeout=lambda: None)  # deja a Python atender Ctrl+C
    latido.start()
    if args.captura:
        def capturar():
            ventana.grab().save(args.captura)
            ventana.pestanas.setCurrentWidget(ventana.guia)
            ventana.guia.scrollToAnchor("eeg")
            QtCore.QTimer.singleShot(500, lambda: (ventana.grab().save(args.captura.replace(".png", "_guia.png")),
                                                   ventana.close()))
        QtCore.QTimer.singleShot(int(args.captura_tras * 1000), capturar)
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
