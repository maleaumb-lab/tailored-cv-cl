// A tiny test harness for the interface modules, run in headless Chrome (no Node).
//
//   import { test, assert, assertEqual, run } from './harness.js';
//   test('adds', () => assertEqual(1 + 1, 2));
//   test('waits', async () => { ... });
//   run();
//
// run() executes the cases in order and writes the outcome into document.title as JSON:
// {"done": true, "passed": n, "failed": n, "results": [{"name", "ok", "error"?}]}.
// tests/test_js_*.py read that title from `chrome --dump-dom`. The same results are listed
// in the page for a person opening it in a browser.

const cases = [];

export function test(name, fn) {
  cases.push({ name, fn });
}

function show(value) {
  try {
    return JSON.stringify(value);
  } catch (ignored) {
    return String(value);
  }
}

// Deep equality through JSON (plain data: strings, numbers, booleans, null, arrays, objects).
export function assertEqual(actual, expected, message) {
  const a = show(actual);
  const e = show(expected);
  if (a !== e) {
    throw new Error(`${message ? message + ': ' : ''}expected ${e}, got ${a}`);
  }
}

export function assert(condition, message) {
  if (!condition) throw new Error(message || 'assertion failed');
}

export async function run() {
  const results = [];
  for (const { name, fn } of cases) {
    try {
      await fn();
      results.push({ name, ok: true });
    } catch (exc) {
      results.push({ name, ok: false, error: String((exc && exc.stack) || exc) });
    }
  }
  const failed = results.filter((r) => !r.ok).length;
  const summary = { done: true, passed: results.length - failed, failed, results };
  const list = document.createElement('ol');
  list.className = 'test-results';
  for (const r of results) {
    const item = document.createElement('li');
    item.textContent = `${r.ok ? 'PASS' : 'FAIL'}  ${r.name}${r.ok ? '' : '\n' + r.error}`;
    list.appendChild(item);
  }
  document.body.appendChild(list);
  document.title = JSON.stringify(summary);
  return summary;
}

// A page error before or during the run still ends with a readable title.
window.addEventListener('error', (event) => {
  if (String(document.title).startsWith('{"done"')) return;
  document.title = JSON.stringify({ done: true, passed: 0, failed: 1, results: [{ name: 'page error', ok: false, error: String(event.message) }] });
});
