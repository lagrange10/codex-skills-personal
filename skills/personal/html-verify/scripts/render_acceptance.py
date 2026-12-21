import argparse
import collections
import html
import json
import re
import subprocess
from html.parser import HTMLParser
from pathlib import Path


ROOT = Path(__file__).resolve().parent.parent
escape = html.escape


class PageData(HTMLParser):
    def __init__(self, source):
        super().__init__(convert_charrefs=True)
        self.payload = []
        self.reading_payload = False
        self.rows = []
        self.in_body = False
        self.table_depth = 0
        self.ac_table_depth = None
        self.ac_table_count = 0
        self.kit_count = 0
        self.html_attributes = {}
        self.feed(source)

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == 'html':
            self.html_attributes = attrs
        if tag == 'link' and 'data-ve-kit' in attrs:
            self.kit_count += 1
        if tag == 'script' and attrs.get('id') == 'ct-acceptance-data':
            if attrs.get('type') != 'application/json' or self.payload:
                raise ValueError('Expected one application/json ct-acceptance-data block')
            self.reading_payload = True
        if tag == 'table':
            self.table_depth += 1
            if attrs.get('id') == 'ac-table':
                self.ac_table_depth = self.table_depth
                self.ac_table_count += 1
        if tag == 'tbody' and self.table_depth == self.ac_table_depth:
            self.in_body = True
        if tag == 'tr' and self.in_body and self.table_depth == self.ac_table_depth:
            self.rows.append((attrs.get('id'), attrs.get('data-status')))

    def handle_endtag(self, tag):
        if tag == 'script':
            self.reading_payload = False
        if tag == 'tbody' and self.table_depth == self.ac_table_depth:
            self.in_body = False
        if tag == 'table':
            if self.table_depth == self.ac_table_depth:
                self.ac_table_depth = None
            self.table_depth -= 1

    def handle_data(self, data):
        if self.reading_payload:
            self.payload.append(data)


def required_text(value, field):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f'Missing text: {field}')
    return value


def validate(profile, data, page):
    if profile.get('version') != 1 or profile.get('scope') != 'acceptance':
        raise ValueError('Unsupported acceptance profile')
    if sorted(profile['overviewOrder']) != sorted(['verdict', 'pending', 'statusMap', 'totals']):
        raise ValueError('overviewOrder must contain each overview component once')
    statuses = {item['id']: item for item in profile['statuses']}
    if len(profile['statuses']) != 4 or set(statuses) != {'PASS', 'WARN', 'FAIL', 'DEFERRED'}:
        raise ValueError('Expected four unique acceptance statuses')
    if not set(profile['pendingStatuses']) <= {'WARN', 'FAIL'}:
        raise ValueError('Only WARN and FAIL may be pending')
    attrs = page.html_attributes
    if page.ac_table_count != 1 or page.kit_count != 1:
        raise ValueError('Expected one ac-table and one upstream data-ve-kit link')
    if attrs.get('data-register') != profile['register'] or profile['pageClass'] not in attrs.get('class', '').split():
        raise ValueError('Source html must use the acceptance register and pageClass')
    for field in ('title', 'verified'):
        required_text(data.get(field), field)
    for field in ('task', 'boundary'):
        if field in data:
            required_text(data[field], field)
    environment = data.get('environment')
    if not isinstance(environment, list) or not environment:
        raise ValueError('environment must contain actual environment labels')
    for value in environment:
        required_text(value, 'environment label')
    checks = data.get('checks')
    if not isinstance(checks, list) or not checks:
        raise ValueError('checks must be a nonempty list of complete ACs')
    ids = set()
    for check in checks:
        ident = check.get('id', '')
        if not re.fullmatch(r'AC[1-9][0-9]*', ident) or ident in ids:
            raise ValueError(f'Invalid or duplicate AC id: {ident}')
        ids.add(ident)
        required_text(check.get('title'), f'{ident}.title')
        status = check.get('status')
        if status not in statuses:
            raise ValueError(f'{ident}: unknown status {status}')
        if status in {'WARN', 'FAIL', 'DEFERRED'}:
            required_text(check.get('remaining'), f'{ident}.remaining')
        elif check.get('remaining'):
            raise ValueError(f'{ident}: PASS cannot have remaining work')
    if page.rows != [(item['id'], item['status']) for item in checks]:
        raise ValueError('AC table ids, order or statuses differ from acceptance data')
    for key in ('maxWidthPx', 'pendingColumns', 'narrowMaxWidthPx', 'narrowPendingColumns', 'maxMapColumns', 'cellSizePx', 'cellGapPx'):
        if type(profile['layout'][key]) is not int or profile['layout'][key] <= 0:
            raise ValueError(f'layout.{key} must be a positive integer')
    return statuses


def render_overview(profile, data, statuses):
    counts = collections.Counter(check['status'] for check in data['checks'])
    counts = {key: counts[key] for key in statuses} | {'total': len(data['checks'])}
    labels = profile['text']
    task = f'<p class="eyebrow">{escape(data["task"])}</p>' if data.get('task') else ''
    verdict = (f'<header>{task}<h1>{escape(data["title"])}</h1>'
               f'<p class="ct-outcome">{escape(data["verified"])} '
               f'{escape(labels["counts"].format(**counts))}</p>'
               f'<p class="ct-overview-meta">{escape(" · ".join(data["environment"]))}</p></header>')

    def work_list(selected):
        return '<ul class="next-checks">' + ''.join(
            f'<li><a data-ac-jump href="#{check["id"]}">{check["id"]}</a> '
            f'{escape(check["title"])}：{escape(check["remaining"])}</li>' for check in selected) + '</ul>'

    pending = [check for check in data['checks'] if check['status'] in profile['pendingStatuses']]
    deferred = [check for check in data['checks'] if check['status'] == 'DEFERRED']
    remaining = (f'<div class="remaining"><p><strong>{escape(labels["pendingHeading"])}</strong></p>'
                 + (work_list(pending) if pending else f'<p>{escape(labels["emptyPending"])}</p>'))
    if deferred:
        remaining += f'<p><strong>{escape(labels["deferredHeading"])}</strong></p>' + work_list(deferred)
    if data.get('boundary'):
        remaining += f'<p>{escape(data["boundary"])}</p>'
    remaining += '</div>'

    cells = ''.join(
        f'<li class="ct-ac-cell" data-status="{check["status"]}" '
        f'aria-label="{check["id"]} {escape(statuses[check["status"]]["label"])}" '
        f'title="{check["id"]} {escape(statuses[check["status"]]["label"])}">{check["id"][2:]}</li>'
        for check in data['checks'])
    status_map = (f'<figure><div class="status-scroll"><ol class="status-map" aria-label="{escape(labels["mapLabel"])}">'
                  f'{cells}</ol></div><figcaption>{escape(labels["mapCaption"])}</figcaption></figure>')
    totals = '<div class="kpis">' + ''.join(
        f'<div class="kpi"><span class="ve-label">{escape(item["label"])}</span>'
        f'<span class="val">{counts[item["id"]]}</span>'
        f'<span class="ct-status" data-status="{item["id"]}">{item["id"]}</span></div>'
        for item in profile['statuses'] if profile['showZeroCounts'] or counts[item['id']]) + '</div>'
    parts = {'verdict': verdict, 'pending': remaining, 'statusMap': status_map, 'totals': totals}
    return '\n'.join(parts[key] for key in profile['overviewOrder'])


def render_style(profile, count):
    layout = profile['layout']
    columns = min(count, layout['maxMapColumns'])
    size, gap = layout['cellSizePx'], layout['cellGapPx']
    scope = '.' + profile['pageClass']
    css = [
        f':root{scope} {{ --bg:{layout["background"]}; }}',
        f'{scope} main {{ max-width:{layout["maxWidthPx"]}px; text-align:{layout["textAlign"]}; }}',
        f'{scope} #ct-acceptance-overview h1 {{ font-size:{layout["titleFontSize"]}; }}',
        f'{scope} #ct-acceptance-overview .ct-outcome {{ font-size:{layout["outcomeFontSize"]}; }}',
        f'{scope} .ct-overview-meta {{ font-size:{layout["metadataFontSize"]}; color:{layout["metadataColor"]}; }}',
        f'{scope} #ct-acceptance-overview .next-checks {{ columns:{layout["pendingColumns"]}; }}',
        f'{scope} #ct-acceptance-overview .status-map {{ display:grid; grid-template-columns:repeat({columns},{size}px); gap:{gap}px; width:{columns * (size + gap) - gap}px; height:auto; padding:0; margin:0; list-style:none; }}',
        f'{scope} .ct-ac-cell {{ display:grid; place-items:center; width:{size}px; height:{size}px; border-radius:var(--r-1); font:600 var(--t-small)/1 var(--font-mono); }}',
        f'{scope} #ct-acceptance-overview .kpis {{ margin-block:var(--s-5); }}',
        f'{scope} #ct-acceptance-overview .kpi .val {{ font-size:{layout["titleFontSize"]}; }}',
        f'@media(max-width:{layout["narrowMaxWidthPx"]}px) {{ {scope} #ct-acceptance-overview .next-checks {{ columns:{layout["narrowPendingColumns"]}; }} }}'
    ]
    for status in profile['statuses']:
        selector = f'{scope} [data-status="{status["id"]}"]'
        css.append(f'{selector}.ct-ac-cell {{ color:{status["cellColor"]}; background:{status["cellBackground"]}; }}')
        css.append(f'{selector}.ct-status {{ color:{status["color"]}; background:{status["background"]}; }}')
    return '\n'.join(css)


def prepare(source, profile):
    page = PageData(source)
    data = json.loads(''.join(page.payload))
    statuses = validate(profile, data, page)
    overview = render_overview(profile, data, statuses)
    pattern = r'<section\b(?=[^>]*\bid="ct-acceptance-overview")[^>]*>.*?</section>'
    if len(re.findall(pattern, source, re.S)) != 1:
        raise ValueError('Expected one section id="ct-acceptance-overview" slot without nested sections')
    source = re.sub(pattern, lambda _: f'<section id="ct-acceptance-overview">\n{overview}\n</section>', source, flags=re.S)
    personal = (ROOT / 'assets' / 'personal-style.css').read_text(encoding='utf-8')
    style = f'<style id="ct-acceptance-profile">\n{personal}\n{render_style(profile, len(data["checks"]))}\n</style>'
    style_pattern = r'<style\b(?=[^>]*\bid="ct-acceptance-profile")[^>]*>.*?</style>(?:\r?\n)?'
    if len(re.findall(style_pattern, source, re.S)) > 1:
        raise ValueError('Duplicate acceptance profile style blocks')
    source = re.sub(style_pattern, '', source, flags=re.S)
    if source.count('</head>') == 1:
        source = source.replace('</head>', style + '\n</head>')
    else:
        raise ValueError('Expected one closing head tag')
    return source


def main():
    parser = argparse.ArgumentParser(description='Prepare the configured acceptance overview, then run the upstream kit renderer.')
    parser.add_argument('source', type=Path)
    parser.add_argument('--prepare-only', action='store_true', help='Prepare source without rendering or checking browser layout.')
    parser.add_argument('--open', action='store_true', help='Open the upstream rendered page.')
    args = parser.parse_args()
    if not args.source.name.endswith('.src.html'):
        parser.error('Source must end with .src.html')
    try:
        profile = json.loads((ROOT / 'assets' / 'acceptance-profile.json').read_text(encoding='utf-8'))
        original = args.source.read_bytes()
        updated = prepare(original.decode('utf-8'), profile)
        with args.source.open('w', encoding='utf-8', newline='') as stream:
            stream.write(updated)
    except (ValueError, KeyError, TypeError, OSError) as error:
        parser.exit(1, f'Acceptance preparation failed: {error}\n')
    print(f'Acceptance data and table match; prepared {args.source}')
    if not args.prepare_only:
        command = ['node', str(ROOT / 'kit' / 'render.mjs'), str(args.source)]
        if args.open:
            command.append('--open')
        raise SystemExit(subprocess.run(command, check=False).returncode)


if __name__ == '__main__':
    main()
