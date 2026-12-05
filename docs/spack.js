/* Renders docs/data/spack.json. No dependencies. */
(() => {
  const $ = (id) => document.getElementById(id);
  const el = (tag, cls, text) => { const e = document.createElement(tag); if (cls) e.className = cls; if (text !== undefined && text !== null) e.textContent = text; return e; };
  const int = (v) => Number(v).toLocaleString('en');
  const share = (v) => `${v < 10 ? v.toFixed(1) : Math.round(v)}%`;
  const SIZES = ['0', '1', '2-5', '6-20', '21-100', 'more than 100'];
  const NOISE = new Set(['c', 'cxx', 'fortran', 'compilers', 'blas', 'gcc_all']);

  // Horizontal bars from rows of {name, repos, pct_of_repos}.
  const bars = (id, rows, top) => {
    const box = $(id);
    rows = (rows || []).slice(0, top || rows.length);
    const max = Math.max(1, ...rows.map((r) => r.pct_of_repos));
    for (const r of rows) {
      const l = el('span', 'l', r.name); l.title = r.name;
      const t = el('span', 't'); const i = el('i'); i.style.width = `${100 * r.pct_of_repos / max}%`; t.append(i);
      box.append(l, t, el('span', 'v', `${share(r.pct_of_repos)} · ${int(r.repos)}`));
    }
    if (!rows.length) box.append(el('span', 'muted', 'Nothing to show.'));
  };
  const bySize = (rows) => SIZES.map((s) => rows.find((r) => r.name === s)).filter(Boolean);
  const named = (rows) => { const none = rows.find((r) => r.name === '(none named)'); return none ? 100 - none.pct_of_repos : null; };

  fetch('data/spack.json').then((r) => r.json()).then((D) => {
    const Y = D.spack_yaml, L = D.spack_lock;
    $('generated').textContent = D.generated || '';
    const tile = (k, v, s) => { const t = el('div', 'tile'); t.append(el('div', 'k', k), el('div', 'v', v), el('div', 's', s)); return t; };
    $('tiles').append(
      tile('Repositories searched', int(D.search.repos_found), `${int(D.scans.ok || 0)} could be cloned`),
      tile('spack.yaml files', int(Y.files), `in ${int(Y.repos)} repositories`),
      tile('spack.lock files', int(L.files), `in ${int(L.repos)} repositories`),
      tile('Name a compiler', share(named(Y.compiler)), 'of repositories'),
      tile('Name a target', share(named(Y.target)), 'of repositories'),
      tile('Switch on a GPU variant', share((Y['gpu variant'].find((r) => r.name === '(any)') || {}).pct_of_repos || 0), 'of repositories'));
    bars('y-package', Y.package, 25);
    bars('y-size', bySize(Y.size));
    bars('y-compiler', Y.compiler.filter((r) => !NOISE.has(r.name)), 12);
    bars('y-mpi', Y.mpi, 10);
    bars('y-target', Y.target, 12);
    bars('y-gpu', Y['gpu variant'].filter((r) => r.name !== '(any)'));
    bars('y-section', Y.section);
    bars('y-feature', Y.feature);
    bars('y-external', Y.external, 10);
    bars('l-root', L['root package'], 20);
    bars('l-size', bySize(L.size));
    bars('l-os', L.os, 10);
    bars('l-target', L.target, 12);
    bars('l-mpi', L.mpi, 10);
  }).catch(() => {
    $('tiles').replaceChildren(el('p', 'muted', 'The data file could not be loaded. If you opened this page from disk, serve the folder instead: python3 -m http.server -d docs'));
  });
})();
