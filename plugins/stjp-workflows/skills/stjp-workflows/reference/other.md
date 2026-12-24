# Other paths (rarely needed)

Part of the ProtoGuard skill (`../SKILL.md`); `stjp` means `node <plugin-root>/bin/stjp.js`.

- Roles that need tools (e.g. web search): `stjp start <id>`, then repeat `stjp next`, launch a
  subagent only for the roles it names, with `[stjp:<Role>]` in the description, answering
  `{"to": "<Role>", "label": "<Label>", "payload": "<content>"}`; end with `stjp end`.
- Compile and store without running: `stjp plan --task ... --roles ... --workflow workflow.json
  [--intent intent.txt]`; later run the stored workflow with `stjp run <id> --briefs briefs.json --model <id>`.
- A hand-written nuScr protocol: `stjp plan --task ... --roles ... --file p.nuscr`.

