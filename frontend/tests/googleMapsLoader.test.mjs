import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import vm from 'node:vm';
import ts from 'typescript';

const source = ts.transpileModule(readFileSync(new URL('../src/googleMapsLoader.ts', import.meta.url), 'utf8'), {
  compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020 },
}).outputText;

function harness() {
  const scripts = [];
  const timers = new Map();
  let nextTimer = 0;
  const window = {};
  const context = {
    exports: {}, window, URLSearchParams,
    setTimeout: (callback) => { timers.set(++nextTimer, callback); return nextTimer; },
    clearTimeout: (id) => timers.delete(id),
    setInterval: (callback) => { timers.set(++nextTimer, callback); return nextTimer; },
    clearInterval: (id) => timers.delete(id),
    document: {
      querySelector: () => scripts[0] ?? null,
      createElement: () => ({ remove() { scripts.splice(scripts.indexOf(this), 1); } }),
      head: { appendChild: (script) => scripts.push(script) },
    },
  };
  vm.runInNewContext(source, context);
  const library = { PlaceAutocompleteElement: class {} };
  const install = () => { window.google = { maps: { importLibrary: async () => library } }; };
  return { ...context.exports, scripts, timers, window, install };
}

test('waits for Google callback and Places import, not the script load event; shares one load', async () => {
  const h = harness();
  const first = h.loadMapsOnce('test-key');
  assert.equal(h.loadMapsOnce('test-key'), first);
  assert.equal(h.scripts.length, 1);
  assert.equal(new URL(h.scripts[0].src).searchParams.get('callback'), '__agreementMapsReady');
  let resolved = false;
  first.then(() => { resolved = true; });
  h.scripts[0].onload?.();
  await Promise.resolve();
  assert.equal(resolved, false);
  h.install();
  h.window.__agreementMapsReady();
  await first;
  assert.equal(h.timers.size, 0);
});

test('failed script is removed so a retry can load successfully', async () => {
  const h = harness();
  const first = h.loadMapsOnce('test-key');
  const rejected = assert.rejects(first, /could not be reached/);
  h.scripts[0].onerror();
  await rejected;
  assert.equal(h.scripts.length, 0);
  const second = h.loadMapsOnce('test-key');
  assert.equal(h.scripts.length, 1);
  h.install();
  h.window.__agreementMapsReady();
  await second;
});

test('timeout frees the loader for retry and a late callback is safe', async () => {
  const h = harness();
  const first = h.loadMapsOnce('test-key');
  const rejected = assert.rejects(first, /timed out/);
  [...h.timers.values()][0]();
  await rejected;
  assert.equal(h.scripts.length, 0);
  assert.equal(h.timers.size, 0);
  assert.doesNotThrow(() => h.window.__agreementMapsReady());
});

test('uses an existing Maps script and clears polling once its library is ready', async () => {
  const h = harness();
  h.scripts.push({});
  const ready = h.loadMapsOnce('test-key');
  h.install();
  [...h.timers.values()][1]();
  await ready;
  assert.equal(h.scripts.length, 1);
  assert.equal(h.timers.size, 0);
});

test('auth failures after initialization still notify mounted components; unsubscribe works', async () => {
  const h = harness();
  let previousCalls = 0;
  h.window.gm_authFailure = () => { previousCalls += 1; };
  h.install();
  await h.loadMapsOnce('test-key');
  let errors = 0;
  const unsubscribe = h.onMapsAuthFailure(() => { errors += 1; });
  h.window.gm_authFailure();
  assert.equal(errors, 1);
  assert.equal(previousCalls, 1);
  unsubscribe();
  h.window.gm_authFailure();
  assert.equal(errors, 1);
});

test('auth failure while loading rejects promptly and clears timers', async () => {
  const h = harness();
  const first = h.loadMapsOnce('test-key');
  const rejected = assert.rejects(first, /authentication failed/);
  h.window.gm_authFailure();
  await rejected;
  assert.equal(h.timers.size, 0);
  assert.equal(h.scripts.length, 0);
});
