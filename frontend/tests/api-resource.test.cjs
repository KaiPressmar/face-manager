const test = require('node:test');
const assert = require('node:assert/strict');
const load = require('./load-typescript.cjs');
const { createApiResource } = load('src/utils/apiResource.ts');

function deferred() {
  let resolve; let reject;
  const promise = new Promise((res, rej) => { resolve = res; reject = rej; });
  return { promise, resolve, reject };
}
const tick = () => new Promise((resolve) => setImmediate(resolve));

function harness(options = {}) {
  const handlers = new Map();
  const calls = [];
  const states = [];
  const resource = createApiResource({
    loader: (signal) => { const call = { ...deferred(), signal }; calls.push(call); return call.promise; },
    subscribe: (topic, handler) => {
      handlers.set(topic, handler);
      return () => handlers.delete(topic);
    },
    onChange: (state) => states.push(state),
    ...options,
  });
  return { resource, handlers, calls, states, last: () => states[states.length - 1] };
}

test('stale response of an older load is ignored', async () => {
  const h = harness();
  h.resource.start();
  h.resource.reload();
  assert.equal(h.calls[0].signal.aborted, true);
  h.calls[1].resolve('new');
  h.calls[0].resolve('old');
  await tick();
  assert.equal(h.last().data, 'new');
  assert.equal(h.last().loading, false);
});

test('response after stop never reaches the state', async () => {
  const h = harness();
  h.resource.start();
  const before = h.states.length;
  h.resource.stop();
  h.calls[0].resolve('late');
  await tick();
  assert.equal(h.states.length, before);
  assert.equal(h.handlers.size, 0);
});

test('topic event reloads and keeps previous data while loading', async () => {
  const h = harness({ topics: ['clusters'] });
  h.resource.start();
  h.calls[0].resolve('a');
  await tick();
  h.handlers.get('clusters')({});
  assert.equal(h.calls.length, 2);
  assert.equal(h.last().loading, true);
  assert.equal(h.last().data, 'a');
});

test('shouldReload filters payloads and reset clears data', async () => {
  const h = harness({
    topics: ['clusters'],
    shouldReload: (_topic, p) => (p.reason === 'database_import' ? 'reset' : p.reason === 'albums_changed'),
  });
  h.resource.start();
  h.calls[0].resolve('a');
  await tick();
  h.handlers.get('clusters')({ reason: 'other' });
  assert.equal(h.calls.length, 1);
  h.handlers.get('clusters')({ reason: 'database_import' });
  assert.equal(h.calls.length, 2);
  assert.equal(h.last().data, undefined);
});

test('bursts of topic events are coalesced into one reload', async () => {
  const h = harness({ topics: ['clusters', 'favorites'], debounceMs: 10 });
  h.resource.start();
  h.calls[0].resolve('a');
  await tick();
  for (let i = 0; i < 5; i += 1) h.handlers.get(i % 2 ? 'favorites' : 'clusters')({});
  assert.equal(h.calls.length, 1);
  await new Promise((resolve) => setTimeout(resolve, 40));
  assert.equal(h.calls.length, 2);
});

test('pending debounce is cancelled by stop', async () => {
  const h = harness({ topics: ['clusters'], debounceMs: 10 });
  h.resource.start();
  h.handlers.get('clusters')({});
  h.resource.stop();
  await new Promise((resolve) => setTimeout(resolve, 30));
  assert.equal(h.calls.length, 1);
});

test('errors surface their message and the next load clears them', async () => {
  const h = harness();
  h.resource.start();
  h.calls[0].reject(new Error('Die Alben konnten nicht geladen werden.'));
  await tick();
  assert.equal(h.last().error, 'Die Alben konnten nicht geladen werden.');
  assert.equal(h.last().loading, false);
  h.resource.reload();
  assert.equal(h.last().error, '');
  h.calls[1].reject('boom');
  await tick();
  assert.equal(h.last().error, 'Daten konnten nicht geladen werden.');
});

test('aborted failure of a superseded load is not reported', async () => {
  const h = harness();
  h.resource.start();
  h.resource.reload();
  h.calls[0].reject(new Error('aborted'));
  await tick();
  assert.equal(h.last().error, '');
});
