import salabim as sim

sim.yieldless(False)

# ---------------------------------------------------------
# 1. DEFINICIÓN DE COMPONENTES
# ---------------------------------------------------------

class Cliente(sim.Component):
    def process(self):
        self.enter(cola_banco)
        yield self.request(cajero)
        self.leave(cola_banco)
        tiempo_atencion = sim.Uniform(4, 10).sample()
        yield self.hold(tiempo_atencion)
        self.release(cajero)

class GeneradorClientes(sim.Component):
    def process(self):
        while True:
            Cliente()
            tiempo_llegada = sim.Uniform(3, 12).sample()
            yield self.hold(tiempo_llegada)

# ---------------------------------------------------------
# 2. CONFIGURACIÓN DEL ENTORNO Y RECURSOS
# ---------------------------------------------------------

env = sim.Environment(trace=False)
env.animation_parameters(animate=True, speed=5)

cajero = sim.Resource("Cajero", capacity=1)
cola_banco = sim.Queue("Cola del Banco")

# ---------------------------------------------------------
# 3. DISEÑO DE LA ANIMACIÓN 2D
# ---------------------------------------------------------

sim.AnimateText(text="Simulación: 500 unidades de tiempo", x=512, y=700, text_anchor="n", fontsize=25)
sim.AnimateRectangle(spec=(700, 300, 800, 400), fillcolor="lightblue", text="Mostrador\nCajero")

sim.AnimateQueue(
    queue=cola_banco,
    x=100, y=350,
    direction="e",
    title="Fila de espera"
)

sim.AnimateQueue(
    queue=cajero.claimers(),
    x=750, y=420,
    direction="n",
    title="En atención"
)

# ---------------------------------------------------------
# 4. EJECUCIÓN — 500 unidades de tiempo
# ---------------------------------------------------------

GeneradorClientes()
env.run(till=500)
