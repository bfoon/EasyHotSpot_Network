import sys, types
class _Any:
    def __init__(self,*a,**k): pass
    def __call__(self,*a,**k): return _Any()
    def __getattr__(self,n): return _Any()
    def __iter__(self): return iter(())
    def __mro_entries__(self, bases): return (object,)
class StubMod(types.ModuleType):
    def __getattr__(self, n):
        if n.startswith('__'): raise AttributeError(n)
        return _Any()
for name in ('models','utils','sync_control','finance','mikrotik','durations','sync'):
    sys.modules['ttc.'+name] = StubMod('ttc.'+name)
sys.modules['ttc.sync_control'].HELD = set()
