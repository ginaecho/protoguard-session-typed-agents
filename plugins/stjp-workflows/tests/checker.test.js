'use strict';
// The ProtoGuard checker (lib/checker.js): one verdict, the union of Scribble's and nuScr's rules; a rejection is
// repaired by code (branch notices), the runs unchanged with the notices erased.
const test = require('node:test');
const assert = require('node:assert');
const checker = require('../lib/checker');

// C is reached by Info in both branches but replies only in one: it cannot tell them apart (R3); neither nuScr nor
// Scribble Java accepts it
const AMBIGUOUS = `global protocol P(role A, role B, role C) {
  choice at A {
    Ok(note: String) from A to B;
    Info(note: String) from B to C;
    Report(note: String) from C to A;
  } or {
    Ko(note: String) from A to B;
    Info(note: String) from B to C;
  }
}
`;

test('a protocol a role cannot read is rejected, then repaired by a notice to that role and accepted', () => {
  const v = checker.check(AMBIGUOUS);
  assert.equal(v.ok, false);
  assert.match(v.errors[0], /^R3 /);
  const r = checker.checkOrRepair(AMBIGUOUS, {});
  assert.equal(r.ok, true);
  assert.equal(r.repaired, 2);                                   // one per branch, both to C, the role that could not tell
  assert.match(r.source, /AChoseOk\(\) from A to C;/);
  assert.ok(checker.check(r.source).ok);
  assert.match(r.source, /Ok\(note: String\) from A to B;/);   // business messages and field names kept
  assert.deepEqual(r.notices.AChoseOk, { by: 'A', when: 'Ok', branch: 'AChoseOk', first: 'Ok', repaired: true });
});

// the same first label reaching a role in two branches is fine when what follows is the same (nuScr and Scribble Java
// both accept it; Scribble's older -oldwf rule, R5, does not decide here)
test('a role reached by the same label in two branches, doing the same after it, is accepted as written', () => {
  const same = AMBIGUOUS.replace('    Info(note: String) from B to C;\n  }', '    Info(note: String) from B to C;\n    Report(note: String) from C to A;\n  }');
  assert.deepEqual(checker.checkOrRepair(same, {}), { ok: true, source: same, notices: {}, errors: [], repaired: 0 });
});

test('an accepted protocol is returned as written, and an unrepairable one is refused with its rule', () => {
  const ok = 'global protocol Q(role A, role B) {\n  Hi(note: String) from A to B;\n}\n';
  assert.deepEqual(checker.checkOrRepair(ok, {}), { ok: true, source: ok, notices: {}, errors: [], repaired: 0 });
  const bad = checker.checkOrRepair('global protocol Q(role A, role B) {\n  Hi() from A to C;\n}\n', {});
  assert.equal(bad.ok, false);
  assert.match(bad.errors[0], /^R8 /);
});
