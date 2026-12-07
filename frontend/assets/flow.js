// Drama Lab's DOM implementation of NBA Game Lab's dependency graph and node inspector.
window.StudioFlow = (() => {
  const states = new WeakMap();
  const make = (tag, cls, text) => {
    const element = document.createElement(tag);
    if (cls) element.className = cls;
    if (text != null) element.textContent = text;
    return element;
  };
  const svg = name => document.createElementNS('http://www.w3.org/2000/svg', name);
  const elapsed = (start, end) => start ? Math.max(0, (Date.parse(end || new Date().toISOString()) - Date.parse(start)) / 1000) : 0;
  const duration = seconds => seconds < 1 ? '<1s' : Math.round(seconds) + 's';
  const finished = status => !['running','writing','reviewing'].includes(status);

  function tasks(operations, run) {
    const roots = [], nested = new Map(), owners = new Map();
    for (const op of operations) {
      const owner = owners.get(op.parent);
      if (owner?.agent === op.agent) {
        owner.calls.push(op);
        owners.set(op.id, owner);
        continue;
      }
      const siblings = op.parent ? nested.get(op.parent) || [] : roots;
      if (op.parent) nested.set(op.parent, siblings);
      let group = siblings.at(-1);
      // A model turn and the tool it selected are one writer/critic task.
      const turn = op.args.turn;
      if (!group || group.agent !== op.agent || (turn && group.turn !== turn) || op.name.startsWith('shots/')) {
        group = {id:op.id, agent:op.agent, label:op.args.scene || op.agent, calls:[], turn};
        siblings.push(group);
      }
      group.calls.push(op);
      owners.set(op.id,group);
    }
    const nodes = [];
    function visit(groups, depth, dependency, column) {
      for (const task of groups) {
        const last = task.calls.find(op => !op.ended) || task.calls.reduce((a,b)=>a.ended>b.ended?a:b);
        const status = !last.ended && finished(run.status) ? 'interrupted' : last.status;
        const item = {...task, depth, dependency, column, status, started:task.calls[0].started, ended:last.ended};
        nodes.push(item);
        dependency = item.id;
        column++;
        for (const op of task.calls) {
          const children = nested.get(op.id);
          if (children) [dependency, column] = visit(children, depth+1, dependency, column);
        }
      }
      return [dependency, column];
    }
    visit(roots, 0, null, 0);
    return nodes;
  }

  function mount(host, id) {
    host.innerHTML = '<details class="research-flow" open><summary class="flow-heading"><span class="symbol">⑂</span><strong>Agent workspace</strong><span class="flow-summary"></span>⌄</summary><div class="flow-body"><div class="flow-toolbar"><strong>Live execution graph</strong><span class="elapsed"></span></div><div class="flow-legend"><span><i class="legend-dot running"></i>Running</span><span><i class="legend-dot completed"></i>Completed</span><span><i class="legend-dot"></i>Failed / interrupted</span><div class="flow-controls"><button type="button" class="fit">Fit graph</button><button type="button" class="follow">Following live</button></div></div><div class="flow-viewport" tabindex="0" aria-label="Execution graph"><div class="flow-stage"><div class="flow-canvas"><svg class="flow-edges" aria-hidden="true"></svg></div></div></div><p class="flow-hint">Select an agent to inspect its calls, arguments and results.</p><section class="flow-inspector" aria-label="Selected agent" hidden></section></div></details>';
    const get = s => host.querySelector(s);
    const state = {id, host, get, selected:null, fit:false, follow:true, signature:null};
    get('.fit').onclick = () => { state.fit = !state.fit; layout(state); };
    get('.follow').onclick = () => {state.follow = !state.follow; layout(state);};
    states.set(host,state);
    return state;
  }
  function layout(s) {
    const viewport = s.get('.flow-viewport'), canvas = s.get('.flow-canvas'), stage = s.get('.flow-stage');
    const scale = s.fit ? Math.min(1,(viewport.clientWidth || s.width)/s.width) : 1;
    canvas.style.cssText = 'min-width:0;width:'+s.width+'px;height:'+s.height+'px;transform:scale('+scale+')';
    stage.style.width = s.width*scale+'px'; stage.style.height = s.height*scale+'px';
    for (const [selector,pressed,label] of [['.fit',s.fit,s.fit?'Actual size':'Fit graph'],['.follow',s.follow,s.follow?'Following live':'Follow live']]) {
      const btn = s.get(selector); btn.textContent=label; btn.setAttribute('aria-pressed',String(pressed));
    }
    if (s.follow && !s.fit) viewport.scrollLeft = viewport.scrollWidth;
  }
  function inspect(s) {
    const task = s.nodes.find(n=>n.id===s.selected), panel=s.get('.flow-inspector');
    const opened = new Set([...panel.querySelectorAll('details[open]')].map(e=>e.dataset.key));
    panel.replaceChildren(); panel.hidden=!task;
    if (!task) return;
    const head=make('div','inspector-heading'), close=make('button','','×');
    close.type='button';close.setAttribute('aria-label','Close agent details');close.onclick=()=>select(s,null);
    head.append(make('strong','',task.agent),close);
    panel.append(head,make('p','inspector-agent',task.status+' · '+duration(elapsed(task.started,task.ended))+' · '+task.calls.length+ (task.calls.length===1?' call':' calls')));
    for (const op of task.calls) {
      const details=make('details','node-tool'),summary=make('summary');
      details.dataset.key=op.id;details.open=opened.has(op.id) || task.calls.length===1;
      summary.append(make('span','',op.name),make('small','',op.status));
      details.append(summary,make('strong','','Arguments'),make('pre','',JSON.stringify(op.args,null,2)),
                     make('strong','','Result'),make('pre','',op.ended?JSON.stringify(op.result,null,2):task.status==='interrupted'?'Worker interrupted.':'Waiting for result…'));
      panel.append(details);
    }
  }
  function select(s,id) {
    s.selected = s.selected===id?null:id; s.follow=false;
    for (const b of s.get('.flow-canvas').querySelectorAll('button')) {
      const selected=b.dataset.id===s.selected;
      b.classList.toggle('selected',selected);b.setAttribute('aria-pressed',String(selected));
    }
    layout(s);inspect(s);
  }
  function update(host,run) {
    const s = states.get(host)?.id===run.id?states.get(host):mount(host,run.id);
    const ops=run.operations?.length?run.operations:(run.events || []).map(e=>({
      id:String(e.turn),agent:e.role==='writing'?'Writer':'Critic',name:e.label,
      args:{turn:e.turn},result:{details:e.details},started:e.time,ended:e.time,status:'completed'}));
    const end=run.ended || run.finished_at || (finished(run.status)?ops.at(-1)?.ended:null);
    s.get('.elapsed').textContent=duration(elapsed(run.started || run.started_at,end));
    s.get('.flow-summary').textContent=run.status+' · '+ops.length+' recorded operations';
    const signature=run.status+':'+ops.length+':'+ops.map(e=>e.status).join(',');
    if(s.signature===signature) {
      for(const n of s.nodes.filter(node=>!node.ended)) {
        const label=s.get('.flow-canvas').querySelector('[data-id="'+n.id+'"] .flow-node-time');
        if(label) label.textContent=duration(elapsed(n.started,null));
      }
      return;
    }
    s.signature=signature;s.nodes=tasks(ops,run);
    const canvas=s.get('.flow-canvas'), edges=svg('svg');edges.classList.add('flow-edges');canvas.replaceChildren(edges);
    s.width=Math.max(160,s.nodes.length*160);s.height=104+Math.max(0,...s.nodes.map(n=>n.depth))*90;
    edges.setAttribute('width',s.width);edges.setAttribute('height',s.height);
    const byId=new Map();
    for(const n of s.nodes){
      const x=16+n.column*160,y=16+n.depth*90;
      const parent=byId.get(n.dependency);
      if(parent){const edge=svg('path'),mid=(parent.x+128+x)/2;edge.setAttribute('d',`M ${parent.x+128} ${parent.y+36} C ${mid} ${parent.y+36}, ${mid} ${y+36}, ${x} ${y+36}`);edge.setAttribute('class','flow-edge '+n.status);edges.append(edge);}
      byId.set(n.id,{x,y});
      const btn=make('button','flow-node '+n.status+(s.selected===n.id?' selected':''));btn.type='button';btn.dataset.id=n.id;
      btn.style.cssText=`left:${x}px;top:${y}px;width:128px;height:72px`;
      btn.setAttribute('aria-pressed',String(s.selected===n.id));btn.setAttribute('aria-label',n.agent+' · '+n.status+' · inspect calls');
      const title=make('span','flow-node-title');title.append(make('strong','',n.label));
      btn.append(title,make('span','flow-node-meta',n.status+' · '+n.calls.length+(n.calls.length===1?' call':' calls')),make('small','flow-node-time',duration(elapsed(n.started,n.ended))));
      btn.onclick=()=>select(s,n.id);canvas.append(btn);
    }
    s.get('.flow-hint').textContent=ops.length?'Select an agent to inspect its calls, arguments and results.':'Waiting for the first recorded call…';
    layout(s);inspect(s);
  }
  return {update};
})();
