"""A real process a process role can run: a mock of an extraction and validation pipeline
(invoice extraction, timesheet extraction, validation, classification), as one OS process.

Input: a JSON config on stdin, written by the agent that asked for the run (for example
{"prompt_version": "v3", "model": "gpt-5.4", "fail": false, "seconds": 1}).
Output: one JSON object on stdout with the stage results and the quality metrics; exit code 0
when the pipeline completed, 1 when it failed (config "fail": true, or model "broken").

The metrics are deterministic for a config (a hash of its text), so an evaluation agent can
compare two configs and a run can be replayed. Nothing here reads the network or the disk.
"""
from __future__ import annotations

import hashlib
import json
import sys
import time


def metrics_for(config: dict) -> dict:
    seed = int(hashlib.sha256(json.dumps(config, sort_keys=True).encode('utf-8')).hexdigest()[:8], 16)

    def score(offset: int, low: float, high: float) -> float:
        return round(low + ((seed >> offset) % 1000) / 1000 * (high - low), 3)
    return {
        'extraction_quality': {'invoice_header_accuracy': score(0, 0.85, 0.99), 'invoice_line_accuracy': score(4, 0.80, 0.98),
                               'timesheet_extraction_accuracy': score(8, 0.82, 0.99)},
        'compliance_quality': {'validation_precision': score(12, 0.86, 0.99), 'false_positive_rate': score(16, 0.005, 0.08),
                               'false_negative_rate': score(20, 0.005, 0.09)},
    }


def main() -> int:
    raw = sys.stdin.read()
    try:
        config = json.loads(raw) if raw.strip() else {}
        if not isinstance(config, dict):
            config = {'config': config}
    except json.JSONDecodeError:
        config = {'config_text': raw[:500]}
    seconds = float(config.get('seconds', 0.5) or 0)
    stages = ['invoice_extraction', 'timesheet_extraction', 'validation', 'classification']
    done: list[str] = []
    for stage in stages:
        time.sleep(min(seconds / len(stages), 5.0))
        done.append(stage)
        if config.get('fail') is True or str(config.get('model', '')).lower() == 'broken':
            print(json.dumps({'status': 'failed', 'stage': stage, 'stages_done': done[:-1],
                              'error': f'{stage} failed: the configured model produced no output', 'config': config}, ensure_ascii=False))
            return 1
    print(json.dumps({'status': 'completed', 'stages_done': done, 'metrics': metrics_for(config), 'config': config}, ensure_ascii=False))
    return 0


if __name__ == '__main__':
    sys.exit(main())
