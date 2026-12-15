// pi-status.ts: the run-state file the pi-agents dashboard, pi-idle, Waybar and
// notifications read. Contract under test: working/done/error/idle/blocked
// transitions from pi's own events; since only moves on a change; a wait-for
// keepalive turn changes nothing; ci_wait/wait_for watches are published;
// "needs you" (dialog, error, question) notifies once per transition; quit
// removes the file.
import { test } from 'node:test';
import assert from 'node:assert/strict';

delete process.env.PI_STATUS_NOTIFY;
const { setup, asksQuestion, registryEntry, sessionKey } = await import('../../config/pi/extensions/pi-status.ts');

function boot({ branch = [] } = {}) {
  const handlers = {}, bus = {}, writes = [], notes = [], forgets = [], regs = [];
  let removed = false, t = 1000, signal = null;
  const pi = {
    on: (name, fn) => { handlers[name] = fn; },
    events: { on: (name, fn) => { bus[name] = fn; } },
  };
  const api = setup(pi, {
    write: (s) => writes.push(s), remove: () => { removed = true; },
    notify: (pane, kind, text) => notes.push([pane, kind, text]),
    forget: (pane) => forgets.push(pane),
    register: (st, ended) => regs.push([st.session_file, ended]),
    onSignal: (fn) => { signal = fn; },
    now: () => t, pid: 42, pane: '%7',
  });
  const ctx = { cwd: '/w', model: { provider: 'p', id: 'm' }, sessionManager: { getSessionFile: () => '/s.jsonl', getSessionName: () => 'name', getBranch: () => branch } };
  const fire = (name, e = {}) => handlers[name](e, ctx);
  const last = () => writes.at(-1);
  return { api, fire, bus, writes, notes, forgets, regs, last, tick: (ms) => { t += ms; }, removed: () => removed, signal: () => signal() };
}

const user = { role: 'user', content: 'go' };
const reply = (text, extra = {}) => ({ role: 'assistant', content: [{ type: 'text', text }], stopReason: 'stop', ...extra });

async function run(b, text, { settled = {}, extra = {}, prompt = user } = {}) {
  await b.fire('agent_start');
  await b.fire('message_start', { message: prompt });
  await b.fire('message_start', { message: reply(text, extra) });
  await b.fire('message_end', { message: reply(text, extra) });
  await b.fire('agent_settled', { aborted: false, ...settled });
}

test('a fresh start is idle', async () => {
  const b = boot();
  await b.fire('session_start', { reason: 'startup' });
  assert.equal(b.last().state, 'idle');
  assert.equal(b.last().question, false);
});

test('reload restores done-with-question from the branch, silently', async () => {
  const b = boot({ branch: [{ type: 'message', message: user }, { type: 'message', message: reply('Shall I push?') }] });
  await b.fire('session_start', { reason: 'reload' });
  assert.equal(b.last().state, 'done');
  assert.equal(b.last().question, true);
  assert.equal(b.last().last, 'Shall I push?');
  assert.equal(b.last().session_file, '/s.jsonl');
  assert.equal(b.last().model, 'p/m');
  assert.equal(b.notes.length, 0);
});

test('reload after an error or mid-run restores error / idle', async () => {
  const e = boot({ branch: [{ type: 'message', message: reply('', { stopReason: 'error', errorMessage: 'overloaded' }) }] });
  await e.fire('session_start', { reason: 'reload' });
  assert.equal(e.last().state, 'error');
  assert.equal(e.last().error, 'overloaded');
  assert.equal(e.notes.length, 0);
  const u = boot({ branch: [{ type: 'message', message: reply('ok') }, { type: 'message', message: user }] });
  await u.fire('session_start', { reason: 'resume' });
  assert.equal(u.last().state, 'idle');
});

test('a run goes working then done; since moves only on change', async () => {
  const b = boot();
  await b.fire('session_start');
  b.tick(10);
  await b.fire('agent_start');
  await b.fire('message_start', { message: user });
  assert.equal(b.last().state, 'working');
  const since = b.last().since;
  b.tick(10);
  await b.fire('message_end', { message: reply('All gates green.') });
  assert.equal(b.last().since, since);
  b.tick(10);
  await b.fire('agent_settled', { aborted: false });
  assert.equal(b.last().state, 'done');
  assert.equal(b.last().question, false);
  assert.equal(b.last().last, 'All gates green.');
  assert.equal(b.last().since, 1030);
  assert.equal(b.notes.length, 0, 'plain done does not notify by default');
});

test('a question notifies once', async () => {
  const b = boot();
  await b.fire('session_start');
  await run(b, 'Done. Want me to merge it?');
  assert.equal(b.last().question, true);
  assert.deepEqual(b.notes, [['%7', 'question', 'Done. Want me to merge it?']]);
});

test('error state carries the first line; abort is idle', async () => {
  const b = boot();
  await b.fire('session_start');
  await run(b, '', { extra: { stopReason: 'error', errorMessage: '429 rate limited\nmore' } });
  assert.equal(b.last().state, 'error');
  assert.equal(b.last().error, '429 rate limited');
  assert.deepEqual(b.notes.at(-1).slice(0, 2), ['%7', 'error']);
  await run(b, 'partial', { settled: { aborted: true } });
  assert.equal(b.last().state, 'idle');
  assert.equal(b.last().error, undefined);
});

test('a dialog blocks and restores the previous state', async () => {
  const b = boot();
  await b.fire('session_start');
  await b.fire('agent_start');
  await b.fire('message_start', { message: user });
  await b.fire('ui_prompt_start', { kind: 'confirm', title: 'Allow rm?' });
  assert.equal(b.last().state, 'blocked');
  assert.deepEqual(b.last().prompt, { kind: 'confirm', title: 'Allow rm?' });
  assert.deepEqual(b.notes.at(-1), ['%7', 'input', 'Allow rm?']);
  await b.fire('ui_prompt_end');
  assert.equal(b.last().state, 'working');
  assert.equal(b.last().prompt, undefined);
});

test('a keepalive turn changes neither state, since nor last', async () => {
  const b = boot();
  await b.fire('session_start');
  await run(b, 'Waiting on CI.');
  const before = b.last();
  b.tick(5000);
  await run(b, 'still waiting', { prompt: { role: 'custom', customType: 'wait-keepalive', content: 'WAIT KEEPALIVE' } });
  assert.equal(b.last().state, 'done');
  assert.equal(b.last().since, before.since);
  assert.equal(b.last().last, 'Waiting on CI.');
});

test('a real wake-up after waiting is a normal run', async () => {
  const b = boot();
  await b.fire('session_start');
  await run(b, 'x', { prompt: { role: 'custom', customType: 'ci-wait', content: 'CI WAIT RESOLVED' } });
  assert.equal(b.last().last, 'x');
});

test('watches from ci-wait and wait-for are published', async () => {
  const b = boot();
  await b.fire('session_start');
  b.bus['ci-wait:state']({ active: true, watches: [{ id: 'c1', pr: 6063 }] });
  b.bus['wait-for:state']({ active: true, watches: [{ id: 'w1', pane: '%3' }] });
  assert.deepEqual(b.last().waits, { ci: 1, wait_for: 1, labels: ['PR #6063', 'pane %3'], items: [{ label: 'PR #6063' }, { label: 'pane %3' }] });
  b.bus['wait-for:state']({ active: true, watches: [{ id: 'wf1', target: 'command `test -f /tmp/x`' }] });
  assert.deepEqual(b.last().waits.labels, ['PR #6063', 'command `test -f /tmp/x`']);
  b.bus['ci-wait:state']({ active: false, watches: [] });
  assert.equal(b.last().waits.ci, 0);
});

test('wait items carry kind, start, deadline and the command', async () => {
  const b = boot();
  await b.fire('session_start');
  b.bus['wait-for:state']({ active: true, watches: [{ id: 'wf1', target: 'command `x`', kind: 'command', since: 5, deadline: 65, command: 'x' }] });
  assert.deepEqual(b.last().waits.items, [{ label: 'command `x`', kind: 'command', since: 5, deadline: 65, command: 'x' }]);
});

test('leaving a needs-you state forgets the notification', async () => {
  const b = boot();
  await b.fire('session_start');
  await run(b, 'Merge it?');
  assert.equal(b.notes.length, 1);
  assert.deepEqual(b.forgets, []);
  await b.fire('agent_start');
  await b.fire('message_start', { message: user });
  assert.deepEqual(b.forgets, ['%7'], 'answered: working again');
  await run(b, 'Done.');
  assert.deepEqual(b.forgets, ['%7'], 'working -> done is not a needs transition');
});

test('registry: start registers, deliberate exits end, signals and reload do not', async () => {
  for (const [reason, signalled, ended] of [['quit', false, true], ['quit', true, false], ['reload', false, false], ['new', false, true], ['fork', false, true]]) {
    const b = boot();
    await b.fire('session_start');
    assert.deepEqual(b.regs, [['/s.jsonl', false]]);
    if (signalled) b.signal();
    await b.fire('session_shutdown', { reason });
    assert.deepEqual(b.regs.slice(1), ended ? [['/s.jsonl', true]] : [], `${reason} signalled=${signalled}`);
  }
});

test('registry entry keeps pi-agents fields and takes tmux names from the pane', () => {
  const st = { session_file: '/s/2026_x.jsonl', cwd: '/w', pane: '%4', pid: 9, session_name: null };
  const old = { pr: 12, parent: 'orch', sess: 'Old', wname: 'stale', cat: 'done' };
  const e = registryEntry(old, st, sessionKey(st.session_file), 'Work\t3\tbeta\n', 5);
  assert.deepEqual(e, { pr: 12, parent: 'orch', cat: 'done', key: '2026_x', session_file: '/s/2026_x.jsonl', cwd: '/w',
    pane: '%4', pid: 9, session_name: null, seen: 5, sess: 'Work', win: '3', wname: 'beta' });
  assert.equal(registryEntry(old, st, '2026_x', '', 5).wname, 'stale', 'no tmux: keep the last known names');
});

test('quit removes the file, reload keeps it', async () => {
  const b = boot();
  await b.fire('session_shutdown', { reason: 'reload' });
  assert.equal(b.removed(), false);
  await b.fire('session_shutdown', { reason: 'quit' });
  assert.equal(b.removed(), true);
});

test('asksQuestion', () => {
  assert.equal(asksQuestion('Merged. Should I delete the branch'), true);
  assert.equal(asksQuestion('Done.\n\nWant me to build 1 and 2?'), true);
  assert.equal(asksQuestion('All green, merged, cleaned up.'), false);
  assert.equal(asksQuestion('```\nwhy?\n```\nFixed.'), false);
  assert.equal(asksQuestion(''), false);
});
