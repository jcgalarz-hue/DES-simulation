from pathlib import Path

PROJECT_ROOT = Path("/home/runner/workspace/topmount_simulator")

FILES = {
    "db/db_manager.py": """import sqlite3
from pathlib import Path
from typing import Any, List, Tuple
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

    def sync_table(
        self,
        table: str,
        df_edited: pd.DataFrame,
        pk_cols: List[str],
        data_cols: List[str],
        auto_pk: bool = False,
        scope_where: str = "",
        scope_params: Tuple[Any, ...] = (),
    ) -> Tuple[bool, str]:
        try:
            with self.get_connection() as conn:
                cur = conn.cursor()
                base_select = f"SELECT {', '.join(pk_cols)} FROM {table}"
                if scope_where:
                    base_select += f" WHERE {scope_where}"
                existing_df = pd.read_sql_query(base_select, conn, params=scope_params)

                if auto_pk:
                    pk = pk_cols[0]
                    existing_ids = set(existing_df[pk].dropna().astype(int).tolist())
                    kept_ids = set(df_edited[pk].dropna().astype(int).tolist()) if pk in df_edited.columns else set()
                    to_delete = existing_ids - kept_ids

                    for del_id in to_delete:
                        cur.execute(f"DELETE FROM {table} WHERE {pk} = ?", (del_id,))

                    for _, row in df_edited.iterrows():
                        vals = [None if pd.isna(row[c]) else row[c] for c in data_cols]
                        if pk in row and pd.notna(row[pk]):
                            set_clause = ", ".join([f"{c} = ?" for c in data_cols])
                            cur.execute(
                                f"UPDATE {table} SET {set_clause} WHERE {pk} = ?",
                                (*vals, int(row[pk])),
                            )
                        else:
                            cols_str = ", ".join(data_cols)
                            placeholders = ", ".join(["?"] * len(data_cols))
                            cur.execute(
                                f"INSERT INTO {table} ({cols_str}) VALUES ({placeholders})",
                                tuple(vals),
                            )
                else:
                    existing_keys = set(tuple(r) for r in existing_df[pk_cols].itertuples(index=False, name=None))
                    edited_keys = set(tuple(r) for r in df_edited[pk_cols].itertuples(index=False, name=None))
                    to_delete = existing_keys - edited_keys

                    where_pk = " AND ".join([f"{c} = ?" for c in pk_cols])
                    for del_key in to_delete:
                        cur.execute(f"DELETE FROM {table} WHERE {where_pk}", del_key)

                    all_cols = pk_cols + data_cols
                    cols_str = ", ".join(all_cols)
                    placeholders = ", ".join(["?"] * len(all_cols))
                    conflict_cols = ", ".join(pk_cols)

                    if data_cols:
                        update_clause = ", ".join([f"{c} = excluded.{c}" for c in data_cols])
                        upsert_sql = (
                            f"INSERT INTO {table} ({cols_str}) VALUES ({placeholders}) "
                            f"ON CONFLICT({conflict_cols}) DO UPDATE SET {update_clause}"
                        )
                    else:
                        upsert_sql = (
                            f"INSERT INTO {table} ({cols_str}) VALUES ({placeholders}) "
                            f"ON CONFLICT({conflict_cols}) DO NOTHING"
                        )

                    for _, row in df_edited.iterrows():
                        vals = [None if pd.isna(row[c]) else row[c] for c in all_cols]
                        cur.execute(upsert_sql, tuple(vals))

                conn.commit()
            return True, "Cambios sincronizados correctamente con la base de datos."
        except sqlite3.IntegrityError as e:
            return False, f"Error de integridad referencial o restricción CHECK/UNIQUE: {e}"
        except sqlite3.Error as e:
            return False, f"Error de SQLite: {e}"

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

    "app/pages/01_products.py": """import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

import pandas as pd
import streamlit as st
from db.db_manager import DatabaseManager

st.set_page_config(page_title="Productos", layout="wide")
st.title("01. Catálogo de Modelos (products)")

db = DatabaseManager()
df = db.fetch_df("SELECT product_id, description, family, volume_lt FROM products ORDER BY product_id")

if df.empty:
    df = pd.DataFrame(columns=["product_id", "description", "family", "volume_lt"])

edited_df = st.data_editor(
    df,
    num_rows="dynamic",
    use_container_width=True,
    hide_index=True,
    column_config={
        "product_id": st.column_config.TextColumn("ID Producto (PK)*", required=True),
        "description": st.column_config.TextColumn("Descripción"),
        "family": st.column_config.TextColumn("Familia"),
        "volume_lt": st.column_config.NumberColumn("Volumen (L)", min_value=0.0, step=10.0, format="%.1f"),
    },
    key="editor_products",
)

if st.button("Guardar Cambios en Productos", type="primary"):
    clean_df = edited_df.dropna(subset=["product_id"]).copy()
    clean_df["product_id"] = clean_df["product_id"].astype(str).str.strip().str.upper()
    clean_df = clean_df[clean_df["product_id"] != ""]
    clean_df["description"] = clean_df["description"].fillna("").astype(str).str.strip()
    clean_df["family"] = clean_df["family"].fillna("").astype(str).str.strip().str.upper()

    if clean_df["product_id"].duplicated().any():
        st.error("Existen códigos 'product_id' duplicados en la tabla.")
    else:
        ok, msg = db.sync_table(
            table="products",
            df_edited=clean_df,
            pk_cols=["product_id"],
            data_cols=["description", "family", "volume_lt"],
            auto_pk=False,
        )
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

import pandas as pd
import streamlit as st
from db.db_manager import DatabaseManager

st.set_page_config(page_title="Líneas de Producción", layout="wide")
st.title("02. Líneas de Producción (production_lines)")

db = DatabaseManager()
df = db.fetch_df("SELECT line_id, description FROM production_lines ORDER BY line_id")

if df.empty:
    df = pd.DataFrame(columns=["line_id", "description"])

edited_df = st.data_editor(
    df,
    num_rows="dynamic",
    use_container_width=True,
    hide_index=True,
    column_config={
        "line_id": st.column_config.TextColumn("ID Línea (PK)*", required=True),
        "description": st.column_config.TextColumn("Descripción"),
    },
    key="editor_lines",
)

if st.button("Guardar Cambios en Líneas", type="primary"):
    clean_df = edited_df.dropna(subset=["line_id"]).copy()
    clean_df["line_id"] = clean_df["line_id"].astype(str).str.strip().str.upper()
    clean_df = clean_df[clean_df["line_id"] != ""]
    clean_df["description"] = clean_df["description"].fillna("").astype(str).str.strip()

    if clean_df["line_id"].duplicated().any():
        st.error("Existen códigos 'line_id' duplicados en la tabla.")
    else:
        ok, msg = db.sync_table(
            table="production_lines",
            df_edited=clean_df,
            pk_cols=["line_id"],
            data_cols=["description"],
            auto_pk=False,
        )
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

import pandas as pd
import streamlit as st
from config.settings import VALID_SCENARIO_STATUSES
from db.db_manager import DatabaseManager

st.set_page_config(page_title="Escenarios", layout="wide")
st.title("03. Escenarios de Simulación (sim_scenarios)")

db = DatabaseManager()
df = db.fetch_df(
    '''
    SELECT id_scenario, scenario_name, description, shifts_per_day,
           hours_per_shift, days_to_simulate, warmup_days, random_seed, status
    FROM sim_scenarios
    ORDER BY id_scenario
    '''
)

if df.empty:
    df = pd.DataFrame(
        columns=[
            "id_scenario", "scenario_name", "description", "shifts_per_day",
            "hours_per_shift", "days_to_simulate", "warmup_days", "random_seed", "status"
        ]
    )

edited_df = st.data_editor(
    df,
    num_rows="dynamic",
    use_container_width=True,
    hide_index=True,
    disabled=["id_scenario"],
    column_config={
        "id_scenario": st.column_config.NumberColumn("ID", format="%d"),
        "scenario_name": st.column_config.TextColumn("Nombre Escenario*", required=True),
        "description": st.column_config.TextColumn("Descripción"),
        "shifts_per_day": st.column_config.NumberColumn("Turnos/Día", min_value=1, max_value=4, step=1, default=1, required=True),
        "hours_per_shift": st.column_config.NumberColumn("Horas/Turno", min_value=0.5, max_value=24.0, step=0.5, default=8.0, required=True),
        "days_to_simulate": st.column_config.NumberColumn("Días Simular", min_value=1, max_value=365, step=1, default=30, required=True),
        "warmup_days": st.column_config.NumberColumn("Días Warmup", min_value=0, max_value=60, step=1, default=0, required=True),
        "random_seed": st.column_config.NumberColumn("Seed", min_value=1, step=1, default=12345, required=True),
        "status": st.column_config.SelectboxColumn("Estado", options=list(VALID_SCENARIO_STATUSES), default="DRAFT", required=True),
    },
    key="editor_scenarios",
)

if st.button("Guardar Cambios en Escenarios", type="primary"):
    clean_df = edited_df.dropna(subset=["scenario_name"]).copy()
    clean_df["scenario_name"] = clean_df["scenario_name"].astype(str).str.strip().str.upper()
    clean_df = clean_df[clean_df["scenario_name"] != ""]
    clean_df["description"] = clean_df["description"].fillna("").astype(str).str.strip()
    clean_df["shifts_per_day"] = clean_df["shifts_per_day"].fillna(1).astype(int)
    clean_df["hours_per_shift"] = clean_df["hours_per_shift"].fillna(8.0).astype(float)
    clean_df["days_to_simulate"] = clean_df["days_to_simulate"].fillna(30).astype(int)
    clean_df["warmup_days"] = clean_df["warmup_days"].fillna(0).astype(int)
    clean_df["random_seed"] = clean_df["random_seed"].fillna(12345).astype(int)
    clean_df["status"] = clean_df["status"].fillna("DRAFT").astype(str)

    if clean_df["scenario_name"].duplicated().any():
        st.error("Existen nombres de escenario duplicados.")
    elif (clean_df["warmup_days"] >= clean_df["days_to_simulate"]).any():
        st.error("En todos los escenarios, 'warmup_days' debe ser menor que 'days_to_simulate'.")
    else:
        ok, msg = db.sync_table(
            table="sim_scenarios",
            df_edited=clean_df,
            pk_cols=["id_scenario"],
            data_cols=[
                "scenario_name", "description", "shifts_per_day",
                "hours_per_shift", "days_to_simulate", "warmup_days",
                "random_seed", "status"
            ],
            auto_pk=True,
        )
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

import pandas as pd
import streamlit as st
from db.db_manager import DatabaseManager

st.set_page_config(page_title="Tiempos de Ciclo", layout="wide")
st.title("04. Parámetros Línea-Producto (line_product_parameters)")

db = DatabaseManager()

scen_df = db.fetch_df("SELECT id_scenario, scenario_name FROM sim_scenarios ORDER BY id_scenario")
lines_df = db.fetch_df("SELECT line_id FROM production_lines ORDER BY line_id")
prod_df = db.fetch_df("SELECT product_id FROM products ORDER BY product_id")

if scen_df.empty or lines_df.empty or prod_df.empty:
    st.warning("Registre al menos un escenario, una línea y un producto antes de editar parámetros.")
    st.stop()

scen_map = {f"{r['id_scenario']} - {r['scenario_name']}": int(r["id_scenario"]) for _, r in scen_df.iterrows()}
selected_scen_label = st.selectbox("Escenario Activo", list(scen_map.keys()))
id_scenario = scen_map[selected_scen_label]

df = db.fetch_df(
    '''
    SELECT
        id_parameter,
        line_id,
        product_id,
        cycle_time_sec,
        ROUND(3600.0 / cycle_time_sec, 2) AS uph_teorico
    FROM line_product_parameters
    WHERE id_scenario = ?
    ORDER BY line_id, product_id
    ''',
    (id_scenario,),
)

if df.empty:
    df = pd.DataFrame(columns=["id_parameter", "line_id", "product_id", "cycle_time_sec", "uph_teorico"])

edited_df = st.data_editor(
    df,
    num_rows="dynamic",
    use_container_width=True,
    hide_index=True,
    disabled=["id_parameter", "uph_teorico"],
    column_config={
        "id_parameter": st.column_config.NumberColumn("ID", format="%d"),
        "line_id": st.column_config.SelectboxColumn("Línea*", options=lines_df["line_id"].tolist(), required=True),
        "product_id": st.column_config.SelectboxColumn("Producto*", options=prod_df["product_id"].tolist(), required=True),
        "cycle_time_sec": st.column_config.NumberColumn("Tiempo Ciclo (seg/u)*", min_value=0.1, step=0.5, default=36.0, required=True),
        "uph_teorico": st.column_config.NumberColumn("UPH Teórico", format="%.2f"),
    },
    key=f"editor_lpp_{id_scenario}",
)

if st.button("Guardar Cambios en Parámetros", type="primary"):
    clean_df = edited_df.dropna(subset=["line_id", "product_id", "cycle_time_sec"]).copy()
    clean_df["id_scenario"] = id_scenario
    clean_df["cycle_time_sec"] = clean_df["cycle_time_sec"].astype(float)

    if (clean_df["cycle_time_sec"] <= 0).any():
        st.error("Todos los tiempos de ciclo deben ser mayores a 0.")
    elif clean_df.duplicated(subset=["line_id", "product_id"]).any():
        st.error("Existen combinaciones duplicadas de (Línea, Producto) en este escenario.")
    else:
        ok, msg = db.sync_table(
            table="line_product_parameters",
            df_edited=clean_df,
            pk_cols=["id_parameter"],
            data_cols=["id_scenario", "line_id", "product_id", "cycle_time_sec"],
            auto_pk=True,
            scope_where="id_scenario = ?",
            scope_params=(id_scenario,),
        )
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

import pandas as pd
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

avail_lines = sorted(valid_combos["line_id"].unique().tolist())
avail_prods = sorted(valid_combos["product_id"].unique().tolist())
valid_pairs = set(zip(valid_combos["line_id"], valid_combos["product_id"]))

mps_df = db.fetch_df(
    '''
    SELECT
        mps.id_plan,
        mps.sequence_order,
        mps.assigned_line_id,
        mps.product_id,
        mps.quantity,
        ROUND((mps.quantity * lpp.cycle_time_sec) / 3600.0, 2) AS horas_req
    FROM production_master_plan mps
    LEFT JOIN line_product_parameters lpp
        ON mps.id_scenario = lpp.id_scenario
        AND mps.assigned_line_id = lpp.line_id
        AND mps.product_id = lpp.product_id
    WHERE mps.id_scenario = ?
    ORDER BY mps.sequence_order ASC
    ''',
    (id_scenario,),
)

if mps_df.empty:
    mps_df = pd.DataFrame(
        columns=["id_plan", "sequence_order", "assigned_line_id", "product_id", "quantity", "horas_req"]
    )

edited_df = st.data_editor(
    mps_df,
    num_rows="dynamic",
    use_container_width=True,
    hide_index=True,
    disabled=["id_plan", "horas_req"],
    column_config={
        "id_plan": st.column_config.NumberColumn("ID", format="%d"),
        "sequence_order": st.column_config.NumberColumn("Secuencia*", min_value=1, step=1, default=1, required=True),
        "assigned_line_id": st.column_config.SelectboxColumn("Línea Asignada*", options=avail_lines, required=True),
        "product_id": st.column_config.SelectboxColumn("Modelo*", options=avail_prods, required=True),
        "quantity": st.column_config.NumberColumn(
            f"Cantidad (Múltiplos de {BATCH_MULTIPLE})*",
            min_value=BATCH_MULTIPLE,
            step=BATCH_MULTIPLE,
            default=BATCH_MULTIPLE * 2,
            required=True,
        ),
        "horas_req": st.column_config.NumberColumn("Horas Requeridas", format="%.2f"),
    },
    key=f"editor_mps_{id_scenario}",
)

if st.button("Guardar Cambios en Plan Maestro", type="primary"):
    clean_df = edited_df.dropna(subset=["sequence_order", "assigned_line_id", "product_id", "quantity"]).copy()
    clean_df["id_scenario"] = id_scenario
    clean_df["sequence_order"] = clean_df["sequence_order"].astype(int)
    clean_df["quantity"] = clean_df["quantity"].astype(int)

    errors = []
    for idx, row in clean_df.iterrows():
        ok_qty, msg_qty = engine.validate_batch_quantity(int(row["quantity"]))
        if not ok_qty:
            errors.append(f"Fila {idx + 1}: {msg_qty}")
        if (row["assigned_line_id"], row["product_id"]) not in valid_pairs:
            errors.append(
                f"Fila {idx + 1}: El producto '{row['product_id']}' no tiene tiempo de ciclo configurado en la línea '{row['assigned_line_id']}'."
            )

    if errors:
        for err in errors:
            st.error(err)
    else:
        ok, msg = db.sync_table(
            table="production_master_plan",
            df_edited=clean_df,
            pk_cols=["id_plan"],
            data_cols=["id_scenario", "sequence_order", "product_id", "assigned_line_id", "quantity"],
            auto_pk=True,
            scope_where="id_scenario = ?",
            scope_params=(id_scenario,),
        )
        if ok:
            engine.normalize_sequence_orders(id_scenario)
            st.success(msg)
            st.rerun()
        else:
            st.error(msg)
""",
}

for rel_path, content in FILES.items():
    target = PROJECT_ROOT / rel_path
    with open(target, "w", encoding="utf-8") as f:
        f.write(content.strip() + "\n")
    print(f"[OK] Actualizado: {target}")
