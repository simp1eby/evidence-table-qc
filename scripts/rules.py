"""Declarative scientific cell normalization. Keep operators, reasons and row identity."""
import json
import hashlib
import re
import unicodedata
from datetime import datetime, timezone
from decimal import Decimal as D, InvalidOperation, getcontext, Inexact
from collections import defaultdict

getcontext().prec = 64
getcontext().traps[Inexact] = True


def compact(x):
    return json.dumps(x, ensure_ascii=False, separators=(',', ':'), allow_nan=False)


def clean(s):
    if s is None:
        return ''
    if isinstance(s, (list, dict)):
        raise ValueError('Nested cell requires an explicit adapter')
    return unicodedata.normalize('NFKC', str(s)).strip().replace('−', '-').replace('\u200b', '')


class InvalidTime(ValueError):
    pass


def instant(value):
    """Normalize explicit ISO instants only. Never guess an offset or trim subseconds."""
    pattern = r'[0-9]{4}-[0-9]{2}-[0-9]{2}[T ][0-9]{2}:[0-9]{2}(?::[0-9]{2}(?:\.[0-9]{1,6})?)?(?:Z|[+-](?:[01][0-9]|2[0-3]):[0-5][0-9])'
    if not re.fullmatch(pattern,value) or value.endswith('-00:00'):
        raise InvalidTime('Missing, ambiguous or unsupported zone/precision')
    try:
        stamp=datetime.fromisoformat(value.replace('Z','+00:00'))
        return stamp.astimezone(timezone.utc).isoformat().replace('+00:00','Z')
    except (ValueError,OverflowError) as err:
        raise InvalidTime('Bad date or offset') from err


def canon(raw, ops):
    s = clean(raw)
    for op in ops:
        if op == 'utc':
            s = instant(s)
        elif op == 'spaces':
            s = ' '.join(s.split())
        elif op == 'compact':
            s = ''.join(s.split())
        elif op == 'casefold':
            s = s.casefold()
        elif op == 'upper':
            s = s.upper()
        elif op == 'dashes':
            s = re.sub('[‐‑‒–—]', '-', s)
        elif isinstance(op, dict) and 'lookup' in op:
            s = op['lookup'].get(s, s)
        elif isinstance(op, dict) and 'pattern' in op:
            s = re.sub(op['pattern'], op.get('replacement', ''), s)
        else:
            raise ValueError('Unknown transform ' + repr(op))
    return s


def dec(raw):
    d = D(str(raw))
    if not d.is_finite() or abs(d.adjusted()) > 250:
        raise ValueError('Nonfinite or unsupported exponent')
    return d


def number(s, spec):
    s = clean(s)
    radix = spec.get('radix', '.')
    thousands = spec.get('thousands')
    if thousands:
        if thousands == radix:
            raise ValueError('Conflicting decimal and grouping separators')
        if thousands in s:
            group = re.escape(thousands)
            if not re.fullmatch(r'[+-]?[0-9]{1,3}(?:' + group + r'[0-9]{3})+(?:' +
                                re.escape(radix) + r'[0-9]+)?(?:[eE][+-]?[0-9]+)?', s):
                raise ValueError('Ambiguous grouping')
            s = s.replace(thousands, '')
    # Spaces around the operator are typesetting; spaces between digits are not.
    s = re.sub(r'(?<=[0-9])\s*×\s*10\s*\^\s*([+-]?)\s*(?=[0-9])', r'e\1', s)
    if radix != '.':
        if '.' in s:
            raise ValueError('Unexpected decimal point')
        s = s.replace(radix, '.')
    if not re.fullmatch(r'[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?', s):
        raise ValueError('Not a scalar number')
    return dec(s)


def registry(spec):
    mapping = {}
    for u, obj in spec.get('units', {}).items():
        if isinstance(obj, list):
            if len(obj) not in (1,2):
                raise ValueError('Unit rule needs a factor and optional offset: ' + u)
            obj = dict(factor=obj[0], offset=obj[1] if len(obj) == 2 else '0')
        factor = dec(obj['factor'])
        offset = dec(obj.get('offset', '0'))
        if factor <= 0:
            raise ValueError('Expected positive unit factor')
        key = clean(u)
        if key in mapping and mapping[key] != (factor, offset):
            raise ValueError('Inconsistent normalized unit alias ' + u)
        mapping[key] = factor, offset
    target = clean(spec['target'])
    if mapping.setdefault(target, (D(1), D(0))) != (D(1), D(0)):
        raise ValueError('Target must be identity')
    if spec.get('scale_only'):
        return {k:(factor,D(0)) for k,(factor,offset) in mapping.items()}
    return mapping


QUAL = {'<': '<', '<=': '<=', '≤': '<=', '>': '>', '>=': '>=', '≥': '>='}


# Interpret only an explicit multiplication by a power of ten. Compatibility
# normalization otherwise turns a footnote such as 12¹ into a plausible 121.
_SCRIPTS = '⁰¹²³⁴⁵⁶⁷⁸⁹'
_POWER = re.compile(r'(?<=[0-9０-９])\s*×\s*[1１][0０]([⁺⁻]?[⁰¹²³⁴⁵⁶⁷⁸⁹]+)(?![\d⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻])')
_EXPONENT = str.maketrans(_SCRIPTS + '⁺⁻', '0123456789+-')


def printed_number(raw, spec=None):
    if not isinstance(raw, str):
        return raw, False
    text, count = _POWER.subn(lambda m: 'e' + m[1].translate(_EXPONENT), raw)
    # Protect only an exact declared suffix containing a real unit symbol.
    # Never normalize superscripts on the measured number itself.
    scan = text.rstrip()
    spec = spec or {}
    labels = list(spec.get('units',{})) + [spec.get('target','')]
    for unit in sorted(labels,key=len,reverse=True):
        if unit and scan.endswith(unit) and unit[0].isalpha() and any(c in _SCRIPTS for c in unit):
            scan=scan[:-len(unit)]
            break
    for c in scan:
        if not c.isascii() and not ('０' <= c <= '９') and any(k.isdigit() for k in clean(c)):
            raise ValueError('ambiguous_printed_digit')
    return text, bool(count)


def unit_sentinel(n,u,spec):
    for name,codes in spec.get('unit_numeric_tokens',{}).items():
        if clean(name)==u:
            for code,state in codes.items():
                if n==dec(code):
                    return state
    return None


def component_result(s, u, spec, tokens, table, out, stop):
    """Only work-order authorized pairs. A difference never takes a location offset."""
    kinds = spec.get('compound', [])
    if not kinds:
        return None
    parts = re.split(r'±|\+/-', s)
    if len(parts) > 1:
        kind, fields = 'plusminus', ('center','spread')
    else:
        kind, fields = 'interval', ('lower','upper')
        parts = re.split(r'[–—~至]|\s+(?:-|to)\s+', s)
        if s.startswith('[') and ']' in s:
            inner, rest = s[1:].split(']',1)
            if ';' in inner:
                parts = inner.split(';')
            elif ',' not in (spec.get('radix'),spec.get('thousands')):
                parts = inner.split(',')
            if len(parts)==2:
                parts[1] += rest
    if kind not in kinds or len(parts)==1:
        return None
    if len(parts)!=2:
        return stop('review','compound_shape')
    values, units = [], []
    for part in parts:
        part = part.strip()
        if part in tokens:
            return stop('review','compound_token')
        suffix = ''
        try:
            n = number(part,spec)
        except (InvalidOperation,ValueError):
            for label in sorted(table,key=len,reverse=True):
                if not label or label[0].isdigit() or not part.endswith(label):
                    continue
                text = part[:-len(label)].strip()
                if text in tokens:
                    return stop('review','compound_token')
                try:
                    n = number(text,spec)
                except (InvalidOperation,ValueError):
                    continue
                suffix = label
                break
            else:
                return stop('review','compound_part')
        if any(n == dec(code) for code in spec.get('numeric_tokens',{})):
            return stop('review','compound_token')
        values.append(n)
        units.append(suffix)
    if units[0] and not (units[1] or u):
        return stop('review','ambiguous_unit_scope')
    if any(units):
        u = u or units[1]
        if u not in table or any(v and table[v]!=table[u] for v in units):
            return stop('review','embedded_unit_disagrees')
        out['flags'].append('embedded_unit')
    if not u and 'default_unit' in spec:
        u = clean(spec['default_unit'])
        out['flags'].append('dictionary_unit')
    if u not in table:
        return stop('review','unknown_unit' if u else 'missing_unit')
    if any(unit_sentinel(v,u,spec) for v in values):
        return stop('review','compound_unit_token')
    a,z = values
    f,b = table[u]
    out.update(parsed=compact([str(a),str(z)]),factor=str(f),offset=str(b),used_unit=u)
    if f!=1 or b:
        out['flags'].append('converted')
    if (kind=='interval' and a>z) or (kind=='plusminus' and z<0):
        return stop('invalid','compound_order_or_sign')
    x,y = a*f+b,z*f+(b if kind=='interval' else D(0))
    for point in ([x,y] if kind=='interval' else [x]):
        violation = range_check(point,spec,out)
        if violation:
            return stop('invalid',violation)
    out.update({fields[0]:str(x), fields[1]:str(y)})
    return stop(kind,'documented_compound')


def range_check(x,spec,out):
    for k, violated in [('min', lambda a: x < a), ('max', lambda a: x > a),
                        ('gt', lambda a: x <= a), ('lt', lambda a: x >= a)]:
        if k in spec and violated(dec(spec[k])):
            return 'physical_' + k
    if ('warn_min' in spec and x < dec(spec['warn_min'])) or ('warn_max' in spec and x > dec(spec['warn_max'])):
        if 'soft_range' not in out['flags']:
            out['flags'].append('soft_range')


def parse(raw, unit, spec, cfg, annotation=''):
    """Only accepted point values enter value. Limits and invalid candidates stay separate."""
    s, u, tag = clean(raw), clean(unit), clean(annotation)
    out = dict(state='', reason='', target=spec['target'], value='', operator='', limit='', candidate='',
               factor='', offset='', used_unit='', flags=[], parsed='',
               center='', spread='', lower='', upper='')
    def stop(state, reason):
        out.update(state=state, reason=reason)
        return out
    tokens = {clean(k):v for layer in (cfg,spec) for k,v in layer.get('tokens',{}).items()}
    tokens.setdefault('', 'missing')
    if tag:
        meanings = {clean(k):v for layer in (cfg,spec) for k,v in layer.get('annotations',{}).items()}
        if tag not in meanings:
            return stop('review', 'unknown_annotation')
        meaning = meanings[tag]
        if meaning != 'pass':
            return stop(meaning, 'annotation:' + tag)
    if spec.get('kind') != 'category':
        try:
            if isinstance(raw,str) and re.search(r'(?<=\d)[\u200b\u200c\u200d\ufeff]+(?=\d)',raw):
                return stop('review','invisible_digit_separator')
            printed, converted = printed_number(raw,spec)
        except ValueError:
            return stop('review', 'ambiguous_printed_digit')
        if converted:
            out['flags'].append('typeset_exponent')
            s = clean(printed)
    if s in tokens:
        return stop(tokens[s], 'token:' + s)
    if spec.get('value_ops'):
        changed = canon(s, spec['value_ops'])
        if changed != s:
            out['flags'].append('value_recode')
            s = changed
        if s in tokens:
            return stop(tokens[s], 'recoded_token:' + s)
    if s not in tokens and spec.get('kind')!='category' and u and u in {clean(x) for x in spec.get('unit_placeholders',[])}:
        return stop('review','unit_placeholder')
    if spec.get('unit_ops') and u:
        changed = canon(u, spec['unit_ops'])
        if not changed:
            return stop('review','unit_erased')
        if changed != u:
            out['flags'].append('unit_recode')
            u = changed
    if spec.get('kind') == 'category':
        codes = {clean(k):v for k,v in spec['codes'].items()}
        if s not in codes:
            return stop('review', 'unknown_code')
        out.update(value=str(codes[s]), parsed=s)
        return stop('valid', 'codebook')
    table = registry(spec)
    paired = component_result(s,u,spec,tokens,table,out,stop)
    if paired is not None:
        return paired
    op = re.match(r'^(<=|>=|[<>≤≥])\s*', s)
    if op:
        out['operator'] = QUAL[op[1]]
        s = s[op.end():]
        if s in tokens and s:
            return stop(tokens[s], 'qualified_token:' + s)
    # Try a bare number first to avoid treating a numeric suffix as an embedded unit.
    try:
        n = number(s, spec)
    except (InvalidOperation, ValueError):
        for suffix in sorted(table, key=len, reverse=True):
            if not suffix or suffix[0].isdigit() or not s.endswith(suffix):
                continue
            try:
                text = s[:-len(suffix)].strip()
                if not op and text and text in tokens:
                    return stop(tokens[text],'embedded_token:' + text)
                n = number(text, spec)
            except (InvalidOperation, ValueError):
                continue
            if u and table.get(u) != table[suffix]:
                return stop('review', 'embedded_unit_disagrees')
            u = suffix
            out['flags'].append('embedded_unit')
            break
        else:
            return stop('review', 'unparsed_value')
    # Match documented numeric codes in raw scale, never in converted coordinates.
    # A qualified bound is not an exact missing-value code.
    if not op:
        for code, label in spec.get('numeric_tokens', {}).items():
            if n == dec(code):
                out['flags'].append('numeric_token')
                return stop(label, 'numeric_token:' + code)
    out['parsed'] = str(n)
    if not u and 'default_unit' in spec:
        u = clean(spec['default_unit'])
        out['flags'].append('dictionary_unit')
    out['used_unit'] = u
    if u not in table:
        return stop('review', 'unknown_unit' if u else 'missing_unit')
    if not op:
        state = unit_sentinel(n,u,spec)
        if state:
            out['flags'].append('numeric_token')
            return stop(state,'unit_numeric_token:' + u + ':' + str(n))
    f, b = table[u]
    out.update(factor=str(f), offset=str(b))
    if f != 1 or b:
        out['flags'].append('converted')
    x = n * f + b
    if op:
        out['limit'] = str(x)
        return stop('censored', 'inequality')
    out['candidate'] = str(x)
    violation = range_check(x,spec,out)
    if violation:
        return stop('invalid',violation)
    if x == 0:
        out['flags'].append('true_zero')
    out['value'] = str(x)
    return stop('valid', 'numeric')


BOUNDS = ('min','max','gt','lt','warn_min','warn_max')


def stat_rule(spec,parts):
    """Apply a rule only to its declared statistic. Never infer spread from its magnitude."""
    if not spec or 'by_stat' not in spec:
        return spec
    branch=spec['by_stat']
    override=branch['rules'].get(parts[branch['key']])
    if override is None:
        return None
    # All physical/warning ranges are local to the statistic. In particular,
    # an absolute temperature bound is not a bound on standard deviation.
    base={k:v for k,v in spec.items() if k not in BOUNDS and k!='by_stat'}
    return dict(base,**override)


def limit_compatible(points,bounds):
    """An inequality constrains every admissible point in the same documented observation."""
    lo,hi=min(points),max(points)
    for row in bounds:
        op=row['operator']
        b=dec(row['limit'])
        if not {'<':hi<b,'<=':hi<=b,'>':lo>b,'>=':lo>=b}[op]:
            return False
    return True


def expand(cfg, source, headers, rows):
    keys = source.get('keys', cfg.get('keys'))
    if not keys:
        raise ValueError('Define a complete natural key')
    required = list(keys.values())
    seen_ids = set()
    if 'stable_id' in source:
        required.append(source['stable_id'])
    for k in source['measures']:
        required.extend(k[r] for r in ('value', 'unit', 'metric_col', 'annotation') if r in k)
    absent = set(required) - set(headers)
    if absent:
        raise ValueError('Absent columns ' + repr(absent))
    if not source['measures']:
        raise ValueError('Define measures')
    for i, record in rows:
        stable_id = ''
        if 'stable_id' in source:
            stable_id = clean(record.get(source['stable_id']))
            if not stable_id or stable_id in seen_ids:
                raise ValueError('Blank or duplicate stable identifier at record '+str(i))
            seen_ids.add(stable_id)
        fingerprint = hashlib.sha256(compact(sorted(record.items())).encode('utf8')).hexdigest()
        parts, time_errors = {}, []
        for name,col in keys.items():
            try:
                parts[name]=canon(record.get(col), cfg.get('normalize', {}).get(name, []))
            except InvalidTime:
                parts[name]=''
                time_errors.append('time_review:' + name)
        raw_parts = {name: record.get(col) for name, col in keys.items()}
        missing = [name for name, value in parts.items() if value in cfg.get('missing_keys', {}).get(name, []) or not value]
        for j, m in enumerate(source['measures'], 1):
            raw_metric = record.get(m['metric_col']) if 'metric_col' in m else m['metric']
            metric = canon(raw_metric, cfg.get('metric_ops', []))
            spec = cfg['metrics'].get(metric)
            raw = record.get(m['value'])
            unit = record.get(m['unit']) if 'unit' in m else m.get('fixed_unit', '')
            tag = record.get(m['annotation']) if 'annotation' in m else ''
            row = dict(uid=f"{source['id']}:{i}:{j}", source=source['id'], record=i,
                       stable_id=stable_id, fingerprint=fingerprint,
                       field=m['value'], raw_key=compact(raw_parts), key=compact(dict(sorted(parts.items()))),
                       raw_metric=raw_metric, metric=metric, raw=raw, raw_unit=unit, raw_annotation=tag,
                       priority=source.get('priority', 0), group='', action='', duplicate_of='')
            rule = stat_rule(spec,parts)
            obs = parse(raw, unit, rule or {'target': ''}, cfg, tag)
            if rule and rule.get('scale_only'):
                obs['flags'].append('scale_only')
            if rule is None:
                obs.update(state='review', target=(spec or {}).get('target',''),
                           reason='unknown_metric' if spec is None else 'unknown_statistic', value='', candidate='', flags=[],
                           operator='', limit='', factor='', offset='', used_unit='', parsed='')
            obs['flags'].extend(time_errors)
            if missing:
                obs['flags'].append('missing_key:' + ','.join(missing))
            if clean(raw_metric) != metric:
                obs['flags'].append('metric_recode')
            if any(raw_parts[k] != parts[k] for k in parts):
                obs['flags'].append('normalized_key')
            if m['value'] not in record:
                obs['flags'].append('absent_field')
            elif raw is None:
                obs['flags'].append('json_null')
            yield dict(row, **obs)


def selection_key(r, spec, equivalent=True):
    base = (dec(r['priority']),r['source'])
    if spec.get('tie_break') != 'first':
        # Prefer a declared source identity. Never use the smaller measurement
        # as a proxy for quality in a tolerance group.
        base += (r.get('stable_id',''),str(r.get('raw',r['value'])) if equivalent else '',
                 r.get('fingerprint') or hashlib.sha256(str(r['value']).encode()).hexdigest(),
                 r.get('field',''))
    return base + (int(r['record']),r['uid'])


def resolve(rows, cfg):
    groups = defaultdict(list)
    for r in rows:
        if any(f.startswith('missing_key:') for f in r['flags']) or not r['metric']:
            r['action'] = 'key_review'
        else:
            groups[r['key'], r['metric']].append(r)
    for idx, ((key, metric), members) in enumerate(sorted(groups.items()), 1):
        spec = cfg['metrics'].get(metric, {})
        accepted = [r for r in members if r['state'] == 'valid']
        for r in members:
            r['group'] = f'g{idx:06d}'
            r['action'] = 'exclude'
            if len(members) > 1:
                r['flags'].append('repeated_key')
        if not accepted:
            continue
        values = {r['value'] for r in accepted}
        close = False
        if spec.get('kind') != 'category':
            values = {dec(x) for x in values}
            if 'tolerance' in spec:
                close = max(values) - min(values) <= dec(spec['tolerance'])
        if len(values) > 1 and not close:
            for r in accepted:
                r['action'] = 'conflict'
            continue
        if spec.get('require_limits'):
            bounds=[r for r in members if r['state']=='censored' and r['operator'] and r['limit']]
            if bounds and not limit_compatible(values,bounds):
                for r in accepted + bounds:
                    r['flags'].append('limit_contradiction')
                    r['action']='limit_conflict'
                continue
        if len(members) > len(accepted):
            for r in accepted:
                r['flags'].append('mixed_states')
            if spec.get('mixed', cfg.get('mixed', 'review')) != 'keep_valid':
                for r in accepted:
                    r['action'] = 'mixed_review'
                continue
        chosen = min(accepted, key=lambda r: selection_key(r,spec,len(values)==1))
        chosen['action'] = 'keep'
        for r in accepted:
            if r is not chosen:
                r['duplicate_of'] = chosen['uid']
                r['action'] = 'duplicate' if len(values) == 1 else 'within_tolerance'


def diagnose(rows, cfg):
    pools = defaultdict(list)
    for r in rows:
        spec = cfg['metrics'].get(r['metric'], {})
        rule = spec.get('iqr')
        if r['action'] == 'keep' and rule and spec.get('kind') != 'category':
            key = json.loads(r['key'])
            pools[r['metric'], tuple((k, key[k]) for k in rule['by'])].append(r)
    findings = []
    for (metric, group), members in sorted(pools.items()):
        rule = cfg['metrics'][metric]['iqr']
        data = sorted(dec(r['value']) for r in members)
        n = len(data)
        row = dict(metric=metric, stratum=dict(group), n=n)
        findings.append(row)
        if n < max(4, rule['min_n']):
            row['status'] = 'small_n'
            continue
        def quantile(p):
            k, rem = divmod((n - 1) * p, 4)
            return data[k] if rem == 0 else data[k] + (data[k + 1] - data[k]) * rem / 4
        q1, q3 = quantile(1), quantile(3)
        row.update(q1=str(q1), q3=str(q3))
        if q1 == q3:
            row['status'] = 'zero_iqr'
            continue
        width = (q3 - q1) * dec(rule.get('factor', '1.5'))
        row.update(status='screened', low=str(q1-width), high=str(q3+width))
        for r in members:
            if not q1-width <= dec(r['value']) <= q3+width:
                r['flags'].append('iqr_review')
    return findings


def neighbors(rows, cfg):
    """Enumerate one insertion/deletion/substitution candidates within strict blocking keys."""
    links = []
    for field in cfg.get('fuzzy_fields', []):
        buckets = defaultdict(dict)
        for r in rows:
            if not r['group']:
                continue
            parts = json.loads(r['key'])
            s = parts.pop(field)
            buckets[r['metric'], compact(parts)][s] = r['group']
        for (metric, block), names in sorted(buckets.items()):
            index = defaultdict(set)
            for s in sorted(names):
                variants = {s} | {s[:i] + s[i+1:] for i in range(len(s))}
                candidates = {prior for v in variants for prior in index[v]}
                for prior in sorted(candidates):
                    if len(s) == len(prior):
                        one = sum(a != b for a, b in zip(s, prior)) == 1
                    else:
                        one = prior in variants or s in {prior[:i] + prior[i+1:] for i in range(len(prior))}
                    if one:
                        links.append(dict(field=field, metric=metric, block=block,
                                          left=names[prior], right=names[s], key_a=prior, key_b=s))
                for v in variants:
                    index[v].add(s)
    return links
