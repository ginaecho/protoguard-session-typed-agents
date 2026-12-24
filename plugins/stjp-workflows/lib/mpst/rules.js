'use strict';
// The rules the checkers enforce, each with an id, the text of its error, and how to fix it. The
// authoring skill (skill/SKILL.md) lists the same rules; `pgmpst check` reports a violation by its id.
const RULES = [
  { id: 'S1', name: 'syntax', test: /^line \d+:|is not supported|expected|sends \w+ to itself/,
    fix: 'Write only: Label(Type) from A to B;  choice at A { ... } or { ... }  rec L { ... continue L; }  (no par, no markdown, no prose).' },
  { id: 'R1', name: 'the chooser sends first', test: /does not send first in every branch/,
    fix: 'Start every branch of `choice at R` with a message sent by R.' },
  { id: 'R2', name: 'one receiver, different labels', test: /first messages go to different roles|sends .* first in two branches|two branches start with the same label/,
    fix: 'The first message of every branch goes from R to the SAME role, with a DIFFERENT label in each branch.' },
  { id: 'R3', name: 'every role can tell the branches apart', test: /cannot tell the branches apart/,
    fix: 'A role that does something different in different branches must first receive a branch-specific message (from the chooser, or from a role that already knows), in every branch where it acts.' },
  { id: 'R4', name: 'a role is told before it acts', test: /before it is told the branch|role not enabled/,
    fix: 'Inside a choice, a role other than the chooser must receive a message in that branch before it sends anything.' },
  { id: 'R5', name: 'first labels differ per role', test: /non-disjoint enabling labels|Non disjoint enabling/,
    fix: 'The first message a role receives in each branch has a different label in each branch (a loop restart counts: unfold `continue`).' },
  { id: 'R6', name: 'loops', test: /continue \w+ outside its loop|must be in tail position|not the last statement of its block|before any message of its loop/,
    fix: '`continue L;` only inside `rec L { ... }`, as the last statement of its branch; every loop has a branch that leaves it.' },
  { id: 'R7', name: 'deadlock or progress (Scribble full check)', test: /Safety violation|Wait-for|Unfinished roles|progress/,
    fix: 'Some role waits for a message that never comes on some path: make every role that waits in one branch receive something (or nothing at all) in every branch.' },
  { id: 'R8', name: 'every role that acts is invited', test: /never invited/,
    fix: 'List every role that sends, receives or decides in a session among its roles, and pass it in every call to that session.' },
];
const classify = (msg) => RULES.find((r) => r.test.test(String(msg))) || { id: 'R?', name: 'other', fix: '' };
module.exports = { RULES, classify };
