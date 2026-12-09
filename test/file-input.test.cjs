const assert = require('node:assert/strict');
const {readFileSync} = require('node:fs');
const {join} = require('node:path');
const {test} = require('node:test');
const {runInNewContext} = require('node:vm');
const {File} = require('node:buffer');
const root = join(__dirname, '..');
const html = readFileSync(join(root, 'frontend/index.html'), 'utf8');
const script = readFileSync(join(root, 'frontend/studio.js'), 'utf8');

test('a selected PDF submits with an empty textarea even without a change event', async () => {
  assert.doesNotMatch(html.match(/<textarea\b[^>]*>/)[0], /\brequired\b/);
  const fields = new Map([...html.matchAll(/\bid="([^"]+)"/g)].map(([, id]) =>
    [id, {value: '', files: [], focus() {}}]));
  const requests = [];
  runInNewContext(script, {
    document: {getElementById: id => fields.get(id)}, window: {addEventListener() {}},
    location: {hash: ''}, URLSearchParams, FormData,
    fetch: async (url, options) => {
      requests.push({url, options});
      return {ok: false, json: async () => ({detail: 'Test response'})};
    }
  });
  const submit = () => fields.get('form').onsubmit({preventDefault() {}});
  await submit();
  assert.equal(requests.length, 0);
  const pdf = readFileSync(join(root, 'data/examples/the-blue-button.pdf'));
  fields.get('story-file').files = [new File([pdf], 'book.pdf', {type: 'application/pdf'})];
  await submit();
  assert.equal(requests[0].url, '/screenplay/upload');
  const sent = requests[0].options.body.get('file');
  assert.deepEqual(Buffer.from(await sent.arrayBuffer()), pdf);
  fields.get('story-file').files = [];
  fields.get('source').value = 'A pasted story.';
  await submit();
  assert.equal(requests[1].url, '/screenplay');
  assert.equal(requests[1].options.body, 'A pasted story.');
});

test('live snapshots append each action once and preserve expanded review details', async () => {
  function element() {
    return {
      children: [], dataset: {}, textContent: '', hidden: false,
      append(child) { this.children.push(child); },
      replaceChildren() { this.children.length = 0; },
      querySelector() { return this; },
      add() {}
    };
  }
  const fields = new Map([...html.matchAll(/\bid="([^"]+)"/g)].map(([, id]) => [id, element()]));
  const run = {id: 'a'.repeat(32), project: 'b'.repeat(32), started_at: '2026-01-01T00:00:00Z',
               source: {filename: 'book.pdf', passages: 51, episodes: 3}, events: []};
  const step = {role: 'reviewing', label: 'Requested revisions', time: run.started_at,
                details: ['E01-S01 · Establish the relationship.']};
  let hash;
  const context = {document: {getElementById: id => fields.get(id), createElement: element},
                   location: {hash: ''}, URLSearchParams, window: {addEventListener() {}},
                   history: {replaceState(a, b, url) { hash = url; }}, Option: class {},
                   fetch: async () => ({ok: true, text: async () => 'Title\nEPISODE 1'})};
  runInNewContext(script, context);
  context.drawActivity({...run, status: 'writing', events: [step]});
  const list = fields.get('activity-log');
  list.children[0].children[0].open = true;
  await context.followRun(run.id, {...run, status: 'done', version: 1, events: [step,
    {...step, label: 'Approved screenplay', details: []}]});
  assert.equal(list.children.length, 2);
  assert.equal(fields.get('review-decisions').textContent, 'Critic decisions · Requested revision → Approved');
  assert.equal(list.children[0].children[0].open, true);
  assert.match(fields.get('activity-source').textContent, /book.pdf · 51/);
  assert.equal(fields.get('script').textContent, 'Title\nEPISODE 1');
  assert.equal(hash, '#run=' + run.id);
});
