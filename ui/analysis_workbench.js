/* Pure presentation helpers. No circuit analysis, measurement extraction or ranking. */
const AnalogOptDisplay = (() => {
  const finite=v=>typeof v==='number'&&Number.isFinite(v);
  const nearestIndex=(samples,frequency)=>{
    if(!samples.length||!finite(frequency)||frequency<=0)return null;
    let lo=0,hi=samples.length-1;
    while(lo<hi){const mid=Math.floor((lo+hi)/2);if(samples[mid].frequency_Hz<frequency)lo=mid+1;else hi=mid;}
    if(lo===0)return 0;
    return Math.abs(Math.log10(samples[lo-1].frequency_Hz/frequency))<=Math.abs(Math.log10(samples[lo].frequency_Hz/frequency))?lo-1:lo;
  };
  const moveIndex=(index,key,length)=>{
    if(!length)return null;
    const change={ArrowLeft:-1,ArrowDown:-1,ArrowRight:1,ArrowUp:1,PageDown:-10,PageUp:10};
    if(key==='Home')return 0;if(key==='End')return length-1;
    return key in change?Math.max(0,Math.min(length-1,index+change[key])):null;
  };
  const segments=(samples,key)=>{
    const result=[];let group=[],previous=null;
    samples.forEach((sample,index)=>{
      const value=sample[key];
      if(!finite(value)){if(group.length)result.push(group);group=[];previous=null;return;}
      if(key==='phase_deg'&&previous!==null&&Math.abs(value-previous)>180){if(group.length)result.push(group);group=[];}
      group.push(index);previous=value;
    });
    if(group.length)result.push(group);return result;
  };
  const axisRange=(values,phase=false)=>{
    const finiteValues=values.filter(finite);if(!finiteValues.length)return null;
    let low=Math.min(...finiteValues),high=Math.max(...finiteValues);
    const raw=(high-low||Math.max(Math.abs(low),1)*.2)/6,power=10**Math.floor(Math.log10(raw));
    const step=phase?45:([1,2,2.5,5,10].find(v=>v*power>=raw)||10)*power;
    low=Math.floor(low/step)*step;high=Math.ceil(high/step)*step;
    if(low===high){low-=step;high+=step;}
    const ticks=Array.from({length:Math.round((high-low)/step)+1},(_,i)=>low+i*step);
    return {low,high,step,ticks};
  };
  const frequencyLabel=frequency=>{
    if(!finite(frequency)||frequency<=0)return 'Unavailable / 不可用';
    const [scale,unit]=frequency>=1e9?[1e9,'GHz']:frequency>=1e6?[1e6,'MHz']:frequency>=1e3?[1e3,'kHz']:[1,'Hz'];
    return `${Number((frequency/scale).toPrecision(9))} ${unit}`;
  };
  const evidenceGroups=data=>{
    const record=data.record,prefix=record.identity.record_id+'/';
    const groups=[['circuit','Circuit & Netlist / 电路与网表'],['dc','DC Operating Point / 直流工作点'],
      ['ac','AC Frequency Response / 频率响应'],['results','Processed Results / 已处理结果'],
      ['execution','Execution & Experiment / 执行与实验记录'],['unclassified','Unclassified Sources / 未分类来源']].map(([id,title])=>({id,title,items:[]}));
    const quantities=[...Object.values(record.measurements),...Object.values(record.circuit.inputs)];
    const stored=new Set(quantities.flatMap(q=>q.stored_source_refs.map(r=>r.artifact_id)));
    const refsFor=names=>new Set(names.flatMap(k=>(record.measurements[k]?.upstream_evidence_refs||[]).map(r=>r.artifact_id)));
    const dcRefs=refsFor(['VG_V','VD_V','VS_V','ID_A','power_W']),acRefs=refsFor(['gain_dB','gain_phase_deg','bandwidth_Hz']);
    const executionRefs=new Set(Object.values(record.analyses).map(s=>s.execution_ref?.artifact_id).filter(Boolean));
    const directory=(name,refs)=>{
      const ref=record.analyses[name]?.execution_ref?.artifact_id||[...refs].find(p=>p.startsWith(prefix));
      return typeof ref==='string'&&ref.startsWith(prefix)?ref.slice(0,ref.lastIndexOf('/')+1):null;
    };
    const dcDir=directory('dc',dcRefs),acDir=directory('ac',acRefs);
    const analysisFile=(artifact,dir)=>dir&&artifact.startsWith(dir)&&['circuit.raw','circuit.op.raw','circuit.log','stdout.txt','stderr.txt'].includes(artifact.slice(dir.length));
    for(const artifact of data.evidence){
      const id=artifact.artifact_id,own=id.startsWith(prefix),shared=!id.includes('/');
      let group='unclassified',title=id.slice(id.lastIndexOf('/')+1),supports='Relationship to a displayed result is not supplied / 未提供与显示结果的明确关联。';
      if(own&&record.circuit.netlist_status==='checked'&&[prefix+'op/circuit.cir',prefix+'ac/circuit.cir'].includes(id)){
        group='circuit';title=id.includes('/op/')?'DC SPICE netlist / 直流网表':'AC SPICE netlist / 交流网表';supports='Saved circuit inputs/topology checked by WP1 / WP1 已对照的电路输入与拓扑。';
      }else if(own&&stored.has(id)){
        group='results';title='Saved candidate measurements / 候选测量记录';supports='Stored quantities and input references point here / 保存的数值与参数引用指向此文件。';
      }else if(own&&(dcRefs.has(id)||analysisFile(id,dcDir))){
        group='dc';title=id.endsWith('.raw')?'DC raw evidence / 直流原始证据':'DC '+title;supports=dcRefs.has(id)?'Explicit upstream reference for saved DC/power quantities / 保存直流或功耗量的上游引用。':'Associated with the recorded DC directory; content may be existence-only / 属于已记录的 DC 目录，内容可能仅核对存在。';
      }else if(own&&(acRefs.has(id)||analysisFile(id,acDir))){
        group='ac';title=id.endsWith('.raw')?'AC-associated raw evidence / 交流相关原始证据':'AC '+title;supports=acRefs.has(id)?'Explicit upstream reference for saved AC quantities / 保存交流量的上游引用。':'Associated with the recorded AC directory; not a new RAW validation / 属于已记录的 AC 目录，不代表新 RAW 验证。';
      }else if((own&&executionRefs.has(id))||(shared&&(['manifest.json','summary.json','evaluations.json','metrics_input.json','launch_ledger.json'].includes(id)||(data.experiment.authority_refs||[]).some(r=>r.artifact_id===id)))){
        group='execution';title=executionRefs.has(id)?'Saved analysis execution / 保存的分析执行记录':title;supports=executionRefs.has(id)?'Referenced by the saved analysis stage / 保存的分析阶段明确引用。':'Saved experiment-level record; no fresh execution or independent Pareto proof is claimed / 实验级保存记录，不代表本轮执行或独立 Pareto 证明。';
      }
      groups.find(g=>g.id===group).items.push({artifact,title,supports,owner:own?record.identity.record_id:shared?data.experiment.experiment_id:null});
    }
    return groups.filter(g=>g.items.length);
  };
  const sectionForPosition=(positions,offset,scrollPadding=0)=>{
    if(!positions.length)return null;
    return [...positions].reverse().find(p=>p.top<=offset+scrollPadding)?.name||positions[0].name;
  };
  const repeatsRoute=(event,target,current)=>target===current&&!event.defaultPrevented&&event.button===0&&!event.ctrlKey&&!event.metaKey&&!event.shiftKey&&!event.altKey;
  const evidenceKindLabel=kind=>kind==='ltspice'?'Saved LTspice evidence / 保存的真实仿真':kind==='synthetic_fixture'?'SYNTHETIC FIXTURE — NOT LTspice measurements':'Saved experiment; evidence kind not recorded / 保存实验，来源类型未记录';
  return Object.freeze({nearestIndex,moveIndex,segments,axisRange,frequencyLabel,evidenceGroups,sectionForPosition,repeatsRoute,evidenceKindLabel});
})();
if(typeof module!=='undefined'&&module.exports)module.exports=AnalogOptDisplay;
if(typeof window!=='undefined')window.AnalogOptAnalysis = (data, drawCircuit) => {
  'use strict';
  const $ = id => document.getElementById(id);
  const record = data.record, experiment = data.experiment;
  const quantities = record.measurements, engineering = record.engineering;
  const finite = v => typeof v === 'number' && Number.isFinite(v);
  const number = v => finite(v) ? Number(v.toPrecision(9)).toString() : 'Unavailable / 不可用';
  const flag = v => v === true ? 'Yes / 是' : v === false ? 'No / 否' : 'Unknown / 未知';
  const value = name => quantities[name].availability === 'available' ? quantities[name].value : null;
  const qText = name => finite(value(name)) ? `${number(value(name))} ${quantities[name].unit}` :
    `${quantities[name].availability === 'unknown' ? 'Unknown / 未知' : 'Unavailable / 不可用'} (${quantities[name].missing_reason})`;
  const put = (id, content) => { $(id).textContent = content; };
  const node = (tag, text, parent) => { const el = document.createElement(tag); el.textContent = text; parent.appendChild(el); return el; };
  const table = (id, rows) => {
    const body = $(id);
    for (const cells of rows) {
      const row = document.createElement('tr');
      for (const cell of cells) node('td', cell, row);
      body.appendChild(row);
    }
  };
  const saved = experiment.evidence_kind === 'ltspice',synthetic=experiment.evidence_kind==='synthetic_fixture';
  const sourceLabel = AnalogOptDisplay.evidenceKindLabel(experiment.evidence_kind);
  const experimentLabel=experiment.source_format==='grid'?'Phase 2B Grid':experiment.source_format==='phase2a'?'Phase 2A Scan':`Random Seed ${experiment.seed}`;
  put('homeWorkspaceIdentity', `${experimentLabel} / ${record.identity.record_id} · ${saved ? 'Saved historical candidate / 已保存历史候选' : synthetic?'Synthetic fixture / 合成测试夹具':'Saved record / 保存记录'}`);
  put('homeCandidate', `${experimentLabel} · ${record.identity.record_id} · ${sourceLabel}`);
  put('candidateIdentity', `${experimentLabel} / ${record.identity.record_id}`);
  if(experiment.source_format==='grid')document.querySelector('.analysis-heading .eyebrow').textContent='SAVED GRID CANDIDATE / 历史网格候选';
  if(experiment.source_format==='phase2a')document.querySelector('.analysis-heading .eyebrow').textContent='SAVED SCAN POINT / 历史扫描点';
  put('analysisWarning', `${sourceLabel}. WP1 saved-record consistency checked; RAW not freshly revalidated. ` +
    (engineering.display_usage === 'diagnostic' ? 'Diagnostic only / 仅作诊断。' : 'No simulation or ranking is run by this page / 本页不运行仿真或排名。'));
  put('regionBadge', engineering.region === null ? 'Unknown region / 工作区未知' : engineering.region);
  if (engineering.region !== 'saturation') $('regionBadge').classList.add('invalid');

  const c = record.circuit.recorded_netlist;
  const componentValues = {
    VDD: `${number(c.VDD_V)} V`, VGATE: `${number(c.VBIAS_V)} V DC`, RD: `${number(c.RD_ohm)} ohm`,
    M1: `W=${number(c.W_m)} m; L=${number(c.L_m)} m`, VSOURCE: `${number(c.VSOURCE_V)} V`
  };
  for (const [key, val] of Object.entries(c.capacitances_F)) componentValues[`C_${key.toUpperCase()}`] = `${number(val)} F`;
  table('inputTable', c.components.map(part => [`${part.name} (${part.nodes.join(' → ')})`, componentValues[part.name.toUpperCase()]]));
  const inputText = name => {
    const q=record.circuit.inputs[name];
    return q.availability==='available' ? `${number(q.value)} ${q.unit}` : `Unavailable / 不可用 (${q.missing_reason})`;
  };
  table('supplyParameters', [['VDD',inputText('VDD')],['VSOURCE · current sensor',`${number(c.VSOURCE_V)} V`]]);
  table('biasParameters', [['VBIAS',inputText('VBIAS')]]);
  table('mosfetParameters', [['Model','NMOS_GENERIC · LEVEL '+c.model.LEVEL],['W',inputText('W')],['L',inputText('L')],
    ['VTO · model input',inputText('VTO')],['VT · model-derived',qText('VT_V')],['KP',inputText('KP')],['LAMBDA',inputText('LAMBDA')],['GAMMA',number(c.model.GAMMA)]]);
  table('externalParameters', [['RD',inputText('RD')],...Object.keys(c.capacitances_F).map(key=>[key,inputText(key)])]);
  put('modelNote', `NMOS_GENERIC · LEVEL=${c.model.LEVEL}; VTO=${number(c.model.VTO)} V; KP=${number(c.model.KP)} A/V²; ` +
    `LAMBDA=${number(c.model.LAMBDA)} V⁻¹; GAMMA=${number(c.model.GAMMA)}; ${number(c.temperature_C)} °C. VTO: model input / 模型输入。`);
  put('capacitorNote', 'External capacitors / 外接电容: ' + Object.entries(c.capacitances_F).map(([k,v]) => `${k}=${number(v)} F`).join('; ') +
    '. Fixed hypothetical educational inputs; no fabrication-process provenance / 固定教学假设，无工艺寄生来源。');
  drawCircuit({circuit:c, ...Object.fromEntries(Object.keys(quantities).map(k => [k,value(k)]))});
  // Analysis-only label layout. Shared SVG paths, devices and node attributes stay intact.
  const circuit=$('circuit');circuit.setAttribute('viewBox','0 0 860 510');
  const labelAt=(selector,index,x,y,text)=>{const label=circuit.querySelector(selector).querySelectorAll('text')[index];label.setAttribute('x',x);label.setAttribute('y',y);if(text!==undefined)label.textContent=text;};
  labelAt('[data-device="RD"]',1,464,155,`${number(c.RD_ohm)} Ω`);
  labelAt('[data-device="VGATE"]',3,140,255,`${number(c.VBIAS_V)} V DC`);
  labelAt('[data-device="M1"]',0,600,318);
  labelAt('[data-device="M1"]',1,600,342);
  labelAt('[data-device="M1"]',2,600,366);
  for(const label of circuit.querySelectorAll('.schematic-wires > text')) {
    if(label.textContent.startsWith('VG =')) {label.setAttribute('x',92);label.setAttribute('y',198);label.textContent=`VG = ${number(value('VG_V'))} V`;}
    if(label.textContent.startsWith('VD =')) {label.setAttribute('x',816);label.setAttribute('y',239);label.setAttribute('text-anchor','end');label.textContent=`VD = ${number(value('VD_V'))} V`;}
    if(label.textContent.startsWith('ID =')) {label.setAttribute('x',540);label.setAttribute('y',480);}
  }

  const dcKeys = ['VG_V','VD_V','VS_V','ID_A','VGS_V','VDS_V','VT_V','VOV_V','saturation_margin_V'];
  table('dcTable', dcKeys.slice(0,4).map(key => [key, qText(key), 'Saved LTspice / 保存测量']));
  table('dcDerivedTable', dcKeys.slice(4).map(key=>[key,qText(key),key==='VT_V'?'Model VTO / 模型来源':quantities[key].method]));
  for(const [id,keys] of [['dcTable',dcKeys.slice(0,4)],['dcDerivedTable',dcKeys.slice(4)]]) {
    [...$(id).children].forEach((row,index)=>{row.dataset.quantity=keys[index];row.dataset.rawValue=value(keys[index])===null?'null':String(value(keys[index]));row.dataset.unit=quantities[keys[index]].unit;});
  }
  put('dcMargin',qText('saturation_margin_V'));
  put('regionExplanation', engineering.region === 'saturation' ? 'Saturation / 饱和区：VOV > 0 and VDS >= VOV.' :
    engineering.region === 'triode' ? 'Triode / 三极管区：VOV > 0 and VDS < VOV.' :
    engineering.region === 'cutoff' ? 'Cutoff / 截止区：VOV <= 0.' : 'Cannot confirm a supported forward-bias region / 无法确认支持的正向工作区。');
  put('regionNumbers', `VGS = ${qText('VGS_V')}; VT = ${qText('VT_V')}; VOV = ${qText('VOV_V')}; ` +
    `VDS = ${qText('VDS_V')}; margin = ${qText('saturation_margin_V')}.`);
  if(Array.isArray(engineering.exclusion_reasons)&&engineering.exclusion_reasons.length){
    const reasons=node('div','',$('regionExplanation').parentElement);reasons.className='saved-rejection';
    node('h4','Saved optimisation exclusions / 保存的优化排除原因',reasons);
    const list=node('ul','',reasons);for(const reason of engineering.exclusion_reasons)node('li',reason,list);
  }

  for (const [key, title, scale, unit] of [
    ['gain_magnitude_V_per_V','Absolute Gain / 增益幅值',1,'V/V'],
    ['bandwidth_Hz','Saved −3 dB Bandwidth / 保存带宽',1e-6,'MHz'],
    ['power_W','DC Supply Power / 直流供电功耗',1e3,'mW']]) {
    const card = document.createElement('article'); card.dataset.quantity = key;
    node('p',key==='power_W'?'↓ MINIMISE / 最小化':'↑ MAXIMISE / 最大化',card).className='objective-direction';
    node('h3', title, card);
    const el = node('strong', finite(value(key)) ? `${number(value(key)*scale)} ${unit}` : 'Unavailable / 不可用', card);
    el.dataset.rawValue = value(key) === null ? 'null' : String(value(key));
    node('p', `${qText(key)} · ${quantities[key].value_kind}`, card);
    node('p', quantities[key].method, card);
    node('p',`Data: ${quantities[key].availability} / 数据可用性`,card);
    $('performanceCards').appendChild(card);
  }
  const pareto = record.optimisation.pareto;
  put('availabilityStatus',`${Object.values(record.optimisation.display_availability).filter(Boolean).length} / 3 objectives available / 目标可用`);
  put('feasibilityStatus',flag(record.optimisation.feasibility));
  put('paretoStatus',flag(pareto.membership));
  table('statusTable', [
    ['DC validity / 直流有效',flag(engineering.dc_validity)], ['AC validity / 交流有效',flag(engineering.ac_validity)],
    ['Optimisation feasible / 优化可行',flag(record.optimisation.feasibility)],
    ['Pareto member / 实验内前沿成员',flag(pareto.membership)], ['Pareto scope / 成员范围',pareto.scope],
    ['Front completeness / 前沿完整性',experiment.front_completeness],
    ['Bandwidth status / 带宽状态',engineering.bandwidth_status], ['AC usage / 交流用途',engineering.display_usage],
    ...Object.entries(record.optimisation.display_availability).map(([k,v])=>[`Available: ${k}`,flag(v)])
  ]);

  const samples = data.response === null ? [] : data.response.samples;
  put('homeSamples',samples.length);
  put('responseCount',`${samples.length} saved samples / 保存采样`);
  put('responseDefinition',`H(f) = V(d)/V(g). Logarithmic frequency / 对数频率轴. ` +
    (samples.length ? `${number(samples[0].frequency_Hz)} Hz → ${number(samples[samples.length-1].frequency_Hz)} Hz. ` : '') +
    `Reference / 参考: ${qText('reference_frequency_Hz')}; gain ${qText('gain_dB')}; phase ${qText('gain_phase_deg')}.`);
  const cutoff = data.response?.cutoff;
  const referenceValid=data.response?.reference.valid===true;
  for(const [key,label,text,raw] of [
    ['reference','Reference gain / 参考增益',qText('gain_dB'),value('gain_dB')],
    ['threshold','Saved −3 dB threshold / 保存阈值',referenceValid&&finite(cutoff?.target_dB)?`${number(cutoff.target_dB)} dB`:'Unavailable / 不可用',referenceValid?cutoff?.target_dB:null],
    ['cutoff','Saved cutoff frequency / 保存截止',cutoff?.status==='found'?AnalogOptDisplay.frequencyLabel(cutoff.upper_3dB_Hz):'Unavailable / 不可用',cutoff?.upper_3dB_Hz??null],
    ['bandwidth','Bandwidth objective / 带宽目标',qText('bandwidth_Hz'),value('bandwidth_Hz')],
    ['bracket','Historical interpolation interval / 历史插值区间',Array.isArray(cutoff?.bracket_Hz)?cutoff.bracket_Hz.map(v=>`${number(v)} Hz`).join(' → '):'Unavailable / 不可用',cutoff?.bracket_Hz??null]
  ]) {
    const item=document.createElement('div');item.dataset.metric=key;
    node('dt',label,item);const reading=node('dd',text,item);reading.dataset.rawValue=JSON.stringify(raw);
    $('bandwidthSummary').appendChild(item);
  }
  put('cutoffExplanation', cutoff ? `Saved cutoff / 保存截止状态: ${cutoff.status}. ` +
    (cutoff.status === 'found' ? `fH=${number(cutoff.upper_3dB_Hz)} Hz; target=${number(cutoff.target_dB)} dB; ` +
      `saved bracket=[${cutoff.bracket_Hz.map(number).join(', ')}] Hz. ` :
      cutoff.status==='not_found_within_sweep'?'No valid downward crossing was recorded within the saved sweep; bandwidth is unavailable, not zero or infinity / 保存扫频内未记录有效向下交点，带宽不可用。 ':
      'The saved low-frequency reference is unavailable or invalid / 保存的低频参考不可用或无效。 ') +
    'First downward reference − 3.0 dB crossing; historical dB–log(f) interpolation. No cutoff is recalculated / 不重新提取截止点。' :
    'AC not measured / 无保存的 AC 响应。');

  const svgNS = 'http://www.w3.org/2000/svg';
  const svgNode = (parent, tag, attrs, content) => {
    const el = document.createElementNS(svgNS,tag);
    for (const [k,v] of Object.entries(attrs)) el.setAttribute(k,v);
    if (content !== undefined) el.textContent=content;
    parent.appendChild(el); return el;
  };
  const plots = [];
  const plot = (id, key, label) => {
    const svg = $(id), w=1000, h=320, left=90, right=970, top=54, bottom=264;
    svg.dataset.sampleCount=samples.length;
    svgNode(svg,'title',{},label);
    const visible=samples.filter(s=>finite(s[key]));
    svg.dataset.plottableCount=visible.length;
    svg.addEventListener('keydown',event=>{
      const next=AnalogOptDisplay.moveIndex(cursorIndex,event.key,samples.length);
      if(next!==null){event.preventDefault();inspectSample(next);}
    });
    if (!samples.length) { svgNode(svg,'text',{x:left,y:100},'Unavailable / 不可用 — no saved AC samples'); return; }
    const low=Math.log10(samples[0].frequency_Hz),high=Math.log10(samples[samples.length-1].frequency_Hz);
    const span=high-low || 1;
    const x=f=>left+(Math.log10(f)-low)/span*(right-left);
    const choose=event=>{
      const rect=svg.getBoundingClientRect(),xx=(event.clientX-rect.left)/rect.width*w;
      const frequency=10**(low+Math.max(0,Math.min(1,(xx-left)/(right-left)))*span);
      const index=AnalogOptDisplay.nearestIndex(samples,frequency);
      if(index!==null)inspectSample(index);
    };
    svg.addEventListener('pointermove',choose);svg.addEventListener('pointerdown',choose);
    if (!visible.length) { svgNode(svg,'text',{x:left,y:100},'Unavailable / 不可用 — no plottable saved samples'); return; }
    const vals=visible.map(s=>s[key]);
    if(key==='magnitude_dB'&&referenceValid&&finite(cutoff?.target_dB))vals.push(cutoff.target_dB);
    const range=AnalogOptDisplay.axisRange(vals,key==='phase_deg'),lo=range.low,hi=range.high;
    svg.dataset.yMinimum=lo;svg.dataset.yMaximum=hi;
    const y=v=>bottom-(v-lo)/(hi-lo)*(bottom-top);
    for(const val of range.ticks) {
      const yy=y(val);
      svgNode(svg,'line',{x1:left,x2:right,y1:yy,y2:yy,class:'grid-line'});
      svgNode(svg,'text',{x:left-12,y:yy+5,'text-anchor':'end'},Number(val.toPrecision(8)).toString());
    }
    for(let decade=Math.ceil(low);decade<=Math.floor(high);decade++) {
      const xx=x(10**decade);
      svgNode(svg,'line',{x1:xx,x2:xx,y1:top,y2:bottom,class:'grid-line'});
      svgNode(svg,'text',{x:xx,y:bottom+24,'text-anchor':'middle'},AnalogOptDisplay.frequencyLabel(10**decade));
    }
    svgNode(svg,'text',{x:left,y:22,class:'plot-title'},label);
    svgNode(svg,'text',{x:(left+right)/2,y:h-8,'text-anchor':'middle'},'Frequency / Hz · logarithmic axis');
    svgNode(svg,'line',{x1:left,x2:right,y1:bottom,y2:bottom,class:'axis-line'});
    const segments=AnalogOptDisplay.segments(samples,key);
    const d=segments.map(indices=>indices.map((index,i)=>`${i?'L':'M'}${x(samples[index].frequency_Hz)},${y(samples[index][key])}`).join(' ')).join(' ');
    const curve=svgNode(svg,'path',{d:d.trim(),class:'response-line'+(key==='phase_deg'?' phase-line':'')});
    curve.dataset.vertices=segments.reduce((count,indices)=>count+indices.length,0);curve.dataset.segmentCount=segments.length;
    if(key==='magnitude_dB'&&referenceValid) {
      const db=data.response.reference.magnitude_dB;
      if(finite(db))svgNode(svg,'line',{x1:left,x2:right,y1:y(db),y2:y(db),class:'baseline-marker','data-reference-db':db});
    }
    if(key==='magnitude_dB' && data.response.reference.valid && finite(cutoff?.target_dB)) {
      svgNode(svg,'line',{x1:left,x2:right,y1:y(cutoff.target_dB),y2:y(cutoff.target_dB),class:'reference-marker'});
    }
    if(cutoff?.status==='found' && finite(cutoff.upper_3dB_Hz)) {
      const xx=x(cutoff.upper_3dB_Hz);
      if(Array.isArray(cutoff.bracket_Hz))svgNode(svg,'rect',{x:x(cutoff.bracket_Hz[0]),y:top,width:x(cutoff.bracket_Hz[1])-x(cutoff.bracket_Hz[0]),height:bottom-top,class:'bracket-band','data-bracket-hz':cutoff.bracket_Hz.join(',')});
      svgNode(svg,'line',{x1:xx,x2:xx,y1:top,y2:bottom,class:'cutoff-marker','data-frequency-hz':cutoff.upper_3dB_Hz});
      svgNode(svg,'text',{x:Math.min(xx+8,right-155),y:22,class:'cutoff-text'},'fH '+AnalogOptDisplay.frequencyLabel(cutoff.upper_3dB_Hz));
    }
    const cursor=svgNode(svg,'line',{x1:left,x2:left,y1:top,y2:bottom,class:'sample-cursor'});
    const dot=svgNode(svg,'circle',{cx:left,cy:top,r:4,class:'sample-dot'});
    plots.push(index=>{const s=samples[index],ok=finite(s[key]);cursor.setAttribute('x1',x(s.frequency_Hz));cursor.setAttribute('x2',x(s.frequency_Hz));dot.setAttribute('visibility',ok?'visible':'hidden');if(ok){dot.setAttribute('cx',x(s.frequency_Hz));dot.setAttribute('cy',y(s[key]));}});
  };
  let cursorIndex=0;
  const inspectSample = index => {
    const s=samples[index]; if(!s)return;
    cursorIndex=index;$('sampleSelector').value=index;
    put('sampleReadout',`[${index+1} / ${samples.length}] actual saved sample / 保存采样`);
    $('sampleReadout').dataset.sampleIndex=index;
    for(const [id,key,unit] of [['cursorFrequency','frequency_Hz','Hz'],['cursorGain','magnitude_dB','dB'],['cursorMagnitude','magnitude_V_per_V','V/V'],['cursorPhase','phase_deg','deg']]) {
      put(id,finite(s[key])?(key==='frequency_Hz'?AnalogOptDisplay.frequencyLabel(s[key]):`${number(s[key])} ${unit}`):'Unavailable / 不可用');
      $(id).dataset.rawValue=s[key]===null?'null':String(s[key]);
    }
    for(const id of ['gainPlot','phasePlot'])$(id).dataset.selectedIndex=index;
    $('sampleSelector').setAttribute('aria-valuetext',`${s.frequency_Hz} Hz, ${number(s.magnitude_dB)} dB, ${number(s.phase_deg)} degrees`);
    plots.forEach(update=>update(index));
  };
  plot('gainPlot','magnitude_dB','Gain magnitude / dB');
  plot('phasePlot','phase_deg','Principal phase / degrees');
  $('sampleSelector').max=Math.max(0,samples.length-1);
  $('sampleSelector').disabled=samples.length===0;
  $('sampleSelector').addEventListener('input',event=>inspectSample(Number(event.target.value)));
  if(samples.length)inspectSample(0);else {
    put('sampleReadout','Unavailable / 不可用');
    for(const id of ['cursorFrequency','cursorGain','cursorMagnitude','cursorPhase']){put(id,'Unavailable / 不可用');$(id).dataset.rawValue='null';}
  }

  for(const [key,val] of [
    ['experiment_id',record.identity.experiment_id], ['record_id',record.identity.record_id],
    ['Canonical contract',data.canonical_schema], ['Evidence kind',experiment.evidence_kind],
    ['Adapter integrity','consistent — saved records only'], ['Identity completeness',experiment.identity_completeness],
    ['Experiment evaluation completed',flag(experiment.evaluation_completed)]]) {
    node('dt',key,$('identityDetails'));node('dd',val,$('identityDetails'));
  }
  for(const [kind,stage] of Object.entries(record.analyses)) {
    node('dt',kind.toUpperCase()+' execution',$('identityDetails'));
    node('dd',`started=${flag(stage.process_started)}; code=${stage.return_code===null?'unknown':stage.return_code}; `+
      `measurement=${stage.measurement_status}; attempt_id=${stage.attempt_id===null?'unknown':stage.attempt_id}; `+
      `ID source=${stage.attempt_id_source}; ledger verified=${flag(stage.attempt_id_ledger_verified)}`,$('identityDetails'));
  }
  put('evidenceCandidate',record.identity.record_id);
  put('evidenceOrigin',`${experimentLabel} · ${sourceLabel}`);
  const available=data.evidence.filter(a=>a.access_status==='available').length,missing=data.evidence.filter(a=>a.access_status==='missing').length;
  put('evidenceAvailability',`${available} available / 可用 · ${missing} missing / 缺失 · ${data.evidence.length-available-missing} unknown / 未知`);
  const recordedCheck=(name,stage)=>`${name}: recorded process started=${flag(stage.process_started)}, return code=${stage.return_code===null?'unknown':stage.return_code}, measurement=${stage.measurement_status}`;
  for(const statement of [
    `${sourceLabel}. Values are historical, not a new simulation / 数值来自历史记录。`,
    ...Object.entries(record.analyses).map(([name,stage])=>recordedCheck(name.toUpperCase(),stage)),
    'WP1 checks saved JSON/netlist/execution consistency. File existence alone does not validate RAW contents / 文件存在不等于 RAW 内容已验证。',
    'Not independently revalidated here: no fresh SPICE, RAW physical check or Pareto recomputation / 本次没有新物理验证或重新排名。',
    experiment.source_format==='phase2a'?
      'Phase 2A contains independent sweeps, not an optimisation run. Optimisation feasibility and Pareto membership were not recorded / 独立扫描未记录优化可行性或前沿身份；未知不等于否。':
    experiment.authority_confirmed===true&&experiment.authority_refs?.length?
      'Saved Pareto authority reference: '+experiment.authority_refs.map(r=>r.artifact_id).join(', ')+'; recognised producer and saved-record checks only, not a new ranking / 仅核对保存来源，不重新排名。':
      'The specific Pareto authority reference is not exported in this presentation; membership remains the saved adapter result / 展示投影未提供具体成员权威引用，保留保存的适配结果。'
  ])node('li',statement,$('verificationScope'));
  const originalLink=(parent,artifact,label)=>{
    if(artifact&&artifact.access_status==='available'&&artifact.href!==null){
      const a=node('a',label,parent);a.href=artifact.href;a.target='_blank';a.rel='noopener';a.dataset.artifactId=artifact.artifact_id;return a;
    }
    return node('span',artifact?'Missing / unavailable original · 原件缺失或不可访问':'Unresolved reference / 无法定位引用',parent);
  };
  for(const [title,entries] of [
    ['Circuit inputs / 电路参数',Object.entries(record.circuit.inputs)],
    ['DC operating point / 直流工作点',dcKeys.map(k=>[k,quantities[k]])],
    ['AC and performance / 交流与性能',['gain_magnitude_V_per_V','gain_dB','gain_phase_deg','bandwidth_Hz','power_W'].map(k=>[k,quantities[k]])]
  ]){
    const group=document.createElement('section');node('h4',title,group);
    for(const [key,q] of entries){
      const row=document.createElement('div');row.className='trace-row';
      node('strong',key,row);node('span',`${q.value_kind} · ${q.availability} · ${q.method||'not recorded'}`,row);
      for(const [kind,refs] of [['Stored / 保存位置',q.stored_source_refs],['Upstream / 上游证据',q.upstream_evidence_refs]]){
        for(const ref of refs){const line=document.createElement('p');node('span',kind+': ',line);originalLink(line,data.evidence.find(a=>a.artifact_id===ref.artifact_id),ref.artifact_id);if(ref.pointer)node('code','#'+ref.pointer,line);row.appendChild(line);}
      }group.appendChild(row);
    }$('resultTraceability').appendChild(group);
  }
  for(const group of AnalogOptDisplay.evidenceGroups(data)){
    const container=document.createElement('details');container.className='evidence-group';container.id='evidenceGroup-'+group.id;
    const summary=document.createElement('summary');node('span',group.title,summary);node('small',`${group.items.length} files / 文件`,summary);container.appendChild(summary);
    for(const item of group.items){
      const artifact=item.artifact,row=document.createElement('article');row.className='evidence-item';row.dataset.artifactId=artifact.artifact_id;
      const heading=document.createElement('div');heading.className='evidence-item-heading';node('h4',item.title,heading);node('span',artifact.access_status==='available'?'Available / 可用':artifact.access_status==='missing'?'Missing / 缺失':'Unknown / 未知',heading).className='source-status';row.appendChild(heading);
      node('code',artifact.artifact_id.split('/').slice(-2).join('/'),row).className='original-filename';
      node('p',item.supports,row);node('p',`Source / 来源: ${item.owner||'Unknown / 未确认'} · Local-only / 仅本地`,row).className='source-caption';
      const action=document.createElement('div');action.className='evidence-action';originalLink(action,artifact,'Open local original / 查看本地原件 ↗');row.appendChild(action);
      const technical=document.createElement('details');technical.className='file-technical';node('summary','Technical details / 技术详情',technical);
      const dl=document.createElement('dl');
      for(const [name,value]of [['Original experiment-relative path',artifact.artifact_id],['Original relative URL',artifact.href===null?'Unavailable / 不可用':artifact.href],['Category',group.title],['Adapter content status',artifact.content_status],['Saved content SHA-256',artifact.content_sha256===null?'Not recorded / 未提供':artifact.content_sha256]]){node('dt',name,dl);node('dd',value,dl);}
      technical.appendChild(dl);row.appendChild(technical);container.appendChild(row);
    }$('evidenceGroups').appendChild(container);
  }
  // Storage references for each displayed quantity are local, resolvable links.
  for(const key of [...dcKeys,'gain_magnitude_V_per_V','bandwidth_Hz','power_W']) {
    const q=quantities[key],ref=q.stored_source_refs[0];
    if(!ref)continue;
    node('dt',key+' source',$('identityDetails'));
    node('dd',ref.artifact_id+(ref.pointer?'#'+ref.pointer:''),$('identityDetails'));
  }

  const sections={circuit:'circuitSection',dc:'dcSection',bode:'bodeSection',performance:'performanceSection',evidence:'evidenceSection'};
  let analysisVisible=false,scrollFrame;
  const activateSection=name=>{
    const changed=document.documentElement.dataset.currentSection!==(analysisVisible?name:'');
    for(const link of $('analysisSections').querySelectorAll('a')){
      if(analysisVisible&&link.dataset.section===name)link.setAttribute('aria-current','location');else link.removeAttribute('aria-current');
    }
    document.documentElement.dataset.currentSection=analysisVisible?name:'';
    if(analysisVisible){
      put('breadcrumb',`Workbench / Circuit Analysis / ${record.identity.record_id} / ${name}`);
      const active=$('analysisSections').querySelector('[aria-current="location"]');
      if(active&&changed){const nav=$('analysisSections'),a=active.getBoundingClientRect(),n=nav.getBoundingClientRect();nav.scrollLeft+=a.left-n.left-(nav.clientWidth-a.width)/2;}
    }
  };
  const updateVisibleSection=()=>{
    scrollFrame=null;if(!analysisVisible)return;
    const nav=$('analysisSections'),offset=nav.getBoundingClientRect().bottom+24;
    const scrollPadding=parseFloat(getComputedStyle(document.documentElement).scrollPaddingTop)||0;
    activateSection(AnalogOptDisplay.sectionForPosition(Object.entries(sections).map(([name,id])=>({name,top:$(id).getBoundingClientRect().top})),offset,scrollPadding));
  };
  const sizeNavigation=()=>document.body.style.setProperty('--analysis-nav-offset',$('analysisSections').getBoundingClientRect().height+'px');
  const route=()=>{
    const parts=location.hash.slice(1).split('/'),analysis=parts[0]==='analysis';
    $('homeView').hidden=analysis;$('analysisView').hidden=!analysis;
    analysisVisible=analysis;sizeNavigation();
    for(const [id,active] of [['homeNav',!analysis],['analysisNav',analysis]]) {
      if(active)$(id).setAttribute('aria-current','page');else $(id).removeAttribute('aria-current');
    }
    put('breadcrumb',analysis?`Workbench / Circuit Analysis / ${record.identity.record_id}`:'Workbench / Home');
    activateSection(analysis&&sections[parts[1]]?parts[1]:'circuit');
    if(analysis && sections[parts[1]]){
      const target=$(sections[parts[1]]),heading=target.querySelector('h2');heading.tabIndex=-1;heading.focus({preventScroll:true});target.scrollIntoView({block:'start'});
    }
    else window.scrollTo(0,0);
  };
  window.addEventListener('scroll',()=>{if(!scrollFrame)scrollFrame=requestAnimationFrame(updateVisibleSection);},{passive:true});
  window.addEventListener('resize',()=>{sizeNavigation();updateVisibleSection();});
  for(const link of document.querySelectorAll('a[href="#home"],a[href="#analysis"],#analysisSections a'))link.addEventListener('click',event=>{
    if(AnalogOptDisplay.repeatsRoute(event,link.getAttribute('href'),location.hash)){event.preventDefault();route();}
  });
  window.addEventListener('hashchange',route);route();
  document.documentElement.dataset.analysisReady='true';
};
