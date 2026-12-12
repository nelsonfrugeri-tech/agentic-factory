"""Prototipo: confere toda dependencia (direta e indireta) de um uv.lock. So a biblioteca padrao.

Uso: verify_lock.py <uv.lock> [--osv URL] [--pypi URL] [--now ISO]
Saida: 0 aprovado | 1 reprovado por regra | 2 nao foi possivel verificar (tambem reprova).
"""
import argparse, datetime as dt, json, os, random, signal, socket, sys, time, tomllib, urllib.error, urllib.request
from concurrent.futures import ThreadPoolExecutor

REGISTRY, FILES = 'https://pypi.org/simple', 'https://files.pythonhosted.org/'
MIN_RELEASE_DAYS, MIN_PROJECT_DAYS = 7, 730
TIMEOUT_S, ATTEMPTS, WORKERS, OSV_BATCH, DEADLINE_S = 10, 3, 8, 500, 120

class Unverifiable(Exception): pass

_resolve = socket.getaddrinfo
def ipv4_first(*a, **k):
    """urllib tenta os enderecos em serie; com IPv6 sem rota, cada chamada perderia 40 s."""
    return sorted(_resolve(*a, **k), key=lambda r: r[0] != socket.AF_INET)
socket.getaddrinfo = ipv4_first

def out_of_time(*_):
    os.write(1, b'NAO VERIFICADO (reprova): prazo total esgotado\n'); os._exit(2)

def fetch(url, body=None):
    """Leituras idempotentes: repete com espera crescente e sorteada; esgotou, levanta (nunca aprova)."""
    for i in range(ATTEMPTS):
        try:
            req = urllib.request.Request(url, data=json.dumps(body).encode() if body else None,
                                         headers={'Content-Type': 'application/json', 'User-Agent': 'lock-check/0'})
            with urllib.request.urlopen(req, timeout=TIMEOUT_S) as r: return json.load(r)
        except urllib.error.HTTPError as e:
            if e.code < 500 and e.code != 429: raise Unverifiable(f'{url}: HTTP {e.code}') from e
            err = e
        except (OSError, ValueError) as e: err = e
        if i + 1 < ATTEMPTS: time.sleep(random.uniform(0, 0.5 * 2 ** i))
    raise Unverifiable(f'{url}: {err}')

def osv(pkgs, base):
    found = {}
    for k in range(0, len(pkgs), OSV_BATCH):
        part = pkgs[k:k + OSV_BATCH]
        res = fetch(base + '/v1/querybatch', {'queries': [
            {'package': {'name': p['name'], 'ecosystem': 'PyPI'}, 'version': p['version']} for p in part]})['results']
        if len(res) != len(part): raise Unverifiable('OSV: resposta incompleta')
        for p, r in zip(part, res):
            ids = [v['id'] for v in r.get('vulns', [])]
            if r.get('next_page_token'): ids.append('(ha mais)')
            if ids: found[p['name']] = ids
    return found

def check(p, pypi, now):
    bad, wheels = [], p.get('wheels', [])
    if not wheels: bad.append('sem pacote pronto (wheel)')
    files = wheels + ([p['sdist']] if 'sdist' in p else [])
    if any(not f.get('url', '').startswith(FILES) for f in files): bad.append('arquivo fora de files.pythonhosted.org')
    rel = fetch(f"{pypi}/pypi/{p['name']}/{p['version']}/json")
    official = {'sha256:' + u['digests']['sha256']: u for u in rel['urls']}
    if any(f.get('hash') not in official for f in files): bad.append('hash diferente do PyPI')
    if rel['info']['yanked'] or any(u['yanked'] for u in rel['urls']): bad.append('yanked')
    day = lambda u: dt.datetime.fromisoformat(u['upload_time_iso_8601'])
    if not rel['urls']: raise Unverifiable(f"{p['name']}: versao sem arquivos no PyPI")
    age = (now - max(map(day, rel['urls']))).days
    if age < MIN_RELEASE_DAYS: bad.append(f'versao com {age} dias')
    history = [day(u) for r in fetch(f"{pypi}/pypi/{p['name']}/json")['releases'].values() for u in r]
    if not history: raise Unverifiable(f"{p['name']}: sem historico no PyPI")
    if (now - min(history)).days < MIN_PROJECT_DAYS: bad.append(f'projeto com {(now - min(history)).days} dias')
    return bad

def verify(path, osv_url, pypi, now):
    with open(path, 'rb') as f: packages = tomllib.load(f)['package']
    report, remote, direct = {}, [], set()
    for p in packages:
        src = p['source']
        if src in ({'virtual': '.'}, {'editable': '.'}):
            direct |= {d['name'] for d in p.get('dependencies', [])}
            for group in (*p.get('dev-dependencies', {}).values(), *p.get('optional-dependencies', {}).values()):
                direct |= {d['name'] for d in group}
        elif src != {'registry': REGISTRY}: report[f"{p['name']} {p.get('version')}"] = [f'fonte nao oficial: {src}']
        else: remote.append(p)
    vulns = osv(remote, osv_url)
    with ThreadPoolExecutor(WORKERS) as ex: results = list(ex.map(lambda p: check(p, pypi, now), remote))
    for p, bad in zip(remote, results):
        ids = vulns.get(p['name'])
        kind = 'direta' if p['name'] in direct else 'indireta'
        report[f"{p['name']} {p['version']} ({kind})"] = bad + ([f"OSV: {len(ids)} falhas, ex. {ids[0]}"] if ids else [])
    return report

def main():
    a = argparse.ArgumentParser(); a.add_argument('lock')
    a.add_argument('--osv', default='https://api.osv.dev'); a.add_argument('--pypi', default='https://pypi.org')
    a.add_argument('--now')
    a.add_argument('--deadline', type=int, default=DEADLINE_S); o = a.parse_args()
    signal.signal(signal.SIGALRM, out_of_time); signal.alarm(o.deadline)
    now = dt.datetime.fromisoformat(o.now) if o.now else dt.datetime.now(dt.timezone.utc)
    try: report = verify(o.lock, o.osv, o.pypi, now)
    except Exception as e:  # borda do processo: qualquer falha reprova
        print(f'NAO VERIFICADO (reprova): {type(e).__name__}: {e}'); return 2
    for k, bad in report.items(): print(('REPROVA ' if bad else 'ok      ') + k, '; '.join(bad))
    failed = any(report.values()); print('REPROVADO' if failed else 'APROVADO'); return int(failed)

if __name__ == '__main__': sys.exit(main())
