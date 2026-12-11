#!/usr/bin/env python3
"""Reduce unnecessary cloud calls using explicit routing and an opt-in cache."""
import argparse
import hashlib
import json
import os
import sqlite3
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

CLOUD = 'https://api.x.ai/v1/chat/completions'
LOCAL = 'http://127.0.0.1:11434/v1/chat/completions'

class ProviderError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status

class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None

def request(provider, payload, key):
    url = CLOUD if provider == 'cloud' else LOCAL
    headers = {'Content-Type': 'application/json'}
    if provider == 'cloud':
        if not key:
            raise ProviderError(401, 'Set XAI_API_KEY before using cloud mode.')
        headers['Authorization'] = 'Bearer ' + key
    req = urllib.request.Request(url, json.dumps(payload).encode(), headers)
    # Do not forward credentials to redirect destinations or a configured proxy.
    opener = urllib.request.build_opener(NoRedirect(), urllib.request.ProxyHandler({}))
    try:
        with opener.open(req, timeout=120) as response:
            data = json.load(response)
        answer = data['choices'][0]['message']['content']
        if not isinstance(answer, str) or not answer.strip():
            raise ValueError('Empty text response')
        return answer, data.get('usage') or {}
    except urllib.error.HTTPError as exc:
        raise ProviderError(exc.code, f'{provider} HTTP {exc.code}') from None
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise ProviderError(503, f'{provider} unavailable: {type(exc).__name__}') from None
    except (ValueError, KeyError, IndexError, TypeError):
        raise ProviderError(502, f'{provider} returned an invalid response') from None

class Store:
    def __init__(self, path):
        if path != ':memory:':
            path = Path(path).expanduser()
            path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            fd = os.open(path, os.O_CREAT | os.O_RDWR, 0o600)
            os.close(fd)
        self.db = sqlite3.connect(path)
        self.db.executescript('''CREATE TABLE IF NOT EXISTS cache (key TEXT PRIMARY KEY, answer TEXT NOT NULL, created REAL NOT NULL);
        CREATE TABLE IF NOT EXISTS events (provider TEXT, outcome TEXT, input_tokens INTEGER, output_tokens INTEGER);''')
    def get(self, key, ttl):
        row = self.db.execute('SELECT answer FROM cache WHERE key=? AND created>?', (key, time.time()-ttl)).fetchone()
        return row[0] if row else None
    def put(self, key, answer):
        with self.db:
            self.db.execute('INSERT OR REPLACE INTO cache VALUES (?,?,?)', (key, answer, time.time()))
    def event(self, provider, outcome, usage=None):
        usage = usage or {}
        with self.db:
            self.db.execute('INSERT INTO events VALUES (?,?,?,?)', (provider, outcome, usage.get('prompt_tokens'), usage.get('completion_tokens')))
    def stats(self):
        return [{'provider':p,'outcome':o,'count':n,'reported_input_tokens':i,'reported_output_tokens':j} for p,o,n,i,j in self.db.execute('SELECT provider,outcome,count(*),sum(input_tokens),sum(output_tokens) FROM events GROUP BY provider,outcome')]
    def clear_cache(self):
        with self.db:
            self.db.execute('DELETE FROM cache')
    def close(self):
        self.db.close()

def run(store, prompt, *, route='cloud', cloud_model='grok-4.7', local_model=None, system=None, max_tokens=512, cache=False, ttl=3600, fallback=False, key=None, send=request):
    if route not in ('cloud','local') or max_tokens < 1 or ttl < 1:
        raise ValueError('Invalid route, token budget or cache TTL')
    if (route == 'local' or fallback) and not local_model:
        raise ValueError('Set OLLAMA_MODEL or --local-model for local routing/fallback.')
    messages = ([{'role':'system','content':system}] if system else []) + [{'role':'user','content':prompt}]
    for provider in ([route,'local'] if route=='cloud' and fallback else [route]):
        payload = {'model':cloud_model if provider=='cloud' else local_model,'messages':messages,'max_tokens':max_tokens,'stream':False}
        digest = hashlib.sha256(json.dumps([provider,payload], sort_keys=True).encode()).hexdigest()
        if cache:
            hit = store.get(digest, ttl)
            if hit is not None:
                store.event(provider,'cache_hit')
                return hit, provider, True
        try:
            answer, usage = send(provider,payload,key if provider=='cloud' else None)
        except ProviderError as exc:
            store.event(provider,'error')
            # Respect provider limits: do not retry, rotate accounts or keys.
            if provider=='cloud' and fallback and exc.status in (429,502,503,504):
                continue
            raise
        store.event(provider,'success',usage)
        if cache:
            store.put(digest,answer)
        return answer, provider, False
    raise RuntimeError('No provider returned an answer')

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--db',default=str(Path.home()/'.grok-unlimited'/'usage.sqlite3'))
    sub=parser.add_subparsers(dest='command',required=True)
    ask=sub.add_parser('ask')
    ask.add_argument('prompt',nargs='?',help='omit to read stdin')
    ask.add_argument('--route',choices=['cloud','local'],default='cloud')
    ask.add_argument('--cloud-model',default=os.getenv('XAI_MODEL','grok-4.7'))
    ask.add_argument('--local-model',default=os.getenv('OLLAMA_MODEL'))
    ask.add_argument('--system')
    ask.add_argument('--max-tokens',type=int,default=512)
    ask.add_argument('--cache',action='store_true',help='opt in to plaintext answer caching; only for non-sensitive repeatable tasks')
    ask.add_argument('--ttl',type=int,default=3600)
    ask.add_argument('--fallback',action='store_true',help='use a different local model on rate limit or temporary provider failure')
    sub.add_parser('stats'); sub.add_parser('clear-cache')
    args=parser.parse_args()
    store=Store(args.db)
    try:
        if args.command=='stats': print(json.dumps(store.stats(),indent=2)); return 0
        if args.command=='clear-cache': store.clear_cache(); print('Cache cleared (not secure erasure).'); return 0
        prompt=args.prompt if args.prompt is not None else sys.stdin.read()
        if not prompt.strip(): raise ValueError('Prompt is empty.')
        answer,provider,cached=run(store,prompt,route=args.route,cloud_model=args.cloud_model,local_model=args.local_model,system=args.system,max_tokens=args.max_tokens,cache=args.cache,ttl=args.ttl,fallback=args.fallback,key=os.getenv('XAI_API_KEY'))
        print(f'[{provider}{" / cache" if cached else ""}]',file=sys.stderr)
        print(answer); return 0
    except (ProviderError,ValueError,OSError,sqlite3.Error) as exc:
        print(f'Error: {exc}',file=sys.stderr); return 1
    finally: store.close()

if __name__=='__main__':
    sys.exit(main())
