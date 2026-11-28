/* Драйвер прогона урока в превью (вставить в консоль страницы или через javascript_tool).
   Проходит открытый урок по разметке: отвечает верно по данным #lessons/#game, собирает замечания к вариантам
   (два верных, дубли, верный среди неверных) и лог шагов. Запуск: __drive({ lesson: 1 }) — индекс урока с 0;
   итог — window.__drv ({ done, steps, log, issues, stats }). Состояние урока (LS) скрыто в замыкании — только DOM. */
(() => {
  const $ = s => document.querySelector(s), $$ = s => [...document.querySelectorAll(s)];
  const sleep = ms => new Promise(r => setTimeout(r, ms));
  const N = s => String(s).toLowerCase().replace(/[¿?¡!.,…]/g, '').replace(/\s+/g, ' ').trim();
  const US = (() => { try { return JSON.parse(localStorage.getItem('castellano-porteno-v1')).trip === 'us' && !!$('#lessons-us'); } catch { return false; } })();
  const L = JSON.parse($(US ? '#lessons-us' : '#lessons').textContent), G = (() => { const ar = JSON.parse($('#game').textContent); if (!US) return ar; const us = JSON.parse($('#game-us').textContent); return Object.assign({}, ar, us, { items: ar.items.map(x => Object.assign({}, x, (us.itemWords || {})[x.id] || {})) }); })(); /* поездка США — свои блоки */
  const words = [...L.flatMap(l => l.words), ...G.sights.flatMap(s => s.words || []), ...(G.miradores || []).flatMap(m => m.words || []), ...G.food, ...G.items.filter(x => x.es && x.ru)];
  const byEs = {}, byRu = {};
  words.forEach(w => { (byEs[w.es] = byEs[w.es] || new Set()).add(w.ru); (byRu[w.ru] = byRu[w.ru] || new Set()).add(w.es); });
  const trOf = {}; words.forEach(w => { if (w.tr) (trOf[w.es] = trOf[w.es] || new Set()).add(w.tr); });
  const D = window.__drv = { done: false, steps: 0, log: [], issues: [], stats: {} };
  const stat = k => { D.stats[k] = (D.stats[k] || 0) + 1; };
  function exerciseText(node) {
    const copy = node.cloneNode(true);
    copy.querySelectorAll('.trx,.ls-reading,.o-ru,kbd').forEach(el => el.remove());
    return copy.textContent.trim();
  }
  const optTexts = () => $$('#lsb .opt').map(exerciseText);
  function optionKeys(opts, kind, question) {
    // В вопросе про ударение регистр обозначает ударный слог: HA-blan и ha-BLAN.
    if (kind !== 'quiz' || !/где ударение/i.test(question)) return opts.map(N);
    const marks = opts.map(t => {
      const syllables = t.trim().split('-');
      if (syllables.length < 2 || !syllables.every(s => /^[a-záéíóúüñ]+$|^[A-ZÁÉÍÓÚÜÑ]+$/.test(s))) return -1;
      const capitals = syllables.filter(s => s === s.toUpperCase());
      return capitals.length === 1 ? syllables.indexOf(capitals[0]) : -1;
    });
    return marks.every(i => i >= 0) ? opts.map((t, i) => N(t) + '#' + marks[i]) : opts.map(N);
  }
  const clickOpt = (pred, kind, ctx) => {
    const opts = optTexts(), hits = opts.map((t, i) => pred(t) ? i : -1).filter(i => i >= 0);
    if (new Set(optionKeys(opts, kind, ctx)).size !== opts.length) D.issues.push(`${kind}: дубли вариантов — ${opts.join(' / ')} (${ctx})`);
    if (hits.length !== 1) D.issues.push(`${kind}: верных вариантов ${hits.length} — ${opts.join(' / ')} (${ctx})`);
    const i = hits.length ? hits[0] : 0; $$('#lsb .opt')[i].click(); D.log.push(`${kind}: ${ctx} → ${opts[i]}`); stat(kind);
  };
  const act = a => { const b = $(`#lesson [data-act="${a}"]`); if (b && !b.disabled) { b.click(); D.log.push('act ' + a); return true; } return false; };
  async function step(li) {
    const l = L[li], label = $('#lsb .ex-label')?.textContent.trim() || '';
    if ($('#cont')) { $('#cont').click(); return 'cont'; }
    if (D.stopAt && label === D.stopAt && ($$('#lsb .opt:not([disabled])').length || $('#cafe-order:not([disabled])'))) return null;
    const order = $('#cafe-order:not([disabled])');
    if (order) {
      const z = l.quiz.find(q => q.kind === 'cafeOrder');
      order.value = z.o[z.a]; order.dispatchEvent(new Event('input', { bubbles: true }));
      order.form.requestSubmit(); stat('cafeOrder'); D.log.push('cafeOrder: ' + order.value); return 'cafeOrder';
    }
    if (act('learned')) return 'learned';
    if ($$('#lsb .opt:not([disabled])').length) {
      if (label === 'Как это читается?') {
        const es = $('#lsb .q-es').childNodes[0].textContent.trim(), tr = trOf[es] || new Set();
        const opts = optTexts().map(t => t.replace(/^\[|\]$/g, ''));
        if (opts.length < 3) D.issues.push(`pron: вариантов ${opts.length} — ${es}`);
        return clickOpt(t => tr.has(t.replace(/^\[|\]$/g, '')), 'pron', es), 'pron';
      }
      if (label === 'Что это значит?') { const es = $('#lsb .q-es').childNodes[0].textContent.trim(), ok = byEs[es] || new Set(); return clickOpt(t => ok.has(t), 'es2ru', es), 'es2ru'; }
      if (label === 'Как сказать по-аргентински?' || label === 'Как сказать по-американски?') { const ru = $('#lsb .q-ru').textContent.trim(), ok = byRu[ru] || new Set(); return clickOpt(t => ok.has(t), 'ru2es', ru), 'ru2es'; }
      if (label === 'Что прозвучало?') { const es = $('#lsb .say-big').dataset.say; return clickOpt(t => t === es, 'listen', es), 'listen'; }
      if (label === 'Вопрос') { const q = exerciseText($('#lsb .q-ru')), z = L.flatMap(x => x.quiz || []).find(z => z.q === q); if (!z) D.issues.push('quiz: не найден — ' + q); return clickOpt(t => z && t === z.o[z.a], 'quiz', q), 'quiz'; }
      const cur = $('#lsb .bub.cur .b-es');
      if (cur) { const es = cur.textContent.trim(), ln = L.flatMap(x => x.dialog?.lines || []).find(d => d.es === es); if (!ln) D.issues.push('dialog: реплика не найдена — ' + es); return clickOpt(t => ln && t === ln.reply.o[ln.reply.a], 'dialog', es), 'dialog'; }
      D.issues.push(`неизвестный вопрос с вариантами: «${label}» — ${optTexts().join(' / ')}`); $$('#lsb .opt')[0].click(); return 'opt?';
    }
    if ($('#typein') && !$('#typein').disabled) {
      const ru = $('#lsb .q-ru').textContent.trim(), es = [...(byRu[ru] || [])][0];
      if (!es) D.issues.push('type: нет слова для ' + ru);
      $('#typein').value = es || 'x'; $('#typein').dispatchEvent(new Event('input', { bubbles: true })); act('check-type'); D.log.push(`type: ${ru} → ${es}`); stat('type'); return 'type';
    }
    if ($('#bbank')) {
      const ru = $('#lsb .q-ru').textContent.trim(), p = l.phrases.find(p => p.ru === ru);
      if (!p) { D.issues.push('build: фраза не найдена — ' + ru); return 'build?'; }
      for (const w of N(p.es).split(' ')) { const t = $$('#bbank .tile:not(.ghost)').find(t => N(t.childNodes[0].textContent) === w); if (!t) { D.issues.push(`build: нет плитки «${w}» — ${p.es}`); break; } t.click(); await sleep(30); }
      act('check-build'); D.log.push('build: ' + p.es); stat('build'); return 'build';
    }
    if ($('#lsb .match')) {
      for (const a of $$('#lsb .m[data-side="es"]:not(.matched)')) { const b = $(`#lsb .m[data-side="ru"][data-m="${CSS.escape(a.dataset.m)}"]`); a.click(); await sleep(30); b.click(); await sleep(30); }
      D.log.push('match'); stat('match'); return 'match';
    }
    for (const a of ['ev-skip', 'ev-next', 'kiosk-next', 'ex-start', 'intro-next', 'part-next']) if (act(a)) return a;
    return null;
  }
  window.__drive = async ({ lesson = 1, max = 400, stopAt = null } = {}) => {
    D.stopAt = stopAt; D.done = false; D.steps = 0;
    for (; D.steps < max; D.steps++) {
      if ($('#lesson').hidden) { D.log.push('урок закрыт'); break; }
      const r = await step(lesson);
      if (!r) { D.log.push('стоп: нечего нажать · ' + ($('#lsf')?.textContent.trim().slice(0, 80) || '')); break; }
      await sleep(r === 'cont' || r === 'learned' ? 120 : 180);
    }
    D.done = true; return D;
  };
})();
