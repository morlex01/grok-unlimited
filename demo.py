"""Deterministic cache demonstration, not a live benchmark."""
from grok import Store,run

def demo(cache):
    store=Store(':memory:')
    calls=0
    def mock(provider,payload,key):
        nonlocal calls
        calls+=1
        return '180 minutes',{'prompt_tokens':12,'completion_tokens':3}
    for _ in range(100): run(store,'Convert 3 hours to minutes',cache=cache,send=mock)
    store.close()
    return calls

if __name__=='__main__':
    before,after=demo(False),demo(True)
    print('MOCK ONLY: 100 identical requests')
    print(f'Cache disabled: {before} upstream calls')
    print(f'Cache enabled:  {after} upstream calls')
    print(f'Avoided: {before-after} calls in this synthetic workload')
