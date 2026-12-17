# Muse_2_test

Monitor EEG en tiempo real y minijuegos de biofeedback, **compatibles con la diadema Muse 2**, escritos en Python
con [BrainFlow](https://brainflow.org/), Qt (PySide6) y pyqtgraph. Es un proyecto experimental y de entretenimiento.

Muestra **todas** las señales que manda la diadema (EEG, movimiento y pulso), explica qué es cada una y permite
grabarlas. Incluye dos juegos que se controlan con la cabeza, la atención y los parpadeos.

![Monitor](docs/img/monitor.png)

> **Proyecto independiente, no afiliado ni respaldado por InteraXon Inc.** No es un dispositivo médico ni sirve para
> diagnosticar o tratar nada (ver [Aviso](#aviso)).

---

## Contenido

| Archivo | Qué es |
|---|---|
| `monitor.py` | Programa principal: monitor de señales, grabación, guía integrada y pestaña de juegos |
| `juegos.py` | Los juegos (vuelo y puntería), que el monitor carga en su pestaña «Juegos» |
| `requirements.txt` | Dependencias de Python |
| `LICENSE` | Licencia MIT |
| `docs/img/` | Capturas para este README |

---

## Puesta en marcha

### Requisitos

- Python 3.10 o superior.
- Bluetooth de baja energía (BLE) en el ordenador. BrainFlow ya incluye el soporte BLE: **no** hace falta el
  adaptador BLED112 ni compilar nada.
- Linux (BlueZ), Windows 10/11 o macOS. Probado en Ubuntu con Python 3.12.

### Instalación

```bash
git clone <url-del-repo> Muse_2_test
cd Muse_2_test
python3 -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt
```

### Primer arranque sin diadema

BrainFlow tiene una placa sintética que genera señales falsas. Sirve para ver el programa y probar los juegos con el
teclado:

```bash
python monitor.py --sintetico
```

### Con la Muse 2

1. **Carga** la diadema (micro-USB, unas 3 h para la carga completa).
2. **Libérala del móvil**: cierra la app Muse y **apaga el Bluetooth del móvil**. La diadema solo acepta una conexión.
3. **Enciéndela** (botón unos 2 s). Las luces deben **parpadear**, porque está esperando conexión. Si se quedan
   fijas, sigue conectada a otro aparato.
4. **Póntela**: la banda en la frente, justo encima de las cejas; las gomas traseras detrás de las orejas, tocando
   piel, con el pelo apartado. Humedecer un poco los sensores mejora el contacto.
5. Arranca el monitor (**no** la emparejes desde los ajustes del sistema; BrainFlow se conecta solo):

```bash
python monitor.py
python monitor.py --nombre Muse-1A2B --timeout 30   # si hay varias o tarda en encontrarla
python monitor.py --sin-ppg                         # sin el sensor de pulso
```

### Si no conecta (`Failed to find Muse Device`)

- Comprueba que el ordenador la ve: `bluetoothctl --timeout 10 scan le | grep -i muse` (Linux). Debe salir
  `Muse-XXXX`. Las Muse tienen direcciones que empiezan por `00:55:DA`.
- Si no aparece: apágala y vuelve a encenderla, apaga el Bluetooth del móvil y acércala al ordenador.
- Si aparece: usa `--nombre Muse-XXXX --timeout 30`.

---

## Cómo se usa

### Monitor

Cada grupo de datos tiene su color. **Pasa el ratón por cualquier panel** y la barra inferior explica qué es; el
botón **?** abre la pestaña **Guía**, que lo explica todo con más detalle.

| Panel | Qué enseña |
|---|---|
| **EEG** | Los 4 canales (TP9, AF7, AF8, TP10) + AUX en directo, con escala y **filtro** elegibles (ninguno, media móvil, mediana móvil, paso banda 1–40 Hz, paso banda + media), con ventana de 2–64 muestras |
| **Contacto** | Dibujo de la cabeza con cada electrodo coloreado según su contacto (verde / amarillo / rojo / gris) |
| **Bandas** | Porcentaje de energía en δ, θ, α, β y γ |
| **Espectro** | Potencia por frecuencia (1–40 Hz), una línea por canal |
| **Río de bandas** | Evolución de las bandas en los últimos 2 minutos |
| **Movimiento** | Acelerómetro y giroscopio, más un horizonte artificial con la inclinación de la cabeza |
| **Pulso** | Señal óptica (PPG), pulsaciones por minuto y variabilidad cardíaca (HRV) |
| **Estados derivados** | Relajación, atención, parpadeos/min, tensión de mandíbula y movimiento |
| **Eventos** | Parpadeos, mandíbula, gestos de cabeza, marcadores y grabaciones |

**Teclas:** `M` marcador · `R` grabar / parar · `C` calibrar cabeza (la postura actual pasa a ser 0°) ·
`Espacio` pausa (en Juegos: turbo o disparo) · `G` monitor ↔ guía · `Enter` reiniciar partida.

### Grabaciones

`R` guarda en `grabaciones/<fecha>_muse2/` un CSV por grupo de datos y otro con los eventos. Todos comparten la
columna `timestamp` (segundos Unix) para poder alinearlos:

| Archivo | Columnas principales |
|---|---|
| `eeg.csv` | `TP9, AF7, AF8, TP10, aux` (µV), `marker` (número del marcador `M`), `timestamp` |
| `movimiento.csv` | `acc_x, acc_y, acc_z` (g), `giro_x, giro_y, giro_z` (°/s), `timestamp` |
| `pulso.csv` | `ppg_ambiente, ppg_infrarrojo, ppg_rojo`, `timestamp` |
| `eventos.csv` | `timestamp, evento` (parpadeos, marcadores, gestos…) |

### Juegos (pestaña «Juegos»)

| ✈ Simulador de vuelo | 🎯 Puntería |
|---|---|
| ![Vuelo](docs/img/vuelo.png) | ![Puntería](docs/img/punteria.png) |
| Cabeza adelante / atrás = bajar / subir; cabeza hacia un hombro = girar. La **velocidad** sale del índice de **atención** del EEG y un **parpadeo** da turbo. Hay que atravesar los aros. | El puntero se mueve **girando la cabeza** (giroscopio), como un ratón. Se dispara **parpadeando** o apretando la mandíbula. Como el parpadeo se detecta con ~0,3 s de retraso, el disparo va donde estaba el puntero al parpadear. |

Pulsa `C` con la cabeza recta antes de jugar. Hay opciones de sensibilidad y casillas para invertir ejes. En modo
**Teclado** se juega con las flechas y `Espacio`.

### Ajustes en el código

Al principio de `monitor.py`:

| Constante | Para qué |
|---|---|
| `EJE_ASENTIR`, `EJE_NEGAR` | Eje del giroscopio (0 = X, 1 = Y, 2 = Z) para el «sí» y el «no» |
| `SIGNO_NEGAR` | `-1` invierte el sentido del eje del «no» (ajuste por defecto para la Muse 2) |
| `UMBRAL_PARPADEO` | µV necesarios en AF7/AF8 para contar un parpadeo (110 por defecto) |
| `UMBRAL_GESTO` | °/s para detectar un gesto de cabeza (70 por defecto) |
| `VENTANA_EEG`, `HISTORIA` | Segundos de EEG en pantalla y de historia para el río de bandas |

---

## La Muse 2 en breve

### Qué es

La Muse 2 es una diadema de **EEG de consumo** pensada para meditación. Mide la actividad eléctrica del cerebro con
**4 electrodos secos** y además lleva **sensores de movimiento** y un **sensor óptico de pulso**. Un EEG clínico usa
de 19 a más de 64 electrodos húmedos (con gel). La Muse se pone en segundos y es cómoda, a cambio de menos cobertura
y más ruido.

### Hardware

| Elemento | Valor |
|---|---|
| Canales EEG | 4: **TP9, AF7, AF8, TP10** (sistema 10-20 extendido); referencia en **FPz**; 1 canal auxiliar por el micro-USB |
| Muestreo EEG | 256 Hz, 12 bits |
| Electrodos | Secos: frontales metálicos y traseros de silicona conductora |
| PPG (pulso) | Sensor óptico en la frente, 3 canales (ambiente, infrarrojo, rojo), 64 Hz |
| Movimiento | Acelerómetro y giroscopio de 3 ejes, 52 Hz |
| Conexión | Bluetooth 4.2 de baja energía (BLE) |
| Batería | Unas 5 h de uso; unas 3 h de carga |

```
               frente
          AF7   FPz   AF8         AF7 / AF8: frente (parpadeos, ojos, actividad frontal)
           ●     ○     ●          FPz: referencia (no da señal propia)
     TP9 ●                 ● TP10 TP9 / TP10: detrás de las orejas (alfa, pero también mandíbula)
        (oreja izq.)   (oreja der.)
```

### Cómo funciona

- **EEG**: millones de neuronas que se activan a la vez generan voltajes diminutos (decenas de microvoltios) que se
  pueden medir en la piel. Cada canal es la diferencia de voltaje entre su electrodo y la referencia FPz. La señal se
  analiza por **bandas de frecuencia**: δ 1–4 Hz (sueño, artefactos), θ 4–8 Hz (somnolencia), **α 8–13 Hz**
  (relajación con los ojos cerrados), β 13–30 Hz (actividad mental) y γ 30–40 Hz (en la Muse, sobre todo músculo).
- **Artefactos**: casi todo lo grande que se ve son ojos (parpadeos en AF7/AF8), músculos (mandíbula en TP9/TP10) y
  movimiento. Por eso conviene filtrar, vigilar el contacto y usar el acelerómetro para descartar trozos.
- **PPG**: un LED ilumina la piel y un fotodiodo mide la luz que vuelve. Con cada latido llega más sangre a la piel
  y cambia la luz reflejada; de los picos se sacan las pulsaciones y la variabilidad cardíaca.
- **IMU**: el acelerómetro mide la gravedad (inclinación de la cabeza) y el giroscopio la velocidad de giro.

### Qué datos manda (y cómo los lee BrainFlow)

La diadema envía por BLE paquetes de cada sensor. BrainFlow (`BoardIds.MUSE_2_BOARD`) los separa en tres
*presets*, cada uno con su frecuencia:

| Preset | Frecuencia | Contenido |
|---|---|---|
| `DEFAULT` | 256 Hz | EEG: TP9, AF7, AF8, TP10 (+ AUX) |
| `AUXILIARY` | 52 Hz | Acelerómetro X/Y/Z y giroscopio X/Y/Z |
| `ANCILLARY` | 64 Hz | PPG: 3 canales |

El modo de la diadema se elige con un comando: `p21` (EEG + movimiento, el de BrainFlow por defecto), `p51` (añade
PPG) o `p20`/`p50` (añaden el canal auxiliar). El monitor envía `p50` para tenerlo todo. El nivel de batería y las
puntuaciones de la app oficial («calma», etc.) **no** están disponibles por BrainFlow.

### Qué dice la investigación

- **Potenciales evocados (ERP)**: Krigolson *et al.* (2017) observaron y cuantificaron con la Muse y un solo
  ordenador los componentes N200 y P300 (tarea *oddball* visual) y la *reward positivity* (tarea de aprendizaje por
  recompensa).
- **Comparación con equipos médicos**: Ratti *et al.* (2017) registraron EEG en reposo con dos equipos médicos y dos
  de consumo (entre ellos la Muse) en 5 personas. Se pudo registrar con todos, pero la Muse mostró más potencia en
  todo el espectro y la mayor variación entre sesiones, y los equipos de consumo sufrieron más artefactos de
  parpadeos y músculos. Concluyen que los equipos médicos dan claramente mejor calidad y fiabilidad.
- **Espectro y asimetría alfa**: Cannard *et al.* (2021) compararon la Muse con un EEG de investigación de 64 canales
  (BioSemi). La Muse sirvió para medir la potencia espectral en todas las bandas, la frecuencia alfa individual y la
  asimetría alfa frontal, con buena consistencia interna en la potencia y la asimetría alfa.
- Se usa mucho en estudios de **meditación, carga cognitiva, interacción humano-robot y BCI pasiva**, casi siempre
  comparando cada persona consigo misma (línea base) y no con valores absolutos.

### Limitaciones

- Solo 4 canales, sin cobertura central ni occipital.
- Electrodos secos: el contacto cambia con el pelo, el sudor y el movimiento.
- TP9/TP10 captan mucho la actividad de la mandíbula; AF7/AF8, la de los ojos.
- Los índices tipo «atención» o «relajación» dependen de la persona y del momento: sirven para ver cambios, no como
  medida absoluta. No sirve para diagnosticar.

### Software habitual

| Herramienta | Para qué |
|---|---|
| [BrainFlow](https://brainflow.readthedocs.io/en/stable/SupportedBoards.html) | Biblioteca multiplataforma con la misma API para muchos equipos; es la que usa este repo |
| [muse-lsl](https://github.com/alexandrebarachant/muse-lsl) | Publica las señales de la Muse como flujos LSL; graba y visualiza |
| [Lab Streaming Layer](https://labstreaminglayer.org/) | Sincroniza varios sensores y marcadores de eventos con un reloj común |
| Mind Monitor | App móvil de pago: contacto, bandas, envío por OSC y grabación en CSV |

---

## Referencias

- Krigolson, O. E., Williams, C. C., Norton, A., Hassall, C. D. y Colino, F. L. (2017). *Choosing MUSE: Validation
  of a Low-Cost, Portable EEG System for ERP Research*. Frontiers in Neuroscience.
- Ratti, E., Waninger, S., Berka, C., Ruffini, G. y Verma, A. (2017). *Comparison of Medical and Consumer Wireless
  EEG Systems for Use in Clinical Trials*. Frontiers in Human Neuroscience, 11.
- Cannard, C., Wahbeh, H. y Delorme, A. (2021). *Validating the wearable MUSE headset for EEG spectral analysis and
  Frontal Alpha Asymmetry*. IEEE BIBM 2021, 3603–3610.
- BrainFlow: documentación de placas soportadas, <https://brainflow.readthedocs.io/en/stable/SupportedBoards.html>.
- InteraXon: especificaciones de Muse 2, <https://choosemuse.com/muse-2/>.

## Aviso

- **Marcas:** Muse y Muse 2 son marcas de InteraXon Inc. Este es un proyecto independiente, no afiliado ni
  respaldado por InteraXon. Solo se indica que funciona con la diadema Muse 2; no usa sus logotipos ni su software.
- **Uso previsto:** experimental, de entretenimiento y de biofeedback. La Muse 2 es un dispositivo de bienestar y
  consumo, no médico, y este programa tampoco lo es. **No sirve para diagnosticar, tratar ni prevenir** ninguna
  enfermedad ni trastorno (por ejemplo TDAH o ansiedad). Los índices de «relajación», «atención», pulso o HRV son
  orientativos y no deben usarse para tomar decisiones de salud.
- **Datos:** las grabaciones son datos fisiológicos personales. Se guardan solo en tu ordenador (`grabaciones/`, que
  está en `.gitignore`); no las subas a ningún sitio sin el consentimiento de la persona registrada.

## Licencia

[MIT](LICENSE).
