import sqlite3
from pathlib import Path

PROJECT_ROOT = Path("/home/runner/workspace/topmount_simulator")
DB_PATH = PROJECT_ROOT / "db" / "parametros.db"
SCHEMA_PATH = PROJECT_ROOT / "db" / "schema.sql"
DB_MANAGER_PATH = PROJECT_ROOT / "db" / "db_manager.py"

NEW_TABLES_DDL = """
CREATE TABLE IF NOT EXISTS bottleneck_machines (
    machine_id       TEXT PRIMARY KEY,
    description      TEXT,
    machine_type     TEXT NOT NULL CHECK (machine_type IN ('SINGLE_STATION', 'MULTI_STATION_LINE')),
    dispatch_policy  TEXT NOT NULL CHECK (dispatch_policy IN ('BATCH_GROUPED', 'CYCLIC_MICRO_BATCH'))
);

CREATE TABLE IF NOT EXISTS critical_bom (
    id_bom             INTEGER PRIMARY KEY AUTOINCREMENT,
    product_id         TEXT NOT NULL,
    component_id       TEXT NOT NULL,
    machine_id         TEXT NOT NULL,
    quantity_required  REAL NOT NULL DEFAULT 1.0 CHECK (quantity_required > 0),
    FOREIGN KEY (product_id) REFERENCES products(product_id) ON DELETE CASCADE,
    FOREIGN KEY (machine_id) REFERENCES bottleneck_machines(machine_id) ON DELETE RESTRICT,
    UNIQUE (product_id, component_id, machine_id)
);

CREATE TABLE IF NOT EXISTS single_station_params (
    id_param        INTEGER PRIMARY KEY AUTOINCREMENT,
    id_scenario     INTEGER NOT NULL,
    machine_id      TEXT NOT NULL,
    component_id    TEXT NOT NULL,
    cycle_time_sec  REAL NOT NULL CHECK (cycle_time_sec > 0),
    setup_time_sec  REAL NOT NULL DEFAULT 0 CHECK (setup_time_sec >= 0),
    FOREIGN KEY (id_scenario) REFERENCES sim_scenarios(id_scenario) ON DELETE CASCADE,
    FOREIGN KEY (machine_id)  REFERENCES bottleneck_machines(machine_id) ON DELETE CASCADE,
    UNIQUE (id_scenario, machine_id, component_id)
);

CREATE TABLE IF NOT EXISTS line_station_params (
    id_station_param  INTEGER PRIMARY KEY AUTOINCREMENT,
    id_scenario       INTEGER NOT NULL,
    machine_id        TEXT NOT NULL,
    station_step      INTEGER NOT NULL CHECK (station_step >= 1),
    station_name      TEXT NOT NULL,
    component_id      TEXT NOT NULL,
    cycle_time_sec    REAL NOT NULL CHECK (cycle_time_sec > 0),
    setup_time_sec    REAL NOT NULL DEFAULT 0 CHECK (setup_time_sec >= 0),
    FOREIGN KEY (id_scenario) REFERENCES sim_scenarios(id_scenario) ON DELETE CASCADE,
    FOREIGN KEY (machine_id)  REFERENCES bottleneck_machines(machine_id) ON DELETE CASCADE,
    UNIQUE (id_scenario, machine_id, station_step, component_id)
);

CREATE TABLE IF NOT EXISTS machine_execution_queue (
    id_ticket          INTEGER PRIMARY KEY AUTOINCREMENT,
    id_scenario        INTEGER NOT NULL,
    production_day     INTEGER NOT NULL CHECK (production_day >= 1),
    machine_id         TEXT NOT NULL,
    component_id       TEXT NOT NULL,
    source_product_id  TEXT NOT NULL,
    sequence_index     INTEGER NOT NULL,
    status             TEXT NOT NULL DEFAULT 'PENDIENTE' CHECK (status IN ('PENDIENTE', 'EN_PROCESO', 'COMPLETADO')),
    programmed_defect  INTEGER NOT NULL DEFAULT 0 CHECK (programmed_defect IN (0, 1)),
    is_rework          INTEGER NOT NULL DEFAULT 0 CHECK (is_rework IN (0, 1)),
    FOREIGN KEY (id_scenario)       REFERENCES sim_scenarios(id_scenario) ON DELETE CASCADE,
    FOREIGN KEY (machine_id)        REFERENCES bottleneck_machines(machine_id) ON DELETE RESTRICT,
    FOREIGN KEY (source_product_id) REFERENCES products(product_id) ON DELETE RESTRICT
);

CREATE INDEX IF NOT EXISTS idx_queue_scen_mach_day
ON machine_execution_queue(id_scenario, machine_id, production_day, sequence_index);
"""

# 1. Actualizar schema.sql
current_schema = SCHEMA_PATH.read_text(encoding="utf-8") if SCHEMA_PATH.exists() else "PRAGMA foreign_keys = ON;\n"
if "bottleneck_machines" not in current_schema:
    SCHEMA_PATH.write_text(current_schema.rstrip() + "\n\n" + NEW_TABLES_DDL.strip() + "\n", encoding="utf-8")

# 2. Actualizar lista de conteo en db_manager.py
db_mgr_txt = DB_MANAGER_PATH.read_text(encoding="utf-8")
old_list = '"production_master_plan",\n        ]'
new_list = '''"production_master_plan",
            "bottleneck_machines",
            "critical_bom",
            "single_station_params",
            "line_station_params",
            "machine_execution_queue",
        ]'''
if "bottleneck_machines" not in db_mgr_txt and old_list in db_mgr_txt:
    DB_MANAGER_PATH.write_text(db_mgr_txt.replace(old_list, new_list), encoding="utf-8")

# 3. Ejecutar DDL y siembra base en parametros.db
conn = sqlite3.connect(DB_PATH)
conn.execute("PRAGMA foreign_keys = ON;")
conn.executescript(NEW_TABLES_DDL)

seed_machines = [
    ("ROLFORMADO", "Línea Multi-Estación de Rolformado de Gabinetes", "MULTI_STATION_LINE", "CYCLIC_MICRO_BATCH"),
    ("TERMOFORMADO", "Estación de Termoformado", "SINGLE_STATION", "BATCH_GROUPED"),
    ("INYECCION_PUERTAS", "Estación de Inyección de Puertas", "SINGLE_STATION", "BATCH_GROUPED"),
]
conn.executemany(
    "INSERT OR IGNORE INTO bottleneck_machines (machine_id, description, machine_type, dispatch_policy) VALUES (?, ?, ?, ?)",
    seed_machines,
)
conn.commit()

tables = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name;").fetchall()]
conn.close()
print("[OK] Tablas activas en parametros.db:", tables)
