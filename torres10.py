"""
============================================================
  SIMULACIÓN DE LÍNEA DE INYECCIÓN DE ESPUMA DE POLIURETANO
  Para Gabinetes - Motor: salabim (Discrete Event Simulation)
============================================================
  Archivo: main.py
  Autor:   Generado con asistencia de IA (Claude / Anthropic)
  Uso:     python main.py
  Req:     pip install salabim

  ESTRUCTURA DEL ARCHIVO:
  ─────────────────────────────────────────────────────────
  1. IMPORTS Y CONFIGURACIÓN GLOBAL (línea ~30)
  2. PARÁMETROS DE SIMULACIÓN - tiempos, etc. (línea ~60)
  3. ESTADO GLOBAL DE TORRES para animación (línea ~130)
  4. COMPONENTES DEL PROCESO (línea ~160)
     - GabineteGenerator  : genera gabinetes desde banda
     - Gabinete           : lógica completa paso a paso
  5. ANIMACIÓN 2D nativa salabim (línea ~380)
     - AnimTorre          : rectángulo dinámico por torre
     - AnimBrazoRobot     : indicador visual del brazo
     - AnimEstadisticas   : panel de KPIs en tiempo real
     - AnimLeyenda        : leyenda de colores
  6. SETUP Y EJECUCIÓN (línea ~520)
============================================================
"""

# ──────────────────────────────────────────────────────────────
# 1. IMPORTS
# ──────────────────────────────────────────────────────────────
import salabim as sim
import random

sim.yieldless(False)

# ──────────────────────────────────────────────────────────────
# 2. PARÁMETROS DE SIMULACIÓN
#    Modifica aquí todos los tiempos (en segundos o minutos
#    según la unidad de tiempo elegida; aquí usamos MINUTOS).
# ──────────────────────────────────────────────────────────────

# --- Generación de gabinetes ---
INTER_ARRIVAL_TIME = 2.5          # minutos entre llegadas de gabinetes

# --- Brazo Robot (tiempos en minutos) ---
ROBOT_CARGA_GABINETE   = 0.5      # tiempo de sujetar/cargar desde carro
ROBOT_MOVER_A_TORRE    = 0.4      # tiempo de desplazamiento a la torre
ROBOT_COLOCAR_EN_TORRE = 0.3      # tiempo de depositar en torre

ROBOT_CARGA_DESDE_TORRE = 0.3     # tiempo de sujetar/cargar desde torre
ROBOT_MOVER_A_CARRO_SAL = 0.4    # tiempo de desplazamiento al carro de salida
ROBOT_COLOCAR_EN_CARRO  = 0.3    # tiempo de depositar en carro de salida

# Prioridad del brazo: mayor número = mayor prioridad
PRIORIDAD_CARGA    = 1            # prioridad para cargar torre
PRIORIDAD_DESCARGA = 2            # prioridad para descargar torre (evita deadlock)

# --- Carros Alimentadores ---
CARRO_ALIMENTADOR_TIEMPO = 0.8    # tiempo de desplazamiento carro con gabinete

# --- Persona (operador) ---
PERSONA_MOVER_A_INYECTORA = 0.6   # tiempo de caminar a la inyectora

# --- Cabezal de Inyección ---
CABEZAL_ACERCAR_PUNTA  = 0.2
CABEZAL_INYECTAR       = 1.2      # tiempo de inyección real
CABEZAL_RETIRAR_PUNTA  = 0.2

# --- Carro de Salida ---
CARRO_SALIDA_TIEMPO = 0.7         # tiempo de sacar el gabinete de la zona

# --- Tiempos específicos por Torre ---
#     Cada entrada es: (t_cerrado, t_curado, t_apertura)
#     Todos en minutos. Cada torre tiene parámetros distintos.
TIEMPOS_TORRE = {
    1:  {"cerrado":  0.8, "curado": 12.0, "apertura": 0.6},
    2:  {"cerrado":  0.9, "curado": 11.5, "apertura": 0.7},
    3:  {"cerrado":  0.7, "curado": 12.5, "apertura": 0.5},
    4:  {"cerrado":  1.0, "curado": 11.0, "apertura": 0.8},
    5:  {"cerrado":  0.8, "curado": 13.0, "apertura": 0.6},
    6:  {"cerrado":  0.9, "curado": 12.0, "apertura": 0.7},
    7:  {"cerrado":  0.7, "curado": 11.5, "apertura": 0.5},
    8:  {"cerrado":  1.1, "curado": 12.5, "apertura": 0.9},
    9:  {"cerrado":  0.8, "curado": 13.5, "apertura": 0.6},
    10: {"cerrado":  1.0, "curado": 12.0, "apertura": 0.8},
}

# --- Tiempo total de simulación ---
SIM_DURATION = 480  # 8 horas en minutos

# ──────────────────────────────────────────────────────────────
# 3. ESTADO GLOBAL DE TORRES (para la animación)
#    Estados posibles y colores asociados
# ──────────────────────────────────────────────────────────────
ESTADO_VACIA      = "VACÍA"
ESTADO_ROBOT_CARG = "ROBOT-CARG"
ESTADO_CERRANDO   = "CERRANDO"
ESTADO_INYECTANDO = "INYECTANDO"
ESTADO_CURANDO    = "CURANDO"
ESTADO_ABRIENDO   = "ABRIENDO"
ESTADO_ROBOT_DESC = "ROBOT-DESC"

COLOR_TORRE = {
    ESTADO_VACIA:      (102, 102, 102),   # gris medio  (era "gray40")
    ESTADO_ROBOT_CARG: "yellow",
    ESTADO_CERRANDO:   "cyan",            # era "cyan3"
    ESTADO_INYECTANDO: "dodger blue",
    ESTADO_CURANDO:    (0, 200, 0),       # verde vivo  (era "green3")
    ESTADO_ABRIENDO:   "orange",
    ESTADO_ROBOT_DESC: "red",
}

# Diccionario compartido de estado de torres (id_torre -> estado)
estado_torres = {i: ESTADO_VACIA for i in range(1, 11)}

# Contadores globales de KPIs
kpi = {
    "gabinetes_completados": 0,
    "gabinetes_en_proceso":  0,
    "gabinetes_en_cola":     0,
}


# ──────────────────────────────────────────────────────────────
# 4. COMPONENTES DEL PROCESO
# ──────────────────────────────────────────────────────────────

class GabineteGenerator(sim.Component):
    """
    Genera gabinetes desde la banda transportadora a intervalos
    de tiempo definidos por INTER_ARRIVAL_TIME.
    Los gabinetes se envían alternando zonas A (torres 1-5) y B (6-10).
    """
    def process(self):
        gabinete_id = 0
        while True:
            gabinete_id += 1
            # Determinar zona según paridad del id
            zona = "A" if gabinete_id % 2 != 0 else "B"
            Gabinete(name=f"Gabinete-{gabinete_id:03d}", zona=zona)
            kpi["gabinetes_en_proceso"] += 1
            yield self.hold(sim.Exponential(INTER_ARRIVAL_TIME).sample())


class Gabinete(sim.Component):
    """
    Lógica completa de un gabinete a través de la línea de inyección.

    FLUJO:
      1. Esperar carro alimentador → Banda a zona
      2. Solicitar Brazo Robot + Torre vacía → Cargar en torre
      3. Torre: Cerrar
      4. Solicitar Persona + Cabezal → Inyectar espuma
      5. Torre: Curar + Abrir
      6. Solicitar Brazo Robot + Carro Salida → Descargar
      7. Carro de salida saca el gabinete → FIN
    """

    def setup(self, zona: str):
        self.zona = zona  # "A" o "B"
        self.torre_asignada = None

    def process(self):
        env = self.env

        # ── Seleccionar recursos según zona ──────────────────
        if self.zona == "A":
            carro_alim   = env.carro_A
            torres_zona  = env.torres_zona_A   # lista de recursos torre 1-5
            brazo        = env.brazo_robot
            cabezal      = env.cabezal_A
            persona      = env.persona_A
            carro_salida = env.carro_Y
        else:
            carro_alim   = env.carro_B
            torres_zona  = env.torres_zona_B   # lista de recursos torre 6-10
            brazo        = env.brazo_robot
            cabezal      = env.cabezal_B
            persona      = env.persona_B
            carro_salida = env.carro_Z

        # ══════════════════════════════════════════════════════
        # PASO 1: ALIMENTACIÓN — Carro alimentador hasta zona
        # ══════════════════════════════════════════════════════
        kpi["gabinetes_en_cola"] += 1
        yield self.request(carro_alim)
        kpi["gabinetes_en_cola"] -= 1
        yield self.hold(CARRO_ALIMENTADOR_TIEMPO)

        # ══════════════════════════════════════════════════════
        # PASO 2: CARGA A TORRE — Robot + Torre libre
        #   Se solicita primero el carro (ya lo tiene),
        #   luego Robot y Torre simultáneamente.
        #   Prioridad CARGA para el brazo.
        # ══════════════════════════════════════════════════════
        yield self.request(
            (brazo,       1, PRIORIDAD_CARGA),   # (recurso, cantidad, prioridad)
            *[(t,         1, 0) for t in torres_zona],
            mode="any"     # toma brazo + cualquier torre libre
        )

        # Identificar cuál torre fue asignada
        torre_recurso = None
        for t in torres_zona:
            if self in t.requesters():
                continue
            if t.available_quantity() == 0 and \
               any(c is self for c in t.claimers()):
                torre_recurso = t
                break

        # Fallback: primera torre con claimers que incluya a self
        if torre_recurso is None:
            for t in torres_zona:
                claimers = list(t.claimers())
                if any(c is self for c in claimers):
                    torre_recurso = t
                    break

        # Obtener número de torre para estado visual
        torre_num = int(torre_recurso.name().split("-")[1])
        self.torre_asignada = torre_num
        estado_torres[torre_num] = ESTADO_ROBOT_CARG

        # Secuencia del brazo robot (carga)
        yield self.hold(ROBOT_CARGA_GABINETE)
        yield self.hold(ROBOT_MOVER_A_TORRE)
        yield self.hold(ROBOT_COLOCAR_EN_TORRE)

        # Liberar carro alimentador y brazo robot
        self.release(carro_alim)
        self.release(brazo)

        # ══════════════════════════════════════════════════════
        # PASO 3: TORRE — Cerrar
        # ══════════════════════════════════════════════════════
        estado_torres[torre_num] = ESTADO_CERRANDO
        yield self.hold(TIEMPOS_TORRE[torre_num]["cerrado"])

        # ══════════════════════════════════════════════════════
        # PASO 4: INYECCIÓN — Persona + Cabezal
        # ══════════════════════════════════════════════════════
        estado_torres[torre_num] = ESTADO_INYECTANDO
        yield self.request(persona, cabezal)

        yield self.hold(PERSONA_MOVER_A_INYECTORA)
        yield self.hold(CABEZAL_ACERCAR_PUNTA)
        yield self.hold(CABEZAL_INYECTAR)
        yield self.hold(CABEZAL_RETIRAR_PUNTA)

        self.release(persona)
        self.release(cabezal)

        # ══════════════════════════════════════════════════════
        # PASO 5: TORRE — Curado + Apertura
        # ══════════════════════════════════════════════════════
        estado_torres[torre_num] = ESTADO_CURANDO
        yield self.hold(TIEMPOS_TORRE[torre_num]["curado"])

        estado_torres[torre_num] = ESTADO_ABRIENDO
        yield self.hold(TIEMPOS_TORRE[torre_num]["apertura"])

        # ══════════════════════════════════════════════════════
        # PASO 6: DESCARGA — Robot + Carro de salida
        #   Prioridad DESCARGA (mayor) para evitar deadlock.
        # ══════════════════════════════════════════════════════
        estado_torres[torre_num] = ESTADO_ROBOT_DESC
        yield self.request(
            (brazo,        1, PRIORIDAD_DESCARGA),
            (carro_salida, 1, 0),
        )

        yield self.hold(ROBOT_CARGA_DESDE_TORRE)
        yield self.hold(ROBOT_MOVER_A_CARRO_SAL)
        yield self.hold(ROBOT_COLOCAR_EN_CARRO)

        # Liberar torre y brazo
        self.release(torre_recurso)
        self.release(brazo)
        estado_torres[torre_num] = ESTADO_VACIA

        # ══════════════════════════════════════════════════════
        # PASO 7: SALIDA — Carro saca gabinete
        # ══════════════════════════════════════════════════════
        yield self.hold(CARRO_SALIDA_TIEMPO)
        self.release(carro_salida)

        # KPIs
        kpi["gabinetes_completados"] += 1
        kpi["gabinetes_en_proceso"]  -= 1


# ──────────────────────────────────────────────────────────────
# 5. ANIMACIÓN 2D NATIVA SALABIM
# ──────────────────────────────────────────────────────────────
# Layout de pantalla:  1280 x 720 px
# Zona A (Torres 1-5): fila superior
# Zona B (Torres 6-10): fila inferior
# Panel de KPIs y leyenda: panel derecho

ANCHO_PANTALLA = 1280
ALTO_PANTALLA  = 720

# Geometría de torres
TORRE_W = 100
TORRE_H = 140
TORRE_MARGEN_X = 20
TORRE_Y_A = 350   # y base zona A
TORRE_Y_B = 200   # y base zona B
INICIO_X  = 60    # x inicio primera torre


def get_torre_xy(num: int):
    """Devuelve (x_centro, y_base) del rectángulo de la torre num."""
    if 1 <= num <= 5:
        idx = num - 1
        x = INICIO_X + idx * (TORRE_W + TORRE_MARGEN_X) + TORRE_W // 2
        y = TORRE_Y_A
    else:
        idx = num - 6
        x = INICIO_X + idx * (TORRE_W + TORRE_MARGEN_X) + TORRE_W // 2
        y = TORRE_Y_B
    return x, y


class AnimTorre(sim.Animate):
    """
    Rectángulo dinámico para cada torre.
    Cambia de color según el estado de la torre.
    """

    def __init__(self, torre_num: int, **kwargs):
        self.torre_num = torre_num
        x, y = get_torre_xy(torre_num)
        super().__init__(
            rectangle0=(x - TORRE_W // 2, y, x + TORRE_W // 2, y + TORRE_H),
            fillcolor0=COLOR_TORRE[ESTADO_VACIA],
            linecolor0="white",
            linewidth0=2,
            **kwargs,
        )

    def fillcolor(self, t):
        estado = estado_torres.get(self.torre_num, ESTADO_VACIA)
        return COLOR_TORRE.get(estado, "gray40")


class AnimTorreTextoEstado(sim.AnimateText):
    """Texto de estado bajo el rectángulo de la torre."""

    def __init__(self, torre_num: int, **kwargs):
        self.torre_num = torre_num
        x, y = get_torre_xy(torre_num)
        super().__init__(
            text="",
            x=x,
            y=y - 18,
            text_anchor="c",
            fontsize=9,
            textcolor="white",
            **kwargs,
        )

    def text(self, t):
        estado = estado_torres.get(self.torre_num, ESTADO_VACIA)
        return estado


class AnimTorreNumero(sim.AnimateText):
    """Número de torre centrado en el rectángulo."""

    def __init__(self, torre_num: int, **kwargs):
        self.torre_num = torre_num
        x, y = get_torre_xy(torre_num)
        super().__init__(
            text=f"T{torre_num}",
            x=x,
            y=y + TORRE_H // 2,
            text_anchor="c",
            fontsize=22,
            textcolor="white",
            font="bold",
            **kwargs,
        )


class AnimBrazoRobot(sim.AnimateText):
    """
    Indicador visual del brazo robot.
    Muestra OCUPADO / LIBRE con color dinámico.
    """

    def __init__(self, brazo_resource, **kwargs):
        self.brazo = brazo_resource
        super().__init__(
            text="",
            x=640,
            y=530,
            text_anchor="c",
            fontsize=16,
            font="bold",
            textcolor="white",
            **kwargs,
        )

    def text(self, t):
        ocupado = self.brazo.available_quantity() == 0
        return "🤖 BRAZO ROBOT: OCUPADO" if ocupado else "🤖 BRAZO ROBOT: LIBRE"

    def textcolor(self, t):
        return "red" if self.brazo.available_quantity() == 0 else "lime green"


class AnimRecursoBar(sim.AnimateText):
    """Muestra estado de un recurso (LIBRE / OCUPADO)."""

    def __init__(self, recurso, label: str, x: int, y: int, **kwargs):
        self.recurso = recurso
        self.label = label
        super().__init__(
            text="",
            x=x, y=y,
            text_anchor="w",
            fontsize=12,
            textcolor="white",
            **kwargs,
        )

    def text(self, t):
        libre = self.recurso.available_quantity() > 0
        icono = "●" if libre else "○"
        estado = "libre" if libre else "ocup."
        return f"{icono} {self.label}: {estado}"

    def textcolor(self, t):
        return "lime green" if self.recurso.available_quantity() > 0 else "tomato"


class AnimKPI(sim.AnimateText):
    """Panel de KPIs en tiempo real."""

    def __init__(self, campo: str, label: str, x: int, y: int, **kwargs):
        self.campo = campo
        self.label = label
        super().__init__(
            text="",
            x=x, y=y,
            text_anchor="w",
            fontsize=13,
            textcolor="white",
            **kwargs,
        )

    def text(self, t):
        return f"{self.label}: {kpi[self.campo]}"


class AnimTiempo(sim.AnimateText):
    """Muestra el tiempo de simulación actual."""

    def __init__(self, env_ref, **kwargs):
        self.env_ref = env_ref
        super().__init__(
            text="",
            x=640, y=695,
            text_anchor="c",
            fontsize=14,
            textcolor="light sky blue",
            **kwargs,
        )

    def text(self, t):
        horas = int(t // 60)
        mins  = int(t % 60)
        return f"⏱  Tiempo simulación: {horas:02d}h {mins:02d}m"


def setup_animacion(env):
    """
    Configura todos los elementos visuales de la simulación.
    Llamar después de crear el environment y antes de run().
    """
    env.animation_parameters(
        animate=True,
        width=ANCHO_PANTALLA,
        height=ALTO_PANTALLA,
        title="Simulación Línea de Inyección PU — Gabinetes",
        background_color=(38, 38, 38),   # gris oscuro (era "gray15")
        fps=30,
        speed=4,            # velocidad de animación (ajustar al gusto)
    )

    # ── Títulos de zona ──────────────────────────────────────
    sim.AnimateText(
        text="ZONA  A  — Torres 1 a 5",
        x=310, y=TORRE_Y_A + TORRE_H + 12,
        text_anchor="c", fontsize=15,
        textcolor="cyan", font="bold",
    )
    sim.AnimateText(
        text="ZONA  B  — Torres 6 a 10",
        x=310, y=TORRE_Y_B + TORRE_H + 12,
        text_anchor="c", fontsize=15,
        textcolor="deep sky blue", font="bold",
    )

    # ── Torres (rectángulos dinámicos) ───────────────────────
    for num in range(1, 11):
        AnimTorre(num)
        AnimTorreNumero(num)
        AnimTorreTextoEstado(num)

    # ── Brazo Robot (indicador central) ─────────────────────
    AnimBrazoRobot(env.brazo_robot)

    # ── Línea divisoria ──────────────────────────────────────
    sim.AnimateLine(
        spec=(0, 560, ANCHO_PANTALLA, 560),
        linecolor=(127, 127, 127), linewidth=1,
    )
    sim.AnimateLine(
        spec=(660, 0, 660, 560),
        linecolor=(127, 127, 127), linewidth=1,
    )

    # ── Panel de Recursos (lado derecho arriba) ──────────────
    px, py = 675, 540
    sim.AnimateText(
        text="RECURSOS", x=px, y=py,
        text_anchor="w", fontsize=14,
        textcolor="gold", font="bold",
    )
    recursos = [
        (env.carro_A,    "Carro Alim. A"),
        (env.carro_B,    "Carro Alim. B"),
        (env.carro_Y,    "Carro Salida Y"),
        (env.carro_Z,    "Carro Salida Z"),
        (env.cabezal_A,  "Cabezal A"),
        (env.cabezal_B,  "Cabezal B"),
        (env.persona_A,  "Persona A"),
        (env.persona_B,  "Persona B"),
    ]
    for i, (rec, label) in enumerate(recursos):
        col = 675 if i < 4 else 870
        row = py - 22 - (i % 4) * 22
        AnimRecursoBar(rec, label, col, row)

    # ── Panel KPI ────────────────────────────────────────────
    kx, ky = 675, 180
    sim.AnimateText(
        text="KPIs EN TIEMPO REAL", x=kx, y=ky,
        text_anchor="w", fontsize=14,
        textcolor="gold", font="bold",
    )
    AnimKPI("gabinetes_completados", "✔ Completados",  kx, ky - 28)
    AnimKPI("gabinetes_en_proceso",  "⚙ En proceso",   kx, ky - 52)
    AnimKPI("gabinetes_en_cola",     "⏳ En cola",     kx, ky - 76)

    # ── Leyenda de colores ───────────────────────────────────
    lx, ly = 675, 100
    sim.AnimateText(
        text="LEYENDA", x=lx, y=ly,
        text_anchor="w", fontsize=14,
        textcolor="gold", font="bold",
    )
    leyenda = [
        (COLOR_TORRE[ESTADO_VACIA],      ESTADO_VACIA),
        (COLOR_TORRE[ESTADO_ROBOT_CARG], ESTADO_ROBOT_CARG),
        (COLOR_TORRE[ESTADO_CERRANDO],   ESTADO_CERRANDO),
        (COLOR_TORRE[ESTADO_INYECTANDO], ESTADO_INYECTANDO),
        (COLOR_TORRE[ESTADO_CURANDO],    ESTADO_CURANDO),
        (COLOR_TORRE[ESTADO_ABRIENDO],   ESTADO_ABRIENDO),
        (COLOR_TORRE[ESTADO_ROBOT_DESC], ESTADO_ROBOT_DESC),
    ]
    for i, (color, texto) in enumerate(leyenda):
        rx = lx
        ry = ly - 22 - i * 20
        sim.AnimateRectangle(
            spec=(rx, ry, rx + 14, ry + 14),
            fillcolor=color,
            linecolor="white",
            linewidth=1,
        )
        sim.AnimateText(
            text=texto,
            x=rx + 20, y=ry + 1,
            text_anchor="w",
            fontsize=11,
            textcolor="white",
        )

    # ── Título principal ──────────────────────────────────────
    sim.AnimateText(
        text="LÍNEA DE INYECCIÓN DE ESPUMA DE POLIURETANO",
        x=ANCHO_PANTALLA // 2, y=ALTO_PANTALLA - 20,
        text_anchor="c", fontsize=18,
        textcolor="white", font="bold",
    )

    # ── Tiempo de simulación ─────────────────────────────────
    AnimTiempo(env)


# ──────────────────────────────────────────────────────────────
# 6. SETUP Y EJECUCIÓN
# ──────────────────────────────────────────────────────────────

def main():
    # Crear environment
    env = sim.Environment(trace=False)

    # ── Recursos globales ─────────────────────────────────────
    env.brazo_robot = sim.Resource("BrazoRobot",   capacity=1)

    env.carro_A     = sim.Resource("CarroAlim-A",  capacity=1)
    env.carro_B     = sim.Resource("CarroAlim-B",  capacity=1)
    env.carro_Y     = sim.Resource("CarroSalida-Y", capacity=1)
    env.carro_Z     = sim.Resource("CarroSalida-Z", capacity=1)

    env.cabezal_A   = sim.Resource("CabezalA",     capacity=1)
    env.cabezal_B   = sim.Resource("CabezalB",     capacity=1)

    env.persona_A   = sim.Resource("PersonaA",     capacity=1)
    env.persona_B   = sim.Resource("PersonaB",     capacity=1)

    # ── Torres como recursos individuales ────────────────────
    env.torres = {
        i: sim.Resource(f"Torre-{i}", capacity=1)
        for i in range(1, 11)
    }
    env.torres_zona_A = [env.torres[i] for i in range(1, 6)]
    env.torres_zona_B = [env.torres[i] for i in range(6, 11)]

    # ── Animación ─────────────────────────────────────────────
    setup_animacion(env)

    # ── Generador de gabinetes ────────────────────────────────
    GabineteGenerator()

    # ── Ejecutar simulación ───────────────────────────────────
    print("=" * 60)
    print("  SIMULACIÓN LÍNEA DE INYECCIÓN DE ESPUMA PU")
    print(f"  Duración: {SIM_DURATION} minutos ({SIM_DURATION/60:.1f} horas)")
    print("  Cierra la ventana de animación para terminar.")
    print("=" * 60)

    env.run(till=SIM_DURATION)

    # ── Resultados finales en consola ─────────────────────────
    print("\n" + "=" * 60)
    print("  RESULTADOS FINALES")
    print("=" * 60)
    print(f"  Gabinetes completados : {kpi['gabinetes_completados']}")
    print(f"  Gabinetes en proceso  : {kpi['gabinetes_en_proceso']}")
    print(f"  Gabinetes en cola     : {kpi['gabinetes_en_cola']}")
    print()
    print("  Utilización de recursos:")
    recursos_monitor = [
        env.brazo_robot,
        env.carro_A, env.carro_B,
        env.carro_Y, env.carro_Z,
        env.cabezal_A, env.cabezal_B,
        env.persona_A, env.persona_B,
    ]
    for rec in recursos_monitor:
        util = rec.claimed_quantity.mean() / rec.capacity() * 100
        print(f"  {rec.name():20s}: {util:5.1f}% utilización")
    print()
    print("  Utilización de Torres:")
    for num in range(1, 11):
        torre = env.torres[num]
        util = torre.claimed_quantity.mean() / torre.capacity() * 100
        print(f"  Torre {num:2d}              : {util:5.1f}% utilización")
    print("=" * 60)


if __name__ == "__main__":
    main()