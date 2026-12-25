"""Lossless table intake and case discovery. No network, no third-party dependencies."""
import csv
import hashlib
import io
import json
import math
import os
import posixpath
import re
from collections import Counter
from pathlib import Path
from xml.etree import ElementTree as ET
from zipfile import ZipFile


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def put(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name('.' + path.name + '.tmp')
    if not isinstance(data, str):
        data = json.dumps(data, ensure_ascii=False, allow_nan=False, indent=2) + '\n'
    temp.write_bytes(data.encode('utf-8'))
    os.replace(temp, path)


def save_csv(path, rows, fields):
    stream = io.StringIO(newline='')
    writer = csv.DictWriter(stream, fieldnames=fields, lineterminator='\r\n')
    writer.writeheader()
    writer.writerows(rows)
    put(path, stream.getvalue())


def decode(path, encoding=None):
    b = path.read_bytes()
    if encoding:
        names = [encoding]
    elif b.startswith((b'\xff\xfe\x00\x00', b'\x00\x00\xfe\xff')):
        names = ['utf-32']
    elif b.startswith((b'\xff\xfe', b'\xfe\xff')):
        names = ['utf-16']
    elif b.startswith(b'\xef\xbb\xbf'):
        names = ['utf-8-sig']
    else:
        names = ['utf-8-sig', 'gb18030']
    for name in names:
        try:
            text = b.decode(name,errors='strict')
        except UnicodeDecodeError:
            continue
        # Inspect Unicode, not bytes. Ordinary UTF-16 headers contain zero bytes.
        if re.search(r'[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f\ufffd\ud800-\udfff]',text):
            raise ValueError('Unsafe decoded character, verify encoding and source bytes')
        return text, name
    raise ValueError('Specify source encoding, refusing lossy decoding')


def xlsx_rows(path, sheet=None):
    """Read raw scalar cells of a rectangular sheet. Never evaluate formulas."""
    with ZipFile(path) as z:
        if sum(i.file_size for i in z.infolist()) > 128 * 1024 * 1024:
            raise ValueError('Expanded workbook too large')
        def xml(name):
            return ET.fromstring(z.read(name))
        def rich(node):
            return ''.join(t.text or '' for t in node.iterfind('.//{*}t'))
        shared = []
        if 'xl/sharedStrings.xml' in z.namelist():
            shared = [rich(i) for i in xml('xl/sharedStrings.xml')]
        rel = {x.get('Id'): x.get('Target') for x in xml('xl/_rels/workbook.xml.rels')}
        sheets = {}
        for s in xml('xl/workbook.xml').findall('.//{*}sheet'):
            rid = next(v for k, v in s.attrib.items() if k.endswith('}id'))
            sheets[s.get('name')] = posixpath.normpath(posixpath.join('xl', rel[rid])).lstrip('/')
        if sheet is None and len(sheets) != 1:
            raise ValueError('Select sheet explicitly: ' + repr(list(sheets)))
        sheet = sheet or next(iter(sheets))
        records = []
        root = xml(sheets[sheet])
        for row in root.findall('.//{*}sheetData/{*}row'):
            cells = []
            for cell in row.findall('{*}c'):
                col = 0
                for char in re.match('[A-Z]+', cell.get('r')).group():
                    col = col * 26 + ord(char) - 64
                if not len(cells) < col <= 16384:
                    raise ValueError('Invalid workbook cell order')
                cells += [''] * (col - len(cells))
                if cell.find('{*}f') is not None:
                    raise ValueError('Formula found at ' + cell.get('r') + ', verify cached value manually')
                t = cell.get('t')
                value = cell.findtext('{*}v') or ''
                if t == 's':
                    value = shared[int(value)]
                elif t == 'inlineStr':
                    value = rich(cell)
                cells[-1] = value
            records.append((int(row.get('r')), cells))
        return records, 'xlsx:' + sheet


def unique_object(items):
    obj = dict(items)
    if len(items) != len(obj):
        raise ValueError('Duplicate JSON property')
    return obj


def invalid_constant(token):
    raise ValueError('Invalid JSON number: ' + token)


def finite_float(text):
    n = float(text)
    if not math.isfinite(n):
        invalid_constant(text)
    return n


def load_json(s, strings=False):
    opts = dict(parse_int=str, parse_float=str) if strings else dict(parse_float=finite_float)
    return json.loads(s, object_pairs_hook=unique_object, parse_constant=invalid_constant, **opts)


def read_table(path, spec):
    fmt = spec.get('format', path.suffix.lower().lstrip('.'))
    skip = spec.get('skip', 0)
    if fmt == 'xlsx':
        items, encoding = xlsx_rows(path, spec.get('sheet'))
        items = items[skip:]
    else:
        txt, encoding = decode(path, spec.get('encoding'))
        if fmt in ('json', 'jsonl', 'ndjson'):
            if fmt == 'json':
                obj = load_json(txt, True)
                for key in spec.get('pointer', []):
                    obj = obj[key]
                if not isinstance(obj, list):
                    raise ValueError('Set pointer to the array of objects')
                items = list(enumerate(obj, 1))
            else:
                items = [(i, load_json(line, True)) for i, line in enumerate(txt.splitlines(), 1) if line.strip()]
            if not all(isinstance(x, dict) for _, x in items):
                raise ValueError('Need array of objects')
            headers = list(dict.fromkeys(k for _, x in items for k in x))
            return headers, items[skip:], encoding
        sep = spec.get('delimiter', '\t' if fmt == 'tsv' else ',')
        reader = csv.reader(io.StringIO(txt, newline=''), delimiter=sep, strict=True)
        items = [(i, row) for i, row in enumerate(reader, 1) if i > skip]
    if not items:
        raise ValueError('No header')
    header = items[0][1]
    if not header or any(not k.strip() for k in header) or len(set(header)) != len(header):
        raise ValueError('Blank or duplicate header; disambiguate by column before processing')
    rows = []
    for i, cells in items[1:]:
        if not cells:
            continue
        if fmt == 'xlsx' and len(cells) < len(header):
            cells += [''] * (len(header) - len(cells))
        if len(cells) != len(header):
            raise ValueError(f'Ragged record {i}: expected {len(header)}, got {len(cells)}')
        rows.append((i, dict(zip(header, cells))))
    return header, rows, encoding


def inspect(root, dest):
    inventory = []
    for path in sorted(root.rglob('*')):
        if not path.is_file() or path.is_symlink():
            continue
        item = dict(path=path.relative_to(root).as_posix(), bytes=path.stat().st_size, sha256=sha(path))
        inventory.append(item)
        try:
            ext = path.suffix.lower()
            if ext in ('.csv', '.tsv', '.xlsx', '.jsonl', '.ndjson', '.json'):
                if ext == '.json':
                    value = load_json(decode(path)[0])
                    if isinstance(value, dict):
                        item['keys'] = list(value)
                        item['arrays'] = {k: len(v) for k, v in value.items() if isinstance(v, list)}
                        continue
                headers, rows, enc = read_table(path, {})
                item.update(encoding=enc, count=len(rows), headers=headers, preview=rows[:3])
                item['examples'] = {k: Counter(str(r.get(k)) for _, r in rows).most_common(6) for k in headers}
        except Exception as err:
            item['attention'] = str(err)
    put(dest, inventory)
    print(json.dumps([(o['path'], o.get('count'), o.get('attention')) for o in inventory], ensure_ascii=False))


def contract(root, path, seed=False):
    case = load_json(decode(root / 'case.json')[0])
    cid = case['case_id']
    schema = case['output_contract']
    if seed:
        if path.exists():
            print('Kept existing result. Check case_id before reuse.')
            return
        put(path, {'case_id': cid, 'status': 'incomplete', 'uncertainties': ['Processing in progress']})
        print('Emergency checkpoint only. Replace with actual contract-compliant output.')
        return
    result = load_json(decode(path)[0])
    errors = []
    if not isinstance(result, dict):
        raise ValueError('Expected JSON object with case_id')
    if type(result.get('case_id')) != type(cid) or result.get('case_id') != cid:
        errors.append('case_id mismatch')
    if result.get('status') == 'incomplete':
        errors.append('Still a checkpoint')
    def walk(obj, spec, where):
        if not isinstance(spec, dict):
            return
        if 'const' in spec and (obj!=spec['const'] or isinstance(obj,bool)!=isinstance(spec['const'],bool)):
            errors.append(where + ' const')
        if isinstance(obj, dict):
            if spec.get('additionalProperties') is False and isinstance(spec.get('properties'),dict) and not any(
                    k in spec for k in ('patternProperties','allOf','oneOf','anyOf','$ref')):
                for unexpected in sorted(set(obj)-set(spec['properties'])):
                    errors.append(where + '.' + unexpected + ' unexpected')
            for key in ['required', 'required_fields', 'required_keys', 'required_top_level_keys']:
                req = spec.get(key, [])
                if isinstance(req, list):
                    for field in req:
                        if isinstance(field, str) and field not in obj:
                            errors.append(where + '.' + field + ' missing')
            for k, sub in spec.get('properties', {}).items() if isinstance(spec.get('properties'), dict) else []:
                if k in obj:
                    walk(obj[k], sub, where + '.' + k)
        if isinstance(obj, list) and 'items' in spec:
            for i, value in enumerate(obj):
                walk(value, spec['items'], f'{where}[{i}]')
        if isinstance(spec.get('enum'), list):
            if not any(obj == v and isinstance(obj,bool) == isinstance(v,bool) for v in spec['enum']):
                errors.append(where + ' enum')
        types = {'object': dict, 'array': list, 'string': str, 'number': (int, float),
                 'integer': int, 'boolean': bool, 'null': type(None)}
        t = spec.get('type')
        allowed = t if isinstance(t,list) else [t]
        if allowed and all(isinstance(k,str) and k in types for k in allowed):
            if not any(isinstance(obj,types[k]) and
                       (k not in ('number','integer') or type(obj) is not bool) for k in allowed):
                errors.append(where + ' type ' + repr(t))
        if type(obj) in (int, float):
            for name in ('minimum','maximum'):
                bound=spec.get(name)
                if type(bound) in (int,float) and (obj < bound if name=='minimum' else obj > bound):
                    errors.append(where + ' ' + name)
        if isinstance(obj,(list,str)):
            suffix='Items' if isinstance(obj,list) else 'Length'
            for prefix in ('min','max'):
                bound=spec.get(prefix+suffix)
                if type(bound) is int and (len(obj)<bound if prefix=='min' else len(obj)>bound):
                    errors.append(where + ' ' + prefix+suffix)
    if isinstance(schema, list) and all(isinstance(k, str) for k in schema):
        walk(result, {'required': schema}, '$')
    else:
        walk(result, schema, '$')
    print('Review ALL contract text, nested wrappers, files, counts and field semantics manually:')
    print(json.dumps(schema, ensure_ascii=False))
    if errors:
        raise ValueError(errors)
    print('Basic checks only passed. This does not prove contract compliance.')
