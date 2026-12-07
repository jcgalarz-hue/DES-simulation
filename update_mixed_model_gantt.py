from pathlib import Path

PROJECT_ROOT = Path("/home/runner/workspace/topmount_simulator")

FILES = {
    "db/schema.sql": """PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS products (
    product_id   TEXT PRIMARY KEY,
    description  TEXT,
    family       TEXT,
    volume_lt    REAL
);

CREATE TABLE IF NOT EXISTS production_lines (
    line_id      TEXT PRIMARY KEY,
    description  TEXT
);

CREATE TABLE IF NOT EXISTS sim_scenarios (
    id_scenario       INTEGER PRIMARY KEY AUTOINCREMENT,
    scenario_name     TEXT NOT NULL UNIQUE,
    description       TEXT,
    shifts_per_day    INTEGER NOT NULL DEFAULT 1 CHECK (shifts_per_day >= 1),
    hours_per_shift   REAL NOT NULL DEFAULT 8.0 CHECK (hours_per_shift > 0),
    days_to_simulate  INTEGER NOT NULL DEFAULT 30 CHECK (days_to_simulate >= 1),
    warmup_days       INTEGER NOT NULL DEFAULT 0 CHECK (warmup_days >= 0),
    random_seed       INTEGER NOT NULL DEFAULT 12345,
    status            TEXT NOT NULL DEFAULT 'DRAFT' CHECK (status IN ('DRAFT', 'READY', 'ARCHIVED'))
);

CREATE TABLE IF NOT EXISTS line_product_parameters (
    id_parameter    INTEGER PRIMARY KEY AUTOINCREMENT,
    id_scenario     INTEGER NOT NULL,
    line_id         TEXT NOT NULL,
    product_id      TEXT NOT NULL,
    cycle_time_sec  REAL NOT NULL CHECK (cycle_time_sec > 0),
    FOREIGN KEY (id_scenario) REFERENCES sim_scenarios(id_scenario) ON DELETE CASCADE,
    FOREIGN KEY (line_id)     REFERENCES production_lines(line_id) ON DELETE RESTRICT,
    FOREIGN KEY (product_id)  REFERENCES products(product_id) ON DELETE RESTRICT,
    UNIQUE (id_scenario, line_id, product_id)
);

CREATE TABLE IF NOT EXISTS production_master_plan (
    id_plan           INTEGER PRIMARY KEY AUTOINCREMENT,
    id_scenario       INTEGER NOT NULL,
    sequence_order    INTEGER NOT NULL CHECK (sequence_order >= 1),
    product_id        TEXT NOT NULL,
    assigned_line_id  TEXT,
    quantity          INTEGER NOT NULL CHECK (quantity > 0 AND quantity % 50 = 0),
    is_shared         INTEGER NOT NULL DEFAULT 0 CHECK (is_shared IN (0, 1)),
    micro_batch_size  INTEGER NOT NULL DEFAULT 1 CHECK (micro_batch_size >= 1),
    FOREIGN KEY (id_scenario)      REFERENCES sim_scenarios(id_scenario) ON DELETE CASCADE,
    FOREIGN KEY (product_id)       REFERENCES products(product_id) ON DELETE RESTRICT,
    FOREIGN KEY (assigned_line_id) REFERENCES production_lines(line_id) ON DELETE SET NULL
);

CREATE INDEX IF NOT EXISTS idx_lpp_scenario ON line_product_parameters(id_scenario);
CREATE INDEX IF NOT EXISTS idx_mps_scenario_seq ON production_master_plan(id_scenario, sequence_order);
""",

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
        self._migrate_mps_columns()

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

    def _migrate_mps_columns(self) -> None:
        with self.get_connection() as conn:
            cur = conn.cursor()
            cur.execute("PRAGMA table_info(production_master_plan);")
            cols = {row[1] for row in cur.fetchall()}
            if "is_shared" not in cols:
                cur.execute(
                    "ALTER TABLE production_master_plan ADD COLUMN is_shared INTEGER NOT NULL DEFAULT 0 CHECK (is_shared IN (0, 1));"
                )
            if "micro_batch_size" not in cols:
                cur.execute(
                    "ALTER TABLE production_master_plan ADD COLUMN micro_batch_size INTEGER NOT NULL DEFAULT 1 CHECK (micro_batch_size >= 1);"
                )
            conn.commit()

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
        CAST(mps.is_shared AS BOOLEAN) AS is_shared,
        mps.micro_batch_size,
        lpp.cycle_time_sec AS tc_base_sec
    FROM production_master_plan mps
    LEFT JOIN line_product_parameters lpp
        ON mps.id_scenario = lpp.id_scenario
        AND mps.assigned_line_id = lpp.line_id
        AND mps.product_id = lpp.product_id
    WHERE mps.id_scenario = ?
    ORDER BY mps.assigned_line_id ASC, mps.sequence_order ASC
    ''',
    (id_scenario,),
)

if mps_df.empty:
    mps_df = pd.DataFrame(
        columns=[
            "id_plan",
            "sequence_order",
            "assigned_line_id",
            "product_id",
            "quantity",
            "is_shared",
            "micro_batch_size",
            "tc_base_sec",
        ]
    )

edited_df = st.data_editor(
    mps_df,
    num_rows="dynamic",
    use_container_width=True,
    hide_index=True,
    disabled=["id_plan", "tc_base_sec"],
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
        "is_shared": st.column_config.CheckboxColumn(
            "¿Corre Compartido?",
            help="Activado: corre en secuencia mezclada con la siguiente orden compartida de la línea (máx. 2 modelos).",
            default=False,
        ),
        "micro_batch_size": st.column_config.NumberColumn(
            "Micro-Lote (u)*",
            min_value=1,
            step=1,
            default=1,
            required=True,
            help="Unidades consecutivas por ciclo de mezcla (ej. 3 de A y 2 de B).",
        ),
        "tc_base_sec": st.column_config.NumberColumn("Tc Base (s)", format="%.2f"),
    },
    key=f"editor_mps_{id_scenario}",
)

if st.button("Guardar Cambios en Plan Maestro", type="primary"):
    clean_df = edited_df.dropna(subset=["sequence_order", "assigned_line_id", "product_id", "quantity"]).copy()
    clean_df["id_scenario"] = id_scenario
    clean_df["sequence_order"] = clean_df["sequence_order"].astype(int)
    clean_df["quantity"] = clean_df["quantity"].astype(int)
    clean_df["is_shared"] = clean_df["is_shared"].fillna(False).astype(bool).astype(int)
    clean_df["micro_batch_size"] = clean_df["micro_batch_size"].fillna(1).astype(int)

    errors = []
    for idx, row in clean_df.iterrows():
        ok_qty, msg_qty = engine.validate_batch_quantity(int(row["quantity"]))
        if not ok_qty:
            errors.append(f"Fila {idx + 1}: {msg_qty}")
        if int(row["micro_batch_size"]) < 1:
            errors.append(f"Fila {idx + 1}: El tamaño de micro-lote debe ser >= 1.")
        if int(row["micro_batch_size"]) > int(row["quantity"]):
            errors.append(f"Fila {idx + 1}: El micro-lote ({row['micro_batch_size']}) no puede superar la cantidad ({row['quantity']}).")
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
            data_cols=[
                "id_scenario",
                "sequence_order",
                "product_id",
                "assigned_line_id",
                "quantity",
                "is_shared",
                "micro_batch_size",
            ],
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

    "services/gantt_service.py": """import math
from typing import Dict, List, Tuple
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
                mps.is_shared,
                mps.micro_batch_size,
                lpp.cycle_time_sec
            FROM production_master_plan mps
            JOIN products p ON mps.product_id = p.product_id
            LEFT JOIN line_product_parameters lpp
                ON mps.id_scenario = lpp.id_scenario
                AND mps.assigned_line_id = lpp.line_id
                AND mps.product_id = lpp.product_id
            WHERE mps.id_scenario = ?
            ORDER BY mps.assigned_line_id ASC, mps.sequence_order ASC, mps.id_plan ASC
        '''
        df = self.db.fetch_df(query, (id_scenario,))
        if df.empty:
            return pd.DataFrame(), pd.DataFrame(), meta

        df = df.dropna(subset=["line_id", "cycle_time_sec"]).copy()
        if df.empty:
            return pd.DataFrame(), pd.DataFrame(), meta

        schedule_rows: List[Dict] = []

        for line_id, group in df.groupby("line_id", sort=True):
            orders = []
            for _, r in group.iterrows():
                orders.append(
                    {
                        "id_plan": int(r["id_plan"]),
                        "sequence_order": int(r["sequence_order"]),
                        "line_id": line_id,
                        "product_id": str(r["product_id"]),
                        "product_desc": str(r["product_desc"] or ""),
                        "rem_qty": int(r["quantity"]),
                        "is_shared": int(r["is_shared"]),
                        "micro_batch_size": max(1, int(r["micro_batch_size"])),
                        "tc_base": float(r["cycle_time_sec"]),
                    }
                )

            current_hr = 0.0

            while True:
                active = [o for o in orders if o["rem_qty"] > 0]
                if not active:
                    break

                first = active[0]

                if first["is_shared"] == 0:
                    qty_run = first["rem_qty"]
                    tc_eff = first["tc_base"]
                    dur_hr = (qty_run * tc_eff) / 3600.0
                    start_hr = current_hr
                    end_hr = start_hr + dur_hr

                    self._append_segment(
                        schedule_rows,
                        first,
                        qty_run=qty_run,
                        tc_eff=tc_eff,
                        start_hr=start_hr,
                        end_hr=end_hr,
                        hours_per_day=hours_per_day,
                        mode="EXCLUSIVO (100% Línea)",
                        slot=0,
                        n_slots=1,
                        mix_pattern=f"{qty_run} u (Solo)",
                    )
                    first["rem_qty"] = 0
                    current_hr = end_hr
                else:
                    partner = next(
                        (o for o in active[1:] if o["is_shared"] == 1 and o["product_id"] != first["product_id"]),
                        None,
                    )
                    if partner is None:
                        partner = next((o for o in active[1:] if o["is_shared"] == 1), None)

                    if partner is None:
                        qty_run = first["rem_qty"]
                        tc_eff = first["tc_base"]
                        dur_hr = (qty_run * tc_eff) / 3600.0
                        start_hr = current_hr
                        end_hr = start_hr + dur_hr

                        self._append_segment(
                            schedule_rows,
                            first,
                            qty_run=qty_run,
                            tc_eff=tc_eff,
                            start_hr=start_hr,
                            end_hr=end_hr,
                            hours_per_day=hours_per_day,
                            mode="REMANENTE EXCLUSIVO (100% Línea)",
                            slot=0,
                            n_slots=1,
                            mix_pattern=f"{qty_run} u (Remanente Solo)",
                        )
                        first["rem_qty"] = 0
                        current_hr = end_hr
                    else:
                        m_a = first["micro_batch_size"]
                        m_b = partner["micro_batch_size"]
                        cycles_a = first["rem_qty"] // m_a
                        cycles_b = partner["rem_qty"] // m_b
                        common_cycles = min(cycles_a, cycles_b)

                        if common_cycles >= 1:
                            qty_a = common_cycles * m_a
                            qty_b = common_cycles * m_b
                        else:
                            qty_a = first["rem_qty"]
                            qty_b = partner["rem_qty"]

                        tc_eff = max(first["tc_base"], partner["tc_base"])
                        total_units_mix = qty_a + qty_b
                        dur_hr = (total_units_mix * tc_eff) / 3600.0
                        start_hr = current_hr
                        end_hr = start_hr + dur_hr
                        pattern_str = f"{m_a}x {first['product_id']} + {m_b}x {partner['product_id']}"

                        self._append_segment(
                            schedule_rows,
                            first,
                            qty_run=qty_a,
                            tc_eff=tc_eff,
                            start_hr=start_hr,
                            end_hr=end_hr,
                            hours_per_day=hours_per_day,
                            mode=f"COMPARTIDO con {partner['product_id']}",
                            slot=0,
                            n_slots=2,
                            mix_pattern=pattern_str,
                        )
                        self._append_segment(
                            schedule_rows,
                            partner,
                            qty_run=qty_b,
                            tc_eff=tc_eff,
                            start_hr=start_hr,
                            end_hr=end_hr,
                            hours_per_day=hours_per_day,
                            mode=f"COMPARTIDO con {first['product_id']}",
                            slot=1,
                            n_slots=2,
                            mix_pattern=pattern_str,
                        )

                        first["rem_qty"] -= qty_a
                        partner["rem_qty"] -= qty_b
                        current_hr = end_hr

        schedule_df = pd.DataFrame(schedule_rows)

        summary_df = (
            schedule_df.groupby("line_id", as_index=False)
            .agg(
                total_units=("quantity", "sum"),
                required_hours=("end_hr", "max"),
                required_days=("end_day", "max"),
            )
        )
        summary_df["required_hours"] = summary_df["required_hours"].round(4)
        summary_df["available_hours"] = available_hours
        summary_df["utilization_pct"] = (
            (summary_df["required_hours"] / available_hours) * 100.0
            if available_hours > 0
            else 0.0
        ).round(2)
        summary_df["over_capacity"] = summary_df["required_hours"] > available_hours

        return schedule_df, summary_df, meta

    @staticmethod
    def _append_segment(
        rows: List[Dict],
        order: Dict,
        qty_run: int,
        tc_eff: float,
        start_hr: float,
        end_hr: float,
        hours_per_day: float,
        mode: str,
        slot: int,
        n_slots: int,
        mix_pattern: str,
    ) -> None:
        start_day = math.floor(start_hr / hours_per_day) + 1 if hours_per_day > 0 else 1
        end_day = math.ceil(end_hr / hours_per_day) if hours_per_day > 0 else 1
        end_day = max(start_day, end_day)
        rows.append(
            {
                "id_plan": order["id_plan"],
                "sequence_order": order["sequence_order"],
                "line_id": order["line_id"],
                "product_id": order["product_id"],
                "mode": mode,
                "mix_pattern": mix_pattern,
                "micro_batch_size": order["micro_batch_size"],
                "quantity": qty_run,
                "tc_base_sec": round(order["tc_base"], 2),
                "tc_effective_sec": round(tc_eff, 2),
                "uph_effective": round(3600.0 / tc_eff, 2),
                "start_hr": round(start_hr, 4),
                "end_hr": round(end_hr, 4),
                "duration_hr": round(end_hr - start_hr, 4),
                "start_day": int(start_day),
                "end_day": int(end_day),
                "day_span": f"Día {start_day}" if start_day == end_day else f"Día {start_day} - Día {end_day}",
                "slot": slot,
                "n_slots": n_slots,
                "y_band": f"{order['line_id']}_S{slot}" if n_slots == 2 else f"{order['line_id']}_FULL",
            }
        )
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
st.title("06. Previsualización Determinística del Plan Maestro (Mixed-Model)")

db = DatabaseManager()
gantt_srv = GanttService(db)

scen_df = db.fetch_df("SELECT id_scenario, scenario_name FROM sim_scenarios ORDER BY id_scenario")
if scen_df.empty:
    st.warning("No existen escenarios creados.")
    st.stop()

scen_map = {f"{r['id_scenario']} - {r['scenario_name']}": int(r["id_scenario"]) for _, r in scen_df.iterrows()}
id_scenario = scen_map[st.selectbox("Escenario a Auditar", list(scen_map.keys()))]

schedule_df, summary_df, meta = gantt_srv.build_deterministic_schedule(id_scenario)
if schedule_df.empty:
    st.info("Sin órdenes en el MPS para este escenario.")
    st.stop()

hours_per_day = meta["hours_per_day"]
available_hours = meta["available_hours"]
max_bar_hr = float(schedule_df["end_hr"].max())

st.caption(
    f"Jornada: {meta['shifts_per_day']} turno(s) x {meta['hours_per_shift']} h = "
    f"{hours_per_day:.2f} h/día | Horizonte: {meta['days_to_simulate']} días ({available_hours:.2f} h)"
)

st.subheader("Balance de Capacidad Teórica por Línea (Makespan vs. Capacidad Reloj)")
st.dataframe(summary_df, use_container_width=True, hide_index=True)

if summary_df["over_capacity"].any():
    st.error("Alerta de Capacidad: Una o más líneas exceden las horas disponibles del escenario.")

with st.container(border=True):
    zoom_key = f"gantt_zoom_{id_scenario}"
    st.session_state.setdefault(zoom_key, 1.0)
    c1, c2, c3, c4 = st.columns([1, 1, 1, 3])
    if c1.button("Acercar (+)"):
        st.session_state[zoom_key] = max(0.2, round(st.session_state[zoom_key] * 0.75, 3))
    if c2.button("Alejar (-)"):
        st.session_state[zoom_key] = min(10.0, round(st.session_state[zoom_key] * 1.35, 3))
    if c3.button("Autoajustar"):
        st.session_state[zoom_key] = 1.0
    show_horizon = c4.checkbox("Mostrar límite total", value=False)

    x_max = max(max_bar_hr * 1.05, 1.0) * st.session_state[zoom_key]
    if show_horizon:
        x_max = max(x_max, available_hours * 1.02)

    days_vis = max(1, math.ceil(x_max / hours_per_day))
    day_boundaries = [
        d * hours_per_day
        for d in range(1, days_vis + 1)
        if d * hours_per_day <= x_max
    ]
    day_df = pd.DataFrame({"b_hr": day_boundaries})

    x_scale = alt.Scale(domain=[0, x_max], clamp=False)
    zoom_pan = alt.selection_interval(bind="scales", encodings=["x"])

    # Construcción de bandas Y apiladas dentro de cada línea (FULL = altura completa, S0/S1 = mitad superior/inferior)
    lines_sorted = sorted(schedule_df["line_id"].unique().tolist())
    y_index_map = {line: idx for idx, line in enumerate(lines_sorted)}

    plot_df = schedule_df.copy()
    y0_list, y1_list = [], []
    for _, r in plot_df.iterrows():
        base_y = float(y_index_map[r["line_id"]])
        if int(r["n_slots"]) == 1:
            y0_list.append(base_y - 0.38)
            y1_list.append(base_y + 0.38)
        else:
            if int(r["slot"]) == 0:
                y0_list.append(base_y - 0.38)
                y1_list.append(base_y - 0.01)
            else:
                y0_list.append(base_y + 0.01)
                y1_list.append(base_y + 0.38)

    plot_df["y0"] = y0_list
    plot_df["y1"] = y1_list

    y_ticks = [float(i) for i in range(len(lines_sorted))]
    y_label_expr = " : ".join([f"datum.value == {i} ? '{line}'" for i, line in enumerate(lines_sorted)]) + " : ''"

    bars = (
        alt.Chart(plot_df)
        .mark_rect(stroke="black", strokeWidth=0.7)
        .encode(
            x=alt.X(
                "start_hr:Q",
                scale=x_scale,
                axis=alt.Axis(title="Tiempo Acumulado (Horas)", orient="bottom"),
            ),
            x2="end_hr:Q",
            y=alt.Y(
                "y0:Q",
                scale=alt.Scale(domain=[-0.6, len(lines_sorted) - 0.4], reverse=True),
                axis=alt.Axis(
                    title="Línea de Producción",
                    values=y_ticks,
                    labelExpr=y_label_expr,
                ),
            ),
            y2="y1:Q",
            color=alt.Color("product_id:N", title="Modelo"),
            tooltip=[
                alt.Tooltip("sequence_order:Q", title="Secuencia MPS"),
                alt.Tooltip("line_id:N", title="Línea"),
                alt.Tooltip("product_id:N", title="Modelo"),
                alt.Tooltip("mode:N", title="Régimen Corrida"),
                alt.Tooltip("mix_pattern:N", title="Patrón Micro-Lote"),
                alt.Tooltip("quantity:Q", title="Cantidad Tramo (u)"),
                alt.Tooltip("tc_base_sec:Q", title="Tc Base (s)"),
                alt.Tooltip("tc_effective_sec:Q", title="Tc Efectivo max (s)"),
                alt.Tooltip("uph_effective:Q", title="UPH Efectivo"),
                alt.Tooltip("start_hr:Q", title="Inicio (h)"),
                alt.Tooltip("end_hr:Q", title="Fin (h)"),
                alt.Tooltip("day_span:N", title="Jornada"),
            ],
        )
        .add_params(zoom_pan)
    )

    day_rules = (
        alt.Chart(day_df)
        .mark_rule(color="#888888", strokeDash=[3, 3], opacity=0.7)
        .encode(
            x=alt.X(
                "b_hr:Q",
                scale=x_scale,
                axis=alt.Axis(
                    title="Calendario (Fin de Día)",
                    orient="top",
                    values=day_boundaries,
                    labelExpr=f"'Día ' + round(datum.value / {hours_per_day})",
                    tickSize=4,
                    labelPadding=4,
                ),
            )
        )
    )

    layers = [day_rules, bars]
    if show_horizon:
        layers.append(
            alt.Chart(pd.DataFrame({"h": [available_hours]}))
            .mark_rule(color="red", strokeDash=[5, 5], size=2)
            .encode(x=alt.X("h:Q", scale=x_scale))
        )

    chart = (
        alt.layer(*layers)
        .resolve_scale(x="shared")
        .properties(height=max(320, len(lines_sorted) * 140))
        .configure_view(stroke="#666666", strokeWidth=1.2)
    )

    st.altair_chart(chart, use_container_width=True)

st.subheader("Detalle de Tramos Calculados (Exclusivos y Mezclados)")
display_cols = [
    "sequence_order",
    "line_id",
    "product_id",
    "mode",
    "mix_pattern",
    "quantity",
    "tc_base_sec",
    "tc_effective_sec",
    "uph_effective",
    "start_hr",
    "end_hr",
    "duration_hr",
    "day_span",
]
st.dataframe(schedule_df[display_cols], use_container_width=True, hide_index=True)
""",
}

for rel_path, content in FILES.items():
    target = PROJECT_ROOT / rel_path
    with open(target, "w", encoding="utf-8") as f:
        f.write(content.strip() + "\n")
    print(f"[OK] Actualizado: {target}")
