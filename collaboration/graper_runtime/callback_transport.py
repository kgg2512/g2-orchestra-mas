"""HTTPS callback transport with connection-time DNS validation and IP pinning.

Host supplies exact authorized callback hostnames. No proxy, redirects, cookies,
credential storage or runtime enablement. This Python transport is not a Worker
fetch replacement; a hosted provider must expose an equivalent trusted adapter.
"""
import http.client
import ipaddress
import json
import socket
import ssl
from urllib.parse import urlsplit
from graper_discord.core import ScopeError, AdapterError

class PinnedHTTPSCallback:
    def __init__(self, *, allowed_hosts, resolver=None, connector=None):
        self.allowed = frozenset(allowed_hosts)
        if not self.allowed: raise ValueError('Authenticated exact callback hosts required')
        self.resolve = resolver or socket.getaddrinfo
        self.connector = connector or self._send

    def __call__(self, url, headers, body):
        parsed = urlsplit(url)
        host = parsed.hostname
        if (parsed.scheme != 'https' or not host or host not in self.allowed
                or parsed.username or parsed.password or parsed.fragment
                or parsed.port not in (None,443) or '\\' in url
                or any(ord(c)<33 for c in url)):
            raise ScopeError('Callback URL outside authenticated scope')
        try:
            ipaddress.ip_address(host)
        except ValueError: pass
        else: raise ScopeError('Callback DNS hostname required')
        if not isinstance(body,bytes) or len(body)>1024*1024:
            raise ValueError('Bounded callback bytes required')
        required={'Content-Type','webhook-id','webhook-timestamp','webhook-signature','X-MCP-Subscription-Id'}
        if set(headers)!=required or headers['Content-Type']!='application/json' or any(
            not isinstance(v,str) or '\r' in v or '\n' in v for v in headers.values()):
            raise ValueError('Exact webhook headers required')
        try:
            answers=self.resolve(host,443,type=socket.SOCK_STREAM)
            addresses=list(dict.fromkeys(answer[4][0] for answer in answers))
            if not addresses or any(not ipaddress.ip_address(a).is_global
                    or ipaddress.ip_address(a).is_multicast or ipaddress.ip_address(a).is_reserved
                    or ipaddress.ip_address(a).is_unspecified for a in addresses):
                raise ScopeError('Non-public callback address refused')
        except ScopeError: raise
        except Exception: raise AdapterError('Callback resolution failed') from None
        # Re-resolve every request; connector receives only validated address.
        path=parsed.path or '/'
        if parsed.query: path+='?'+parsed.query
        return self.connector(host,addresses[0],path,dict(headers),body)

    @staticmethod
    def _send(host,address,path,headers,body):
        class PinnedConnection(http.client.HTTPSConnection):
            def connect(self):
                raw=socket.create_connection((address,443),timeout=10)
                try: self.sock=self._context.wrap_socket(raw,server_hostname=host)
                except BaseException: raw.close(); raise
        connection=PinnedConnection(host,timeout=10,context=ssl.create_default_context())
        try:
            connection.request('POST',path,body=body,headers=headers)
            response=connection.getresponse()
            raw=response.read(1024*1024+1)
            if len(raw)>1024*1024: raise AdapterError('Callback response exceeded bound')
            # Redirects are returned as failure, never followed.
            try: data=json.loads(raw) if raw else None
            except (ValueError,UnicodeError): data=None
            return {'status':response.status,'data':data}
        except AdapterError: raise
        except Exception: raise AdapterError('Callback connection failed') from None
        finally: connection.close()
