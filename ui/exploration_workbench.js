/* Saved-value presentation, without simulation, fitting or Pareto ranking. */
const AnalogOptExploration=(()=>{
  const finite=v=>typeof v==='number'&&Number.isFinite(v);
  const value=(r,k)=>{const q=r.measurements[k];return q?.availability==='available'&&finite(q.value)?q.value:null;};
  const input=(r,k)=>{const q=r.parameters[k];return q?.availability==='available'&&finite(q.value)?q.value:null;};
  const valid=r=>r.engineering.source_status==='valid';
  const sweep=(records,variable)=>records.filter(r=>r.sweep.variable===variable).slice().sort((a,b)=>input(a,variable)-input(b,variable));
  const points=(records,variable,key)=>records.filter(r=>input(r,variable)!==null&&value(r,key)!==null);
  const segments=(records,variable,key)=>{const result=[];let current=[];for(const r of records){if(valid(r)&&input(r,variable)!==null&&value(r,key)!==null){current.push(r);}else if(current.length){result.push(current);current=[];}}if(current.length)result.push(current);return result;};
  const identity=(eid,rid)=>eid+'/'+rid;
  const evidenceKindLabel=kind=>kind==='ltspice'?'Saved LTspice evidence / 保存的真实仿真':kind==='synthetic_fixture'?'SYNTHETIC FIXTURE — NOT LTspice measurements':'Saved experiment; evidence kind not recorded / 保存实验，来源类型未记录';
  const evidencePresentation=artifact=>{
    const labels={'Packaged':'Packaged / 已打包','Not Packaged':'Not Packaged / 未打包','Source Missing':'Source Missing / 源缺失','Unknown':'Unknown / 未知'};
    const legacy=!Object.prototype.hasOwnProperty.call(artifact,'packaging_status');
    const sourceAvailable=artifact.access_status==='available';
    const label=legacy?(sourceAvailable?'Available / 可用':artifact.access_status==='missing'?labels['Source Missing']:labels.Unknown):(labels[artifact.packaging_status]||labels.Unknown);
    const href=sourceAvailable&&typeof artifact.href==='string'&&artifact.href.length>0&&(legacy||artifact.packaging_status==='Packaged')?artifact.href:null;
    return {label,href};
  };
  return Object.freeze({evidencePresentation,value,input,valid,sweep,points,segments,identity,evidenceKindLabel});
})();
if(typeof module!=='undefined'&&module.exports)module.exports=AnalogOptExploration;
if(typeof window!=='undefined')(()=>{
  'use strict';
  const data=JSON.parse(document.getElementById('explorationData').textContent),$=id=>document.getElementById(id),u=AnalogOptExploration;
  const number=v=>typeof v==='number'&&Number.isFinite(v)?Number(v.toPrecision(9)).toString():'Unavailable / 不可用';
  const flag=v=>v===true?'Yes / 是':v===false?'No / 否':'Unknown / 未知';
  const node=(tag,text,parent)=>{const e=document.createElement(tag);e.textContent=text;parent.appendChild(e);return e;};
  const experiments=new Map(data.experiments.map(e=>[e.experiment.experiment_id,e]));
  const capacitances=e=>['cgs','cgd','cdb'].map(k=>{const q=e.capacitances[k];return `${k}: ${q.availability==='available'?number(q.value*1e12)+' pF':'Unavailable'}`;}).join(' · ');
  for(const e of data.experiments){const eid=e.experiment.experiment_id,card=node('a','',$('experimentCards'));card.className='experiment-card';card.href='#explore/'+eid;
    node('span','PHASE 2A · INDEPENDENT SWEEPS',card);node('h2','RD / VBIAS exploration',card);node('p',capacitances(e),card);node('p',`${e.records.length} points · RD ${u.sweep(e.records,'RD').length} / VBIAS ${u.sweep(e.records,'VBIAS').length}`,card);
    node('p',eid,card).className='experiment-id';node('span','Open saved scans / 打开扫描 ↗',card).className='card-open';
    const option=node('option',eid+' · '+capacitances(e),$('experimentSelect'));option.value=eid;
  }
  if(data.grid){const card=node('a','',$('experimentCards'));card.className='experiment-card';card.id='openSavedGrid';card.href=data.grid.href;node('span','PHASE 2B · SAVED GRID',card);node('h2','Multi-objective Grid results',card);node('p',`${data.grid.records} saved candidates / 保存候选`,card);node('p',data.grid.experiment_id,card).className='experiment-id';node('span','Open Grid Workbench / 打开网格结果 ↗',card).className='card-open';$('gridModuleNav').href=data.grid.href;$('gridModuleNav').hidden=false;node('option','Phase 2B Grid / 打开网格结果',$('experimentSelect')).value='@grid';}
  let current=null,variable=null,selected=null,pinned=[];
  const metrics=[['gain_real_V_per_V',1,'Signed Re(Av) / V/V'],['gain_dB',1,'Gain / dB'],['bandwidth_Hz',1e-6,'Bandwidth / MHz'],['power_W',1e3,'DC Power / mW']];
  const measured=(r,key,scale=1)=>{const v=u.value(r,key);return v===null?'Unavailable / 不可用':number(v*scale);};
  function evidence(e){$('scanEvidence').replaceChildren();for(const a of e.evidence){const display=u.evidencePresentation(a),label=a.artifact_id+' · '+display.label;if(display.href!==null){const link=node('a',label+' ↗',$('scanEvidence'));link.href=display.href;link.target='_blank';link.rel='noopener';}else node('span',label,$('scanEvidence'));}}
  function table(rows){$('scanTable').replaceChildren();for(const r of rows){const tr=node('tr','',$('scanTable'));tr.dataset.recordId=r.identity.record_id;const td=node('td','',tr),button=node('button',r.identity.record_id,td);button.type='button';button.addEventListener('click',()=>choose(r.identity.record_id));node('td',number(u.input(r,'RD')/1000),tr);node('td',number(u.input(r,'VBIAS')),tr);node('td',r.engineering.region||'Unknown',tr);for(const[k,s]of metrics){const cell=node('td',measured(r,k,s),tr);cell.dataset.quantity=k;cell.dataset.rawValue=JSON.stringify(r.measurements[k].value);}node('td',r.engineering.source_status||'Unknown',tr);const action=node('td','',tr);if(r.analysis_href){const a=node('a','Inspect / 分析 ↗',action);a.href=r.analysis_href;}else node('span','No saved netlist / 无网表',action);}$('scanTableCount').textContent=`${rows.length} / ${current.records.length} points · ${variable} sweep / 当前独立扫描`;}
  const ns='http://www.w3.org/2000/svg',svgNode=(parent,tag,attrs,text)=>{const e=document.createElementNS(ns,tag);for(const[k,v]of Object.entries(attrs))e.setAttribute(k,v);if(text!==undefined)e.textContent=text;parent.appendChild(e);return e;};
  function plots(rows){for(const[id,key,scale,label]of [['scanGainPlot','gain_real_V_per_V',1,'Signed Re(Av) / V/V'],['scanBandwidthPlot','bandwidth_Hz',1e-6,'Bandwidth / MHz'],['scanPowerPlot','power_W',1e3,'DC Power / mW']]){
    const svg=$(id),points=u.points(rows,variable,key),xscale=variable==='RD'?.001:1,xlabel=variable==='RD'?'RD / kΩ':'VBIAS / V',left=88,right=610,top=55,bottom=290;svg.replaceChildren();svg.dataset.pointCount=points.length;svgNode(svg,'title',{},label+' vs '+xlabel);svgNode(svg,'text',{x:left,y:27,class:'plot-title'},label);
    if(!points.length){svgNode(svg,'text',{x:left,y:150},'Unavailable / 无可用保存值');continue;}
    const extent=a=>{const lo=Math.min(...a),hi=Math.max(...a),pad=(hi-lo||Math.max(Math.abs(lo),1))*.08;return[lo-pad,hi+pad];};
    const[xmin,xmax]=extent(rows.map(r=>u.input(r,variable)*xscale)),[ymin,ymax]=extent(points.map(r=>u.value(r,key)*scale));
    const x=r=>left+(u.input(r,variable)*xscale-xmin)/(xmax-xmin)*(right-left),y=r=>bottom-(u.value(r,key)*scale-ymin)/(ymax-ymin)*(bottom-top);
    for(let i=0;i<=4;i++){const xx=left+(right-left)*i/4,yy=bottom-(bottom-top)*i/4;svgNode(svg,'line',{x1:xx,x2:xx,y1:top,y2:bottom,class:'grid-line'});svgNode(svg,'text',{x:xx,y:bottom+24,'text-anchor':'middle'},Number((xmin+(xmax-xmin)*i/4).toPrecision(4)).toString());svgNode(svg,'line',{x1:left,x2:right,y1:yy,y2:yy,class:'grid-line'});svgNode(svg,'text',{x:left-8,y:yy+5,'text-anchor':'end'},Number((ymin+(ymax-ymin)*i/4).toPrecision(4)).toString());}
    svgNode(svg,'text',{x:(left+right)/2,y:347,'text-anchor':'middle'},xlabel);svgNode(svg,'text',{x:18,y:(top+bottom)/2,transform:`rotate(-90 18 ${(top+bottom)/2})`,'text-anchor':'middle'},label);
    for(const segment of u.segments(rows,variable,key))if(segment.length>1)svgNode(svg,'polyline',{points:segment.map(r=>x(r)+','+y(r)).join(' '),class:'scan-curve'});
    for(const r of points){const px=x(r),py=y(r),diagnostic=!u.valid(r),p=svgNode(svg,diagnostic?'path':'circle',diagnostic?{d:`M ${px} ${py-7} L ${px+7} ${py} L ${px} ${py+7} L ${px-7} ${py} Z`}:{cx:px,cy:py,r:6});p.setAttribute('class','scan-point'+(diagnostic?' diagnostic':''));p.dataset.recordId=r.identity.record_id;p.dataset.experimentId=current.experiment.experiment_id;p.setAttribute('tabindex','0');p.setAttribute('role','button');p.setAttribute('aria-label',`${r.identity.record_id}; ${xlabel}: ${number(u.input(r,variable)*xscale)}; ${label}: ${measured(r,key,scale)}; ${r.engineering.region||'unknown'}; ${diagnostic?'diagnostic only':'source valid'}`);svgNode(p,'title',{},p.getAttribute('aria-label'));p.addEventListener('click',()=>choose(r.identity.record_id));p.addEventListener('keydown',event=>{if(event.key==='Enter'||event.key===' '){event.preventDefault();choose(r.identity.record_id);}});}
  }$('scanPlotAvailability').textContent=[...document.querySelectorAll('.scan-plots svg')].map(s=>`${s.id}: ${s.dataset.pointCount} / ${rows.length}`).join(' · ')+'. Missing cutoff is unavailable, never zero / 无截止值不填零。';}
  function compare(){const target=$('scanComparison');target.replaceChildren();$('comparisonNotice').textContent=`${pinned.length} / 2 points pinned / 已选对照点`;if(!pinned.length)return;const head=node('thead','',target),tr=node('tr','',head);node('th','Saved quantity / 保存量',tr);for(const rid of pinned)node('th',rid,tr);const body=node('tbody','',target),records=pinned.map(id=>current.records.find(r=>r.identity.record_id===id));const rows=[['RD / kΩ',r=>number(u.input(r,'RD')/1000)],['VBIAS / V',r=>number(u.input(r,'VBIAS'))],['Region / 工作区',r=>r.engineering.region||'Unknown'],...metrics.map(([k,s,label])=>[label,r=>measured(r,k,s)]),['Source status / 原记录状态',r=>r.engineering.source_status||'Unknown']];for(const[label,read]of rows){const row=node('tr','',body);node('th',label,row);for(const r of records)node('td',read(r),row);}}
  function select(r){selected=r.identity.record_id;$('pointSelect').value=selected;$('scanIdentity').textContent=u.identity(current.experiment.experiment_id,selected);$('scanMetrics').replaceChildren();for(const[label,value]of [['RD',number(u.input(r,'RD')/1000)+' kΩ'],['VBIAS',number(u.input(r,'VBIAS'))+' V'],...metrics.map(([k,s,label])=>[label,measured(r,k,s)]),...['VG_V','VD_V','VS_V','ID_A'].map(k=>[k,k==='ID_A'?measured(r,k,1e3)+' mA':measured(r,k)+' V'])]){const box=node('div','',$('scanMetrics'));node('dt',label,box);node('dd',value,box);}
    $('scanStatus').textContent=`Source status: ${r.engineering.source_status}; region: ${r.engineering.region||'Unknown'}; bandwidth: ${r.engineering.bandwidth_status}. ${u.valid(r)?'':'DC rejected; saved AC is diagnostic only / 工作区拒绝，已有 AC 仅作诊断。'}`;
    $('scanRankingScope').textContent=`Optimisation feasibility: ${flag(r.optimisation.feasibility)}; Pareto membership: ${flag(r.optimisation.pareto.membership)}. Not recorded for independent scans / 独立扫描未记录这些优化状态。`;
    $('scanReasons').replaceChildren();for(const reason of r.engineering.exclusion_reasons||[])node('li',reason,$('scanReasons'));
    for(const id of ['openPointAnalysis','pointAnalysisNav']){const a=$(id);a.hidden=!r.analysis_href;if(r.analysis_href)a.href=r.analysis_href;else a.removeAttribute('href');}$('scanAnalysisUnavailable').hidden=!!r.analysis_href;
    for(const tr of document.querySelectorAll('#scanTable tr'))tr.setAttribute('aria-selected',String(tr.dataset.recordId===selected));for(const p of document.querySelectorAll('.scan-point'))p.classList.toggle('selected',p.dataset.recordId===selected);
    $('pinPoint').disabled=pinned.includes(selected)||pinned.length>=2;
  }
  function route(){const parts=location.hash.slice(1).split('/');$('explorationRouteError').hidden=true;if(parts[0]===''||parts[0]==='home'){$('experimentHome').hidden=false;$('explorationView').hidden=true;$('explorationBreadcrumb').textContent='Workbench / Experiments';return;}
    const e=parts[0]==='explore'?experiments.get(parts[1]||data.experiments[0].experiment.experiment_id):null,r=e&&(parts[2]?e.records.find(r=>r.identity.record_id===parts[2]):e.records[0]);
    if(parts.length>3||!r){$('experimentHome').hidden=true;$('explorationView').hidden=true;$('explorationRouteError').hidden=false;$('explorationRouteError').textContent='Unknown experiment or saved point / 未找到所选实验或设计点。不替换为其他候选。';return;}
    const changed=current!==e;if(changed){current=e;pinned=[];compare();}$('experimentHome').hidden=true;$('explorationView').hidden=false;$('experimentSelect').value=e.experiment.experiment_id;
    if(changed||variable!==r.sweep.variable){variable=r.sweep.variable;$('sweepSelect').value=variable;const rows=u.sweep(e.records,variable);$('pointSelect').replaceChildren();for(const row of rows)node('option',row.identity.record_id+' · '+number(u.input(row,variable))+(variable==='RD'?' Ω':' V'),$('pointSelect')).value=row.identity.record_id;table(rows);plots(rows);const fixed=variable==='RD'?'VBIAS':'RD',values=[...new Set(rows.map(r=>u.input(r,fixed)))];$('sweepDefinition').textContent=`${variable} changes; saved ${fixed}: ${values.map(number).join(', ')} ${fixed==='RD'?'Ω':'V'}. Each point retains its original measurements / 只改变一个参数，保留原测量。`;}
    $('scanExperiment').textContent=e.experiment.experiment_id;$('scanScope').textContent=u.evidenceKindLabel(e.experiment.evidence_kind)+' · '+capacitances(e)+'. Capacitance provenance is documented in the linked original experiment; no device realism is inferred / 电容来源以原实验为准。';$('scanAuthority').textContent=`Identity completeness: ${e.experiment.identity_completeness}; evaluation completed: ${flag(e.experiment.evaluation_completed)}; front completeness: ${e.experiment.front_completeness}. No saved optimisation frontier / 扫描没有已保存优化前沿。`;evidence(e);select(r);$('explorationBreadcrumb').textContent=`Workbench / Phase 2A / ${variable} / ${selected}`;
  }
  function choose(rid){const hash='#explore/'+current.experiment.experiment_id+'/'+rid;if(location.hash===hash)route();else location.hash=hash;}
  $('experimentSelect').addEventListener('change',()=>{const v=$('experimentSelect').value;if(v==='@grid')location.href=data.grid.href;else location.hash='#explore/'+v;});
  $('sweepSelect').addEventListener('change',()=>{const first=u.sweep(current.records,$('sweepSelect').value)[0];if(first)choose(first.identity.record_id);});$('pointSelect').addEventListener('change',()=>choose($('pointSelect').value));
  $('pinPoint').addEventListener('click',()=>{if(selected&&!pinned.includes(selected)&&pinned.length<2){pinned.push(selected);compare();select(current.records.find(r=>r.identity.record_id===selected));}});$('clearComparison').addEventListener('click',()=>{pinned=[];compare();if(selected)select(current.records.find(r=>r.identity.record_id===selected));});
  window.addEventListener('hashchange',route);route();document.documentElement.dataset.explorationReady='true';
})();
