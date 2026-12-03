"""Qualification-only Python socket guard; not a kernel-wide egress claim."""
import ipaddress
import json
import os
from pathlib import Path
import socket


def permitted(host):
    if host in ('localhost', None):
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except (ValueError, TypeError):
        return False


def refuse(kind):
    path = Path(os.environ['ATOM_RESTORE_GUARD_FILE'])
    with path.open('a') as file:
        file.write(json.dumps({'blocked': kind, 'pid': os.getpid()}) + '\n')
    raise OSError('Qualification forbids non-loopback Python networking')


lookup = socket.getaddrinfo
connect = socket.socket.connect
connect_ex = socket.socket.connect_ex


def guarded_lookup(host, *args, **kwargs):
    if not permitted(host):
        refuse('external_dns')
    return lookup(host, *args, **kwargs)


def guarded_connect(sock, address):
    if sock.family in (socket.AF_INET, socket.AF_INET6) and not permitted(address[0]):
        refuse('external_connect')
    return connect(sock, address)


def guarded_connect_ex(sock, address):
    if sock.family in (socket.AF_INET, socket.AF_INET6) and not permitted(address[0]):
        refuse('external_connect_ex')
    return connect_ex(sock, address)


socket.getaddrinfo = guarded_lookup
socket.socket.connect = guarded_connect
socket.socket.connect_ex = guarded_connect_ex

with Path(os.environ['ATOM_RESTORE_GUARD_FILE']).with_name('guard-loads.jsonl').open('a') as file:
    file.write(json.dumps({'pid': os.getpid(), 'guard': 'loopback-python-v1'}) + '\n')
os.environ['ATOM_RESTORE_GUARD_ACTIVE'] = 'loopback-python-v1'
