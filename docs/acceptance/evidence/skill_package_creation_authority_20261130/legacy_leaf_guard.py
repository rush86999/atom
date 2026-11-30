"""Leaf transport guard for legacy route-unit fixture comparison only."""
def pytest_configure(config):
    import socket
    def blocked(*args,**kwargs):
        raise RuntimeError("External transport is disabled for this fixture audit")
    socket.socket.connect=blocked
    socket.socket.connect_ex=blocked
    socket.create_connection=blocked
    from atom_security.analyzers.llm import LLMAnalyzer
    LLMAnalyzer.__init__=lambda self,*args,**kwargs:None
    async def no_inference(*args,**kwargs):
        raise RuntimeError("Model inference is disabled for this fixture audit")
    LLMAnalyzer.analyze=no_inference
