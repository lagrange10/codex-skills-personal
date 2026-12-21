async function inspectPage(options = {}) {
  const minFont = Number(options.minSvgFontPx) || 12;
  const maxNodes = Math.max(1, Number(options.maxTextNodes) || 400);
  const maxOverlaps = Math.max(1, Number(options.maxOverlapCandidates) || 40);
  const hardErrors = [], reviewCandidates = [], externalResources = [], limits = [];
  const describe = element => {
    const id = element.id ? `#${element.id}` : '';
    return `${element.tagName.toLowerCase()}${id}: ${(element.textContent || element.getAttribute('alt') || '').trim().replace(/\s+/g, ' ').slice(0, 90)}`;
  };
  const visible = element => {
    const style = getComputedStyle(element), rect = element.getBoundingClientRect();
    return style.display !== 'none' && style.visibility === 'visible' && Number(style.opacity) !== 0 && rect.width > 0 && rect.height > 0;
  };
  const addResource = (raw, source, base = document.baseURI) => {
    try {
      raw = raw.trim();
      const referenceKind = /^https?:\/\//i.test(raw) ? 'absolute-http' : raw.startsWith('//') ? 'protocol-relative' : 'relative';
      const url = new URL(referenceKind === 'protocol-relative' && !/^https?:/i.test(base) ? `https:${raw}` : raw, base);
      const relation = url.origin === new URL(location.href).origin ? 'same-origin' : 'cross-origin';
      if (/^https?:$/.test(url.protocol) && (referenceKind !== 'relative' || relation === 'cross-origin') &&
          !externalResources.some(item => item.url === url.href && item.source === source && item.raw === raw)) {
        externalResources.push({ raw, url: url.href, source, referenceKind, relation });
      }
    } catch { limits.push(`Unresolved resource URL: ${String(raw).slice(0, 100)}`); }
  };
  const scanCss = (css, source, base = document.baseURI) => {
    const pattern = /url\(\s*(?:"([^"]*)"|'([^']*)'|([^)]*))\s*\)|@import\s+(?:"([^"]*)"|'([^']*)')/gi;
    for (const match of css.matchAll(pattern)) {
      const value = (match[1] ?? match[2] ?? match[3] ?? match[4] ?? match[5] ?? '').trim();
      if (value && !value.startsWith('#')) addResource(value, source, base);
    }
  };
  const pageWidth = document.documentElement.clientWidth;
  const contentWidth = Math.max(document.documentElement.scrollWidth, document.body?.scrollWidth || 0);
  if (contentWidth > pageWidth + 1) hardErrors.push({ type: 'page-horizontal-overflow', pageWidth, contentWidth });
  for (const img of document.images) {
    if (img.complete && img.naturalWidth === 0) {
      hardErrors.push({ type: 'broken-image', element: describe(img), src: img.currentSrc || img.getAttribute('src') });
    } else if (!img.complete) reviewCandidates.push({ type: 'image-pending', element: describe(img) });
  }
  for (const graphic of document.querySelectorAll('img, svg')) {
    if (!visible(graphic) || graphic.getAttribute('aria-hidden') === 'true' || graphic.getAttribute('role') === 'presentation') continue;
    const figure = graphic.closest('figure');
    const caption = figure?.querySelector('figcaption') || graphic.parentElement?.querySelector('.caption');
    if (!caption || !visible(caption) || !caption.textContent.trim()) {
      reviewCandidates.push({ type: 'caption-review', element: describe(graphic), note: 'No nearby visible figcaption/.caption; verify a visible figure name.' });
    }
  }
  for (const text of document.querySelectorAll('svg text')) {
    if (!visible(text)) continue;
    const matrix = text.getScreenCTM();
    const scale = matrix ? Math.min(Math.hypot(matrix.a, matrix.b), Math.hypot(matrix.c, matrix.d)) : 1;
    const size = parseFloat(getComputedStyle(text).fontSize) * scale;
    if (size < minFont) reviewCandidates.push({ type: 'small-svg-text', element: describe(text), screenFontPx: Math.round(size * 10) / 10 });
  }
  for (const link of document.querySelectorAll('a[href], area[href]')) {
    let url;
    try { url = new URL(link.getAttribute('href'), document.baseURI); } catch { continue; }
    const current = new URL(location.href);
    if (url.origin !== current.origin || url.pathname !== current.pathname || url.search !== current.search || !url.hash) continue;
    let target;
    try { target = decodeURIComponent(url.hash.slice(1)); } catch {
      reviewCandidates.push({ type: 'invalid-fragment-encoding', href: link.getAttribute('href') });
      continue;
    }
    if (target.startsWith(':~:text=')) continue;
    target = target.split(':~:text=')[0];
    const exists = document.getElementById(target) || [...document.getElementsByName(target)].some(element => element.tagName === 'A');
    if (!exists && target.toLowerCase() !== 'top') hardErrors.push({ type: 'broken-anchor', href: link.getAttribute('href') });
  }
  const attributes = [
    ['[src]', 'src'], ['video[poster]', 'poster'], ['object[data]', 'data'],
    ['svg image[href], svg use[href]', 'href'],
    ['svg image, svg use', 'xlink:href']
  ];
  const resourceRels = new Set(['stylesheet', 'icon', 'preload', 'modulepreload', 'manifest', 'prefetch', 'apple-touch-icon', 'mask-icon']);
  for (const link of document.querySelectorAll('link[href]')) {
    const rels = (link.getAttribute('rel') || '').toLowerCase().split(/\s+/);
    if (rels.some(rel => resourceRels.has(rel))) addResource(link.getAttribute('href'), `link[rel=${rels.join(' ')}]`);
  }
  for (const [selector, attribute] of attributes) {
    for (const element of document.querySelectorAll(selector)) {
      const value = element.getAttribute(attribute);
      if (value && !value.startsWith('#')) addResource(value, `${element.tagName.toLowerCase()}[${attribute}]`);
    }
  }
  for (const element of document.querySelectorAll('[srcset]')) {
    const input = element.getAttribute('srcset');
    let offset = 0;
    while (offset < input.length) {
      while (/[\t\n\f\r ,]/.test(input[offset] || '') && offset < input.length) offset++;
      const start = offset;
      while (offset < input.length && !/[\t\n\f\r ]/.test(input[offset])) offset++;
      let value = input.slice(start, offset);
      if (value.endsWith(',')) value = value.replace(/,+$/, '');
      else {
        let depth = 0;
        while (offset < input.length) {
          const char = input[offset++];
          if (char === '(') depth++;
          if (char === ')') depth = Math.max(0, depth - 1);
          if (char === ',' && depth === 0) break;
        }
      }
      if (value && !/^data:/i.test(value)) addResource(value, `${element.tagName.toLowerCase()}[srcset]`);
    }
  }
  for (const style of document.querySelectorAll('style')) scanCss(style.textContent, 'style');
  for (const element of document.querySelectorAll('[style]')) scanCss(element.getAttribute('style'), 'inline-style');
  for (const sheet of document.styleSheets) {
    if (!sheet.href) continue;
    try {
      for (const rule of sheet.cssRules) scanCss(rule.cssText, sheet.href, sheet.href);
    } catch { limits.push(`Stylesheet rules inaccessible: ${sheet.href}`); }
  }
  const walker = document.createTreeWalker(document.body || document.documentElement, NodeFilter.SHOW_TEXT);
  const texts = [];
  let node, inspected = 0, overlaps = 0;
  while ((node = walker.nextNode())) {
    const parent = node.parentElement;
    if (!node.textContent.trim() || !parent || parent.closest('script,style,noscript,template') || !visible(parent)) continue;
    if (inspected++ >= maxNodes) { limits.push(`Visible text-node scan capped at ${maxNodes}.`); break; }
    const range = document.createRange();
    range.selectNodeContents(node);
    for (const rect of range.getClientRects()) {
      if (rect.width > 1 && rect.height > 1 && rect.right > 0 && rect.bottom > 0 && rect.left < innerWidth && rect.top < innerHeight) {
        texts.push({ parent, rect, node, text: node.textContent.trim().replace(/\s+/g, ' ').slice(0, 70) });
      }
    }
  }
  outer: for (let a = 0; a < texts.length; a++) {
    for (let b = a + 1; b < texts.length; b++) {
      const first = texts[a], second = texts[b];
      if (first.node === second.node) continue;
      const width = Math.min(first.rect.right, second.rect.right) - Math.max(first.rect.left, second.rect.left);
      const height = Math.min(first.rect.bottom, second.rect.bottom) - Math.max(first.rect.top, second.rect.top);
      if (width > 3 && height > Math.min(first.rect.height, second.rect.height) * 0.45) {
        reviewCandidates.push({ type: 'text-overlap-review', first: first.text, second: second.text, overlapPx: [Math.round(width), Math.round(height)] });
        if (++overlaps >= maxOverlaps) { limits.push(`Overlap candidates capped at ${maxOverlaps}.`); break outer; }
      }
    }
  }
  return {
    viewport: { width: innerWidth, height: innerHeight },
    scope: 'Current HTML document/state; no clicks, business tests, or Unity validation.',
    hardErrors, reviewCandidates, externalResources,
    limits: [...new Set([...limits, 'Text overlaps are viewport-only heuristics; hidden states, frames, Shadow DOM, dynamic resources and all interactions are not covered.'])]
  };
}
