import os
from pathlib import Path

PROJECT_ROOT = Path("topmount_simulator")

# Definición de archivos y su contenido completo
FILES_CONTENT = {
    "run_streamlit.sh": """#!/bin/bash
export PYTHONPATH="${PYTHONPATH}:$(pwd)/topmount_simulator"
streamlit run topmount_simulator/app/streamlit_app.py --server.port 5000 --server.address 0.0.0.0
""",

    "config/settings.py": """from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
DB_PATH = BASE_DIR / "db" / "parametros.db"

BATCH_MULTIPLE = 50
VALID_SCENARIO_STATUSES = ("DRAFT", "VALIDATED", "ACTIVE", "ARCHIVED")
""",

    "db/schema.sql": """PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS products(
    product_id TEXT PRIMARY KEY,
    description TEXT,
    family TEXT,
    volume_lt REAL
);

CREATE TABLE IF NOT EXISTS production_lines(
    line_id TEXT PRIMARY KEY,
    description TEXT
);

CREATE TABLE IF NOT EXISTS sim_scenarios(
    id_scenario INTEGER PRIMARY KEY AUTOINCREMENT,
    scenario_name TEXT NOT NULL UNIQUE,
    description TEXT,
    shifts_per_day INTEGER NOT NULL DEFAULT 1,
    hours_per_shift REAL NOT NULL DEFAULT 8,
    days_to_simulate INTEGER NOT NULL DEFAULT 30,
    warmup_days INTEGER NOT NULL DEFAULT 0,
    random_seed INTEGER DEFAULT 12345,
    status TEXT NOT NULL DEFAULT 'DRAFT'
        CHECK(status IN ('DRAFT','VALIDATED','ACTIVE','ARCHIVED'))
);

CREATE TABLE IF NOT EXISTS line_product_parameters(
    id_parameter INTEGER PRIMARY KEY AUTOINCREMENT,
    id_scenario INTEGER NOT NULL,
    line_id TEXT NOT NULL,
    product_id TEXT NOT NULL,
    cycle_time_sec REAL NOT NULL CHECK(cycle_time_sec > 0),
    FOREIGN KEY(id_scenario) REFERENCES sim_scenarios(id_scenario),
    FOREIGN KEY(line_id) REFERENCES production_lines(line_id),
    FOREIGN KEY(product_id) REFERENCES products(product_id),
    UNIQUE(id_scenario, line_id, product_id)
);

CREATE TABLE IF NOT EXISTS production_master_plan(
    id_plan INTEGER PRIMARY KEY AUTOINCREMENT,
    id_scenario INTEGER NOT NULL,
    sequence_order INTEGER NOT NULL,
    product_id TEXT NOT NULL,
    assigned_line_id TEXT,
    quantity INTEGER NOT NULL,
    FOREIGN KEY(id_scenario) REFERENCES sim_scenarios(id_scenario),
    FOREIGN KEY(product_id) REFERENCES products(product_id),
    FOREIGN KEY(assigned_line_id) REFERENCES production_lines(line_id)
);
""",

    "db/db_manager.py": """import sqlite3
from pathlib import Path
from typing import Any, Optional, Tuple
import pandas as pd
from config.settings import DB_PATH


class DatabaseManager:
    def __init__(self, db_path: Path = DB_PATH):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def get_connection(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path)
        conn.execute("PRAGMA foreign_keys = ON;")
        return conn

    def _init_schema(self) -> None:
        schema_path = self.db_path.parent / "schema.sql"
        if schema_path.exists():
            with open(schema_path, "r", encoding="utf-8") as f:
                ddl = f.read()
            with self.get_connection() as conn:
                conn.executescript(ddl)

    def fetch_df(self, query: str, params: Tuple[Any, ...] = ()) -> pd.DataFrame:
        with self.get_connection() as conn:
            return pd.read_sql_query(query, conn, params=params)

    def execute_query(self, query: str, params: Tuple[Any, ...] = ()) -> Tuple[bool, str]:
        try:
            with self.get_connection() as conn:
                conn.execute(query, params)
                conn.commit()
            return True, "Operación ejecutada correctamente."
        except sqlite3.IntegrityError as e:
            return False, f"Error de integridad referencial o unicidad: {e}"
        except sqlite3.Error as e:
            return False, f"Error de base de datos SQLite: {e}"

    def get_table_counts(self) -> pd.DataFrame:
        tables = [
            "products",
            "production_lines",
            "sim_scenarios",
            "line_product_parameters",
            "production_master_plan",
        ]
        counts = []
        with self.get_connection() as conn:
            cursor = conn.cursor()
            for table in tables:
                cursor.execute(f"SELECT COUNT(*) FROM {table}")
                count = cursor.fetchone()[0]
                counts.append({"Tabla": table, "Registros": count})
        return pd.DataFrame(counts)
""",

    "services/planning_engine.py": """from typing import Tuple
from config.settings import BATCH_MULTIPLE
from db.db_manager import DatabaseManager


class PlanningEngine:
    def __init__(self, db: DatabaseManager):
        self.db = db

    @staticmethod
    def validate_batch_quantity(quantity: int) -> Tuple[bool, str]:
        if quantity <= 0:
            return False, "La cantidad debe ser estrictamente mayor a 0."
        if quantity % BATCH_MULTIPLE != 0:
            return False, f"La cantidad ({quantity}) debe ser múltiplo exacto de {BATCH_MULTIPLE} unidades."
        return True, "Cantidad válida."

    def validate_cycle_time_exists(
        self, id_scenario: int, line_id: str, product_id: str
    ) -> Tuple[bool, str]:
        query = '''
            SELECT cycle_time_sec
            FROM line_product_parameters
            WHERE id_scenario = ? AND line_id = ? AND product_id = ?
        '''
        df = self.db.fetch_df(query, (id_scenario, line_id, product_id))
        if df.empty:
            return (
                False,
                f"No existe tiempo de ciclo definido para el producto '{product_id}' en la línea '{line_id}' bajo este escenario.",
            )
        return True, "Parámetro verificado."

    def get_next_sequence_order(self, id_scenario: int) -> int:
        query = "SELECT COALESCE(MAX(sequence_order), 0) + 1 AS next_seq FROM production_master_plan WHERE id_scenario = ?"
        df = self.db.fetch_df(query, (id_scenario,))
        return int(df["next_seq"].iloc[0])

    def normalize_sequence_orders(self, id_scenario: int) -> None:
        query = "SELECT id_plan FROM production_master_plan WHERE id_scenario = ? ORDER BY sequence_order ASC, id_plan ASC"
        df = self.db.fetch_df(query, (id_scenario,))
        for idx, row in df.iterrows():
            self.db.execute_query(
                "UPDATE production_master_plan SET sequence_order = ? WHERE id_plan = ?",
                (idx + 1, int(row["id_plan"])),
            )
""",

    "services/gantt_service.py": """from typing import Tuple
import pandas as pd
from db.db_manager import DatabaseManager


class GanttService:
    def __init__(self, db: DatabaseManager):
        self.db = db

    def build_deterministic_schedule(self, id_scenario: int) -> Tuple[pd.DataFrame, pd.DataFrame]:
        scen_df = self.db.fetch_df(
            "SELECT * FROM sim_scenarios WHERE id_scenario = ?", (id_scenario,)
        )
        if scen_df.empty:
            return pd.DataFrame(), pd.DataFrame()

        scen = scen_df.iloc[0]
        available_hours = float(
            scen["days_to_simulate"] * scen["shifts_per_day"] * scen["hours_per_shift"]
        )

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
            return pd.DataFrame(), pd.DataFrame()

        df = df.dropna(subset=["line_id", "cycle_time_sec"]).copy()
        if df.empty:
            return pd.DataFrame(), pd.DataFrame()

        df["duration_sec"] = df["quantity"] * df["cycle_time_sec"]
        df["duration_hr"] = df["duration_sec"] / 3600.0
        df["uph"] = 3600.0 / df["cycle_time_sec"]

        schedule_rows = []
        for line_id, group in df.groupby("line_id", sort=True):
            current_hr = 0.0
            for _, row in group.iterrows():
                start_hr = current_hr
                end_hr = start_hr + row["duration_hr"]
                schedule_rows.append(
                    {
                        "id_plan": row["id_plan"],
                        "sequence_order": row["sequence_order"],
                        "line_id": line_id,
                        "product_id": row["product_id"],
                        "product_desc": row["product_desc"],
                        "quantity": int(row["quantity"]),
                        "cycle_time_sec": float(row["cycle_time_sec"]),
                        "uph": round(float(row["uph"]), 2),
                        "start_hr": round(start_hr, 4),
                        "end_hr": round(end_hr, 4),
                        "duration_hr": round(float(row["duration_hr"]), 4),
                    }
                )
                current_hr = end_hr

        schedule_df = pd.DataFrame(schedule_rows)

        summary_df = (
            schedule_df.groupby("line_id", as_index=False)
            .agg(
                total_units=("quantity", "sum"),
                required_hours=("duration_hr", "sum"),
            )
        )
        summary_df["available_hours"] = available_hours
        summary_df["utilization_pct"] = (
            (summary_df["required_hours"] / available_hours) * 100.0
            if available_hours > 0
            else 0.0
        ).round(2)
        summary_df["over_capacity"] = summary_df["required_hours"] > available_hours

        return schedule_df, summary_df
""",

    "app/streamlit_app.py": """import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

import streamlit as st
from config.settings import DB_PATH
from db.db_manager import DatabaseManager

st.set_page_config(
    page_title="Topmount DES - Gestión de Parámetros",
    layout="wide",
)

st.title("Arquitectura de Datos — Simulación de Eventos Discretos")
st.markdown(f"**Base de datos activa:** `{DB_PATH}`")

db = DatabaseManager()

st.subheader("Auditoría de Tablas Base")
counts_df = db.get_table_counts()
st.dataframe(counts_df, use_container_width=True, hide_index=True)

st.markdown("---")
st.markdown(
    '''
    ### Flujo de Configuración Secuencial
    1. **01 Products**: Definir catálogo de modelos (`products`).
    2. **02 Production Lines**: Registrar líneas de manufactura (`production_lines`).
    3. **03 Scenarios**: Configurar horizontes de simulación, turnos y semillas (`sim_scenarios`).
    4. **04 Line Product Parameters**: Asignar tiempos de ciclo ($T_c$) por escenario, línea y modelo (`line_product_parameters`).
    5. **05 Master Plan**: Construir secuencia de producción en lotes múltiplos de 50 (`production_master_plan`).
    6. **06 Gantt Preview**: Auditar carga determinística y utilización teórica de capacidad.
    '''
)
""",

    "app/pages/01_products.py": """import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

import streamlit as st
from db.db_manager import DatabaseManager

st.set_page_config(page_title="Productos", layout="wide")
st.title("01. Catálogo de Modelos (products)")

db = DatabaseManager()

col1, col2 = st.columns([1, 2])

with col1:
    st.subheader("Registrar / Actualizar Modelo")
    with st.form("form_product", clear_on_submit=True):
        product_id = st.text_input("ID Producto (PK)*", placeholder="Ej. RI400").strip().upper()
        description = st.text_input("Descripción", placeholder="Ej. Refrigeradora Topmount 400L").strip()
        family = st.text_input("Familia", placeholder="Ej. TOPMOUNT").strip().upper()
        volume_lt = st.number_input("Volumen (Litros)", min_value=0.0, step=10.0, value=400.0)
        submitted = st.form_submit_button("Guardar Producto")

        if submitted:
            if not product_id:
                st.error("El campo 'product_id' es obligatorio.")
            else:
                query = '''
                    INSERT INTO products (product_id, description, family, volume_lt)
                    VALUES (?, ?, ?, ?)
                    ON CONFLICT(product_id) DO UPDATE SET
                        description = excluded.description,
                        family = excluded.family,
                        volume_lt = excluded.volume_lt
                '''
                ok, msg = db.execute_query(query, (product_id, description, family, volume_lt))
                if ok:
                    st.success(msg)
                else:
                    st.error(msg)

with col2:
    st.subheader("Modelos Registrados")
    df = db.fetch_df("SELECT * FROM products ORDER BY product_id")
    st.dataframe(df, use_container_width=True, hide_index=True)

    if not df.empty:
        st.markdown("#### Eliminar Modelo")
        del_id = st.selectbox("Seleccionar product_id a eliminar", df["product_id"].tolist())
        if st.button("Eliminar Producto Seleccionado", type="secondary"):
            ok, msg = db.execute_query("DELETE FROM products WHERE product_id = ?", (del_id,))
            if ok:
                st.success(msg)
                st.rerun()
            else:
                st.error(msg)
""",

    "app/pages/02_production_lines.py": """import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

import streamlit as st
from db.db_manager import DatabaseManager

st.set_page_config(page_title="Líneas de Producción", layout="wide")
st.title("02. Líneas de Producción (production_lines)")

db = DatabaseManager()

col1, col2 = st.columns([1, 2])

with col1:
    st.subheader("Registrar / Actualizar Línea")
    with st.form("form_line", clear_on_submit=True):
        line_id = st.text_input("ID Línea (PK)*", placeholder="Ej. LINEA_ENS_1").strip().upper()
        description = st.text_input("Descripción", placeholder="Ej. Línea Ensamble Principal 1").strip()
        submitted = st.form_submit_button("Guardar Línea")

        if submitted:
            if not line_id:
                st.error("El campo 'line_id' es obligatorio.")
            else:
                query = '''
                    INSERT INTO production_lines (line_id, description)
                    VALUES (?, ?)
                    ON CONFLICT(line_id) DO UPDATE SET
                        description = excluded.description
                '''
                ok, msg = db.execute_query(query, (line_id, description))
                if ok:
                    st.success(msg)
                else:
                    st.error(msg)

with col2:
    st.subheader("Líneas Registradas")
    df = db.fetch_df("SELECT * FROM production_lines ORDER BY line_id")
    st.dataframe(df, use_container_width=True, hide_index=True)

    if not df.empty:
        st.markdown("#### Eliminar Línea")
        del_id = st.selectbox("Seleccionar line_id a eliminar", df["line_id"].tolist())
        if st.button("Eliminar Línea Seleccionada", type="secondary"):
            ok, msg = db.execute_query("DELETE FROM production_lines WHERE line_id = ?", (del_id,))
            if ok:
                st.success(msg)
                st.rerun()
            else:
                st.error(msg)
""",

    "app/pages/03_scenarios.py": """import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

import streamlit as st
from config.settings import VALID_SCENARIO_STATUSES
from db.db_manager import DatabaseManager

st.set_page_config(page_title="Escenarios", layout="wide")
st.title("03. Escenarios de Simulación (sim_scenarios)")

db = DatabaseManager()

col1, col2 = st.columns([1, 2])

with col1:
    st.subheader("Crear Escenario")
    with st.form("form_scenario", clear_on_submit=True):
        scenario_name = st.text_input("Nombre Escenario (UNIQUE)*", placeholder="Ej. ESC_001_BASE").strip().upper()
        description = st.text_input("Descripción", placeholder="Ej. Producción estándar 2 turnos").strip()
        shifts_per_day = st.number_input("Turnos por día", min_value=1, max_value=4, value=1, step=1)
        hours_per_shift = st.number_input("Horas por turno", min_value=0.5, max_value=24.0, value=8.0, step=0.5)
        days_to_simulate = st.number_input("Días a simular", min_value=1, max_value=365, value=30, step=1)
        warmup_days = st.number_input("Días de calentamiento (Warmup)", min_value=0, max_value=60, value=0, step=1)
        random_seed = st.number_input("Semilla aleatoria (Seed)", min_value=1, value=12345, step=1)
        status = st.selectbox("Estado", VALID_SCENARIO_STATUSES, index=0)

        submitted = st.form_submit_button("Crear Escenario")
        if submitted:
            if not scenario_name:
                st.error("El nombre del escenario es obligatorio.")
            elif warmup_days >= days_to_simulate:
                st.error("Los días de calentamiento deben ser menores a los días totales a simular.")
            else:
                query = '''
                    INSERT INTO sim_scenarios (
                        scenario_name, description, shifts_per_day, hours_per_shift,
                        days_to_simulate, warmup_days, random_seed, status
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                '''
                ok, msg = db.execute_query(
                    query,
                    (
                        scenario_name,
                        description,
                        int(shifts_per_day),
                        float(hours_per_shift),
                        int(days_to_simulate),
                        int(warmup_days),
                        int(random_seed),
                        status,
                    ),
                )
                if ok:
                    st.success(msg)
                else:
                    st.error(msg)

with col2:
    st.subheader("Escenarios Configurados")
    df = db.fetch_df("SELECT * FROM sim_scenarios ORDER BY id_scenario")
    st.dataframe(df, use_container_width=True, hide_index=True)

    if not df.empty:
        st.markdown("#### Actualizar Estado o Eliminar")
        c_sel, c_stat = st.columns(2)
        with c_sel:
            scen_map = {f"{r['id_scenario']} - {r['scenario_name']}": r["id_scenario"] for _, r in df.iterrows()}
            selected_label = st.selectbox("Seleccionar Escenario", list(scen_map.keys()))
            selected_id = scen_map[selected_label]
        with c_stat:
            new_status = st.selectbox("Nuevo Estado", VALID_SCENARIO_STATUSES)

        b1, b2 = st.columns(2)
        with b1:
            if st.button("Actualizar Estado"):
                ok, msg = db.execute_query(
                    "UPDATE sim_scenarios SET status = ? WHERE id_scenario = ?",
                    (new_status, selected_id),
                )
                if ok:
                    st.success(msg)
                    st.rerun()
                else:
                    st.error(msg)
        with b2:
            if st.button("Eliminar Escenario", type="secondary"):
                ok, msg = db.execute_query("DELETE FROM sim_scenarios WHERE id_scenario = ?", (selected_id,))
                if ok:
                    st.success(msg)
                    st.rerun()
                else:
                    st.error(msg)
""",

    "app/pages/04_line_product_parameters.py": """import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

import streamlit as st
from db.db_manager import DatabaseManager

st.set_page_config(page_title="Tiempos de Ciclo", layout="wide")
st.title("04. Parámetros Línea-Producto (line_product_parameters)")

db = DatabaseManager()

scen_df = db.fetch_df("SELECT id_scenario, scenario_name FROM sim_scenarios ORDER BY id_scenario")
lines_df = db.fetch_df("SELECT line_id, description FROM production_lines ORDER BY line_id")
prod_df = db.fetch_df("SELECT product_id, description FROM products ORDER BY product_id")

if scen_df.empty or lines_df.empty or prod_df.empty:
    st.warning("Debe registrar al menos un escenario, una línea de producción y un producto antes de configurar parámetros.")
    st.stop()

scen_map = {f"{r['id_scenario']} - {r['scenario_name']}": int(r["id_scenario"]) for _, r in scen_df.iterrows()}
selected_scen_label = st.selectbox("Escenario Activo", list(scen_map.keys()))
id_scenario = scen_map[selected_scen_label]

col1, col2 = st.columns([1, 2])

with col1:
    st.subheader("Asignar Tiempo de Ciclo")
    with st.form("form_lpp", clear_on_submit=True):
        line_id = st.selectbox("Línea de Producción", lines_df["line_id"].tolist())
        product_id = st.selectbox("Modelo (Product ID)", prod_df["product_id"].tolist())
        cycle_time_sec = st.number_input(
            "Tiempo de Ciclo (segundos/unidad)*",
            min_value=0.1,
            value=36.0,
            step=0.5,
        )
        submitted = st.form_submit_button("Guardar Parámetro")

        if submitted:
            query = '''
                INSERT INTO line_product_parameters (id_scenario, line_id, product_id, cycle_time_sec)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(id_scenario, line_id, product_id) DO UPDATE SET
                    cycle_time_sec = excluded.cycle_time_sec
            '''
            ok, msg = db.execute_query(query, (id_scenario, line_id, product_id, float(cycle_time_sec)))
            if ok:
                st.success(msg)
            else:
                st.error(msg)

with col2:
    st.subheader("Matriz de Capacidad Configurada")
    query = '''
        SELECT
            lpp.id_parameter,
            lpp.line_id,
            lpp.product_id,
            p.description AS producto,
            lpp.cycle_time_sec,
            ROUND(3600.0 / lpp.cycle_time_sec, 2) AS uph_teorico
        FROM line_product_parameters lpp
        JOIN products p ON lpp.product_id = p.product_id
        WHERE lpp.id_scenario = ?
        ORDER BY lpp.line_id, lpp.product_id
    '''
    df = db.fetch_df(query, (id_scenario,))
    st.dataframe(df, use_container_width=True, hide_index=True)

    if not df.empty:
        del_param_id = st.selectbox("Seleccionar id_parameter a eliminar", df["id_parameter"].tolist())
        if st.button("Eliminar Parámetro", type="secondary"):
            ok, msg = db.execute_query("DELETE FROM line_product_parameters WHERE id_parameter = ?", (int(del_param_id),))
            if ok:
                st.success(msg)
                st.rerun()
            else:
                st.error(msg)
""",

    "app/pages/05_master_plan.py": """import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

import streamlit as st
from config.settings import BATCH_MULTIPLE
from db.db_manager import DatabaseManager
from services.planning_engine import PlanningEngine

st.set_page_config(page_title="Plan Maestro (MPS)", layout="wide")
st.title("05. Plan Maestro de Producción (production_master_plan)")

db = DatabaseManager()
engine = PlanningEngine(db)

scen_df = db.fetch_df("SELECT id_scenario, scenario_name FROM sim_scenarios ORDER BY id_scenario")
if scen_df.empty:
    st.warning("No existen escenarios creados.")
    st.stop()

scen_map = {f"{r['id_scenario']} - {r['scenario_name']}": int(r["id_scenario"]) for _, r in scen_df.iterrows()}
selected_scen_label = st.selectbox("Escenario de Planificación", list(scen_map.keys()))
id_scenario = scen_map[selected_scen_label]

valid_combos = db.fetch_df(
    '''
    SELECT DISTINCT line_id, product_id
    FROM line_product_parameters
    WHERE id_scenario = ?
    ORDER BY line_id, product_id
    ''',
    (id_scenario,),
)

if valid_combos.empty:
    st.warning("Configure primero tiempos de ciclo en '04_line_product_parameters' para este escenario.")
    st.stop()

col1, col2 = st.columns([1, 2])

with col1:
    st.subheader("Agregar Orden al MPS")
    lines_avail = sorted(valid_combos["line_id"].unique().tolist())
    selected_line = st.selectbox("Línea Asignada", lines_avail)
    prods_for_line = valid_combos[valid_combos["line_id"] == selected_line]["product_id"].tolist()

    with st.form("form_mps", clear_on_submit=True):
        selected_product = st.selectbox("Modelo (Product ID)", prods_for_line)
        next_seq = engine.get_next_sequence_order(id_scenario)
        sequence_order = st.number_input("Orden de Secuencia", min_value=1, value=next_seq, step=1)
        quantity = st.number_input(
            f"Cantidad (Múltiplos de {BATCH_MULTIPLE})",
            min_value=BATCH_MULTIPLE,
            value=BATCH_MULTIPLE * 2,
            step=BATCH_MULTIPLE,
        )
        submitted = st.form_submit_button("Añadir al Plan Maestro")

        if submitted:
            valid_qty, msg_qty = engine.validate_batch_quantity(int(quantity))
            valid_ct, msg_ct = engine.validate_cycle_time_exists(id_scenario, selected_line, selected_product)

            if not valid_qty:
                st.error(msg_qty)
            elif not valid_ct:
                st.error(msg_ct)
            else:
                query = '''
                    INSERT INTO production_master_plan (
                        id_scenario, sequence_order, product_id, assigned_line_id, quantity
                    ) VALUES (?, ?, ?, ?, ?)
                '''
                ok, msg = db.execute_query(
                    query,
                    (id_scenario, int(sequence_order), selected_product, selected_line, int(quantity)),
                )
                if ok:
                    engine.normalize_sequence_orders(id_scenario)
                    st.success(msg)
                    st.rerun()
                else:
                    st.error(msg)

with col2:
    st.subheader("Secuencia Programada")
    mps_df = db.fetch_df(
        '''
        SELECT
            mps.id_plan,
            mps.sequence_order,
            mps.assigned_line_id,
            mps.product_id,
            p.description,
            mps.quantity,
            lpp.cycle_time_sec,
            ROUND((mps.quantity * lpp.cycle_time_sec) / 3600.0, 2) AS horas_requeridas
        FROM production_master_plan mps
        JOIN products p ON mps.product_id = p.product_id
        LEFT JOIN line_product_parameters lpp
            ON mps.id_scenario = lpp.id_scenario
            AND mps.assigned_line_id = lpp.line_id
            AND mps.product_id = lpp.product_id
        WHERE mps.id_scenario = ?
        ORDER BY mps.sequence_order ASC
        ''',
        (id_scenario,),
    )
    st.dataframe(mps_df, use_container_width=True, hide_index=True)

    if not mps_df.empty:
        st.markdown("#### Eliminar Registro del MPS")
        del_plan_id = st.selectbox("Seleccionar id_plan a eliminar", mps_df["id_plan"].tolist())
        if st.button("Eliminar Registro MPS", type="secondary"):
            ok, msg = db.execute_query("DELETE FROM production_master_plan WHERE id_plan = ?", (int(del_plan_id),))
            if ok:
                engine.normalize_sequence_orders(id_scenario)
                st.success(msg)
                st.rerun()
            else:
                st.error(msg)
""",

    "app/pages/06_gantt_preview.py": """import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

import altair as alt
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

schedule_df, summary_df = gantt_srv.build_deterministic_schedule(id_scenario)

if schedule_df.empty:
    st.info("No hay órdenes válidas en el Plan Maestro para este escenario.")
    st.stop()

st.subheader("Balance de Capacidad Teórica por Línea")
st.dataframe(summary_df, use_container_width=True, hide_index=True)

if summary_df["over_capacity"].any():
    st.error("Alerta de Capacidad: Una o más líneas exceden las horas disponibles del escenario.")

st.subheader("Diagrama de Gantt Determinístico (Horas Acumuladas)")

available_hr = float(summary_df["available_hours"].iloc[0])

bars = (
    alt.Chart(schedule_df)
    .mark_bar(stroke="black", strokeWidth=0.5)
    .encode(
        x=alt.X("start_hr:Q", title="Tiempo Acumulado (Horas)"),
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
        ],
    )
)

capacity_rule = (
    alt.Chart(summary_df)
    .mark_rule(color="red", strokeDash=[5, 5], size=2)
    .encode(x=alt.X("available_hours:Q"))
)

chart = (bars + capacity_rule).properties(height=300)
st.altair_chart(chart, use_container_width=True)

st.subheader("Detalle Secuencial Calculado")
st.dataframe(schedule_df, use_container_width=True, hide_index=True)
""",
}


def build_project():
    for rel_path, content in FILES_CONTENT.items():
        full_path = PROJECT_ROOT / rel_path
        full_path.parent.mkdir(parents=True, exist_ok=True)
        with open(full_path, "w", encoding="utf-8") as f:
            f.write(content.strip() + "\n")
        print(f"[OK] Escrito: {full_path}")

    # Otorgar permisos de ejecución al script bash
    sh_path = PROJECT_ROOT / "run_streamlit.sh"
    os.chmod(sh_path, 0o755)
    print(f"[OK] Permisos +x asignados a: {sh_path}")


if __name__ == "__main__":
    build_project()
    print("\nConstrucción completada. Ejecuta: ./topmount_simulator/run_streamlit.sh")