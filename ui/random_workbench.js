/* Saved-result presentation only. No candidate evaluation or Pareto ranking. */
const AnalogOptGridDisplay=(()=>{
  const finite=v=>typeof v==='number'&&Number.isFinite(v);
  const value=(record,key)=>{const q=record.measurements[key];return q?.availability==='available'&&finite(q.value)?q.value:null;};
  const plotRecords=(records,x,y)=>records.filter(r=>value(r,x)!==null&&value(r,y)!==null);
  const matches=(record,filter)=>filter.startsWith('status:')?record.engineering.source_status===filter.slice(7):filter==='unknown'?record.optimisation.pareto.membership===null:filter==='pareto'?record.optimisation.pareto.membership===true:
    filter==='feasible'?record.optimisation.feasibility===true:filter==='excluded'?record.optimisation.feasibility!==true:true;
  const evidenceKindLabel=kind=>kind==='ltspice'?'Saved LTspice evidence / 保存的真实仿真':kind==='synthetic_fixture'?'SYNTHETIC FIXTURE — NOT LTspice measurements':'Saved experiment; evidence kind not recorded / 保存实验，来源类型未记录';
  const evidencePresentation=artifact=>{
    const labels={'Packaged':'Packaged / 已打包','Not Packaged':'Not Packaged / 未打包','Source Missing':'Source Missing / 源缺失','Unknown':'Unknown / 未知'};
    const legacy=!Object.prototype.hasOwnProperty.call(artifact,'packaging_status');
    const sourceAvailable=artifact.access_status==='available';
    const label=legacy?(sourceAvailable?'Available / 可用':artifact.access_status==='missing'?labels['Source Missing']:labels.Unknown):(labels[artifact.packaging_status]||labels.Unknown);
    const href=sourceAvailable&&typeof artifact.href==='string'&&artifact.href.length>0&&(legacy||artifact.packaging_status==='Packaged')?artifact.href:null;
    return {label,href};
  };
  return Object.freeze({evidencePresentation,value,plotRecords,matches,evidenceKindLabel});
})();
if(typeof module!=='undefined'&&module.exports)module.exports=AnalogOptGridDisplay;
if(typeof window!=='undefined')(()=>{
  'use strict';
  const data=JSON.parse(document.getElementById('gridData').textContent),records=data.records,experiment=data.experiment;
  const $=id=>document.getElementById(id),byId=new Map(records.map(r=>[r.identity.record_id,r]));
  const val=AnalogOptGridDisplay.value;
  const number=v=>typeof v==='number'&&Number.isFinite(v)?Number(v.toPrecision(9)).toString():'Unavailable / 不可用';
  const flag=v=>v===true?'Yes / 是':v===false?'No / 否':'Unknown / 未知';
  const node=(tag,text,parent)=>{const e=document.createElement(tag);e.textContent=text;parent.appendChild(e);return e;};
  const nPareto=records.filter(r=>r.optimisation.pareto.membership===true).length;
  const nUnknown=records.filter(r=>r.optimisation.pareto.membership===null).length;
  const nFeasible=records.filter(r=>r.optimisation.feasibility===true).length;
  const nMissingBandwidth=records.filter(r=>r.engineering.bandwidth_status==='not_found_within_sweep').length;
  $('gridHomeSummary').textContent=`${records.length} saved candidates · ${nFeasible} feasible · ${nPareto} confirmed saved Pareto members · ${nUnknown} unknown memberships / 保存候选、三目标可行与前沿成员。`;
  $('gridExperiment').textContent=experiment.experiment_id+' · seed='+experiment.seed+' · completed='+flag(experiment.evaluation_completed)+' · execution success='+flag(experiment.execution_success);
  $('gridWarning').textContent=AnalogOptGridDisplay.evidenceKindLabel(experiment.evidence_kind)+
    '. Read-only saved-record checks; no new RAW physical validation, SPICE execution or ranking / 不重新仿真或排名。';
  for(const [count,label] of [[records.length,'Saved candidates / 保存候选'],[nFeasible,'Three-objective feasible / 三目标可行'],[nPareto,'Confirmed saved Pareto / 确认保存成员'],[nUnknown,'Unknown Pareto / 前沿未知'],[nMissingBandwidth,'Cutoff not found / 扫频内无截止']]){
    const card=node('article','',$('gridCounts'));node('strong',String(count),card);node('span',label,card);
  }
  const authority=experiment.authority_refs.map(r=>r.artifact_id).join(', ')||'Unavailable / 未提供';
  $('gridAuthority').textContent=`Front completeness: ${experiment.front_completeness}; authority confirmed: ${flag(experiment.authority_confirmed)}; source: ${authority}. ${experiment.authority_scope}`;
  for(const artifact of data.evidence){
    const display=AnalogOptGridDisplay.evidencePresentation(artifact),label=artifact.artifact_id+' · '+display.label;
    if(display.href!==null){const a=node('a',label+' ↗',$('gridEvidence'));a.href=display.href;a.target='_blank';a.rel='noopener';}
    else node('span',label,$('gridEvidence'));
  }
  const columns=[['gain_magnitude_V_per_V',1],['gain_real_V_per_V',1],['gain_dB',1],['bandwidth_Hz',1e-6],['power_W',1e3]];
  function renderTable(){
    $('candidateTable').replaceChildren();const shown=records.filter(r=>AnalogOptGridDisplay.matches(r,$('candidateFilter').value));
    $('tableCount').textContent=`${shown.length} / ${records.length} saved records shown / 当前显示`;
    for(const record of shown){
      const tr=node('tr','',$('candidateTable'));tr.dataset.recordId=record.identity.record_id;tr.setAttribute('aria-selected',String(record.identity.record_id===selectedId));
      const first=node('td','',tr),button=node('button',record.identity.record_id,first);button.type='button';button.addEventListener('click',()=>choose(record.identity.record_id));
      node('td',number(record.parameters.RD.value/1000),tr);node('td',number(record.parameters.VBIAS.value),tr);node('td',record.engineering.source_status,tr);node('td',record.engineering.region||'Unknown / 未知',tr);
      for(const [key,scale]of columns){const v=val(record,key),td=node('td',v===null?'Unavailable / 不可用':number(v*scale),tr);td.dataset.quantity=key;td.dataset.rawValue=JSON.stringify(record.measurements[key].value);}
      node('td',flag(record.optimisation.feasibility),tr);node('td',flag(record.optimisation.pareto.membership),tr);
      const action=node('td','',tr);if(record.analysis_href){const a=node('a','Inspect / 分析 ↗',action);a.href=record.analysis_href;}else node('span','Unavailable / 无网表',action);
    }
  }
  const ns='http://www.w3.org/2000/svg',plots=[];
  const svgNode=(parent,tag,attrs,text)=>{const e=document.createElementNS(ns,tag);for(const[k,v]of Object.entries(attrs))e.setAttribute(k,v);if(text!==undefined)e.textContent=text;parent.appendChild(e);return e;};
  for(const [id,xkey,ykey,xscale,yscale,xlabel,ylabel]of [
    ['gainBandwidthPlot','gain_magnitude_V_per_V','bandwidth_Hz',1,1e-6,'|Av| / V/V ↑','Bandwidth / MHz ↑'],
    ['gainPowerPlot','gain_magnitude_V_per_V','power_W',1,1e3,'|Av| / V/V ↑','DC Power / mW ↓'],
    ['bandwidthPowerPlot','bandwidth_Hz','power_W',1e-6,1e3,'Bandwidth / MHz ↑','DC Power / mW ↓']]){
    const svg=$(id),points=AnalogOptGridDisplay.plotRecords(records,xkey,ykey),left=88,right=608,top=55,bottom=288;
    svg.dataset.pointCount=points.length;svgNode(svg,'title',{},xlabel+' vs '+ylabel);
    svgNode(svg,'text',{x:left,y:27,class:'plot-title'},xlabel+' × '+ylabel);
    if(!points.length){svgNode(svg,'text',{x:left,y:150},'No saved coordinate pairs / 无可用坐标');continue;}
    const xs=points.map(r=>val(r,xkey)*xscale),ys=points.map(r=>val(r,ykey)*yscale);
    const extent=values=>{const a=Math.min(...values),b=Math.max(...values),pad=(b-a||Math.max(Math.abs(a),1))*.08;return[a>=0?Math.max(0,a-pad):a-pad,b+pad];};
    const [xmin,xmax]=extent(xs),[ymin,ymax]=extent(ys),x=v=>left+(v-xmin)/(xmax-xmin)*(right-left),y=v=>bottom-(v-ymin)/(ymax-ymin)*(bottom-top);
    for(let i=0;i<=4;i++){const xx=left+(right-left)*i/4,yy=bottom-(bottom-top)*i/4;
      svgNode(svg,'line',{x1:xx,x2:xx,y1:top,y2:bottom,class:'grid-line'});svgNode(svg,'text',{x:xx,y:bottom+23,'text-anchor':'middle'},Number((xmin+(xmax-xmin)*i/4).toPrecision(4)).toString());
      svgNode(svg,'line',{x1:left,x2:right,y1:yy,y2:yy,class:'grid-line'});svgNode(svg,'text',{x:left-8,y:yy+5,'text-anchor':'end'},Number((ymin+(ymax-ymin)*i/4).toPrecision(4)).toString());}
    svgNode(svg,'text',{x:(left+right)/2,y:347,'text-anchor':'middle'},xlabel);
    svgNode(svg,'text',{x:18,y:(top+bottom)/2,transform:`rotate(-90 18 ${(top+bottom)/2})`,'text-anchor':'middle'},ylabel);
    for(const record of points){
      const px=x(val(record,xkey)*xscale),py=y(val(record,ykey)*yscale),pareto=record.optimisation.pareto.membership===true,feasible=record.optimisation.feasibility===true;
      const point=svgNode(svg,feasible?'circle':'path',feasible?{cx:px,cy:py,r:6}:{d:`M ${px} ${py-7} L ${px+7} ${py} L ${px} ${py+7} L ${px-7} ${py} Z`});
      point.setAttribute('class','grid-point'+(pareto?' pareto':'')+(!feasible?' excluded':''));point.dataset.recordId=record.identity.record_id;
      point.setAttribute('tabindex','0');point.setAttribute('role','button');point.setAttribute('aria-label',`${record.identity.record_id}; ${xlabel}: ${number(val(record,xkey)*xscale)}; ${ylabel}: ${number(val(record,ykey)*yscale)}; feasible ${flag(record.optimisation.feasibility)}; Pareto ${flag(record.optimisation.pareto.membership)}`);
      const title=svgNode(point,'title',{},point.getAttribute('aria-label'));
      point.addEventListener('click',()=>choose(record.identity.record_id));point.addEventListener('keydown',event=>{if(event.key==='Enter'||event.key===' '){event.preventDefault();choose(record.identity.record_id);}});
      plots.push({record:record.identity.record_id,point,svg,px,py});
    }
  }
  $('plotAvailability').textContent=[...document.querySelectorAll('.grid-plots svg')].map(svg=>`${svg.id}: ${svg.dataset.pointCount} / ${records.length}`).join(' · ')+'. Points absent from a plot remain in the table / 不可绘制的候选仍保留在表中。';
  let selectedId=null;
  function select(id){
    const record=byId.get(id);if(!record)return false;selectedId=id;
    $('selectionIdentity').textContent=`${experiment.experiment_id} / ${id}`;$('selectionMetrics').replaceChildren();
    for(const [label,value]of [['RD',number(record.parameters.RD.value)+' ohm'],['VBIAS',number(record.parameters.VBIAS.value)+' V'],['|Av|',val(record,'gain_magnitude_V_per_V')===null?'Unavailable / 不可用':number(val(record,'gain_magnitude_V_per_V'))+' V/V'],['Bandwidth',val(record,'bandwidth_Hz')===null?'Unavailable / 不可用':number(val(record,'bandwidth_Hz')/1e6)+' MHz'],['DC Power',val(record,'power_W')===null?'Unavailable / 不可用':number(val(record,'power_W')*1e3)+' mW'],['Signed Re(Av)',val(record,'gain_real_V_per_V')===null?'Unavailable / 不可用':number(val(record,'gain_real_V_per_V'))+' V/V']]){
      const box=node('div','',$('selectionMetrics'));node('dt',label,box);node('dd',value,box);
    }
    $('selectionStatus').textContent=`Status: ${record.engineering.source_status}; region: ${record.engineering.region||'Unknown'}; bandwidth: ${record.engineering.bandwidth_status}; feasible: ${flag(record.optimisation.feasibility)}; saved Pareto: ${flag(record.optimisation.pareto.membership)}`;
    $('selectionReasons').replaceChildren();for(const reason of record.engineering.exclusion_reasons||[])node('li',reason,$('selectionReasons'));
    $('selectionExecution').textContent='Saved observation mask: '+JSON.stringify(record.optimisation.source_observation?.mask??null)+' · '+Object.entries(record.analyses).map(([name,stage])=>`${name.toUpperCase()}: saved executed=${flag(stage.source_executed)}, started=${flag(stage.process_started)}, code=${stage.return_code===null?'unknown':stage.return_code}, measurement=${stage.measurement_status}`).join(' · ');
    for(const id of ['openCandidateAnalysis','selectedAnalysisNav']){const link=$(id);link.hidden=!record.analysis_href;if(record.analysis_href)link.href=record.analysis_href;else link.removeAttribute('href');}
    $('analysisUnavailable').hidden=!!record.analysis_href;
    for(const marker of plots){marker.point.setAttribute('aria-pressed',String(marker.record===selectedId));}
    document.querySelectorAll('.selection-ring').forEach(e=>e.remove());for(const p of plots.filter(p=>p.record===id))svgNode(p.svg,'circle',{cx:p.px,cy:p.py,r:11,class:'selection-ring'});
    for(const row of document.querySelectorAll('#candidateTable tr'))row.setAttribute('aria-selected',String(row.dataset.recordId===selectedId));
    return true;
  }
  function choose(id){if(!byId.has(id))return;if(location.hash==='#random/'+id)select(id);else location.hash='random/'+id;}
  function route(){
    const parts=location.hash.slice(1).split('/'),grid=parts[0]==='random';$('selectedAnalysisNav').hidden=true;$('selectionPanel').hidden=true;$('gridHomeView').hidden=grid;$('gridResultsView').hidden=!grid;
    for(const [id,active]of [['gridHomeNav',!grid],['gridResultsNav',grid]]){if(active)$(id).setAttribute('aria-current','page');else $(id).removeAttribute('aria-current');}
    $('gridBreadcrumb').textContent=grid?'Workbench / Random Results':'Workbench / Home';$('gridRouteError').hidden=true;
    if(grid){const id=parts[1]||records[0]?.identity.record_id;if(!select(id)){$('gridRouteError').textContent='Unknown saved candidate / 未找到保存候选';$('gridRouteError').hidden=false;$('selectionPanel').hidden=true;$('selectedAnalysisNav').hidden=true;}else $('selectionPanel').hidden=false;}
  }
  $('candidateFilter').addEventListener('change',renderTable);window.addEventListener('hashchange',route);renderTable();route();
  document.documentElement.dataset.gridReady='true';
})();
