# Workspace

## Overview

pnpm workspace monorepo using TypeScript. Each package manages its own dependencies.

## Stack

- **Monorepo tool**: pnpm workspaces
- **Node.js version**: 24
- **Package manager**: pnpm
- **TypeScript version**: 5.9
- **API framework**: Express 5
- **Database**: PostgreSQL + Drizzle ORM
- **Validation**: Zod (`zod/v4`), `drizzle-zod`
- **API codegen**: Orval (from OpenAPI spec)
- **Build**: esbuild (CJS bundle)

## Key Commands

- `pnpm run typecheck` — full typecheck across all packages
- `pnpm run build` — typecheck + build all packages
- `pnpm --filter @workspace/api-spec run codegen` — regenerate API hooks and Zod schemas from OpenAPI spec
- `pnpm --filter @workspace/db run push` — push DB schema changes (dev only)
- `pnpm --filter @workspace/api-server run dev` — run API server locally

See the `pnpm-workspace` skill for workspace structure, TypeScript setup, and package details.

## Python Simulation Project (salabim)

A discrete-event simulation project using `salabim` lives in the workspace root.

### Files
- `main.py` — Entry point (paste simulation code here). Starts with `import salabim as sim`.
- `requirements.txt` — Python dependencies (`salabim`, `pygame`).
- `run_sim.sh` — Launch script that configures Xvfb virtual display if needed, then runs `main.py` inside the nix environment that includes Tkinter support.

### Python Stack
- **Python**: 3.11
- **Simulation library**: salabim 26.0.4
- **Animation backend**: Tkinter (via `python311Packages.tkinter` nix shell) + Pygame
- **Display**: Xvfb virtual display (auto-configured when `$DISPLAY` is not set)

### Running the simulation
```bash
bash run_sim.sh
```
Or from the "Simulación salabim" workflow (uses VNC output mode for GUI window support).
