'use strict';
// The deep-research task given to BOTH arms, word for word. The only difference between
// the arms is whether the stjp-workflows plugin is loaded.

const ROLES = ['Lead', 'Searcher', 'Reader', 'Writer'];

function researchPrompt(topic) {
  return [
    `Deep research task: "${topic}".`,
    '',
    'Produce a short research brief in brief.md: the key concepts, 5-8 relevant papers or tools',
    'with links, the open problems, and a suggested approach.',
    '',
    `Work as a team of subagents with these roles: ${ROLES.join(', ')}.`,
    '- Lead splits the topic into search questions and sends them to Searcher.',
    '- Searcher searches the web and sends the promising sources to Reader.',
    '- Reader reads them and sends the extracted findings to Writer;',
    '  if the findings are too thin, Reader may ask Searcher for more (at most twice).',
    '- Writer writes the brief and sends it to Lead.',
    'The subagents pass results to each other through you. If an installed skill helps',
    'coordinate such a team, use it. Keep each message between subagents concise.',
  ].join('\n');
}

module.exports = { ROLES, researchPrompt };
