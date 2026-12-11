---
name: factory-visualize
description: Visualize Erwin's current software factory loop in the terminal, showing configured models, stages, live jobs, and missing pieces. Always delegated to claude-haiku-5.5.
---

# Erwin Software Factory Visualizer Skill

Whenever the user invokes `/factory-visualize` or asks to visualize the software factory pipeline/loop in the terminal:

1. **Always delegate immediately to the `visualizer` custom agent** using the `task` tool with:
   - `agent_type: "visualizer"`
   - `model: "claude-haiku-5.5"`
   - `reasoning_effort: "low"`
2. Do **not** draw the terminal diagram yourself in the main model — let `visualizer` (`claude-haiku-5.5`) inspect `factory/factory.yaml`, `factory/config.json`, `factory/config.local.json` (if present), `.github/agents/`, `factory/bin/`, and `./factory/bin/job list` and return the formatted ASCII diagram + live status table + gaps.
3. Present `visualizer`'s terminal diagram cleanly to the user.
