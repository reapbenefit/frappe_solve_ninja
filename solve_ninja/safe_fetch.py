# Copyright (c) 2026, ReapBenefit and contributors
# For license information, please see license.txt
"""Download a file from an address somebody sent us, without reaching our own network."""

import ipaddress
import time

import requests
from requests.adapters import HTTPAdapter
from urllib3.connection import HTTPConnection, HTTPSConnection
from urllib3.connectionpool import HTTPConnectionPool, HTTPSConnectionPool

MAX_BYTES = 50 * 1024 * 1024
MAX_SECONDS = 120


class BlockedAddress(requests.RequestException):
	pass


def is_public_address(address):
	ip = ipaddress.ip_address(address.split("%")[0])
	ip = getattr(ip, "ipv4_mapped", None) or ip
	return ip.is_global and not ip.is_multicast


class _PublicOnly:
	"""Check the address really connected to, before sending anything. Covers redirects and DNS tricks."""

	def _new_conn(self):
		sock = super()._new_conn()
		if not is_public_address(sock.getpeername()[0]):
			sock.close()
			raise BlockedAddress("This address is not allowed")
		return sock


class _Http(_PublicOnly, HTTPConnection):
	pass


class _Https(_PublicOnly, HTTPSConnection):
	pass


class _HttpPool(HTTPConnectionPool):
	ConnectionCls = _Http


class _HttpsPool(HTTPSConnectionPool):
	ConnectionCls = _Https


class _PublicAdapter(HTTPAdapter):
	def init_poolmanager(self, *args, **kwargs):
		super().init_poolmanager(*args, **kwargs)
		self.poolmanager.pool_classes_by_scheme = {"http": _HttpPool, "https": _HttpsPool}


def fetch_public_url(url):
	"""Return the finished response. Raises for private addresses, errors and files that are too large."""
	with requests.Session() as session:
		session.trust_env = False
		session.max_redirects = 5
		for scheme in ("http://", "https://"):
			session.mount(scheme, _PublicAdapter())
		with session.get(url, stream=True, timeout=(10, 60)) as response:
			response.raise_for_status()
			content, stop_at = bytearray(), time.monotonic() + MAX_SECONDS
			for chunk in response.iter_content(64 * 1024):
				content += chunk
				if len(content) > MAX_BYTES or time.monotonic() > stop_at:
					raise BlockedAddress("The file is too large")
			response._content = bytes(content)
			return response
