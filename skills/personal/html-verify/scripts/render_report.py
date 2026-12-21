import argparse
import collections
import html
import json
import os
import re
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import quote, unquote, urlsplit

ASSETS = Path(__file__).resolve().parent.parent / 'assets'
STATUSES = ('PASS', 'FAIL', 'WARN', 'DEFERRED')
escape = html.escape


def validate_data(data):
    for key in ('title', 'verifiedAt', 'outcome', 'scope'):
        if not isinstance(data.get(key), str) or not data[key].strip():
            raise ValueError(f'Missing report field: {key}')
    if data.get('mode') not in ('dynamic', 'static', 'mixed'):
        raise ValueError('mode must be dynamic, static or mixed')
    if not isinstance(data.get('checks'), list) or not data['checks']:
        raise ValueError('checks must be a nonempty list')
    figures = data.get('figures', [])
    ids = {'acceptance', 'engineering', 'figures', 'search', 'experiments'}
    for kind, items in (('check', data['checks']), ('figure', figures)):
        for item in items:
            ident = item.get('id', '')
            if not re.fullmatch(r'[A-Za-z][A-Za-z0-9_-]*', ident) or ident in ids:
                raise ValueError(f'Invalid or duplicate id: {ident}')
            ids.add(ident)
            keys = ('title', 'operationSummary', 'proof') + (('conclusion',) if kind == 'check' else ())
            for key in keys:
                if not isinstance(item.get(key), str) or not item[key].strip():
                    raise ValueError(f'{ident}: missing {key}')
            steps = item.get('operationSteps')
            if not isinstance(steps, list) or not steps or any(not isinstance(s, str) or not s.strip() for s in steps):
                raise ValueError(f'{ident}: actual operationSteps must be a nonempty string list')
            if kind == 'check':
                if item.get('status') not in STATUSES:
                    raise ValueError(f'{ident}: invalid status')
                if item['status'] == 'DEFERRED' and not item.get('deferReason'):
                    raise ValueError(f'{ident}: user deferReason required')
                if item['status'] == 'PASS' and item.get('remaining'):
                    raise ValueError(f'{ident}: PASS cannot contain unresolved remaining items')
            else:
                if any(item.get(k) not in (*STATUSES, 'NA') for k in ('operationStatus', 'visualStatus')):
                    raise ValueError(f'{ident}: invalid operation/visual status')
                if item['visualStatus'] == 'PASS' and not item.get('image'):
                    raise ValueError(f'{ident}: visual PASS requires an actual image')
    check_ids = {x['id'] for x in data['checks']}
    figure_ids = {x['id'] for x in figures}
    experiments = data.get('experiments', [])
    if not isinstance(experiments, list):
        raise ValueError('experiments must be a list')
    for item in experiments:
        ident = item.get('id', '')
        if not re.fullmatch(r'[A-Za-z][A-Za-z0-9_-]*', ident) or ident in ids:
            raise ValueError(f'Invalid or duplicate experiment id: {ident}')
        ids.add(ident)
        for key in ('title', 'purpose', 'method', 'criterion', 'result', 'decision'):
            if not isinstance(item.get(key), str) or not item[key].strip():
                raise ValueError(f'{ident}: missing {key}')
        if any(x not in check_ids for x in item.get('checkIds', [])):
            raise ValueError(f'{ident}: unknown check reference')
    for item in data['checks']:
        if any(x not in figure_ids for x in item.get('figureIds', [])):
            raise ValueError(f'{item["id"]}: unknown figure reference')
    for item in figures:
        if any(x not in check_ids for x in item.get('checkIds', [])):
            raise ValueError(f'{item["id"]}: unknown check reference')
    for gap in data.get('gaps', []):
        if gap.get('target') and gap['target'] not in check_ids | figure_ids:
            raise ValueError(f'Unknown gap target: {gap["target"]}')


def href_for(value, source_dir, output_dir):
    text = str(value)
    if text.startswith(('https://', 'http://', 'file:///')):
        return text
    path = Path(text)
    path = path.resolve() if path.is_absolute() else (source_dir / path).resolve()
    try:
        return quote(os.path.relpath(path, output_dir).replace('\\', '/'), safe='/')
    except ValueError:
        return path.as_uri()


def operation_block(item, labels):
    steps = ''.join(f'<li>{escape(s)}</li>' for s in item['operationSteps'])
    return (f'<div class="sequence"><p>{escape(item["operationSummary"])}</p>'
            f'<details class="operation-details"><summary>{escape(labels["expand"])}</summary>'
            f'<ol>{steps}</ol></details>'
            f'<p class="proof">{escape(labels["proofLabel"])}: {escape(item["proof"])}</p></div>')


def render_report(data, labels, source_path, output_path):
    source_dir, output_dir = source_path.parent, output_path.parent
    project_root = Path(data.get('projectRoot', source_dir))
    if not project_root.is_absolute():
        project_root = (source_dir / project_root).resolve()
    counts = collections.Counter(x['status'] for x in data['checks'])
    rows = []
    for item in data['checks']:
        status = item['status']
        badge = f'<span class="badge {status}">{escape(labels["statuses"][status])}</span>'
        if item.get('staticOnly') or data['mode'] == 'static':
            badge += f'<p class="proof">{escape(labels["staticNote"])}</p>'
        code_links = []
        for ref in item.get('codeRefs', []):
            path = Path(ref['path'])
            path = path if path.is_absolute() else project_root / path
            label = ref.get('label') or (path.name + (f':{ref["line"]}' if ref.get('line') else ''))
            url = href_for(path, source_dir, output_dir)
            code_links.append(f'<a href="{escape(url)}">{escape(label)}</a>')
        figures = ' '.join(f'<a href="#{escape(x)}">{escape(x)}</a>' for x in item.get('figureIds', []))
        extra = []
        for key, label_key, checked in (('completed', 'completeLabel', True), ('remaining', 'pendingLabel', False)):
            if item.get(key):
                entries = ''.join(f'<li><input type="checkbox" disabled {"checked" if checked else ""} aria-label="{escape(s)}">{escape(s)}</li>' for s in item[key])
                extra.append(f'<strong>{escape(labels[label_key])}</strong><ul class="checklist">{entries}</ul>')
        if item.get('deferReason'):
            extra.append(f'<p>{escape(labels["deferLabel"])}: {escape(item["deferReason"])}</p>')
        details = f'<details class="subcheck"><summary>{escape(labels["completeLabel"])} / {escape(labels["pendingLabel"])}</summary>{"".join(extra)}</details>' if extra else ''
        rows.append(f'<tr id="{escape(item["id"])}" data-status="{status}"><td>{escape(item["id"])}</td><td>{escape(item["title"])}</td><td>{badge}</td><td class="operation-cell">{operation_block(item,labels)}</td><td class="conclusion-cell"><p>{escape(item["conclusion"])}</p><div class="code">{" · ".join(code_links)}</div><p>{figures}</p>{details}</td></tr>')
    cards = []
    for item in data.get('figures', []):
        ident = item['id']
        display_id = re.sub(r'^FIG', '', ident)
        title = f'{labels["figureLabel"]} {display_id} · {item["title"]}'
        checks = ' · '.join(f'<a data-check="{escape(x)}" href="#{escape(x)}">{escape(x)}</a>' for x in item.get('checkIds', []))
        version = ' · '.join(escape(str(item[k])) for k in ('observedAt', 'version') if item.get(k))
        result = []
        for field, label_key in (('operationStatus', 'operationLabel'), ('visualStatus', 'visualLabel')):
            state = item[field]
            result.append(f'{escape(labels[label_key])} <span class="badge {state}">{escape(labels["statuses"][state])}</span>')
        heading = f'<figcaption class="figure-heading"><h3>{escape(title)}</h3>{operation_block(item,labels)}<div class="results">{" ".join(result)}</div></figcaption>'
        if item.get('image'):
            url = href_for(item['image'], source_dir, output_dir)
            actual = f'<a class="image" href="{escape(url)}"><img loading="lazy" src="{escape(url)}" alt="{escape(title)}"></a><p class="caption">{escape(item.get("caption", ""))} · {escape(labels["clickOriginal"])}</p>'
        else:
            actual = f'<div class="missing">{escape(labels["missingImage"])}</div>'
        actual = f'<figure>{heading}{actual}</figure>'
        reference = item.get('reference')
        if reference:
            ref_title = f'{labels["referenceLabel"]}: {reference["title"]}'
            url = href_for(reference['image'], source_dir, output_dir)
            paired = f'<figure class="reference"><figcaption><h3>{escape(ref_title)}</h3></figcaption><a class="image" href="{escape(url)}"><img loading="lazy" src="{escape(url)}" alt="{escape(ref_title)}"></a><p class="caption">{escape(labels["clickOriginal"])}</p></figure>'
            actual = f'<div class="comparison">{actual}{paired}</div>'
        remaining = ''
        if item.get('remaining'):
            entries = ''.join(f'<li>{escape(x)}</li>' for x in item['remaining'])
            remaining = f'<details><summary>{escape(labels["figureMore"])}</summary><ul>{entries}</ul></details>'
        cards.append(f'<article class="figure-card" id="{escape(ident)}"><div class="meta">{checks} · {version}</div>{actual}{remaining}</article>')
    metrics = ''.join(f'<div class="metric"><strong>{counts[s]}</strong><span class="badge {s}">{escape(labels["statuses"][s])}</span></div>' for s in STATUSES)
    gaps = []
    for gap in data.get('gaps', []):
        title = escape(gap['title'])
        if gap.get('target'):
            attr = f' data-check="{escape(gap["target"])}"' if gap['target'] in {x['id'] for x in data['checks']} else ''
            title = f'<a{attr} href="#{escape(gap["target"])}">{title}</a>'
        gaps.append(f'<li><strong>{title}</strong>: {escape(gap["reason"])}</li>')
    sources = [{'label':labels['dataLabel'], 'path':str(source_path)}, *data.get('sourceLinks', [])]
    source_links = ' · '.join(f'<a href="{escape(href_for(x["path"],source_dir,output_dir))}">{escape(x["label"])}</a>' for x in sources)
    figures_html = f'<h2 id="figures">{escape(labels["figuresTitle"])}</h2>{"".join(cards)}' if cards else ''
    experiment_cards = []
    for item in data.get('experiments', []):
        fields = ''.join(f'<p><strong>{escape(labels[key + "Label"])}：</strong>{escape(item[key])}</p>'
                         for key in ('purpose', 'method', 'criterion', 'result', 'decision'))
        checks = ' · '.join(f'<a data-check="{escape(x)}" href="#{escape(x)}">{escape(x)}</a>'
                            for x in item.get('checkIds', []))
        experiment_cards.append(f'<article class="panel" id="{escape(item["id"])}"><h3>{escape(item["title"])}</h3>{fields}<p>{checks}</p></article>')
    experiments_html = (f'<section id="experiments"><h2>{escape(labels["experimentsTitle"])}</h2>'
                        f'{"".join(experiment_cards)}</section>') if experiment_cards else ''
    values = {'TITLE':escape(data['title']), 'META':escape(data['verifiedAt']+' · '+labels['modes'][data['mode']]), 'OUTCOME':escape(data['outcome']), 'SCOPE':escape(data['scope']), 'COUNT':str(len(data['checks'])), 'METRICS':metrics, 'ROWS':''.join(rows), 'FIGURES':figures_html, 'FIGURE_NAV':f'<a href="#figures">{escape(labels["figuresNav"])}</a>' if cards else '', 'GAPS':f'<section class="panel"><h3>{escape(labels["gapsTitle"])}</h3><ul>{"".join(gaps)}</ul></section>' if gaps else '', 'ENGINEERING':'<ul>'+''.join(f'<li>{escape(x)}</li>' for x in data.get('engineering', []))+'</ul>', 'SOURCES':source_links, 'LANG':escape(labels['lang'])}
    values.update({'L_'+k:escape(v) for k,v in labels.items() if isinstance(v,str)})
    values.update({'S_'+k:escape(v) for k,v in labels['statuses'].items()})
    values.update({'EXPERIMENTS': experiments_html,
                   'EXPERIMENT_NAV': f'<a href="#experiments">{escape(labels["experimentsTitle"])}</a>' if experiment_cards else ''})
    template = (ASSETS/'report.html').read_text(encoding='utf-8')
    return re.sub(r'@@([A-Za-z0-9_]+)@@', lambda m:values[m[1]], template), dict(counts)


class LinkCollector(HTMLParser):
    def __init__(self):
        super().__init__()
        self.ids = set()
        self.links = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if 'id' in attrs:
            self.ids.add(attrs['id'])
        for key in ('href', 'src'):
            if key in attrs:
                self.links.append(attrs[key])


def check_links(page, output_path):
    parser = LinkCollector()
    parser.feed(page)
    broken, external = [], []
    for link in parser.links:
        parts = urlsplit(link)
        if parts.scheme in ('https', 'http'):
            external.append(link)
        elif link.startswith('#'):
            if unquote(link[1:]) not in parser.ids:
                broken.append(link)
        elif parts.scheme == 'file':
            path = unquote(parts.path)
            if os.name == 'nt' and re.match(r'^/[A-Za-z]:/', path):
                path = path[1:]
            if not Path(path).is_file():
                broken.append(link)
        elif parts.scheme:
            broken.append(link)
        elif not (output_path.parent / unquote(parts.path)).is_file():
            broken.append(link)
    return {'linksChecked':len(parser.links), 'broken':sorted(set(broken)), 'externalNotChecked':sorted(set(external))}


def main():
    parser = argparse.ArgumentParser(description='Render an offline evidence-based verification report.')
    parser.add_argument('data', type=Path)
    parser.add_argument('--output', type=Path)
    parser.add_argument('--labels', type=Path, default=ASSETS/'labels.zh.json')
    parser.add_argument('--check-only', action='store_true')
    args = parser.parse_args()
    source = args.data.resolve()
    output = (args.output or source.with_name('index.html')).resolve()
    if source == output:
        raise ValueError('HTML output must not overwrite the input JSON')
    data = json.loads(source.read_text(encoding='utf-8-sig'))
    labels = json.loads(args.labels.read_text(encoding='utf-8-sig'))
    validate_data(data)
    page, counts = render_report(data, labels, source, output)
    result = {'checkCount':len(data['checks']), 'figureCount':len(data.get('figures', [])), 'counts':{s:counts.get(s,0) for s in STATUSES}, 'output':str(output), **check_links(page,output)}
    output.parent.mkdir(parents=True,exist_ok=True)
    diagnostic = output.with_suffix('.check.json')
    diagnostic.write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
    if result['broken']:
        raise ValueError(f'Broken local evidence links; inspect {diagnostic}')
    if not args.check_only:
        output.write_text(page,encoding='utf-8')
    print(json.dumps(result,ensure_ascii=False))


if __name__ == '__main__':
    try:
        main()
    except (ValueError,KeyError,OSError) as error:
        raise SystemExit(f'Report generation failed: {error}')
