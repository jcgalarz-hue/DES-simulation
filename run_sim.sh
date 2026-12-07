#!/usr/bin/env bash

# run_sim.sh — Lanza la simulación salabim con soporte gráfico completo (Tkinter + Xvfb).
# Uso: bash run_sim.sh
#
# ╔══════════════════════════════════════════════════════╗
# ║  SELECCIONA EL SCRIPT QUE QUIERES EJECUTAR AQUÍ:    ║
# ╚══════════════════════════════════════════════════════╝
#SCRIPT="basica.py" #ejemplo de la linea del banco

####SIMULACION DE LAS TORRRES DE INYECCION####
#SCRIPT="torres10.py" #simulacion de las 10 torres de inyeccion
#SCRIPT="NLRI_10torres/torres10.py" #simulacion de las 10 torres de inyeccion
#SCRIPT="NLRI_10torres/db_init.py" #simulacion de las 10 torres de inyeccion

####SIMULACION TERMOFORMADO A PUR####  simulacion basica 
#SCRIPT="termo2PUR/simulacion_base.py"

####SIMULACION TERMOFORMADO A PUR####  simulacion con fondo de la planta
SCRIPT="termo2PUR_V2/simulacion_con_fondo.py"

# SCRIPT="mi_otra_simulacion.py"

# ─── Configuración del entorno ────────────────────────────────────────────────
WORKSPACE="/home/runner/workspace"
REPLIT_PY="${WORKSPACE}/.pythonlibs/bin/python3"
REPLIT_LIBS="${WORKSPACE}/.pythonlibs/lib/python3.11/site-packages"

# ─── Display virtual (Xvfb) si no hay pantalla física ────────────────────────
XVFB_PID=""
if [ -z "$DISPLAY" ]; then
    echo "[INFO] No se detectó DISPLAY. Iniciando Xvfb en :99 ..."
    Xvfb :99 -screen 0 1280x720x24 &
    XVFB_PID=$!
    export DISPLAY=:99
    sleep 0.5
    echo "[INFO] Xvfb listo (PID $XVFB_PID), DISPLAY=$DISPLAY"
else
    echo "[INFO] DISPLAY ya configurado: $DISPLAY"
fi

echo "[INFO] Ejecutando: $SCRIPT"

CURRENT_DISPLAY="$DISPLAY"

nix-shell -p python311Packages.tkinter --run "
    export DISPLAY=${CURRENT_DISPLAY}
    export PYTHONPATH='${REPLIT_LIBS}':\$PYTHONPATH
    ${REPLIT_PY} ${WORKSPACE}/${SCRIPT}
"

EXIT_CODE=$?

# ─── Limpieza de Xvfb ────────────────────────────────────────────────────────
if [ -n "$XVFB_PID" ]; then
    echo "[INFO] Deteniendo Xvfb (PID $XVFB_PID) ..."
    kill "$XVFB_PID" 2>/dev/null || true
fi

exit $EXIT_CODE
