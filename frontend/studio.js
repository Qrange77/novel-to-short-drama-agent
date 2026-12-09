const el = id => document.getElementById(id);
const node = (tag, text) => {
  const element = document.createElement(tag);
  element.textContent = text;
  return element;
};
let current, output;

function busy(active, message) {
  for (const id of ['submit', 'settings', 'sample', 'review-demo', 'revise']) el(id).disabled = active;
  el('status').textContent = message;
}

async function checked(url, options) {
  const response = await fetch(url, options);
  if (!response.ok) {
    if (response.status === 404 && url === '/screenplay/upload') {
      throw new Error('This server has no screenplay upload endpoint. Restart the project server, refresh the page, and select your file again.');
    }
    const data = await response.json().catch(() => null);
    throw new Error(typeof data?.detail === 'string' ? data.detail : 'The request failed. Please retry.');
  }
  return response;
}

function selectProject(project, version, episodeCount, title, script) {
  current = {project, version, episodeCount};
  el('sample-workflow').hidden = project !== 'sample';
  el('revision-panel').hidden = project === 'sample';
  el('workspace-title').textContent = title;
  el('form').hidden = el('introduction').hidden = true;
  el('episode-label').textContent = episodeCount === 1 ? 'Film' : 'Episode';
  if (window.StudioFlow) {
    el('video-flow').replaceChildren();
    el('video-history').replaceChildren();
    if (project !== 'sample') loadVideoHistory(project, version);
  }
  output = null;
  el('result').hidden = !script;
  el('script').textContent = script || '';
  if (script) el('result').querySelector('details').open = true;
  el('production').hidden = false;
  el('pack').hidden = true;
  el('project-title').textContent = title;
  el('episode').replaceChildren();
  for (let i = 1; i <= episodeCount; i++) el('episode').add(new Option(episodeCount === 1 ? 'Full film' : String(i), i));
  history.replaceState(null, '', '#' + new URLSearchParams({project, version}));
}

function showPack(data) {
  output = data;
  const pack = data.pack;
  const textOnly = el('images').value === 'text';
  el('episode-title').textContent = pack.episode_title;
  const count = pack.scenes.reduce((sum, scene) => sum + scene.shots.length, 0);
  el('totals').textContent = pack.seconds + 's · ' + count + ' shots · ' + pack.profile.target + ' · ' + pack.profile.aspect;
  const container = el('shots');
  container.replaceChildren();
  for (const scene of pack.scenes) {
    container.append(node('h3', scene.scene + ' · ' + scene.setting));
    for (const shot of scene.shots) {
      const detail = node('details', '');
      detail.append(node('summary', shot.id + ' · ' + shot.seconds + 's · ' + shot.cut_reason));
      detail.append(node('p', 'Generate ' + shot.generation_seconds + 's. Use 0–' + shot.seconds + 's.'));
      if (!textOnly && shot.reference_plan.length) {
        detail.append(node('h4', 'Reference images to attach in order'));
        const list = node('ol', '');
        for (const ref of shot.reference_plan) list.append(node('li', ref.subject + ' · ' + ref.state + ' — ' + ref.use));
        detail.append(list);
      }
      const prompt = textOnly ? shot.standalone_prompt : shot.video_prompt;
      for (const [label, value] of [['First frame', shot.first_frame_prompt], ['Video prompt', prompt]]) {
        const pre = node('pre', value);
        pre.className = 'prompt';
        detail.append(node('h4', label), pre);
      }
      const copy = node('button', 'Copy video prompt');
      copy.className = 'secondary';
      copy.onclick = async () => {
        try {
          await navigator.clipboard.writeText(prompt);
          el('status').textContent = shot.id + ' copied.';
        } catch {
          el('status').textContent = 'Select the video prompt above to copy it.';
        }
      };
      detail.append(copy);
      container.append(detail);
    }
  }
  el('pack').hidden = false;
}

async function direct() {
  const profile = {target: el('target').value, aspect: el('aspect').value};
  const sample = current.project === 'sample';
  el('pack').hidden = true;
  if (!sample) el('video-flow').scrollIntoView({block:'nearest'});
  busy(true, sample ? 'Opening recorded example…' : 'Designing and reviewing shots for this episode…');
  try {
    const response = sample
      ? await checked('/sample/video-prompts?' + new URLSearchParams({...profile, number: el('episode').value}))
      : await checked('/projects/' + current.project + '/versions/' + current.version + '/episodes/' +
                      el('episode').value + '/video-prompts', {method: 'POST',
                        headers: {'Content-Type': 'application/json', Accept:'application/vnd.drama.run+json'}, body: JSON.stringify(profile)});
    if (response.status === 202) {
      await followVideo(await response.json());
      return;
    }
    showPack(await response.json());
    busy(false, sample ? 'Recorded example ready.' : 'Video prompts ready.');
  } catch (error) {
    busy(false, error.message);
  }
}

async function openSample() {
  el('activity').hidden = true;
  busy(true, 'Opening the recorded adaptation…');
  try {
    const sample = await checked('/studio-assets/magi-workflow.json').then(response => response.json());
    selectProject('sample', sample.version, sample.episodes, sample.title, sample.screenplay);
    el('result').querySelector('details').open = false;
    el('sample-brief').textContent = sample.brief;
    for (const [id, steps] of [['sample-editorial', sample.editorial], ['sample-shot-review', sample.shot_review]]) {
      const container = el(id);
      container.replaceChildren();
      for (const step of steps) {
        const details = node('details', '');
        details.append(node('summary', step.title));
        for (const line of step.details) details.append(node('p', line));
        if (id === 'sample-editorial') {
          const item = node('li', '');
          item.append(details);
          container.append(item);
          if (step.title === 'Critic · Requested revision') details.open = true;
        } else container.append(details);
      }
    }
    await direct();
  } catch (error) {
    busy(false, error.message);
  }
}

function drawActivity(run) {
  el('retry').hidden = !run.can_retry;
  el('form').hidden = el('introduction').hidden = true;
  window.StudioFlow?.update(el('writing-flow'), run);
  if (window.StudioFlow) showRuntime(run.runtime_estimate, run.actual_seconds);
  const panel = el('activity');
  const log = el('activity-log');
  const decisions = run.events.filter(step => step.role === 'reviewing' &&
    (step.decision || ['Approved screenplay', 'Requested revisions'].includes(step.label)))
    .map(step => step.decision === 'accept' || step.label === 'Approved screenplay' ? 'Approved' : 'Requested revision');
  const summary = el('review-decisions');
  const prefix = run.origin === 'reference_replay' ? 'Recorded Critic decisions' : 'Critic decisions';
  const decisionText = decisions.length ? prefix + ' · ' + decisions.join(' → ')
    : (run.status === 'reviewing' ? 'Critic is reviewing the draft.' : 'No Critic decision yet.');
  if (summary.textContent !== decisionText) summary.textContent = decisionText;
  if (panel.dataset.run !== run.id) {
    panel.dataset.run = run.id;
    log.replaceChildren();
    if (run.origin === 'reference_replay') log.parentElement.open = true;
  }
  panel.hidden = false;
  if (run.source) el('activity-source').textContent =
    run.source.filename + ' · ' + run.source.passages + ' source passages read';
  for (const step of run.events.slice(log.children.length)) {
    const item = node('li', '');
    const role = step.role === 'writing' ? 'Writer' : 'Critic';
    const elapsed = Math.max(0, Math.round((Date.parse(step.time) - Date.parse(run.started_at)) / 1000));
    const title = role + ' · ' + step.label;
    if (step.details.length) {
      const detail = node('details', '');
      detail.append(node('summary', title));
      for (const line of step.details) detail.append(node('p', line));
      item.append(detail);
    } else item.append(node('span', title));
    if (Number.isFinite(elapsed)) {
      const time = node('span', ' +' + elapsed + 's');
      time.className = 'step-time';
      item.append(time);
    }
    log.append(item);
  }
  const running = ['writing', 'reviewing'].includes(run.status);
  const last = run.finished_at || run.events.at(-1)?.time || run.started_at;
  const seconds = Math.floor(((running ? Date.now() : Date.parse(last)) - Date.parse(run.started_at)) / 1000);
  el('activity-elapsed').textContent = Number.isFinite(seconds) ? Math.max(0, seconds) + 's elapsed' : '';
  const active = {writing: 'Writer is preparing the next action…', reviewing: 'Critic is reviewing the draft…',
                  done: 'Screenplay approved.', failed: run.error, interrupted: run.error};
  const working = run.operations?.filter(op => !op.ended).at(-1);
  const delayed = run.stalled_since && 'The worker has stopped recording progress. ' +
    (run.can_retry ? 'You can resume from the last saved step.' : 'A newer screenplay version is available.');
  const message = delayed || (running && working ? working.agent + ' · ' + working.name : active[run.status] || 'Run stopped before approval.');
  if (el('activity-now').textContent !== message) el('activity-now').textContent = message;
}

let activePoll = 0;
async function followRun(id, initial) {
  const poll = ++activePoll;
  const hash = '#' + new URLSearchParams({run: id});
  history.replaceState(null, '', hash);
  let run = initial;
  while (poll === activePoll) {
    if (!run) run = await checked('/runs/' + id + '/activity').then(r => r.json());
    if (poll !== activePoll) return;
    if (run.continued_as) return followRun(run.continued_as);
    drawActivity(run);
    if (run.status === 'done') {
      const base = '/projects/' + run.project + '/versions/' + run.version;
      const script = await checked(base + '/screenplay').then(r => r.text());
      selectProject(run.project, run.version, run.source.episodes, script.split('\n')[0], script);
      history.replaceState(null, '', hash);
      busy(false, 'Screenplay ready.');
      if (window.StudioFlow) studioHistory();
      return;
    }
    if (!['writing', 'reviewing'].includes(run.status)) {
      busy(false, run.error || 'Run stopped before approval.');
      if (window.StudioFlow) studioHistory();
      return;
    }
    await new Promise(resolve => setTimeout(resolve, 900));
    run = null;
  }
}

function updateSource() {
  const file = el('story-file').files[0];
  const hasFile = Boolean(file);
  el('file-name').textContent = file?.name || 'No file selected';
  el('source').disabled = hasFile;
  el('clear-file').hidden = !hasFile;
}
el('choose-file').onclick = () => el('story-file').click();
el('story-file').onchange = () => {
  updateSource();
  el('status').textContent = '';
};
el('clear-file').onclick = () => {
  el('story-file').value = '';
  updateSource();
  el('status').textContent = '';
};
window.addEventListener('pageshow', updateSource);

el('form').onsubmit = async event => {
  event.preventDefault();
  const file = el('story-file').files[0];
  const source = el('source').value;
  if (!file && !source.trim()) {
    el('status').textContent = 'Choose a PDF or TXT file, or paste the novel text.';
    el('choose-file').focus();
    return;
  }
  el('activity').hidden = el('production').hidden = el('result').hidden = true;
  const accept = 'application/vnd.drama.run+json';
  busy(true, 'Reading your story…');
  try {
    let response;
    const format = el('story-format').value;
    const query = format === 'film' ? '?format=film' : format === 'series'
      ? '?' + new URLSearchParams({format, episodes:el('episode-count').value, seconds:el('episode-seconds').value}) : '';
    if (file) {
      const body = new FormData();
      body.append('file', file);
      response = await checked('/screenplay/upload'+query, {method: 'POST', headers: {Accept: accept}, body});
    } else {
      response = await checked('/screenplay'+query, {method: 'POST', headers: {Accept: accept, 'Content-Type': 'text/plain; charset=utf-8'},
                                               body: source});
    }
    if (response.status === 202) {
      const run = await response.json();
      studioHistory();
      busy(true, 'Adaptation in progress…');
      await followRun(run.id, run);
      return;
    }
    const script = await response.text();
    selectProject(response.headers.get('X-Project-Id'), Number(response.headers.get('X-Screenplay-Version')),
                  Number(response.headers.get('X-Episodes')), script.split('\n')[0], script);
    busy(false, 'Screenplay ready.');
  } catch (error) {
    busy(false, error.message);
  }
};
el('sample').onclick = openSample;
el('review-demo').onclick = async () => {
  busy(true, 'Replaying the recorded editorial decisions…');
  try {
    const run = await checked('/demo', {method: 'POST'}).then(response => response.json());
    await followRun(run.id);
  } catch (error) {
    busy(false, error.message);
  }
};
el('revision').onsubmit = async event => {
  event.preventDefault();
  const instruction = el('revision-note').value.trim();
  if (!instruction || !current) return;
  busy(true, 'Sending revisions to the writer…');
  try {
    const response = await checked('/projects/' + current.project + '/runs', {
      method: 'POST', headers: {'Content-Type':'application/json', Accept:'application/vnd.drama.run+json'},
      body: JSON.stringify({base_version:current.version, instruction})
    });
    const run = await response.json();
    await followRun(run.id, run);
  } catch (error) {
    busy(false, error.message);
  }
};
el('retry').onclick = async () => {
  const id = el('activity').dataset.run;
  el('retry').disabled = true;
  busy(true, 'Resuming adaptation…');
  try {
    const response = await checked('/runs/' + id + '/retry', {method: 'POST'});
    const next = await response.json();
    await followRun(next.id, next);
  } catch (error) {
    busy(false, error.message);
  } finally {
    el('retry').disabled = false;
  }
};
el('direct').onclick = direct;
for (const id of ['episode', 'target', 'aspect']) el(id).onchange = () => {
  output = null;
  el('pack').hidden = true;
  if (current?.project === 'sample') direct();
};
el('images').onchange = () => { if (output) showPack(output); };
for (const id of ['markdown', 'json']) {
  el(id).onclick = () => {
    const md = id === 'markdown';
    const pack = output.pack;
    const markdown = el('images').value === 'text' ? output.standalone_markdown : output.markdown;
    const url = URL.createObjectURL(new Blob([md ? markdown : JSON.stringify(pack, null, 2)],
                                             {type: md ? 'text/markdown' : 'application/json'}));
    const a = document.createElement('a');
    a.href = url;
    a.download = 'EP' + pack.episode + '-v' + pack.version + '-' + pack.profile.target + '-' +
                 pack.profile.aspect.replace(':', 'x') + (md ? '.md' : '.json');
    a.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  };
}

async function restore() {
  const params = new URLSearchParams(location.hash.slice(1));
  const project = params.get('project'), version = params.get('version');
  const video = params.get('video');
  if (/^[a-f0-9]{32}(?:-[a-f0-9]{32})?$/.test(video)) {
    busy(true,'Restoring production…');
    try {
      const state = await checked('/video-runs/'+video).then(r=>r.json());
      const base='/projects/'+state.project+'/versions/'+state.version;
      const [result,script]=await Promise.all([checked(base).then(r=>r.json()),checked(base+'/screenplay').then(r=>r.text())]);
      selectProject(state.project,state.version,result.season.episodes.length,result.season.title,script);
      const editorial=await checked('/runs/'+result.run+'/activity').then(r=>r.json());
      drawActivity(editorial);
      el('episode').value=state.episode;el('target').value=state.profile.target;el('aspect').value=state.profile.aspect;
      await followVideo(state);
    } catch(error) {busy(false,error.message);}
    return;
  }
  const run = params.get('run');
  if (/^[a-f0-9]{32}(?:-[a-f0-9]{32})?$/.test(run)) {
    busy(true, 'Opening agent activity…');
    try { await followRun(run); } catch (error) { busy(false, error.message); }
    return;
  }
  if (project === 'sample') return openSample();
  if (!/^[a-f0-9]{32}$/.test(project) || !/^[1-9]\d*$/.test(version)) return;
  busy(true, 'Opening approved version…');
  try {
    const base = '/projects/' + project + '/versions/' + version;
    const [result, script] = await Promise.all([checked(base).then(r => r.json()),
                                               checked(base + '/screenplay').then(r => r.text())]);
    selectProject(project, version, result.season.episodes.length, result.season.title, script);
    if (result.origin === 'studio') drawActivity(await checked('/runs/'+result.run+'/activity').then(r=>r.json()));
    busy(false, 'Screenplay ready.');
  } catch (error) {
    busy(false, error.message);
  }
}
async function followVideo(state) {
  history.replaceState(null,'','#video='+state.id);
  while (true) {
    window.StudioFlow.update(el('video-flow'), state);
    if (state.status === 'running') el('status').textContent = state.operations.filter(op=>!op.ended).at(-1)?.name || 'Preparing production…';
    if (state.status === 'done') {
      showPack(await checked('/video-runs/'+state.id+'/result').then(r=>r.json()));
      busy(false,'Video prompts ready.');
      break;
    }
    if (state.status !== 'running') {busy(false,state.error || state.status);break;}
    await new Promise(resolve=>setTimeout(resolve,900));
    state=await checked('/video-runs/'+state.id).then(r=>r.json());
  }
  loadVideoHistory(state.project,state.version);
}

async function loadVideoHistory(project,version) {
  const area=el('video-history');
  try {
    const jobs=await checked('/projects/'+project+'/versions/'+version+'/video-runs').then(r=>r.json());
    if(current?.project!==project || current.version!==version) return;
    area.replaceChildren();
    if (!jobs.length) return;
    const details=node('details','');details.append(node('summary','Production runs ('+jobs.length+')'));
    for(const job of jobs) {
      const link=node('a',(current.episodeCount===1?'Film':'Episode '+job.episode)+' · '+job.status+' · '+new Date(job.started).toLocaleString());
      link.href='#video='+job.id;details.append(link,node('br',''));
    }
    area.append(details);
  } catch {area.textContent='Production history is unavailable.';}
}

function showRuntime(estimate,actual) {
  const box=el('runtime-estimate');
  if (!estimate) {box.replaceChildren();box.dataset.key='';return;}
  const key=JSON.stringify([estimate,actual]);if(box.dataset.key===key)return;box.dataset.key=key;
  const time=s=>Math.floor(s/60)+'m '+s%60+'s';
  const panel=node('details','');
  panel.append(node('summary','Timing editor · '+time(estimate.seconds)+' estimated'+(actual?' · '+time(actual)+' scripted':'')));
  const list=node('ol','');
  for (const row of estimate.sections) list.append(node('li',row.event+' · '+row.seconds+'s — '+row.timing_basis+
      ' ('+row.spoken_words+' spoken words, '+row.action_seconds+'s action, '+row.pause_seconds+'s pauses; '+row.sources.join(', ')+')'));
  panel.append(list,node('p',estimate.uncertainty));box.replaceChildren(panel);
}

async function studioHistory() {
  const area=el('history');
  try {
    const runs=await checked('/studio/history').then(r=>r.json());
    function draw() {
      const q=el('history-search').value.trim().toLowerCase(), seen=new Set();
      area.replaceChildren();
      for(const run of runs) {
        if(seen.has(run.project)||!run.title.toLowerCase().includes(q)) continue;
        seen.add(run.project);
        const link=node('a',run.title);link.className='history-row';link.href='#run='+run.id;
        link.append(node('small',new Date(run.started).toLocaleDateString()+' · '+run.status));
        if(location.hash==='#run='+run.id)link.setAttribute('aria-current','page');
        area.append(link);
      }
      el('history-count').textContent=String(seen.size);
      if(!seen.size)area.append(node('p',q?'No matching projects.':'Your adaptations will appear here.'));
    }
    draw();el('history-search').oninput=draw;
  } catch {area.textContent='Project history is unavailable.';}
}
el('story-format').onchange=()=>{
  const film=el('story-format').value==='film';
  el('runtime-mode').hidden=!film;
  for (const id of ['episode-field','seconds-field']) el(id).hidden=film;
  for (const id of ['episode-count','episode-seconds']) el(id).disabled=film;
};
window.addEventListener('DOMContentLoaded',()=>{
  el('story-format').onchange();
  try {document.documentElement.classList.toggle('dark',localStorage.getItem('studio-theme')!=='light');}catch{}
  el('theme').onclick=()=>{const dark=document.documentElement.classList.toggle('dark');try{localStorage.setItem('studio-theme',dark?'dark':'light');}catch{}};
  el('menu').onclick=()=>el('menu').setAttribute('aria-expanded',String(el('sidebar').classList.toggle('open')));
  window.addEventListener('hashchange',()=>location.reload());
  studioHistory();
});
restore();
