from pathlib import Path

PROJECT_ROOT = Path("/home/runner/workspace/topmount_simulator")

FILES = {
    "services/gantt_service.py": """import math
from typing import Dict, Tuple
import pandas as pd
from db.db_manager import DatabaseManager


class GanttService:
    def __init__(self, db: DatabaseManager):
        self.db = db

    def build_deterministic_schedule(
        self, id_scenario: int
    ) -> Tuple[pd.DataFrame, pd.DataFrame, Dict[str, float]]:
        scen_df = self.db.fetch_df(
            "SELECT * FROM sim_scenarios WHERE id_scenario = ?", (id_scenario,)
        )
        if scen_df.empty:
            return pd.DataFrame(), pd.DataFrame(), {}

        scen = scen_df.iloc[0]
        hours_per_day = float(scen["shifts_per_day"] * scen["hours_per_shift"])
        available_hours = float(scen["days_to_simulate"] * hours_per_day)

        meta = {
            "shifts_per_day": int(scen["shifts_per_day"]),
            "hours_per_shift": float(scen["hours_per_shift"]),
            "days_to_simulate": int(scen["days_to_simulate"]),
            "hours_per_day": hours_per_day,
            "available_hours": available_hours,
        }

        query = '''
            SELECT
                mps.id_plan,
                mps.sequence_order,
                mps.assigned_line_id AS line_id,
                mps.product_id,
                p.description AS product_desc,
                mps.quantity,
                lpp.cycle_time_sec
            FROM production_master_plan mps
            JOIN products p ON mps.product_id = p.product_id
            LEFT JOIN line_product_parameters lpp
                ON mps.id_scenario = lpp.id_scenario
                AND mps.assigned_line_id = lpp.line_id
                AND mps.product_id = lpp.product_id
            WHERE mps.id_scenario = ?
            ORDER BY mps.assigned_line_id ASC, mps.sequence_order ASC
        '''
        df = self.db.fetch_df(query, (id_scenario,))
        if df.empty:
            return pd.DataFrame(), pd.DataFrame(), meta

        df = df.dropna(subset=["line_id", "cycle_time_sec"]).copy()
        if df.empty:
            return pd.DataFrame(), pd.DataFrame(), meta

        df["duration_sec"] = df["quantity"] * df["cycle_time_sec"]
        df["duration_hr"] = df["duration_sec"] / 3600.0
        df["uph"] = 3600.0 / df["cycle_time_sec"]

        schedule_rows = []
        for line_id, group in df.groupby("line_id", sort=True):
            current_hr = 0.0
            for _, row in group.iterrows():
                start_hr = current_hr
                end_hr = start_hr + float(row["duration_hr"])
                start_day = math.floor(start_hr / hours_per_day) + 1 if hours_per_day > 0 else 1
                end_day = math.ceil(end_hr / hours_per_day) if hours_per_day > 0 else 1
                end_day = max(start_day, end_day)

                schedule_rows.append(
                    {
                        "id_plan": int(row["id_plan"]),
                        "sequence_order": int(row["sequence_order"]),
                        "line_id": line_id,
                        "product_id": row["product_id"],
                        "product_desc": row["product_desc"],
                        "quantity": int(row["quantity"]),
                        "cycle_time_sec": float(row["cycle_time_sec"]),
                        "uph": round(float(row["uph"]), 2),
                        "start_hr": round(start_hr, 4),
                        "end_hr": round(end_hr, 4),
                        "duration_hr": round(float(row["duration_hr"]), 4),
                        "start_day": int(start_day),
                        "end_day": int(end_day),
                        "day_span": f"Día {start_day}" if start_day == end_day else f"Día {start_day} - Día {end_day}",
                    }
                )
                current_hr = end_hr

        schedule_df = pd.DataFrame(schedule_rows)

        summary_df = (
            schedule_df.groupby("line_id", as_index=False)
            .agg(
                total_units=("quantity", "sum"),
                required_hours=("duration_hr", "sum"),
                required_days=("end_day", "max"),
            )
        )
        summary_df["available_hours"] = available_hours
        summary_df["utilization_pct"] = (
            (summary_df["required_hours"] / available_hours) * 100.0
            if available_hours > 0
            else 0.0
        ).round(2)
        summary_df["over_capacity"] = summary_df["required_hours"] > available_hours

        return schedule_df, summary_df, meta
""",

    "app/pages/06_gantt_preview.py": """import math
import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

import altair as alt
import pandas as pd
import streamlit as st
from db.db_manager import DatabaseManager
from services.gantt_service import GanttService

st.set_page_config(page_title="Previsualización Gantt", layout="wide")
st.title("06. Previsualización Determinística del Plan Maestro")

db = DatabaseManager()
gantt_srv = GanttService(db)

scen_df = db.fetch_df("SELECT id_scenario, scenario_name FROM sim_scenarios ORDER BY id_scenario")
if scen_df.empty:
    st.warning("No existen escenarios creados.")
    st.stop()

scen_map = {f"{r['id_scenario']} - {r['scenario_name']}": int(r["id_scenario"]) for _, r in scen_df.iterrows()}
selected_scen_label = st.selectbox("Escenario a Auditar", list(scen_map.keys()))
id_scenario = scen_map[selected_scen_label]

schedule_df, summary_df, meta = gantt_srv.build_deterministic_schedule(id_scenario)

if schedule_df.empty:
    st.info("No hay órdenes válidas en el Plan Maestro para este escenario.")
    st.stop()

hours_per_day = meta["hours_per_day"]
available_hours = meta["available_hours"]
max_bar_hr = float(schedule_df["end_hr"].max())

st.caption(
    f"Jornada configurada: **{meta['shifts_per_day']} turno(s)** × **{meta['hours_per_shift']} h** = "
    f"**{hours_per_day:.2f} h/día** | Horizonte total: **{meta['days_to_simulate']} días** ({available_hours:.2f} h)"
)

st.subheader("Balance de Capacidad Teórica por Línea")
st.dataframe(summary_df, use_container_width=True, hide_index=True)

if summary_df["over_capacity"].any():
    st.error("Alerta de Capacidad: Una o más líneas exceden las horas disponibles del escenario.")

st.subheader("Diagrama de Gantt Determinístico (Horas y Días de Producción)")

# Estado de escala del eje X (1.0 = ajuste automático al largo de las barras)
zoom_key = f"gantt_zoom_{id_scenario}"
if zoom_key not in st.session_state:
    st.session_state[zoom_key] = 1.0

c_z1, c_z2, c_z3, c_z4 = st.columns([1, 1, 1, 3])
with c_z1:
    if st.button("➕ Acercar (Zoom In)", use_container_width=True):
        st.session_state[zoom_key] = max(0.2, round(st.session_state[zoom_key] * 0.75, 3))
with c_z2:
    if st.button("➖ Alejar (Zoom Out)", use_container_width=True):
        st.session_state[zoom_key] = min(10.0, round(st.session_state[zoom_key] * 1.35, 3))
with c_z3:
    if st.button("🔄 Autoajustar Barras", use_container_width=True):
        st.session_state[zoom_key] = 1.0
with c_z4:
    show_horizon = st.checkbox("Mostrar límite de capacidad total del escenario", value=False)

base_max_x = max(max_bar_hr * 1.05, 1.0)
x_max = base_max_x * st.session_state[zoom_key]
if show_horizon:
    x_max = max(x_max, available_hours * 1.02)

# Construcción de marcas y etiquetas del eje X secundario (Días)
total_days_visible = max(1, math.ceil(x_max / hours_per_day))
day_ticks_df = pd.DataFrame(
    [
        {
            "boundary_hr": d * hours_per_day,
            "mid_hr": (d + 0.5) * hours_per_day,
            "day_label": f"Día {d + 1}",
        }
        for d in range(total_days_visible)
        if (d * hours_per_day) <= x_max
    ]
)

zoom_pan = alt.selection_interval(bind="scales", encodings=["x"])

x_scale = alt.Scale(domain=[0, x_max], clamp=False)

bars = (
    alt.Chart(schedule_df)
    .mark_bar(stroke="black", strokeWidth=0.6)
    .encode(
        x=alt.X(
            "start_hr:Q",
            scale=x_scale,
            axis=alt.Axis(title="Tiempo Acumulado (Horas)", orient="bottom"),
        ),
        x2="end_hr:Q",
        y=alt.Y("line_id:N", title="Línea de Producción"),
        color=alt.Color("product_id:N", title="Modelo"),
        tooltip=[
            alt.Tooltip("sequence_order:Q", title="Secuencia"),
            alt.Tooltip("line_id:N", title="Línea"),
            alt.Tooltip("product_id:N", title="Modelo"),
            alt.Tooltip("quantity:Q", title="Cantidad"),
            alt.Tooltip("uph:Q", title="UPH"),
            alt.Tooltip("start_hr:Q", title="Inicio (h)"),
            alt.Tooltip("end_hr:Q", title="Fin (h)"),
            alt.Tooltip("duration_hr:Q", title="Duración (h)"),
            alt.Tooltip("day_span:N", title="Jornada Producción"),
        ],
    )
    .add_params(zoom_pan)
)

# Eje X secundario superior con escala en Días + divisores verticales de jornada
day_rules = (
    alt.Chart(day_ticks_df)
    .mark_rule(color="#888888", strokeDash=[3, 3], opacity=0.55)
    .encode(
        x=alt.X(
            "boundary_hr:Q",
            scale=x_scale,
            axis=alt.Axis(
                title="Calendario de Producción (Días)",
                orient="top",
                values=day_ticks_df["mid_hr"].tolist(),
                labelExpr=f"'Día ' + (floor(datum.value / {hours_per_day}) + 1)",
                tickSize=0,
            ),
        )
    )
)

layers = [day_rules, bars]

if show_horizon:
    cap_df = pd.DataFrame({"available_hours": [available_hours]})
    capacity_rule = (
        alt.Chart(cap_df)
        .mark_rule(color="red", strokeDash=[5, 5], size=2)
        .encode(x=alt.X("available_hours:Q", scale=x_scale))
    )
    layers.append(capacity_rule)

chart = (
    alt.layer(*layers)
    .resolve_scale(x="shared")
    .properties(height=320)
)

st.altair_chart(chart, use_container_width=True)

st.subheader("Detalle Secuencial Calculado")
st.dataframe(schedule_df, use_container_width=True, hide_index=True)
""",
}

for rel_path, content in FILES.items():
    target = PROJECT_ROOT / rel_path
    with open(target, "w", encoding="utf-8") as f:
        f.write(content.strip() + "\n")
    print(f"[OK] Actualizado: {target}")
