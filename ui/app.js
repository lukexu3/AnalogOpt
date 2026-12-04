(() => {
  'use strict';
  const data = JSON.parse(document.getElementById('workbenchData').textContent);
  const state = { scenario: 'illustrative', sweep: 'RD', metric: 'gain', id: 2 };
  const $ = id => document.getElementById(id);
  const text = (id, value) => { $(id).textContent = value; };
  const finite = value => typeof value === 'number' && Number.isFinite(value);
  const fmt = (value, digits = 3) => finite(value) ? value.toFixed(digits) : '—';
  const esc = value => String(value).replace(/[&<>"']/g, char => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[char]));
  const currentCase = () => data.cases[state.scenario];
  const sweepRows = () => currentCase().rows.filter(row => row.sweep_variable === state.sweep);
  const selected = () => currentCase().rows.find(row => row.id === state.id);
  const baseline = () => currentCase().rows.find(row => row.RD_ohm === 2000 && row.VBIAS_V === 2);
  const regionText = row => ({saturation:'饱和区',triode:'三极管区',cutoff:'截止区',unsupported_reverse_bias:'反向偏置'}[row.region] || '测量失败');
  const selectBaseline = () => { state.id = sweepRows().find(row => row.RD_ohm === 2000 && row.VBIAS_V === 2)?.id ?? sweepRows()[0].id; };
  const tick = value => Math.abs(value) >= 1000 ? value.toExponential(0) : parseFloat(value.toPrecision(3)).toString();

  function drawSweep() {
    const rows = [...sweepRows()].sort((a,b) => (state.sweep === 'RD' ? a.RD_ohm-b.RD_ohm : a.VBIAS_V-b.VBIAS_V));
    const settings = {
      gain: {key:'gain_real_V_per_V',scale:1,unit:'增益 / V/V'},
      bandwidth: {key:'bandwidth_Hz',scale:1e-6,unit:'截止频率 / MHz'},
      power: {key:'power_W',scale:1000,unit:'供电功耗 / mW'}
    }[state.metric];
    const compact = window.innerWidth <= 680;
    const width = compact ? 440 : 650, height = 280, left = compact ? 49 : 61, right = width-27, top = 35, bottom = 225;
    const xv = row => state.sweep === 'RD' ? row.RD_ohm / 1000 : row.VBIAS_V;
    const xs = rows.map(xv), values = rows.map(row => finite(row[settings.key]) ? row[settings.key] * settings.scale : null);
    const ys = values.filter(finite), empty = !ys.length;
    let ymin = empty ? 0 : Math.min(...ys), ymax = empty ? 1 : Math.max(...ys);
    const pad = ymax === ymin ? Math.max(Math.abs(ymax)*.12,.1) : (ymax-ymin)*.14;
    ymin -= pad; ymax += pad;
    const xmin = Math.min(...xs), xmax = Math.max(...xs);
    const px = value => left+(value-xmin)/(xmax-xmin || 1)*(right-left);
    const py = value => bottom-(value-ymin)/(ymax-ymin)*(bottom-top);
    let svg = `<svg viewBox="0 0 ${width} ${height}" role="img" aria-label="${esc(settings.unit)} 参数扫描曲线"><text x="${left}" y="15" class="chart-unit">${settings.unit}</text>`;
    for(let i=0;i<5;i++) {
      const y = ymin+(ymax-ymin)*i/4;
      svg += `<path d="M${left},${py(y)} H${right}" class="chart-grid"/>`;
      if(!empty) svg += `<text x="${left-12}" y="${py(y)+3}" text-anchor="end" class="chart-label">${tick(y)}</text>`;
    }
    for(const row of rows) svg += `<text x="${px(xv(row))}" y="250" text-anchor="middle" class="chart-label">${tick(xv(row))}</text>`;
    svg += `<text x="${right}" y="272" text-anchor="end" class="chart-unit">${state.sweep === 'RD' ? 'RD / kΩ' : 'VBIAS / V'}</text>`;
    let previous = null;
    rows.forEach((row,index) => {
      const value = values[index], x = px(xv(row)), y = finite(value) ? py(value) : bottom+10;
      const valid = row.status === 'valid', active = row.id === state.id;
      if(valid && finite(value)) {
        if(previous) svg += `<path d="M${previous[0]},${previous[1]} L${x},${y}" fill="none" stroke="#789bbd" stroke-width="1.4"/>`;
        previous = [x,y];
      } else previous = null;
      const tip = `${state.sweep}=${xv(row)} ${state.sweep==='RD'?'kΩ':'V'} · ${finite(value)?fmt(value):'未检出'} · ${valid?'有效设计':regionText(row)+'，已拒绝'}`;
      svg += `<g class="chart-point" tabindex="0" role="button" aria-label="${esc(tip)}" data-point="${row.id}"><title>${esc(tip)}</title><circle class="point-hit" cx="${x}" cy="${y}" r="12"/>`;
      if(active) svg += `<circle cx="${x}" cy="${y}" r="8" class="selected-ring" ${valid?'':'style="stroke:#a55048"'}/>`;
      if(!valid) svg += `<path d="M${x-3.5},${y-3.5} l7,7 m-7,0 l7,-7" stroke="#a55048" stroke-width="1.7"/>`;
      else svg += `<circle cx="${x}" cy="${y}" r="3.5" fill="${finite(value)?'#245c93':'white'}" stroke="${finite(value)?'#245c93':'#9ca9b5'}"/>`;
      svg += '</g>';
    });
    if(empty) svg += `<text x="${(left+right)/2}" y="120" text-anchor="middle" class="chart-empty">当前配置未检出 −3 dB 截止频率</text><text x="${(left+right)/2}" y="143" text-anchor="middle" class="chart-label">缺失值保持为空，不绘制虚构带宽</text>`;
    svg += '</svg>';
    $('sweepChart').innerHTML = svg;
    $('sweepChart').querySelectorAll('[data-point]').forEach(point => {
      const choose = () => { state.id = Number(point.dataset.point); render(); };
      point.addEventListener('click',choose);
      point.addEventListener('keydown',event => { if(event.key==='Enter'||event.key===' ') { event.preventDefault(); choose(); } });
    });
  }

  function drawBode(row) {
    const compact = window.innerWidth <= 680;
    const samples = row.response, w = compact ? 520 : 1100, h = 252, left = compact ? 50 : 65, right = w-(compact?52:76), top = 28, bottom = 205;
    if(!samples.length) { $('bodeChart').innerHTML = '<p class="chart-empty">该点没有可读取的频率响应。</p>'; return; }
    const magnitudes = samples.map(s=>s[1]).filter(finite);
    let min = magnitudes.length ? Math.min(...magnitudes) : 0, max = magnitudes.length ? Math.max(...magnitudes) : 1;
    const pad = max===min ? 3 : Math.max((max-min)*.1,.5);
    min -= pad; max += pad;
    const logmin = Math.log10(samples[0][0]), logmax = Math.log10(samples.at(-1)[0]);
    const px = frequency => left+(Math.log10(frequency)-logmin)/(logmax-logmin)*(right-left);
    const py = db => bottom-(db-min)/(max-min)*(bottom-top);
    const phaseMin = samples.some(s=>finite(s[2])&&s[2]<-1) ? -180 : 0;
    const pp = deg => bottom-(deg-phaseMin)/(180-phaseMin)*(bottom-top);
    let svg = `<svg viewBox="0 0 ${w} ${h}" role="img" aria-label="所选工作点的实际 AC 增益与相位曲线"><defs><clipPath id="bodeClip"><rect x="${left}" y="${top-2}" width="${right-left}" height="${bottom-top+4}"/></clipPath></defs>`;
    for(let i=0;i<5;i++) {
      const y = min+(max-min)*i/4, phase = phaseMin+(180-phaseMin)*i/4;
      svg += `<path d="M${left},${py(y)} H${right}" class="chart-grid"/><text x="${left-12}" y="${py(y)+3}" text-anchor="end" class="chart-label">${tick(y)}</text><text x="${right+14}" y="${py(y)+3}" class="chart-label">${tick(phase)}°</text>`;
    }
    for(let i=Math.ceil(logmin);i<=Math.floor(logmax);i+=2) {
      const f = 10**i, label = f>=1e9 ? `${f/1e9}G` : f>=1e6 ? `${f/1e6}M` : f>=1e3 ? `${f/1e3}k` : `${f}`;
      svg += `<text x="${px(f)}" y="228" text-anchor="middle" class="chart-label">${label}</text>`;
    }
    svg += `<text x="${right}" y="246" text-anchor="end" class="chart-unit">Frequency / Hz · logarithmic</text>`;
    const path = (column, transform) => {
      let d = '', pen = false;
      samples.forEach(sample => {
        if(!finite(sample[column])) { pen=false; return; }
        d += `${pen?'L':'M'}${px(sample[0]).toFixed(2)},${transform(sample[column]).toFixed(2)} `; pen=true;
      });
      return d;
    };
    svg += `<g clip-path="url(#bodeClip)"><path d="${path(2,pp)}" stroke="#a5b2bf" stroke-width="1.3" fill="none" stroke-dasharray="4 5"/><path d="${path(1,py)}" stroke="#245c93" stroke-width="1.8" fill="none"/>`;
    if(finite(row.bandwidth_Hz)) {
      const x=px(row.bandwidth_Hz);
      svg += `<path d="M${x},${top} V${bottom}" stroke="#7e9ebd" stroke-width="1" stroke-dasharray="3 5"/>`;
      if(finite(row.cutoff.target_dB)) svg+=`<circle cx="${x}" cy="${py(row.cutoff.target_dB)}" r="3" fill="#245c93"/>`;
    }
    svg+='</g>';
    if(!magnitudes.length) svg+=`<text x="${(left+right)/2}" y="111" text-anchor="middle" class="chart-empty">输出为零：增益 dB 与相位无定义</text>`;
    svg += `<line id="bodeHoverLine" x1="0" x2="0" y1="${top}" y2="${bottom}" stroke="#b8c4cf" stroke-dasharray="2 3" visibility="hidden"/><text id="bodeHoverText" x="${left+10}" y="18" class="chart-hover"></text><rect id="bodeHit" x="${left}" y="${top}" width="${right-left}" height="${bottom-top}" fill="transparent"/></svg>`;
    $('bodeChart').innerHTML = svg;
    const hit=$('bodeHit');
    hit.addEventListener('pointermove',event=>{
      const svg=hit.ownerSVGElement, point=svg.createSVGPoint(); point.x=event.clientX; point.y=event.clientY;
      const local=point.matrixTransform(svg.getScreenCTM().inverse());
      const target=10**(logmin+(local.x-left)/(right-left)*(logmax-logmin));
      let lo=0,hi=samples.length-1;
      while(lo<hi) {const mid=(lo+hi)>>1; if(samples[mid][0]<target)lo=mid+1;else hi=mid;}
      const sample=samples[lo],x=px(sample[0]),line=$('bodeHoverLine');
      line.setAttribute('x1',x);line.setAttribute('x2',x);line.setAttribute('visibility','visible');
      text('bodeHoverText',`${sample[0].toPrecision(4)} Hz  ·  ${fmt(sample[1],3)} dB  ·  ${fmt(sample[2],2)}°  / 实际采样点`);
    });
    hit.addEventListener('pointerleave',()=>{$('bodeHoverLine').setAttribute('visibility','hidden');text('bodeHoverText','');});
  }

  function renderTable(row) {
    $('records').innerHTML=sweepRows().map(item=>`<tr data-row="${item.id}" class="${item.id===row.id?'current':''}"><td><button class="row-selector" aria-label="选择 RD ${item.RD_ohm/1000} kΩ、VBIAS ${item.VBIAS_V} V">${fmt(item.RD_ohm/1000,2)}</button></td><td>${fmt(item.VBIAS_V,2)}</td><td>${fmt(item.gain_real_V_per_V,4)}</td><td>${fmt(item.gain_dB,3)}</td><td>${fmt(finite(item.bandwidth_Hz)?item.bandwidth_Hz/1e6:null,3)}</td><td>${fmt(finite(item.power_W)?item.power_W*1000:null,4)}</td><td><span class="table-status ${item.status==='valid'?'':'invalid'}">${regionText(item)}${item.status==='valid'?'':' · 拒绝'}</span></td></tr>`).join('');
    $('records').querySelectorAll('[data-row]').forEach(tr=>tr.addEventListener('click',()=>{state.id=Number(tr.dataset.row);render();}));
  }

  function renderComparison(row) {
    if(row.status!=='valid') {text('comparison','该工作点已拒绝，图表数值只保留为诊断记录，不参与有效设计比较。');return;}
    const base=baseline();
    if(row.RD_ohm===2000&&row.VBIAS_V===2) {text('comparison','基准工作点 · RD = 2 kΩ，VBIAS = 2 V。选择其他点，比较增益、截止频率与功耗。');return;}
    const delta=(value,ref)=>finite(value)&&finite(ref)&&ref!==0 ? `${((value/ref-1)*100)>=0?'+':''}${((value/ref-1)*100).toFixed(1)}%` : '不可比较';
    $('comparison').innerHTML=`相对基准 <span class="muted">/</span> 增益幅值 <b>${delta(row.gain_magnitude_V_per_V,base.gain_magnitude_V_per_V)}</b>　截止频率 <b>${delta(row.bandwidth_Hz,base.bandwidth_Hz)}</b>　功耗 <b>${delta(row.power_W,base.power_W)}</b>`;
  }

  // Native MathML keeps the offline view dependency-free; data keys remain ASCII.
  const voltage = suffix => `<msub><mi>V</mi><mi mathvariant="normal">${suffix}</mi></msub>`;
  const math = content => `<math xmlns="http://www.w3.org/1998/Math/MathML"><mrow>${content}</mrow></math>`;
  function renderRejection(row) {
    $('rejectionDetails').hidden=row.status==='valid';
    if(row.status==='valid')return;
    const report=row.rejection || {confirmed:false,values:{},criteria:[],missing_fields:[],evidence_status:'insufficient_data'};
    const values=report.values || {};
    const number=value=>finite(value)?Number(value.toPrecision(10)).toString():'无法确认 / Unconfirmed';
    text('rejectionPoint',`RD = ${number(values.RD_ohm)} Ω · VBIAS = ${number(values.VBIAS_V)} V · ${row.sweep_variable || '扫描变量未记录'}`);
    const labels={triode:'Triode Region / 三极管区',cutoff:'Cutoff / 截止区'};
    text('rejectionTitle',report.confirmed?`拒绝原因：${labels[report.region]}`:'拒绝原因：无法确认');
    const unknown={
      insufficient_data:'工作点或阈值证据缺失，无法确认 MOSFET 工作区；不补造缺失值。',
      inconsistent_data:'工作点、推导量、模型或原始工作区标签存在不一致，无法确认拒绝原因。',
      unsupported_model:'当前模型、体端连接或温度不满足已验证的判据条件，无法确认工作区。',
      unsupported_reverse_bias:'VDS < 0，超出当前正向偏置判据的适用范围，无法确认工作区。',
      other_failure:'不能将此点的拒绝归因于 Triode 或 Cutoff；请核对原始失败记录。'
    };
    text('rejectionReason',report.confirmed?(report.region==='triode'?'VGS > VT，但 0 ≤ VDS < VOV：MOSFET 进入 Triode Region，不满足目标饱和区条件。':'VGS ≤ VT：MOSFET 处于 Cutoff，不满足目标饱和区条件。即使裕量为正，也不能判为饱和区。'):(unknown[report.evidence_status] || '无法确认拒绝原因。')+(report.missing_fields?.length?` 缺失字段：${report.missing_fields.join(', ')}。`:''));
    $('rejectionValues').innerHTML=[['VG_V','VG','V'],['VD_V','VD','V'],['VS_V','VS','V'],['ID_A','ID','A'],['VGS_V','VGS','V'],['VDS_V','VDS','V'],['VT_V','VT','V'],['VOV_V','VOV','V']].map(([key,label,unit])=>`<div data-rejection-quantity="${key}"><span>${label}</span><strong>${esc(number(values[key]))} ${finite(values[key])?unit:''}</strong><small>${key==='VT_V'?'模型 VTO，非测量 / Model VTO, not measured':key==='VOV_V'?'VGS − VT':key==='VGS_V'?'VG − VS':key==='VDS_V'?'VD − VS':'DC RAW'}</small></div>`).join('');
    $('rejectionCriteria').innerHTML=(report.criteria || []).map(criterion=>{
      const threshold=criterion.expression==='VGS > VT';
      const comparison=threshold?(criterion.passed?'>':'≤'):(criterion.passed?'≥':'<');
      const formula=threshold?`${voltage('GS')}<mo>&gt;</mo>${voltage('T')}`:`${voltage('DS')}<mo>≥</mo>${voltage('OV')}`;
      return `<div class="${criterion.passed?'criterion-pass':'criterion-fail'}">${math(formula)}<span>${esc(number(criterion.left_V))} ${esc(comparison)} ${esc(number(criterion.right_V))} V · ${criterion.passed?'满足 / Pass':'不满足 / Fail'}</span></div>`;
    }).join('');
    text('rejectionThreshold',report.confirmed?'VT 来自该点实际 .model 的 VTO，而非测量。适用条件：LEVEL=1、GAMMA=0、B=S、27 °C、VDS ≥ 0。饱和需要上面两个判据同时成立。':'显示已有数值不等于判据已获确认；缺失或矛盾的证据不会被解释为 Triode 或 Cutoff。');
    text('rejectionRecordedReason',`原始记录：status=${row.status}；reason=${row.reason || '未记录'}。诊断数值不作为有效放大器性能。`);
    for(const [id,key] of [['rejectionRawLink','op_raw'],['rejectionJsonLink','json'],['rejectionNetlistLink','netlist']]) {
      const anchor=$(id),href=row.links?.[key];anchor.hidden=!href;
      if(href)anchor.href=href;else anchor.removeAttribute('href');
    }
  }

  function renderEngineering(row) {
    const e=row.engineering, c=row.circuit, m=e.MOSFET, dc=e.DC;
    const quantity = (key,value,unit,label,source) => `<div class="quantity" data-quantity="${key}" data-value="${value}"><span>${label}</span><strong>${fmt(value,key==='ID_A'?9:6)} <small>${unit}</small></strong><small>${source}</small></div>`;
    $('dcGrid').innerHTML=[['VG_V',dc.VG_V,'V','G','V(g)'],['VD_V',dc.VD_V,'V','D','V(d)'],['VS_V',dc.VS_V,'V','S','V(s)']].map(([key,value,unit,suffix,source])=>quantity(key,value,unit,math(voltage(suffix)),source+' · RAW')).join('')+quantity('ID_A',dc.ID_A,'A',math('<msub><mi>I</mi><mi>D</mi></msub>'),'Id(M1) · RAW');
    $('mosGrid').innerHTML=quantity('VGS_V',m.VGS_V,'V',math(voltage('GS')),'VG − VS')+quantity('VDS_V',m.VDS_V,'V',math(voltage('DS')),'VD − VS')+quantity('VT_V',m.VT_V,'V',math(voltage('T')),'模型 VTO，非测量 / Model VTO, not measured')+quantity('VOV_V',m.VOV_V,'V',math(voltage('OV')),'VGS − VT');
    text('engineeringRegion',({saturation:'Saturation / 饱和区',triode:'Triode / 三极管区',cutoff:'Cutoff / 截止区',unsupported_reverse_bias:'Unsupported / 反向偏置'}[e.region]));
    $('engineeringRegion').className=row.status==='valid'?'region-pass':'region-fail';
    const thresholdPass=e.conditions.above_threshold, drainPass=e.conditions.VDS_ge_VOV;
    $('thresholdCondition').innerHTML=math(`${voltage('GS')}<mo>${thresholdPass?'&gt;':'≤'}</mo>${voltage('T')}`)+`<span>${fmt(m.VGS_V,6)} ${thresholdPass?'>':'≤'} ${fmt(m.VT_V,6)} V</span>`;
    $('drainCondition').innerHTML=math(`${voltage('DS')}<mo>${drainPass?'≥':'&lt;'}</mo>${voltage('OV')}<mo>=</mo>${voltage('GS')}<mo>−</mo>${voltage('T')}`)+`<span>${fmt(m.VDS_V,6)} ${drainPass?'≥':'<'} ${fmt(m.VOV_V,6)} V</span>`;
    const reason = e.region==='cutoff' ? 'VGS ≤ VT：未超过模型阈值，归类为截止区并拒绝。正的饱和裕量不能单独证明处于饱和区。' : e.region==='triode' ? 'VGS > VT，但 0 ≤ VDS < VGS − VT：处于三极管区，拒绝作为有效饱和区设计。' : e.region==='saturation' ? 'VGS > VT 且 VDS ≥ VGS − VT：满足当前 Level-1 模型的饱和区判据。' : 'VDS < 0：超出当前工作区判断的正向偏置适用范围。';
    text('physicalReason',reason);
    text('thresholdOrigin',`VT = VTO = ${m.VT_V} V，来自实际网表的 .model，而非 RAW 测量。在 LEVEL=1、GAMMA=0、B=S、27 °C 的当前模型条件下使用此阈值。VOV = VGS − VT；饱和裕量 = VDS − VOV = ${fmt(e.saturation_margin_V,6)} V。`);
    text('topologyStatus','DC / AC 网表一致 · DC RAW / JSON 已核对');
    text('capLabel',Object.entries(c.capacitances_F).map(([name,value])=>`${name} = ${fmt(value*1e12,3)} pF`).join(' · ')+(Object.values(c.capacitances_F).some(v=>v>0)?' · 教学假设':' · 未接入外部电容'));
    const labels={VDD:`DC ${c.VDD_V} V`,VGATE:`DC ${c.VBIAS_V} V · AC 1 V`,VSOURCE:'DC 0 V · 电流检测 / Current sense',RD:`${c.RD_ohm} Ω`,M1:`NMOS_GENERIC · W/L ${c.W_m*1e6}/${c.L_m*1e6} µm`};
    for(const [name,value] of Object.entries(c.capacitances_F))labels['C_'+name.toUpperCase()]=`${fmt(value*1e12,3)} pF · 假设 / Hypothetical`;
    $('componentList').innerHTML='<table><thead><tr><th>器件 / Device</th><th>节点顺序 / Node order</th><th>实际参数 / Parameters</th></tr></thead><tbody>'+c.components.map(part=>`<tr><td class="notranslate" translate="no">${esc(part.name)}</td><td class="notranslate" translate="no">${esc(part.nodes.join(' → '))}</td><td class="notranslate" translate="no">${esc(labels[part.name.toUpperCase()])}</td></tr>`).join('')+'</tbody></table>';
    text('circuitModel',`LEVEL=${c.model.LEVEL} · VTO=${c.model.VTO} V · KP=${c.model.KP} A/V² · LAMBDA=${c.model.LAMBDA} V⁻¹ · GAMMA=${c.model.GAMMA} · ${c.temperature_C} °C。模型未设有效内部寄生；理想栅极驱动。`);
    text('opNetlist',row.netlists.op);text('acNetlist',row.netlists.ac);
    text('netlistHashes',`${row.source}\nop/circuit.cir  SHA256 ${row.netlists.op_sha256}\nac/circuit.cir  SHA256 ${row.netlists.ac_sha256}`);
    drawCircuit(row);
  }

  function drawCircuit(row) {
    const c=row.circuit, caps=c.capacitances_F;
    const acLabel=['single_circuit','candidate_analysis'].includes(data.view_kind) ? (finite(row.gate_ac_V)?` / AC ${row.gate_ac_V} V`:'') : ' / AC 1 V';
    const label=(x,y,value,anchor='start')=>`<text x="${x}" y="${y}" text-anchor="${anchor}">${esc(value)}</text>`;
    const device=(name,content)=>{const part=c.components.find(p=>p.name.toUpperCase()===name.toUpperCase());return `<g data-device="${esc(part.name)}" data-nodes="${esc(part.nodes.join(' '))}">${content}</g>`;};
    const ground=(x,y)=>`<path d="M${x-12},${y} h24 m-20,5 h16 m-12,5 h8"/>${label(x+18,y+8,'0')}`;
    const description=data.view_kind==='single_circuit'?'Fixed common-source topology; see source and execution labels. Four-terminal NMOS, body tied to source.':'实际网表的共源放大器 / Netlist-verified common-source amplifier: four-terminal NMOS, body tied to source, supplies and optional external capacitors';
    let svg=`<title>${esc(description)}</title><g class="schematic-wires">`;
    svg+=device('VDD',`<path d="M610,38 V18 H440 V90 M610,82 V110"/><circle cx="610" cy="60" r="22"/>${label(610,55,'+','middle')}${label(610,74,'−','middle')}${label(640,53,'VDD')}${label(640,73,c.VDD_V+' V')}${ground(610,110)}`);
    svg+=device('RD',`<path d="M440,90 V115 M440,165 V205"/><rect x="430" y="115" width="20" height="50"/>${label(464,132,'RD')}${label(464,153,fmt(c.RD_ohm/1000,2)+' kΩ')}`);
    svg+=device('VGATE',`<path d="M162,290 H400 M118,290 H90 V360"/><circle cx="140" cy="290" r="22"/>${label(151,296,'+','middle')}${label(128,296,'−','middle')}${label(140,235,'VGATE','middle')}${label(140,255,c.VBIAS_V+' V DC'+acLabel,'middle')}${ground(90,360)}`);
    svg+=device('M1',`<path d="M440,205 V255 H416 M416,255 V270 M416,282 V298 M416,310 V325 H440 V360 M400,250 V330 M460,290 H480 V360 H440 M460,290 H425"/><path d="M433,285 l-8,5 8,5"/>${label(490,254,'M1 · NMOS_GENERIC')}${label(490,316,`W/L = ${c.W_m*1e6}/${c.L_m*1e6} µm`)}${label(490,338,'B = S')}`);
    svg+=device('VSOURCE',`<path d="M440,360 V387 M440,423 V450"/><circle cx="440" cy="405" r="18"/>${label(440,401,'+','middle')}${label(440,419,'−','middle')}${label(475,403,'VSOURCE · 0 V')}${label(475,424,'零伏检测 / Current sense')}${ground(440,450)}`);
    if(caps.cgs>0)svg+=device('C_cgs',`<path d="M240,290 V340 M225,340 H255 M225,350 H255 M240,350 V360 H440"/>${label(218,331,`C_cgs ${fmt(caps.cgs*1e12,2)} pF`,'end')}`);
    if(caps.cgd>0)svg+=device('C_cgd',`<path d="M300,290 V205 H324 M324,190 V220 M334,190 V220 M334,205 H440"/>${label(327,180,`C_cgd ${fmt(caps.cgd*1e12,2)} pF`,'middle')}`);
    if(caps.cdb>0)svg+=device('C_cdb',`<path d="M440,205 H560 V280 M545,280 H575 M545,290 H575 M560,290 V360 H440"/>${label(580,284,`C_cdb ${fmt(caps.cdb*1e12,2)} pF`)}`);
    svg+=`<path d="M440,205 H680"/>${label(680,190,'d / out','end')}${label(451,224,`VD = ${fmt(row.VD_V,4)} V`)}${label(325,279,'g / in')}${label(295,310,`VG = ${fmt(row.VG_V,4)} V`)}${label(445,380,`s · VS = ${fmt(row.VS_V,4)} V`)}${label(363,470,`ID = ${fmt(finite(row.ID_A)?row.ID_A*1000:null,6)} mA`)}${label(425,77,'supply','end')}`;
    svg+='</g><g class="schematic-junctions">'+[[440,90],[440,205],[440,360],[400,290],...(caps.cgs>0?[[240,290]]:[]),...(caps.cgd>0?[[300,290]]:[])].map(([x,y])=>`<circle cx="${x}" cy="${y}" r="3"/>`).join('')+'</g>';
    $('circuit').innerHTML=svg;
  }

  function render() {
    const row=selected(), record=currentCase(), valid=row.status==='valid';
    text('pointName',`RD ${fmt(row.RD_ohm/1000,2)} kΩ  /  VBIAS ${fmt(row.VBIAS_V,2)} V`);
    text('countValid',record.counts.valid);text('countInvalid',record.counts.invalid_region);
    text('regionBadge',valid?'● 饱和区 · 通过检查':`× ${regionText(row)} · 已拒绝`);
    $('regionBadge').className='badge'+(valid?'':' invalid');
    text('gainValue',row.reference.valid?fmt(row.gain_real_V_per_V,3):'N/A');
    text('gainNote',row.reference.valid?`${fmt(row.gain_dB,3)} dB · ${fmt(row.gain_phase_deg,1)}° / ${row.reference_frequency_Hz} Hz`:'低频增益参考未通过检查');
    text('bandValue',finite(row.bandwidth_Hz)?fmt(row.bandwidth_Hz/1e6,3):'N/A');
    text('bandUnit',finite(row.bandwidth_Hz)?'MHz':'');
    text('bandNote',finite(row.bandwidth_Hz)?(valid?'相对低频参考下降 3.0 dB':'无效工作区：仅作诊断'):(row.bandwidth_status==='reference_unavailable'?'低频参考无效':'扫频范围内无向下交点'));
    text('powerValue',finite(row.power_W)&&row.power_W>0&&row.power_W*1000<.001?'<0.001':fmt(finite(row.power_W)?row.power_W*1000:null,3));
    text('marginValue',fmt(row.saturation_margin_V,3));
    text('marginNote',`VDS − (VGS − VTO) · VTO=${row.VTO_V} V`);
    $('diagnosticNote').hidden=valid;
    text('diagnosticNote',`此点不作为有效放大器设计：${regionText(row)}。${row.reference.valid?'保留的增益、带宽与功耗是诊断数据。':'低频参考也未通过检查，不能将数值当作有效增益或带宽。'} 原始原因见结果 JSON。`);
    document.querySelectorAll('[data-sweep]').forEach(button=>{const active=button.dataset.sweep===state.sweep;button.classList.toggle('selected',active);button.setAttribute('aria-pressed',active);});
    document.querySelectorAll('[data-metric]').forEach(button=>{const active=button.dataset.metric===state.metric;button.classList.toggle('selected',active);button.setAttribute('aria-pressed',active);});
    text('fixedParameter',state.sweep==='RD'?'固定 VBIAS = 2 V':'固定 RD = 2 kΩ');
    renderEngineering(row);
    text('provenance',state.scenario==='illustrative'?'各 1 pF 为教学假设，未来源于真实器件或工艺。保留固定电容近似，不代表工艺寄生提取。':'外接电容全部关闭；原通用模型没有已设定的有效寄生电容。无截止交点不能解释为真实器件具有无限带宽。');
    text('responseNote',`${row.response.length} 个真实采样点 · 当前工作点`);
    text('cutoffLabel',finite(row.bandwidth_Hz)?`${valid?'fH':'诊断 fH'} ${fmt(row.bandwidth_Hz/1e6,3)} MHz`:'fH 不可用');
    text('dcValues',`VG ${fmt(row.VG_V,4)} V  ·  VD ${fmt(row.VD_V,4)} V  ·  VS ${fmt(row.VS_V,4)} V  ·  VGS ${fmt(row.VGS_V,4)} V  ·  VDS ${fmt(row.VDS_V,4)} V  ·  ID ${fmt(finite(row.ID_A)?row.ID_A*1000:null,6)} mA`);
    text('sourcePath',row.source);
    $('csvLink').href=record.links[state.sweep==='RD'?'rd':'vbias'];
    for(const [id,name] of [['rawLink','raw'],['dcRawLink','op_raw'],['acNetlistLink','ac_netlist'],['netlistLink','netlist'],['jsonLink','json'],['logLink','log']]) $(id).href=row.links[name];
    drawSweep();drawBode(row);renderTable(row);renderComparison(row);renderRejection(row);
  }

  if(data.view_kind==='candidate_analysis') {
    window.AnalogOptAnalysis(data, drawCircuit);
    return;
  }

  if(data.view_kind==='single_circuit') {
    const p=data.point,c=p.circuit,number=(value,unit='')=>finite(value)?`${value} ${unit}`.trim():'Unavailable / 未测量';
    const flag=value=>value===true?'Yes / 是':value===false?'No / 否':'Unknown / 未知';
    const rows=(id,items)=>{const body=$(id);for(const [name,value] of items){const tr=document.createElement('tr');for(const cell of [name,value]){const td=document.createElement('td');td.textContent=String(cell);tr.appendChild(td);}body.appendChild(tr);}};
    text('singleTitle',data.mode==='default'?'Default circuit · 未仿真默认电路':`Random candidate · ${data.id}`);
    text('singleSource',`${data.source}${data.seed===null?'':` · seed ${data.seed}`} · ${data.evidence_kind}`);
    text('singleTrust',data.source_status);
    text('singleModel',`LEVEL=${c.model.LEVEL}; VTO=${c.model.VTO} V (model input / 模型输入); KP=${c.model.KP} A/V²; LAMBDA=${c.model.LAMBDA} V⁻¹; GAMMA=${c.model.GAMMA}; W/L=${c.W_m*1e6}/${c.L_m*1e6} µm; ${c.temperature_C} °C`);
    text('singleCaps',data.capacitance_note);
    const deviceValues={VDD:`${c.VDD_V} V`,VGATE:`${c.VBIAS_V} V DC${finite(p.gate_ac_V)?` / AC ${p.gate_ac_V} V`:''}`,RD:`${c.RD_ohm} Ω`,M1:`W=${c.W_m} m, L=${c.L_m} m`,VSOURCE:'0 V · Current sense'};
    for(const [name,value] of Object.entries(c.capacitances_F))deviceValues['C_'+name.toUpperCase()]=`${value} F`;
    rows('singleDevices',c.components.map(part=>[`${part.name} (${part.nodes.join(' → ')})`,deviceValues[part.name.toUpperCase()]]));
    rows('singleDC',[...['VG_V','VD_V','VS_V','ID_A','VGS_V','VDS_V','saturation_margin_V'].map(key=>[key,number(p[key],key==='ID_A'?'A':'V')]),['VT_V (model-derived)',number(data.VT_V,'V')],['VOV_V (derived)',number(data.VOV_V,'V')]]);
    rows('singleMetrics',[['Re{Av} (not signed |Av|)',number(p.gain_real_V_per_V,'V/V')],['Im{Av}',number(p.gain_imag_V_per_V,'V/V')],['|Av|',number(p.gain_magnitude_V_per_V,'V/V')],['Gain',number(p.gain_dB,'dB')],['Phase',number(p.gain_phase_deg,'°')],['Reference frequency',number(p.reference_frequency_Hz,'Hz')],['Upper −3 dB cutoff',number(p.bandwidth_Hz,'Hz')],['Bandwidth status',data.bandwidth_status],['DC supply power',number(p.power_W,'W')]]);
    rows('singleStatus',[['Execution/measurement state',data.status],['Recorded region',data.region===null?'Unknown / 未知':data.region],['Optimisation feasible',flag(data.optimization_feasible)],['Recorded Pareto member',flag(data.pareto_member)],['Diagnostic only',flag(data.diagnostic_only)],...Object.entries(data.observation.mask).map(([key,value])=>[`Available: ${key}`,flag(value)])]);
    rows('singleExecution',Object.entries(data.analyses).flatMap(([kind,stage])=>[[`${kind}: attempted`,flag(stage.attempted)],[`${kind}: recorded process started`,flag(stage.executed)],[`${kind}: return code`,stage.return_code===null?'Unknown / 未知':stage.return_code],[`${kind}: measurement`,stage.measurement_status],[`${kind}: ledger`,stage.ledger_status]]));
    text('singleReason',data.reason);text('singleMeasurementNote',data.measurement_note);
    for(const item of data.evidence){const div=document.createElement('div'),link=document.createElement('a');link.textContent=item.label;link.setAttribute('href',item.href);div.appendChild(link);$('singleEvidence').appendChild(div);}
    for(const item of data.missing_evidence){const div=document.createElement('div');div.textContent=`${item}: unavailable / 不存在`;$('singleEvidence').appendChild(div);}
    drawCircuit(p);
    return;
  }

  $('scenario').addEventListener('change',event=>{state.scenario=event.target.value;selectBaseline();render();});
  document.querySelectorAll('[data-sweep]').forEach(button=>button.addEventListener('click',()=>{state.sweep=button.dataset.sweep;selectBaseline();render();}));
  document.querySelectorAll('[data-metric]').forEach(button=>button.addEventListener('click',()=>{state.metric=button.dataset.metric;render();}));
  $('assumptionsButton').addEventListener('click',()=>$('assumptions').showModal());
  $('closeDialog').addEventListener('click',()=>$('assumptions').close());
  $('assumptions').addEventListener('click',event=>{if(event.target===$('assumptions')){const rect=$('assumptions').getBoundingClientRect();if(event.clientX<rect.left||event.clientX>rect.right||event.clientY<rect.top||event.clientY>rect.bottom)$('assumptions').close();}});
  const observer=new IntersectionObserver(entries=>{for(const entry of entries)if(entry.isIntersecting)document.querySelectorAll('.nav-item').forEach(link=>link.classList.toggle('active',link.getAttribute('href')==='#'+entry.target.id));},{rootMargin:'-10% 0px -60% 0px'});
  ['workspace','response','measurements'].forEach(id=>observer.observe($(id)));
  let resizeFrame;
  window.addEventListener('resize',()=>{cancelAnimationFrame(resizeFrame);resizeFrame=requestAnimationFrame(()=>{drawSweep();drawBode(selected());});});
  render();
})();
