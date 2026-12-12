(() => {
  // Poll a small status response during sync instead of reloading long reports.
  const form = document.querySelector('.sync');
  const status = form?.querySelector('[role=status]');
  const syncButton = form?.querySelector('button');
  form?.addEventListener('submit', () => {
    syncButton.disabled = true;
    status.textContent = 'Syncing…';
  });
  if (form?.hasAttribute('data-running')) {
    const stop = (message, failed = false) => {
      form.removeAttribute('data-running');
      status.classList.remove('busy');
      status.classList.toggle('alert', failed);
      status.textContent = message;
      syncButton.disabled = false;
    };
    const poll = async () => {
      try {
        const res = await fetch('/sync-status', {cache: 'no-store'});
        if (!res.ok) throw new Error();
        if ((await res.json()).running) {
          setTimeout(poll, 2500);
        } else if (document.querySelector('.research-content, .published, details[open]')) {
          stop('Refresh for sync results');
        } else {
          location.reload();
        }
      } catch {
        stop('Status unavailable', true);
        const first = document.getElementById('initial-state');
        if (first) first.textContent = 'Refresh to check the sync';
      }
    };
    setTimeout(poll, 1800);
  }

  const host = document.querySelector('.chart');
  if (!host) return;
  const points = JSON.parse(host.dataset.points);
  const controls = document.querySelector('.units');
  const readout = document.querySelector('.readout');
  const n = points.length;
  const svgNS = 'http://www.w3.org/2000/svg';
  const svg = document.createElementNS(svgNS, 'svg');
  svg.setAttribute('aria-hidden', 'true');
  host.append(svg);
  host.tabIndex = 0;
  host.setAttribute('role', 'slider');
  host.setAttribute('aria-label', 'Cumulative performance by trade');
  host.setAttribute('aria-valuemin', '1');
  host.setAttribute('aria-valuemax', n);
  controls.hidden = false;

  let unit = 2, selected = n;
  const axisLabel = (v, precision) => {
    const sign = v < 0 ? '−' : '';
    const value = Math.abs(v).toLocaleString('en-US', {
      minimumFractionDigits: precision, maximumFractionDigits: precision
    });
    return sign + (unit === 2 ? value + 'R' : '$' + value);
  };
  const add = (kind, attrs, parent = svg) => {
    const element = document.createElementNS(svgNS, kind);
    for (const [key, value] of Object.entries(attrs)) element.setAttribute(key, value);
    parent.append(element);
    return element;
  };

  function draw() {
    const width = host.clientWidth, height = host.clientHeight;
    if (!width || !height) return;
    svg.replaceChildren();
    svg.setAttribute('viewBox', '0 0 ' + width + ' ' + height);
    const values = [0, ...points.map(row => row[unit])];
    let min = 0, max = 0;
    for (const v of values) {
      min = Math.min(min, v);
      max = Math.max(max, v);
    }
    if (min === max) { min = -1; max = 1; }
    const target = (max - min) / 5;
    const magnitude = 10 ** Math.floor(Math.log10(target));
    const step = [1, 2, 2.5, 5, 10].find(k => k * magnitude >= target) * magnitude;
    const low = Math.floor(min / step), high = Math.ceil(max / step);
    const digits = Math.max(0, -Math.floor(Math.log10(step)) + (step === 2.5 * magnitude ? 1 : 0));
    const labels = Array.from({length:high-low+1}, (_, i) => axisLabel((low+i)*step, digits));
    const left = 11 + Math.max(...labels.map(s => s.length)) * 7;
    const right = width - 12, top = 12, bottom = height - 26;
    const x = i => left + i / n * (right - left);
    const y = v => top + (high - v / step) / (high - low) * (bottom - top);
    const gradient = add('linearGradient', {id:'curve-fill',x1:0,x2:0,y1:0,y2:1},add('defs',{}));
    for (const [offset, opacity] of [[0,0.25],[1,0.01]]) {
      add('stop', {offset,'stop-color':'#589bff','stop-opacity':opacity},gradient);
    }
    labels.forEach((label, i) => {
      const row = y((low+i)*step);
      add('line',{x1:left,x2:right,y1:row,y2:row,class:low+i===0?'zero':'grid'});
      add('text',{x:left-9,y:row+4,'text-anchor':'end'}).textContent = label;
    });
    const budget = Math.max(1, Math.floor((right-left)/60));
    const power = 10 ** Math.max(0,Math.floor(Math.log10(n/budget)));
    const stride = [1, 2, 5, 10].find(k => k*power >= n/budget) * power;
    const ticks = [0];
    for (let i=stride; i<n && x(n)-x(i)>40; i+=stride) ticks.push(i);
    ticks.push(n);
    for (const i of ticks) {
      add('text',{x:x(i),y:height-4,'text-anchor':i===n?'end':'middle'}).textContent = i;
    }
    const path = values.map((v,i)=>(i?'L':'M')+x(i).toFixed(2)+' '+y(v).toFixed(2)).join(' ');
    add('path',{d:path+' L'+right+' '+bottom+' L'+left+' '+bottom+' Z',fill:'url(#curve-fill)'});
    add('path',{d:path,class:'series'});
    const guide = add('line',{y1:top,y2:bottom,class:'guide'});
    const dot = add('circle',{r:4.5,class:'dot'});
    const inspect = index => {
      selected = Math.min(n,Math.max(1,index));
      const row = points[selected-1];
      const px = x(selected);
      guide.setAttribute('x1',px);
      guide.setAttribute('x2',px);
      dot.setAttribute('cx',px);
      dot.setAttribute('cy',y(row[unit]));
      const label = '#' + selected + ' · ' + row[0] + ' ' + row[1] + ' ET · ' + row[unit+3];
      host.setAttribute('aria-valuenow',selected);
      host.setAttribute('aria-valuetext',label);
      readout.textContent = label + ' ↗';
      readout.href = row[4];
    };
    inspect(selected);
    host.onpointermove = host.onpointerdown = event =>
      inspect(Math.round((event.clientX - host.getBoundingClientRect().left - left) * n / (right-left)));
    host.onkeydown = event => {
      const targets = {ArrowLeft:selected-1,ArrowRight:selected+1,ArrowDown:selected-1,
        ArrowUp:selected+1,Home:1,End:n};
      if (Object.hasOwn(targets,event.key)) {
        event.preventDefault();
        inspect(targets[event.key]);
      }
    };
  }
  controls.onclick = event => {
    const button = event.target.closest('button');
    if (!button) return;
    unit = Number(button.dataset.unit);
    for (const item of controls.children) item.setAttribute('aria-pressed',item===button);
    draw();
  };
  const observer = new ResizeObserver(() => host.isConnected ? draw() : observer.disconnect());
  observer.observe(host);
  draw();
})();
