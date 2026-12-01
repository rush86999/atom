"""Worker-local transport guard; never modifies application policy or auth."""
import socket
import pytest
_real_connect=socket.socket.connect
_real_connect_ex=socket.socket.connect_ex
_real_addrinfo=socket.getaddrinfo
_allowed={'127.0.0.1','localhost','::1',None}
def _local(host):
 if isinstance(host,bytes):host=host.decode('ascii',errors='replace')
 if host not in _allowed:raise AssertionError('External transport prohibited in Canvas comparison')
def _connect(sock,address):
 if isinstance(address,tuple):_local(address[0])
 return _real_connect(sock,address)
def _connect_ex(sock,address):
 if isinstance(address,tuple):_local(address[0])
 return _real_connect_ex(sock,address)
def _addrinfo(host,*args,**kwargs):
 _local(host);return _real_addrinfo(host,*args,**kwargs)
socket.socket.connect=_connect
socket.socket.connect_ex=_connect_ex
socket.getaddrinfo=_addrinfo
@pytest.fixture(autouse=True)
def disable_actual_correction_model(monkeypatch):
 import core.student_learning_service as learning
 monkeypatch.setattr(learning,'_correction_llm',lambda *args,**kwargs:None)
