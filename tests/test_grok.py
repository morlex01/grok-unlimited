import unittest
from grok import Store, run, ProviderError

class RouterTests(unittest.TestCase):
    def setUp(self):
        self.store=Store(':memory:')
        self.calls=[]
    def tearDown(self): self.store.close()
    def send(self,provider,payload,key):
        self.calls.append((provider,payload,key))
        return 'result', {'prompt_tokens':10,'completion_tokens':5}
    def test_cache(self):
        for _ in range(3): run(self.store,'hello',cache=True,send=self.send)
        self.assertEqual(len(self.calls),1)
        self.assertEqual(self.store.stats()[0]['count'],2)
    def test_cache_opt_in(self):
        for _ in range(2): run(self.store,'hello',send=self.send)
        self.assertEqual(len(self.calls),2)
    def test_budget_changes_cache_key(self):
        for budget in (100,200): run(self.store,'hello',cache=True,max_tokens=budget,send=self.send)
        self.assertEqual(len(self.calls),2)
    def test_local(self):
        run(self.store,'hello',route='local',local_model='local',key='secret',send=self.send)
        self.assertEqual(self.calls[0][0],'local'); self.assertIsNone(self.calls[0][2])
    def test_fallback(self):
        def send(provider,payload,key):
            if provider=='cloud': raise ProviderError(429,'limited')
            return self.send(provider,payload,key)
        self.assertEqual(run(self.store,'hello',fallback=True,local_model='local',send=send),('result','local',False))
    def test_auth_error_not_bypassed(self):
        def send(provider,payload,key): raise ProviderError(401,'unauthorized')
        with self.assertRaises(ProviderError): run(self.store,'hello',fallback=True,local_model='local',send=send)
    def test_fallback_is_opt_in(self):
        def send(provider,payload,key): raise ProviderError(429,'limited')
        with self.assertRaises(ProviderError): run(self.store,'hello',send=send)
    def test_clear(self):
        run(self.store,'hello',cache=True,send=self.send); self.store.clear_cache()
        run(self.store,'hello',cache=True,send=self.send); self.assertEqual(len(self.calls),2)
if __name__=='__main__': unittest.main()
