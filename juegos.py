"""Juegos controlados con la Muse 2 (pestaña «Juegos» del monitor).

- Vuelo: avión en 3D sencillo. Cabeza adelante/atrás = bajar/subir, cabeza al hombro = girar,
  la velocidad sale del índice de atención del EEG y un parpadeo da turbo. Atraviesa los aros.
- Puntería: el puntero se mueve con el giro de la cabeza (giroscopio) y se dispara parpadeando
  (o apretando la mandíbula). Rondas de 60 s.

Sin diadema se puede jugar con el teclado: flechas + Espacio.
"""
import collections
import math
import random
import time

from PySide6 import QtCore, QtGui, QtWidgets

C = {
    "fondo": "#0E131D", "panel": "#161D2B", "borde": "#25304A", "texto": "#E6EAF2", "suave": "#8A94A8",
    "eeg": "#4C9BE8", "mov": "#E07A1F", "der": "#3DBE7A", "mala": "#F87171", "oro": "#FBBF24", "cian": "#22D3EE",
}
TIT, TXT = "Montserrat", "Inter"


def col(h, a=255):
    q = QtGui.QColor(h)
    q.setAlpha(a)
    return q


def fnt(fam, tam, neg=False):
    f = QtGui.QFont(fam, tam)
    f.setBold(neg)
    return f


def zona_muerta(v, muerta, total):
    """Pasa un valor (grados o °/s) a -1..1 con zona muerta central."""
    if abs(v) < muerta:
        return 0.0
    return max(-1.0, min(1.0, (abs(v) - muerta) / (total - muerta))) * (1 if v > 0 else -1)


class Controles:
    """Lo que el monitor sabe de la persona, actualizado continuamente. Los juegos solo leen de aquí."""

    def __init__(self):
        self.cabeceo = 0.0      # grados (calibrado)
        self.lateral = 0.0      # grados (calibrado)
        self.giro_si = 0.0      # °/s, eje de asentir
        self.giro_no = 0.0      # °/s, eje de negar (ya con el signo corregido)
        self.atencion = 50.0    # 0-100 respecto a tus últimos 2 min
        self.relajacion = 50.0
        self.hay_mov = False
        self.n_calibracion = 0  # cambia cada vez que se pulsa «Calibrar cabeza»
        self.oyentes = []

    def evento(self, tipo, ts):
        for f in self.oyentes:
            f(tipo, ts)


class Opciones:
    def __init__(self, teclado):
        self.teclado = teclado
        self.inv_v = False      # invertir arriba/abajo
        self.inv_h = False      # invertir izquierda/derecha
        self.sens = 1.0         # sensibilidad
        self.disparo = "parpadeo"


# ---------------------------------------------------------------------------------------------- base
class Juego(QtWidgets.QWidget):
    titulo = ""

    def __init__(self, ctl, op):
        super().__init__()
        self.ctl, self.op = ctl, op
        self.teclas = set()
        self.setFocusPolicy(QtCore.Qt.FocusPolicy.StrongFocus)
        self.setMinimumSize(640, 420)
        self.timer = QtCore.QTimer(self, interval=16, timeout=self._tic)
        self.t_ant = time.time()
        self.reiniciar()

    def showEvent(self, e):
        self.t_ant = time.time()
        self.timer.start()
        self.setFocus()
        super().showEvent(e)

    def hideEvent(self, e):
        self.timer.stop()
        super().hideEvent(e)

    def keyPressEvent(self, e):
        if not e.isAutoRepeat():
            self.teclas.add(e.key())
            if e.key() in (QtCore.Qt.Key.Key_Return, QtCore.Qt.Key.Key_Enter):
                self.reiniciar()

    def keyReleaseEvent(self, e):
        if not e.isAutoRepeat():
            self.teclas.discard(e.key())

    def flechas(self):
        K = QtCore.Qt.Key
        h = (K.Key_Right in self.teclas) - (K.Key_Left in self.teclas)
        v = (K.Key_Up in self.teclas) - (K.Key_Down in self.teclas)
        return float(h), float(v)

    def _tic(self):
        ahora = time.time()
        dt = min(0.05, ahora - self.t_ant)
        self.t_ant = ahora
        self.actualizar(dt)
        self.update()

    # a implementar
    def reiniciar(self): ...
    def actualizar(self, dt): ...
    def accion(self): ...          # Espacio
    def evento(self, tipo, ts): ...  # parpadeo, mandíbula, gestos

    def hud_texto(self, p, x, y, txt, tam=11, c=C["texto"], neg=True, alin=QtCore.Qt.AlignmentFlag.AlignLeft):
        p.setFont(fnt(TIT, tam, neg))
        p.setPen(col("#000000", 120))
        r = QtCore.QRectF(x, y, 420, tam * 2.4)
        if alin & QtCore.Qt.AlignmentFlag.AlignRight:
            r.moveRight(x)
        if alin & QtCore.Qt.AlignmentFlag.AlignHCenter:
            r.moveCenter(QtCore.QPointF(x, y + tam * 1.2))
        p.drawText(r.translated(1.5, 1.5), alin, txt)
        p.setPen(col(c))
        p.drawText(r, alin, txt)


# ---------------------------------------------------------------------------------------------- vuelo
class Vuelo(Juego):
    titulo = "Vuelo"
    RADIO = 6.0

    def reiniciar(self):
        self.px, self.py = 0.0, 18.0
        self.alabeo = self.cabeceo = 0.0  # -1..1 suavizados
        self.recorrido = 0.0
        self.vel = 30.0
        self.turbo = 0.0
        self.puntos = self.fallos = self.racha = self.mejor_racha = 0
        self.aros = []
        self.siguiente_z = 60.0
        self.destello = 0.0
        self.aviso = ""
        self.nubes = [(random.uniform(-1, 1), random.uniform(0.05, 0.4), random.uniform(0.5, 1.4))
                      for _ in range(7)]

    def accion(self):
        self.turbo = 2.0

    def evento(self, tipo, ts):
        if tipo == "parpadeo":
            self.turbo = 2.0

    def entradas(self):
        if self.op.teclado:
            h, v = self.flechas()
            return h, v
        h = zona_muerta(self.ctl.lateral, 4, 25 / self.op.sens)
        v = zona_muerta(self.ctl.cabeceo, 4, 20 / self.op.sens)
        return h, v

    def actualizar(self, dt):
        h, v = self.entradas()
        if self.op.inv_h:
            h = -h
        if self.op.inv_v:
            v = -v
        k = min(1.0, dt * 4)
        self.alabeo += (h - self.alabeo) * k
        self.cabeceo += (v - self.cabeceo) * k
        # velocidad: con la diadema depende de la atención
        objetivo = 30.0 if self.op.teclado else 18 + 0.42 * self.ctl.atencion
        if self.turbo > 0:
            objetivo *= 1.8
            self.turbo -= dt
        self.vel += (objetivo - self.vel) * min(1.0, dt * 2)
        self.px = max(-55.0, min(55.0, self.px + self.alabeo * 22 * dt))
        self.py = max(2.0, min(45.0, self.py + self.cabeceo * 16 * dt))
        self.aviso = "¡SUELO!" if self.py <= 2.5 else ("TECHO" if self.py >= 44.5 else "")
        avance = self.vel * dt
        self.recorrido += avance
        for a in self.aros:
            a[2] -= avance
        self.siguiente_z -= avance
        while self.siguiente_z < 160:
            ult = self.aros[-1] if self.aros else [self.px, self.py, 0]
            x = max(-40, min(40, ult[0] + random.uniform(-14, 14)))
            y = max(6, min(38, ult[1] + random.uniform(-9, 9)))
            self.aros.append([x, y, self.siguiente_z])
            self.siguiente_z += 45
        while self.aros and self.aros[0][2] <= 0:
            x, y, _ = self.aros.pop(0)
            if math.hypot(x - self.px, y - self.py) < self.RADIO:
                self.puntos += 1
                self.racha += 1
                self.mejor_racha = max(self.mejor_racha, self.racha)
                self.destello = 1.0
            else:
                self.fallos += 1
                self.racha = 0
        self.destello = max(0.0, self.destello - dt * 2)

    def paintEvent(self, _):
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
        w, h = self.width(), self.height()
        cx, cy = w / 2, h * 0.42
        f = h * 0.9
        cam_y = self.py + 2.0
        hor = cy - self.cabeceo * h * 0.12  # el horizonte sube al bajar el morro

        p.save()
        p.translate(cx, hor)
        p.rotate(-self.alabeo * 28)
        D = max(w, h) * 1.6
        cielo = QtGui.QLinearGradient(0, -h, 0, 0)
        cielo.setColorAt(0, col("#0B2A52"))
        cielo.setColorAt(1, col("#6FA8DC"))
        p.fillRect(QtCore.QRectF(-D, -D, 2 * D, D), cielo)
        suelo = QtGui.QLinearGradient(0, 0, 0, h)
        suelo.setColorAt(0, col("#4E7A3A"))
        suelo.setColorAt(1, col("#1F3A17"))
        p.fillRect(QtCore.QRectF(-D, 0, 2 * D, D), suelo)
        # nubes (paralaje lento)
        p.setPen(QtCore.Qt.PenStyle.NoPen)
        for nx, ny, ns in self.nubes:
            x = ((nx * w - self.px * 3 - self.recorrido * 0.15 * ns) % (2.4 * w)) - 1.2 * w
            p.setBrush(col("#FFFFFF", 70))
            for dx, dy, r in ((0, 0, 40), (35, 8, 30), (-35, 10, 28)):
                p.drawEllipse(QtCore.QPointF(x + dx * ns, -ny * h + dy * ns), r * ns * 1.4, r * ns * 0.8)
        # rejilla del suelo
        p.setPen(QtGui.QPen(col("#B6E39A", 60), 1))
        paso = 12.0
        z0 = paso - (self.recorrido % paso)
        for i in range(30):
            z = z0 + i * paso + 6
            y = cam_y * f / z
            if y < h * 1.2:
                p.drawLine(QtCore.QPointF(-D, y), QtCore.QPointF(D, y))
        for i in range(-12, 13):
            x = i * 15 - (self.px % 15)
            a = QtCore.QPointF(x * f / 6, cam_y * f / 6)
            b = QtCore.QPointF(x * f / 400, cam_y * f / 400)
            p.drawLine(a, b)
        p.setPen(QtGui.QPen(col("#FFFFFF", 160), 1.5))
        p.drawLine(QtCore.QPointF(-D, 0), QtCore.QPointF(D, 0))
        # aros (del más lejano al más cercano)
        for i, (x, y, z) in sorted(enumerate(self.aros), key=lambda a: -a[1][2]):
            zc = z + 8
            if zc < 2:
                continue
            sx = (x - self.px) * f / zc
            sy = -(y - cam_y) * f / zc
            r = self.RADIO * f / zc
            proximo = i == 0
            alfa = int(max(40, min(255, 255 * (1 - z / 170))))
            p.setBrush(QtCore.Qt.BrushStyle.NoBrush)
            p.setPen(QtGui.QPen(col("#000000", alfa // 3), max(2, r * 0.22)))
            p.drawEllipse(QtCore.QPointF(sx + r * 0.05, sy + r * 0.08), r, r)
            p.setPen(QtGui.QPen(col(C["oro"] if proximo else "#F5D27A", alfa), max(2, r * 0.18)))
            p.drawEllipse(QtCore.QPointF(sx, sy), r, r)
            if proximo:
                p.setPen(QtGui.QPen(col("#FFFFFF", alfa), max(1, r * 0.04)))
                p.drawEllipse(QtCore.QPointF(sx, sy), r * 0.82, r * 0.82)
        p.restore()

        # avión (vista desde detrás)
        p.save()
        p.translate(cx, h * 0.72)
        p.rotate(self.alabeo * 12)
        e = min(w, h) / 9
        p.setPen(QtGui.QPen(col("#0E131D"), 2))
        p.setBrush(col("#E6EAF2"))
        p.drawPolygon(QtGui.QPolygonF([QtCore.QPointF(-2.4 * e, 0.15 * e), QtCore.QPointF(2.4 * e, 0.15 * e),
                                       QtCore.QPointF(2.2 * e, 0.45 * e), QtCore.QPointF(-2.2 * e, 0.45 * e)]))
        p.setBrush(col(C["mov"]))
        p.drawPolygon(QtGui.QPolygonF([QtCore.QPointF(-0.9 * e, -0.15 * e), QtCore.QPointF(0.9 * e, -0.15 * e),
                                       QtCore.QPointF(0.8 * e, 0.05 * e), QtCore.QPointF(-0.8 * e, 0.05 * e)]))
        p.drawPolygon(QtGui.QPolygonF([QtCore.QPointF(-0.1 * e, -0.1 * e), QtCore.QPointF(0, -0.95 * e),
                                       QtCore.QPointF(0.1 * e, -0.1 * e)]))
        p.setBrush(col("#CBD5E1"))
        p.drawEllipse(QtCore.QPointF(0, 0.3 * e), 0.42 * e, 0.42 * e)
        p.setBrush(col("#1F4E79"))
        p.drawEllipse(QtCore.QPointF(0, 0.3 * e), 0.2 * e, 0.2 * e)
        if self.turbo > 0:
            p.setPen(QtCore.Qt.PenStyle.NoPen)
            for k in range(3):
                p.setBrush(col(C["oro"] if k % 2 else C["mala"], 160 - k * 40))
                p.drawEllipse(QtCore.QPointF(0, 0.3 * e + (0.5 + k * 0.35) * e * random.uniform(0.8, 1.2)),
                              0.18 * e, 0.3 * e)
        p.restore()

        # indicador hacia el próximo aro si está fuera de la vista
        if self.aros:
            x, y, z = self.aros[0]
            dx, dy = x - self.px, y - self.py
            if math.hypot(dx, dy) > self.RADIO * 2.2 and z < 120:
                ang = math.atan2(-dy, dx)
                rr = min(w, h) * 0.32
                q = QtCore.QPointF(cx + math.cos(ang) * rr, h * 0.5 + math.sin(ang) * rr)
                p.save()
                p.translate(q)
                p.rotate(math.degrees(ang))
                p.setPen(QtCore.Qt.PenStyle.NoPen)
                p.setBrush(col(C["oro"], 200))
                p.drawPolygon(QtGui.QPolygonF([QtCore.QPointF(14, 0), QtCore.QPointF(-8, -9),
                                               QtCore.QPointF(-8, 9)]))
                p.restore()

        if self.destello > 0:
            p.fillRect(self.rect(), col(C["der"], int(90 * self.destello)))
        # HUD
        self.hud_texto(p, 18, 12, f"AROS  {self.puntos}", 16)
        self.hud_texto(p, 18, 44, f"fallados {self.fallos}   ·   racha {self.racha}  (mejor {self.mejor_racha})",
                       9, C["texto"], False)
        self.hud_texto(p, 18, 64, f"altitud {self.py:.0f} m", 9, C["texto"], False)
        # barra de velocidad / atención
        bx, by, bw, bh = w - 250, 16, 230, 14
        p.setPen(QtCore.Qt.PenStyle.NoPen)
        p.setBrush(col("#000000", 110))
        p.drawRoundedRect(QtCore.QRectF(bx - 10, by - 6, bw + 20, 74), 8, 8)
        frac = max(0.0, min(1.0, (self.vel - 15) / 75))
        p.setBrush(col(C["borde"]))
        p.drawRoundedRect(QtCore.QRectF(bx, by + 20, bw, bh), 6, 6)
        p.setBrush(col(C["oro"] if self.turbo > 0 else C["der"]))
        p.drawRoundedRect(QtCore.QRectF(bx, by + 20, bw * frac, bh), 6, 6)
        p.setPen(col(C["texto"]))
        p.setFont(fnt(TIT, 9, True))
        p.drawText(QtCore.QRectF(bx, by, bw, 18), QtCore.Qt.AlignmentFlag.AlignLeft,
                   f"VELOCIDAD {self.vel:.0f}" + ("   TURBO!" if self.turbo > 0 else ""))
        p.setFont(fnt(TXT, 8))
        p.setPen(col(C["suave"]))
        origen = "teclado" if self.op.teclado else f"atención {self.ctl.atencion:.0f}/100 · parpadeo = turbo"
        p.drawText(QtCore.QRectF(bx, by + 38, bw, 16), QtCore.Qt.AlignmentFlag.AlignLeft, origen)
        if self.aviso:
            self.hud_texto(p, cx, h * 0.18, self.aviso, 22, C["mala"], True, QtCore.Qt.AlignmentFlag.AlignHCenter)
        if not self.op.teclado and not self.ctl.hay_mov:
            self.hud_texto(p, cx, h * 0.08, "Sin datos de movimiento: usa el modo Teclado", 11, C["mala"], True,
                           QtCore.Qt.AlignmentFlag.AlignHCenter)


# ---------------------------------------------------------------------------------------------- puntería
class Punteria(Juego):
    titulo = "Puntería"
    DURACION = 60.0

    def reiniciar(self):
        self.x, self.y = 0.5, 0.5
        self.dianas = []
        self.particulas = []
        self.disparos = []  # (x, y, t, acierto)
        self.puntos = self.tiros = self.aciertos = self.escapadas = 0
        self.t_restante = self.DURACION
        self.t_nueva = 0.5
        self.hist = collections.deque(maxlen=120)  # (time, x, y) para compensar el retraso del parpadeo
        self.calib = self.ctl.n_calibracion
        self.fin = False

    def accion(self):
        if self.fin:
            self.reiniciar()
        else:
            self.disparar(self.x, self.y)

    def evento(self, tipo, ts):
        if self.op.teclado or self.fin:
            return
        if (tipo == "parpadeo" and self.op.disparo == "parpadeo") or \
                (tipo == "mandibula" and self.op.disparo == "mandibula"):
            # dispara donde estaba el puntero cuando ocurrió el parpadeo (se detecta con ~0,3 s de retraso)
            x, y = self.x, self.y
            for t, hx, hy in reversed(self.hist):
                if t <= ts:
                    x, y = hx, hy
                    break
            self.disparar(x, y)

    def disparar(self, x, y):
        w, h = max(1, self.width()), max(1, self.height())
        self.tiros += 1
        acierto = False
        for d in list(self.dianas):
            if math.hypot((d["x"] - x) * w, (d["y"] - y) * h) < d["r"] * self.radio_ref() * d["escala"]:
                self.dianas.remove(d)
                self.aciertos += 1
                self.puntos += int(100 * (1.5 - d["r"]))
                acierto = True
                for _ in range(26):
                    a = random.uniform(0, 2 * math.pi)
                    v = random.uniform(0.1, 0.45)
                    self.particulas.append([d["x"], d["y"], math.cos(a) * v, math.sin(a) * v, 0.8,
                                            random.choice([C["oro"], C["mala"], "#FFFFFF"])])
                break
        self.disparos.append((x, y, time.time(), acierto))

    def radio_ref(self):
        return min(self.width(), self.height()) * 0.085

    def actualizar(self, dt):
        if self.ctl.n_calibracion != self.calib:  # «Calibrar cabeza» recentra el puntero
            self.calib = self.ctl.n_calibracion
            self.x, self.y = 0.5, 0.5
        if self.fin:
            return
        if self.op.teclado:
            h, v = self.flechas()
            vx, vy = h * 0.6, -v * 0.6
        else:
            ganancia = self.op.sens / 55.0  # 55° de giro = ancho de la pantalla
            vx = zona_muerta(self.ctl.giro_no, 4, 400) * 400 * ganancia
            vy = -zona_muerta(self.ctl.giro_si, 4, 400) * 400 * ganancia
        if self.op.inv_h:
            vx = -vx
        if self.op.inv_v:
            vy = -vy
        self.x = max(0.0, min(1.0, self.x + vx * dt))
        self.y = max(0.0, min(1.0, self.y + vy * dt))
        self.hist.append((time.time(), self.x, self.y))
        # dianas
        self.t_nueva -= dt
        if self.t_nueva <= 0 and len(self.dianas) < 4:
            self.dianas.append({"x": random.uniform(0.1, 0.9), "y": random.uniform(0.15, 0.85),
                                "r": random.uniform(0.6, 1.2), "vida": 4.5, "escala": 0.0})
            self.t_nueva = random.uniform(0.8, 1.6)
        for d in list(self.dianas):
            d["vida"] -= dt
            d["escala"] = min(1.0, d["escala"] + dt * 4) if d["vida"] > 1 else max(0.0, d["vida"])
            if d["vida"] <= 0:
                self.dianas.remove(d)
                self.escapadas += 1
        for q in list(self.particulas):
            q[0] += q[2] * dt
            q[1] += q[3] * dt
            q[3] += 0.4 * dt
            q[4] -= dt
            if q[4] <= 0:
                self.particulas.remove(q)
        self.t_restante -= dt
        if self.t_restante <= 0:
            self.t_restante = 0
            self.fin = True

    def paintEvent(self, _):
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
        w, h = self.width(), self.height()
        fondo = QtGui.QRadialGradient(QtCore.QPointF(w / 2, h / 2), max(w, h) * 0.7)
        fondo.setColorAt(0, col("#1A2438"))
        fondo.setColorAt(1, col("#0A0E16"))
        p.fillRect(self.rect(), fondo)
        p.setPen(QtGui.QPen(col("#FFFFFF", 12), 1))
        for i in range(1, 12):
            p.drawLine(QtCore.QPointF(w * i / 12, 0), QtCore.QPointF(w * i / 12, h))
            p.drawLine(QtCore.QPointF(0, h * i / 12), QtCore.QPointF(w, h * i / 12))
        R = self.radio_ref()
        for d in self.dianas:
            r = d["r"] * R * d["escala"]
            c = QtCore.QPointF(d["x"] * w, d["y"] * h)
            p.setPen(QtCore.Qt.PenStyle.NoPen)
            for k, cc in enumerate((C["mala"], "#FFFFFF", C["mala"], "#FFFFFF", C["mala"])):
                p.setBrush(col(cc))
                p.drawEllipse(c, r * (1 - k * 0.2), r * (1 - k * 0.2))
            if d["vida"] < 1.5:  # parpadea antes de escapar
                p.setPen(QtGui.QPen(col(C["oro"], 200), 2))
                p.setBrush(QtCore.Qt.BrushStyle.NoBrush)
                p.drawEllipse(c, r * 1.15, r * 1.15)
        for x, y, vx, vy, vida, cc in self.particulas:
            p.setPen(QtCore.Qt.PenStyle.NoPen)
            p.setBrush(col(cc, int(255 * min(1, vida / 0.8))))
            p.drawEllipse(QtCore.QPointF(x * w, y * h), 4, 4)
        ahora = time.time()
        self.disparos = [d for d in self.disparos if ahora - d[2] < 0.5]
        for x, y, t, ok in self.disparos:
            k = (ahora - t) / 0.5
            p.setPen(QtGui.QPen(col(C["der"] if ok else C["cian"], int(255 * (1 - k))), 3))
            p.setBrush(QtCore.Qt.BrushStyle.NoBrush)
            p.drawEllipse(QtCore.QPointF(x * w, y * h), 10 + 40 * k, 10 + 40 * k)
        # puntero
        q = QtCore.QPointF(self.x * w, self.y * h)
        p.setPen(QtGui.QPen(col(C["cian"]), 2.5))
        p.setBrush(QtCore.Qt.BrushStyle.NoBrush)
        p.drawEllipse(q, 18, 18)
        for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
            p.drawLine(q + QtCore.QPointF(dx * 8, dy * 8), q + QtCore.QPointF(dx * 28, dy * 28))
        p.setBrush(col(C["cian"]))
        p.drawEllipse(q, 2.5, 2.5)
        # HUD
        prec = 100 * self.aciertos / self.tiros if self.tiros else 0
        self.hud_texto(p, 18, 12, f"PUNTOS  {self.puntos}", 16)
        self.hud_texto(p, 18, 44, f"aciertos {self.aciertos}/{self.tiros} ({prec:.0f} %)   ·   escapadas "
                                  f"{self.escapadas}", 9, C["texto"], False)
        self.hud_texto(p, w - 18, 12, f"{self.t_restante:4.1f} s", 16, C["oro"] if self.t_restante < 10 else
                       C["texto"], True, QtCore.Qt.AlignmentFlag.AlignRight)
        gatillo = "Espacio" if self.op.teclado else ("parpadea" if self.op.disparo == "parpadeo"
                                                       else "aprieta la mandíbula")
        self.hud_texto(p, w - 18, 44, f"disparar: {gatillo}", 9, C["suave"], False, QtCore.Qt.AlignmentFlag.AlignRight)
        if not self.op.teclado and not self.ctl.hay_mov:
            self.hud_texto(p, w / 2, h * 0.08, "Sin datos de movimiento: usa el modo Teclado", 11, C["mala"], True,
                           QtCore.Qt.AlignmentFlag.AlignHCenter)
        if self.fin:
            p.fillRect(self.rect(), col("#000000", 150))
            self.hud_texto(p, w / 2, h * 0.36, "¡TIEMPO!", 30, C["oro"], True, QtCore.Qt.AlignmentFlag.AlignHCenter)
            self.hud_texto(p, w / 2, h * 0.50, f"{self.puntos} puntos · {self.aciertos} dianas · precisión "
                                               f"{prec:.0f} %", 13, C["texto"], True,
                           QtCore.Qt.AlignmentFlag.AlignHCenter)
            self.hud_texto(p, w / 2, h * 0.58, "Enter o «Reiniciar» para jugar otra vez", 10, C["suave"], False,
                           QtCore.Qt.AlignmentFlag.AlignHCenter)


# ---------------------------------------------------------------------------------------------- página
INSTRUCCIONES = {
    "Vuelo": ("✈", "Simulador de vuelo",
              "<b>Cabeza adelante / atrás</b>: bajar / subir.<br><b>Cabeza hacia un hombro</b>: girar.<br>"
              "<b>Velocidad</b>: tu índice de atención (EEG).<br><b>Parpadeo</b>: turbo 2 s.<br>"
              "Atraviesa los aros dorados; la flecha te indica el siguiente.<br><br>"
              "<i>Teclado: flechas para volar, Espacio = turbo.</i>"),
    "Puntería": ("🎯", "Puntería",
                 "<b>Gira la cabeza</b> (sí/no) para mover el puntero, como un ratón.<br>"
                 "<b>Parpadea</b> (o aprieta la mandíbula) para disparar.<br>"
                 "El disparo va al sitio donde estaba el puntero al parpadear.<br>"
                 "<b>Calibrar cabeza (C)</b> lo vuelve al centro. Rondas de 60 s.<br><br>"
                 "<i>Teclado: flechas para apuntar, Espacio = disparar.</i>"),
}


class PaginaJuegos(QtWidgets.QWidget):
    def __init__(self, ctl, sintetico):
        super().__init__()
        self.ctl = ctl
        self.op = Opciones(teclado=sintetico)
        lay = QtWidgets.QHBoxLayout(self)
        lay.setContentsMargins(0, 8, 0, 0)
        lay.setSpacing(10)

        lado = QtWidgets.QFrame()
        lado.setObjectName("panel")
        lado.setFixedWidth(330)
        ll = QtWidgets.QVBoxLayout(lado)
        ll.setContentsMargins(14, 12, 14, 12)
        t = QtWidgets.QLabel("JUEGOS")
        t.setFont(fnt(TIT, 12, True))
        ll.addWidget(t)
        self.pila = QtWidgets.QStackedWidget()
        self.juegos = [Vuelo(ctl, self.op), Punteria(ctl, self.op)]
        self.botones = []
        grupo = QtWidgets.QButtonGroup(self)
        for i, j in enumerate(self.juegos):
            self.pila.addWidget(j)
            ico, nom, _ = INSTRUCCIONES[j.titulo]
            b = QtWidgets.QPushButton(f"{ico}   {nom}")
            b.setCheckable(True)
            b.setMinimumHeight(52)
            b.setFont(fnt(TIT, 11, True))
            b.setStyleSheet(f"QPushButton{{text-align:left; padding-left:16px; color:{C['texto']};"
                            f"background:{C['fondo']}; border:1px solid {C['borde']}; border-radius:10px;}}"
                            f"QPushButton:checked{{border:2px solid {C['mov']}; background:#2A1E14;}}")
            b.clicked.connect(lambda _=False, k=i: self.elegir(k))
            grupo.addButton(b)
            ll.addWidget(b)
            self.botones.append(b)

        self.lbl_instr = QtWidgets.QLabel()
        self.lbl_instr.setWordWrap(True)
        self.lbl_instr.setStyleSheet(f"color:{C['texto']}; background:{C['fondo']}; border-radius:8px;"
                                     "padding:10px; font-size:9pt;")
        ll.addWidget(self.lbl_instr)

        forma = QtWidgets.QFormLayout()
        self.cb_modo = QtWidgets.QComboBox()
        self.cb_modo.addItems(["Diadema Muse", "Teclado (pruebas)"])
        self.cb_modo.setCurrentIndex(1 if sintetico else 0)
        self.cb_modo.currentIndexChanged.connect(self.cambiar_opciones)
        forma.addRow("Control:", self.cb_modo)
        self.cb_disparo = QtWidgets.QComboBox()
        self.cb_disparo.addItems(["Parpadeo", "Mandíbula apretada"])
        self.cb_disparo.currentIndexChanged.connect(self.cambiar_opciones)
        forma.addRow("Disparo:", self.cb_disparo)
        self.sl_sens = QtWidgets.QSlider(QtCore.Qt.Orientation.Horizontal)
        self.sl_sens.setRange(5, 25)
        self.sl_sens.setValue(10)
        self.sl_sens.valueChanged.connect(self.cambiar_opciones)
        forma.addRow("Sensibilidad:", self.sl_sens)
        self.ck_v = QtWidgets.QCheckBox("Invertir arriba / abajo")
        self.ck_h = QtWidgets.QCheckBox("Invertir izquierda / derecha")
        for ck in (self.ck_v, self.ck_h):
            ck.toggled.connect(self.cambiar_opciones)
            forma.addRow(ck)
        ll.addLayout(forma)
        b = QtWidgets.QPushButton("⟲  Reiniciar partida  (Enter)")
        b.setMinimumHeight(36)
        b.clicked.connect(lambda: (self.activo().reiniciar(), self.activo().setFocus()))
        ll.addWidget(b)
        ll.addStretch()
        self.lbl_estado = QtWidgets.QLabel()
        self.lbl_estado.setWordWrap(True)
        self.lbl_estado.setStyleSheet(f"color:{C['suave']}; font-size:8pt;")
        ll.addWidget(self.lbl_estado)

        marco = QtWidgets.QFrame()
        marco.setObjectName("panel")
        ml = QtWidgets.QVBoxLayout(marco)
        ml.setContentsMargins(6, 6, 6, 6)
        ml.addWidget(self.pila)
        lay.addWidget(lado)
        lay.addWidget(marco, 1)

        ctl.oyentes.append(self.evento)
        self.t_estado = QtCore.QTimer(self, interval=200, timeout=self.actualizar_estado)
        self.t_estado.start()
        self.botones[0].setChecked(True)
        self.elegir(0)
        self.cambiar_opciones()

    def activo(self):
        return self.pila.currentWidget()

    def elegir(self, k):
        self.pila.setCurrentIndex(k)
        ico, nom, txt = INSTRUCCIONES[self.juegos[k].titulo]
        self.lbl_instr.setText(f"<b style='font-size:11pt'>{ico} {nom}</b><br><br>{txt}")
        self.cb_disparo.setEnabled(self.juegos[k].titulo == "Puntería")
        self.juegos[k].setFocus()

    def cambiar_opciones(self):
        self.op.teclado = self.cb_modo.currentIndex() == 1
        self.op.disparo = "parpadeo" if self.cb_disparo.currentIndex() == 0 else "mandibula"
        self.op.sens = self.sl_sens.value() / 10
        self.op.inv_v, self.op.inv_h = self.ck_v.isChecked(), self.ck_h.isChecked()
        self.activo().setFocus()

    def accion(self):
        self.activo().accion()

    def evento(self, tipo, ts):
        if self.isVisible():
            self.activo().evento(tipo, ts)

    def actualizar_estado(self):
        c = self.ctl
        self.lbl_estado.setText(
            f"Entradas en directo · cabeceo {c.cabeceo:+.0f}° · lateral {c.lateral:+.0f}°<br>"
            f"giro sí {c.giro_si:+.0f}°/s · giro no {c.giro_no:+.0f}°/s<br>"
            f"atención {c.atencion:.0f} · relajación {c.relajacion:.0f}")
