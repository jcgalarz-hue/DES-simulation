from pathlib import Path

PROJECT_ROOT = Path("/home/runner/workspace/topmount_simulator")

FILES = {
    "services/ticket_generator.py": '''import math
from typing import Dict, List, Tuple
import pandas as pd
from db.db_manager import DatabaseManager
from services.gantt_service import GanttService


class TicketGeneratorService:
    def __init__(self, db: DatabaseManager):
        self.db = db
        self.gantt_srv = GanttService(db)

    @staticmethod
    def _allocate_integer_hamilton(exact_shares: Dict[int, float], total_int: int) -> Dict[int, int]:
        """Reparte un entero total entre días conservando la suma exacta mediante el método del mayor resto."""
        if not exact_shares or total_int <= 0:
            return {}
        floors = {d: math.floor(val) for d, val in exact_shares.items()}
        remainder = int(round(total_int - sum(floors.values())))
        sorted_days = sorted(
            exact_shares.keys(),
            key=lambda d: (exact_shares[d] - floors[d], -d),
            reverse=True,
        )
        for i in range(max(0, remainder)):
            floors[sorted_days[i % len(sorted_days)]] += 1
        return {d: q for d, q in floors.items() if q > 0}

    def compute_daily_mps_demand(self, id_scenario: int) -> pd.DataFrame:
        """Intersecta los tramos horarios del Gantt con los límites de jornada diaria."""
        schedule_df, _, meta = self.gantt_srv.build_deterministic_schedule(id_scenario)
        if schedule_df.empty:
            return pd.DataFrame()

        h_day = float(meta["hours_per_day"])
        daily_records: List[Dict] = []

        for _, row in schedule_df.iterrows():
            start_hr = float(row["start_hr"])
            end_hr = float(row["end_hr"])
            qty_seg = int(round(float(row["quantity"])))
            dur_hr = end_hr - start_hr
            if dur_hr <= 0 or qty_seg <= 0:
                continue

            d_start = math.floor(start_hr / h_day)
            d_end = math.floor(max(start_hr, end_hr - 1e-9) / h_day)
            exact_shares: Dict[int, float] = {}

            for d in range(d_start, d_end + 1):
                win_start = d * h_day
                win_end = (d + 1) * h_day
                overlap = max(0.0, min(end_hr, win_end) - max(start_hr, win_start))
                if overlap > 0:
                    exact_shares[d + 1] = qty_seg * (overlap / dur_hr)

            int_alloc = self._allocate_integer_hamilton(exact_shares, qty_seg)
            for prod_day, day_qty in sorted(int_alloc.items()):
                daily_records.append(
                    {
                        "production_day": int(prod_day),
                        "line_id": str(row["line_id"]),
                        "sequence_order": int(row["sequence_order"]),
                        "product_id": str(row["product_id"]),
                        "micro_batch_size": int(row["micro_batch_size"]),
                        "daily_qty": int(day_qty),
                    }
                )

        if not daily_records:
            return pd.DataFrame()

        df_daily = pd.DataFrame(daily_records)
        agg_df = (
            df_daily.groupby(["production_day", "line_id", "sequence_order", "product_id"], as_index=False)
            .agg(
                daily_qty=("daily_qty", "sum"),
                micro_batch_size=("micro_batch_size", "max"),
            )
            .sort_values(["production_day", "line_id", "sequence_order"])
            .reset_index(drop=True)
        )
        return agg_df

    def generate_tickets_for_scenario(self, id_scenario: int) -> Tuple[bool, str, int]:
        """Explosiona la demanda diaria contra critical_bom y pobla machine_execution_queue."""
        daily_df = self.compute_daily_mps_demand(id_scenario)
        if daily_df.empty:
            return False, "No existe demanda programada en el Plan Maestro para este escenario.", 0

        bom_df = self.db.fetch_df(
            '''
            SELECT
                cb.product_id,
                cb.component_id,
                cb.machine_id,
                cb.quantity_required,
                bm.dispatch_policy
            FROM critical_bom cb
            JOIN bottleneck_machines bm ON cb.machine_id = bm.machine_id
            '''
        )
        if bom_df.empty:
            return False, "La tabla critical_bom está vacía. Configure componentes críticos en la página 07.", 0

        merged = daily_df.merge(bom_df, on="product_id", how="inner")
        if merged.empty:
            return False, "Ningún modelo del MPS actual tiene componentes asociados en critical_bom.", 0

        merged["req_tickets"] = (merged["daily_qty"] * merged["quantity_required"]).round().astype(int)
        merged = merged[merged["req_tickets"] > 0].copy()

        tickets_to_insert: List[Tuple] = []

        for (machine_id, prod_day), grp in merged.groupby(["machine_id", "production_day"], sort=True):
            policy = str(grp["dispatch_policy"].iloc[0])
            grp_sorted = grp.sort_values(["line_id", "sequence_order", "component_id"]).reset_index(drop=True)

            seq_idx = 1
            if policy == "BATCH_GROUPED":
                for _, r in grp_sorted.iterrows():
                    count = int(r["req_tickets"])
                    for _ in range(count):
                        tickets_to_insert.append(
                            (
                                id_scenario,
                                int(prod_day),
                                str(machine_id),
                                str(r["component_id"]),
                                str(r["product_id"]),
                                seq_idx,
                            )
                        )
                        seq_idx += 1
            else:
                # CYCLIC_MICRO_BATCH: intercalado cíclico por tamaño de micro_batch_size
                streams = []
                for _, r in grp_sorted.iterrows():
                    streams.append(
                        {
                            "component_id": str(r["component_id"]),
                            "source_product_id": str(r["product_id"]),
                            "rem": int(r["req_tickets"]),
                            "batch": max(1, int(r["micro_batch_size"])),
                        }
                    )

                while any(s["rem"] > 0 for s in streams):
                    for s in streams:
                        if s["rem"] <= 0:
                            continue
                        take = min(s["rem"], s["batch"])
                        for _ in range(take):
                            tickets_to_insert.append(
                                (
                                    id_scenario,
                                    int(prod_day),
                                    str(machine_id),
                                    s["component_id"],
                                    s["source_product_id"],
                                    seq_idx,
                                )
                            )
                            seq_idx += 1
                        s["rem"] -= take

        try:
            with self.db.get_connection() as conn:
                cur = conn.cursor()
                cur.execute("DELETE FROM machine_execution_queue WHERE id_scenario = ?", (id_scenario,))
                cur.executemany(
                    '''
                    INSERT INTO machine_execution_queue (
                        id_scenario, production_day, machine_id, component_id, source_product_id, sequence_index
                    ) VALUES (?, ?, ?, ?, ?, ?)
                    ''',
                    tickets_to_insert,
                )
                conn.commit()
            return True, f"Cola generada exitosamente: {len(tickets_to_insert)} tickets discretos.", len(tickets_to_insert)
        except Exception as e:
            return False, f"Error al generar cola de tickets: {e}", 0

    def get_workload_summary(self, id_scenario: int) -> pd.DataFrame:
        """Calcula tickets totales, cambios de modelo (setups) y tiempo requerido por máquina y día."""
        q_df = self.db.fetch_df(
            '''
            SELECT
                q.production_day,
                q.machine_id,
                bm.machine_type,
                bm.dispatch_policy,
                q.component_id,
                q.sequence_index
            FROM machine_execution_queue q
            JOIN bottleneck_machines bm ON q.machine_id = bm.machine_id
            WHERE q.id_scenario = ?
            ORDER BY q.machine_id, q.production_day, q.sequence_index
            ''',
            (id_scenario,),
        )
        if q_df.empty:
            return pd.DataFrame()

        single_df = self.db.fetch_df(
            "SELECT machine_id, component_id, cycle_time_sec, setup_time_sec FROM single_station_params WHERE id_scenario = ?",
            (id_scenario,),
        )
        single_map = {
            (r["machine_id"], r["component_id"]): (float(r["cycle_time_sec"]), float(r["setup_time_sec"]))
            for _, r in single_df.iterrows()
        }

        line_df = self.db.fetch_df(
            '''
            SELECT machine_id, component_id, MAX(cycle_time_sec) AS bottleneck_tc, SUM(setup_time_sec) AS total_setup
            FROM line_station_params
            WHERE id_scenario = ?
            GROUP BY machine_id, component_id
            ''',
            (id_scenario,),
        )
        line_map = {
            (r["machine_id"], r["component_id"]): (float(r["bottleneck_tc"]), float(r["total_setup"]))
            for _, r in line_df.iterrows()
        }

        rows = []
        for (m_id, p_day), grp in q_df.groupby(["machine_id", "production_day"], sort=True):
            m_type = str(grp["machine_type"].iloc[0])
            policy = str(grp["dispatch_policy"].iloc[0])
            comps = grp["component_id"].tolist()
            total_tickets = len(comps)
            changeovers = sum(1 for i in range(1, len(comps)) if comps[i] != comps[i - 1])

            run_sec = 0.0
            setup_sec = 0.0
            missing_params = False
            t_map = single_map if m_type == "SINGLE_STATION" else line_map

            for idx, c_id in enumerate(comps):
                params = t_map.get((m_id, c_id))
                if params is None:
                    missing_params = True
                    continue
                tc, stp = params
                run_sec += tc
                if idx > 0 and comps[idx] != comps[idx - 1]:
                    setup_sec += stp

            rows.append(
                {
                    "production_day": int(p_day),
                    "machine_id": m_id,
                    "dispatch_policy": policy,
                    "total_tickets": total_tickets,
                    "model_changeovers": changeovers,
                    "run_hours": round(run_sec / 3600.0, 3),
                    "setup_hours": round(setup_sec / 3600.0, 3),
                    "total_hours": round((run_sec + setup_sec) / 3600.0, 3),
                    "params_complete": not missing_params,
                }
            )

        return pd.DataFrame(rows)
''',

    "app/pages/07_bottleneck_bom.py": '''import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

import pandas as pd
import streamlit as st
from db.db_manager import DatabaseManager

st.set_page_config(page_title="BOM Crítico y Cuellos de Botella", layout="wide")
st.title("07. Áreas Cuello de Botella, BOM Crítico y Tiempos de Proceso")

db = DatabaseManager()

scen_df = db.fetch_df("SELECT id_scenario, scenario_name FROM sim_scenarios ORDER BY id_scenario")
if scen_df.empty:
    st.warning("Cree primero un escenario en la pestaña 03.")
    st.stop()

scen_map = {f"{r['id_scenario']} - {r['scenario_name']}": int(r["id_scenario"]) for _, r in scen_df.iterrows()}
id_scenario = scen_map[st.selectbox("Escenario de Configuración", list(scen_map.keys()))]

tab_mach, tab_bom, tab_single, tab_line = st.tabs(
    [
        "1. Máquinas Cuello de Botella",
        "2. BOM Crítico (critical_bom)",
        "3. Tiempos Estación Única",
        "4. Tiempos Línea Multi-Estación (Rolformado)",
    ]
)

# --- TAB 1: MÁQUINAS ---
with tab_mach:
    st.subheader("Catálogo de Áreas / Máquinas Cuello de Botella")
    mach_df = db.fetch_df("SELECT machine_id, description, machine_type, dispatch_policy FROM bottleneck_machines ORDER BY machine_id")
    ed_mach = st.data_editor(
        mach_df,
        num_rows="dynamic",
        use_container_width=True,
        hide_index=True,
        column_config={
            "machine_id": st.column_config.TextColumn("Código Máquina*", required=True),
            "description": st.column_config.TextColumn("Descripción"),
            "machine_type": st.column_config.SelectboxColumn(
                "Arquitectura*",
                options=["SINGLE_STATION", "MULTI_STATION_LINE"],
                default="SINGLE_STATION",
                required=True,
            ),
            "dispatch_policy": st.column_config.SelectboxColumn(
                "Regla de Cola*",
                options=["BATCH_GROUPED", "CYCLIC_MICRO_BATCH"],
                default="BATCH_GROUPED",
                required=True,
            ),
        },
        key="ed_bottleneck_machines",
    )
    if st.button("Guardar Máquinas", type="primary"):
        clean = ed_mach.dropna(subset=["machine_id", "machine_type", "dispatch_policy"]).copy()
        clean["machine_id"] = clean["machine_id"].str.strip().str.upper()
        ok, msg = db.sync_table("bottleneck_machines", clean, ["machine_id"], ["description", "machine_type", "dispatch_policy"])
        if ok:
            st.success(msg)
            st.rerun()
        else:
            st.error(msg)

# --- TAB 2: BOM CRÍTICO ---
with tab_bom:
    st.subheader("Explosión de Componentes Críticos por Modelo")
    prods = db.fetch_df("SELECT product_id FROM products ORDER BY product_id")["product_id"].tolist()
    machs = db.fetch_df("SELECT machine_id FROM bottleneck_machines ORDER BY machine_id")["machine_id"].tolist()

    if not prods or not machs:
        st.info("Debe existir al menos un producto y una máquina cuello de botella.")
    else:
        bom_df = db.fetch_df(
            "SELECT id_bom, product_id, component_id, machine_id, quantity_required FROM critical_bom ORDER BY product_id, machine_id"
        )
        ed_bom = st.data_editor(
            bom_df,
            num_rows="dynamic",
            use_container_width=True,
            hide_index=True,
            disabled=["id_bom"],
            column_config={
                "id_bom": st.column_config.NumberColumn("ID", format="%d"),
                "product_id": st.column_config.SelectboxColumn("Producto Final*", options=prods, required=True),
                "component_id": st.column_config.TextColumn("Componente Crítico*", required=True),
                "machine_id": st.column_config.SelectboxColumn("Máquina Fabricación*", options=machs, required=True),
                "quantity_required": st.column_config.NumberColumn("Cant. por Unidad*", min_value=0.01, step=0.5, default=1.0, required=True),
            },
            key="ed_critical_bom",
        )
        if st.button("Guardar BOM Crítico", type="primary"):
            clean = ed_bom.dropna(subset=["product_id", "component_id", "machine_id", "quantity_required"]).copy()
            clean["component_id"] = clean["component_id"].str.strip().str.upper()
            ok, msg = db.sync_table(
                "critical_bom",
                clean,
                ["id_bom"],
                ["product_id", "component_id", "machine_id", "quantity_required"],
                auto_pk=True,
            )
            if ok:
                st.success(msg)
                st.rerun()
            else:
                st.error(msg)

# --- TAB 3: ESTACIÓN ÚNICA ---
with tab_single:
    st.subheader("Tiempos de Ciclo y Set-up (Termoformado / Inyección)")
    single_machs = db.fetch_df(
        "SELECT machine_id FROM bottleneck_machines WHERE machine_type = 'SINGLE_STATION' ORDER BY machine_id"
    )["machine_id"].tolist()
    comps = db.fetch_df("SELECT DISTINCT component_id FROM critical_bom ORDER BY component_id")["component_id"].tolist()

    if not single_machs or not comps:
        st.info("Configure primero máquinas SINGLE_STATION y componentes en critical_bom.")
    else:
        sp_df = db.fetch_df(
            '''
            SELECT id_param, machine_id, component_id, cycle_time_sec, setup_time_sec
            FROM single_station_params
            WHERE id_scenario = ?
            ORDER BY machine_id, component_id
            ''',
            (id_scenario,),
        )
        ed_sp = st.data_editor(
            sp_df,
            num_rows="dynamic",
            use_container_width=True,
            hide_index=True,
            disabled=["id_param"],
            column_config={
                "id_param": st.column_config.NumberColumn("ID", format="%d"),
                "machine_id": st.column_config.SelectboxColumn("Máquina*", options=single_machs, required=True),
                "component_id": st.column_config.SelectboxColumn("Componente*", options=comps, required=True),
                "cycle_time_sec": st.column_config.NumberColumn("Tc (seg)*", min_value=0.1, step=0.5, required=True),
                "setup_time_sec": st.column_config.NumberColumn("Set-up Cambio Modelo (seg)*", min_value=0.0, step=10.0, default=0.0, required=True),
            },
            key=f"ed_single_{id_scenario}",
        )
        if st.button("Guardar Tiempos Estación Única", type="primary"):
            clean = ed_sp.dropna(subset=["machine_id", "component_id", "cycle_time_sec"]).copy()
            clean["id_scenario"] = id_scenario
            clean["setup_time_sec"] = clean["setup_time_sec"].fillna(0.0)
            ok, msg = db.sync_table(
                "single_station_params",
                clean,
                ["id_param"],
                ["id_scenario", "machine_id", "component_id", "cycle_time_sec", "setup_time_sec"],
                auto_pk=True,
                scope_where="id_scenario = ?",
                scope_params=(id_scenario,),
            )
            if ok:
                st.success(msg)
                st.rerun()
            else:
                st.error(msg)

# --- TAB 4: LÍNEA MULTI-ESTACIÓN ---
with tab_line:
    st.subheader("Tiempos por Estación de Conformado y Set-up Cíclico (Rolformado)")
    line_machs = db.fetch_df(
        "SELECT machine_id FROM bottleneck_machines WHERE machine_type = 'MULTI_STATION_LINE' ORDER BY machine_id"
    )["machine_id"].tolist()
    comps = db.fetch_df("SELECT DISTINCT component_id FROM critical_bom ORDER BY component_id")["component_id"].tolist()

    if not line_machs or not comps:
        st.info("Configure primero máquinas MULTI_STATION_LINE y componentes en critical_bom.")
    else:
        lp_df = db.fetch_df(
            '''
            SELECT id_station_param, machine_id, station_step, station_name, component_id, cycle_time_sec, setup_time_sec
            FROM line_station_params
            WHERE id_scenario = ?
            ORDER BY machine_id, component_id, station_step
            ''',
            (id_scenario,),
        )
        ed_lp = st.data_editor(
            lp_df,
            num_rows="dynamic",
            use_container_width=True,
            hide_index=True,
            disabled=["id_station_param"],
            column_config={
                "id_station_param": st.column_config.NumberColumn("ID", format="%d"),
                "machine_id": st.column_config.SelectboxColumn("Línea Máquina*", options=line_machs, required=True),
                "station_step": st.column_config.NumberColumn("Paso Estación*", min_value=1, step=1, default=1, required=True),
                "station_name": st.column_config.TextColumn("Nombre Estación*", required=True),
                "component_id": st.column_config.SelectboxColumn("Componente*", options=comps, required=True),
                "cycle_time_sec": st.column_config.NumberColumn("Tc Estación (seg)*", min_value=0.1, step=0.5, required=True),
                "setup_time_sec": st.column_config.NumberColumn("Set-up Cambio Modelo (seg)*", min_value=0.0, step=1.0, default=0.0, required=True),
            },
            key=f"ed_line_{id_scenario}",
        )
        if st.button("Guardar Tiempos Multi-Estación", type="primary"):
            clean = ed_lp.dropna(subset=["machine_id", "station_step", "station_name", "component_id", "cycle_time_sec"]).copy()
            clean["id_scenario"] = id_scenario
            clean["station_name"] = clean["station_name"].str.strip().str.upper()
            clean["setup_time_sec"] = clean["setup_time_sec"].fillna(0.0)
            ok, msg = db.sync_table(
                "line_station_params",
                clean,
                ["id_station_param"],
                ["id_scenario", "machine_id", "station_step", "station_name", "component_id", "cycle_time_sec", "setup_time_sec"],
                auto_pk=True,
                scope_where="id_scenario = ?",
                scope_params=(id_scenario,),
            )
            if ok:
                st.success(msg)
                st.rerun()
            else:
                st.error(msg)
''',

    "app/pages/08_execution_tickets.py": '''import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

import streamlit as st
from db.db_manager import DatabaseManager
from services.ticket_generator import TicketGeneratorService

st.set_page_config(page_title="Cola de Tickets de Ejecución", layout="wide")
st.title("08. Generación de Tickets de Ejecución (machine_execution_queue)")

db = DatabaseManager()
t_gen = TicketGeneratorService(db)

scen_df = db.fetch_df("SELECT id_scenario, scenario_name FROM sim_scenarios ORDER BY id_scenario")
if scen_df.empty:
    st.warning("No existen escenarios creados.")
    st.stop()

scen_map = {f"{r['id_scenario']} - {r['scenario_name']}": int(r["id_scenario"]) for _, r in scen_df.iterrows()}
id_scenario = scen_map[st.selectbox("Escenario de Simulación", list(scen_map.keys()))]

c_btn, c_info = st.columns([2, 4])
if c_btn.button("Generar / Regenerar Tickets desde MPS", type="primary"):
    ok, msg, _ = t_gen.generate_tickets_for_scenario(id_scenario)
    if ok:
        st.success(msg)
    else:
        st.error(msg)

with st.expander("1. Demanda Diaria Particionada del MPS (Método Conservativo de Hamilton)", expanded=False):
    daily_mps = t_gen.compute_daily_mps_demand(id_scenario)
    if daily_mps.empty:
        st.info("Sin registros en el Plan Maestro.")
    else:
        st.dataframe(daily_mps, use_container_width=True, hide_index=True)

st.subheader("2. Resumen de Carga, Cambios de Modelo (Set-ups) y Horas Requeridas")
workload_df = t_gen.get_workload_summary(id_scenario)
if workload_df.empty:
    st.info("Aún no se han generado tickets para este escenario. Presione el botón superior.")
    st.stop()

st.dataframe(workload_df, use_container_width=True, hide_index=True)
if not workload_df["params_complete"].all():
    st.warning("Existen componentes sin tiempos de ciclo configurados en la pestaña 07 (el cálculo de horas está parcial).")

st.subheader("3. Auditoría de Cola Discreta Unitaria (machine_execution_queue)")
f1, f2 = st.columns(2)
machines_avail = ["TODAS"] + sorted(workload_df["machine_id"].unique().tolist())
days_avail = ["TODOS"] + sorted(workload_df["production_day"].unique().tolist())

sel_mach = f1.selectbox("Filtrar por Máquina", machines_avail)
sel_day = f2.selectbox("Filtrar por Día de Producción", days_avail)

query = '''
    SELECT
        id_ticket,
        production_day,
        machine_id,
        sequence_index,
        component_id,
        source_product_id,
        status,
        programmed_defect,
        is_rework
    FROM machine_execution_queue
    WHERE id_scenario = ?
'''
params = [id_scenario]
if sel_mach != "TODAS":
    query += " AND machine_id = ?"
    params.append(sel_mach)
if sel_day != "TODOS":
    query += " AND production_day = ?"
    params.append(int(sel_day))
query += " ORDER BY machine_id, production_day, sequence_index LIMIT 5000"

queue_df = db.fetch_df(query, tuple(params))
st.caption(f"Mostrando {len(queue_df)} tickets (límite de vista: 5,000 filas).")
st.dataframe(queue_df, use_container_width=True, hide_index=True)
''',
}

for rel_path, content in FILES.items():
    target = PROJECT_ROOT / rel_path
    target.write_text(content.strip() + "\n", encoding="utf-8")
    print(f"[OK] Desplegado: {target}")
