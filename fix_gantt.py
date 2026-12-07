code = '''import math, sys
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
    st.stop()
scen_map = {f"{r['id_scenario']} - {r['scenario_name']}": int(r["id_scenario"]) for _, r in scen_df.iterrows()}
id_scenario = scen_map[st.selectbox("Escenario a Auditar", list(scen_map.keys()))]
schedule_df, summary_df, meta = gantt_srv.build_deterministic_schedule(id_scenario)
if schedule_df.empty:
    st.info("Sin órdenes en el MPS.")
    st.stop()

hours_per_day = meta["hours_per_day"]
available_hours = meta["available_hours"]
max_bar_hr = float(schedule_df["end_hr"].max())
st.caption(f"Jornada: {meta['shifts_per_day']} turno(s) x {meta['hours_per_shift']} h = {hours_per_day:.2f} h/día | Horizonte: {meta['days_to_simulate']} días ({available_hours:.2f} h)")
st.dataframe(summary_df, use_container_width=True, hide_index=True)

zoom_key = f"gantt_zoom_{id_scenario}"
st.session_state.setdefault(zoom_key, 1.0)
c1, c2, c3, c4 = st.columns([1, 1, 1, 3])
if c1.button("Acercar (+)"): st.session_state[zoom_key] = max(0.2, round(st.session_state[zoom_key] * 0.75, 3))
if c2.button("Alejar (-)"): st.session_state[zoom_key] = min(10.0, round(st.session_state[zoom_key] * 1.35, 3))
if c3.button("Autoajustar"): st.session_state[zoom_key] = 1.0
show_horizon = c4.checkbox("Mostrar límite total", value=False)

x_max = max(max_bar_hr * 1.05, 1.0) * st.session_state[zoom_key]
if show_horizon: x_max = max(x_max, available_hours * 1.02)

days_vis = max(1, math.ceil(x_max / hours_per_day))
day_df = pd.DataFrame([{"b_hr": d * hours_per_day, "m_hr": (d + 0.5) * hours_per_day} for d in range(days_vis) if d * hours_per_day <= x_max])
x_scale = alt.Scale(domain=[0, x_max], clamp=False)
zoom_pan = alt.selection_interval(bind="scales", encodings=["x"])

bars = alt.Chart(schedule_df).mark_bar(stroke="black", strokeWidth=0.6).encode(
    x=alt.X("start_hr:Q", scale=x_scale, axis=alt.Axis(title="Tiempo Acumulado (Horas)", orient="bottom")),
    x2="end_hr:Q", y=alt.Y("line_id:N", title="Línea"), color=alt.Color("product_id:N", title="Modelo"),
    tooltip=["sequence_order", "line_id", "product_id", "quantity", "uph", "start_hr", "end_hr", "day_span"]
).add_params(zoom_pan)

day_rules = alt.Chart(day_df).mark_rule(color="#888888", strokeDash=[3, 3], opacity=0.55).encode(
    x=alt.X("b_hr:Q", scale=x_scale, axis=alt.Axis(title="Calendario (Días)", orient="top", values=day_df["m_hr"].tolist(), labelExpr=f"'Día ' + (floor(datum.value / {hours_per_day}) + 1)", tickSize=0))
)

layers = [day_rules, bars]
if show_horizon:
    layers.append(alt.Chart(pd.DataFrame({"h": [available_hours]})).mark_rule(color="red", strokeDash=[5, 5], size=2).encode(x=alt.X("h:Q", scale=x_scale)))

st.altair_chart(alt.layer(*layers).resolve_scale(x="shared").properties(height=320), use_container_width=True)
st.dataframe(schedule_df, use_container_width=True, hide_index=True)
'''
with open("/home/runner/workspace/topmount_simulator/app/pages/06_gantt_preview.py", "w", encoding="utf-8") as f:
    f.write(code)
print("ARCHIVO_REESCRITO_OK")
