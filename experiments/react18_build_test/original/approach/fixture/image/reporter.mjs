// Trusted node:test reporter: one JSON line per top-level test result.
export default async function* reporter(source) {
  for await (const event of source) {
    if (event.type !== 'test:pass' && event.type !== 'test:fail') continue;
    const data = event.data;
    if (data.nesting !== 0) continue;
    const error = data.details && data.details.error;
    const cause = error && (error.cause || error);
    yield JSON.stringify({
      status: event.type === 'test:pass' ? 'pass' : 'fail',
      name: String(data.name),
      skip: Boolean(data.skip),
      todo: Boolean(data.todo),
      message: cause ? String(cause.message || cause).slice(0, 800) : null,
    }) + '\n';
  }
}
