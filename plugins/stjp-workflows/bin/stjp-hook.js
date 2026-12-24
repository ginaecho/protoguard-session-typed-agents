#!/usr/bin/env node
'use strict';
// Hook entry point for Claude Code and GitHub Copilot (Claude-format hooks, PascalCase
// events, matcher "Agent"). Usage: stjp-hook.js pre | post — reads the hook JSON on stdin.
//   pre:  PreToolUse on a subagent launch -> deny it if the scheduler does not allow it
//   post: PostToolUse on a subagent       -> run its answer through the gate
// A launch without an [stjp:<Role>] marker is not touched (no output, exit 0).
const fs = require('fs');
const config = require('../lib/config');
const hooks = require('../lib/hooks');

function readInput() {
  try {
    return JSON.parse(fs.readFileSync(0, 'utf8') || '{}');
  } catch (e) {
    return {};
  }
}

const preOutput = ({ allow, message }) => (allow
  ? { hookSpecificOutput: { hookEventName: 'PreToolUse', additionalContext: message } }
  : {
    hookSpecificOutput: { hookEventName: 'PreToolUse', permissionDecision: 'deny', permissionDecisionReason: message },
    permissionDecision: 'deny', permissionDecisionReason: message,   // Copilot's native field names
  });

const postOutput = ({ block, message }) => ({
  ...(block ? { decision: 'block', reason: message } : {}),
  hookSpecificOutput: { hookEventName: 'PostToolUse', additionalContext: message },
});

function main() {
  const phase = process.argv[2];
  const input = readInput();
  if (input.cwd && !process.env.STJP_PROJECT_DIR) process.env.STJP_PROJECT_DIR = input.cwd;
  const toolInput = input.tool_input || input.toolArgs || {};
  if (!hooks.markerOf(toolInput)) return;               // not an STJP subagent
  let output;
  try {
    output = phase === 'pre'
      ? preOutput(hooks.beforeLaunch(toolInput))
      : postOutput(hooks.afterResult(toolInput,
        input.tool_response ?? input.tool_result ?? input.toolResult ?? input.response));   // tool_result: Copilot CLI
  } catch (e) {
    // the session cannot be read or updated: block only when enforcement is hard
    const hard = config.get().enforcement === 'hard';
    const message = `STJP: ${e.message}`;
    output = phase === 'pre' ? preOutput({ allow: !hard, message }) : postOutput({ block: hard, message });
  }
  process.stdout.write(JSON.stringify(output));
}

main();
