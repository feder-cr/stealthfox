"""The IPv6 addresses of the tests, in one place: every test that needs one imports it from here and writes none of its own.

All of 3fff::/20 (RFC 9637, the documentation range for IPv6 that the check of the engine accepts as the network of a home, where ``2001:db8::/32`` is
refused), none of a service that exists.

* ``V6_EXIT`` is an IPv6 exit and ``V6_PREFIX`` its /64 in the form the engine reads (``<prefix>::/64``);
* ``V6_EXIT_SAME_NET`` is another address of the same /64 (RFC 4941 temporary addresses);
* ``V6_OTHER_EXIT`` is an address of another /64, ``V6_OTHER_PREFIX``;
* ``V6_NOT_THE_LAB`` is an IPv6 address a gateway of the tests REFUSES (it is not loopback, not of ``2001:db8::/32`` and not of an interface of the host: the
  networks of the lab are ``_socks_servers.LAB_NETWORKS``), for a test that needs a destination that is not the lab's;
* ``V6_STUN`` is an IPv6 STUN server, for a list of ``udp_stun_servers``.
"""
V6_EXIT = "3fff:0:1:2::abcd"
V6_PREFIX = "3fff:0:1:2::/64"
V6_EXIT_SAME_NET = "3fff:0:1:2:9876:5432:10fe:dcba"
V6_OTHER_EXIT = "3fff:0:1:3::abcd"
V6_OTHER_PREFIX = "3fff:0:1:3::/64"
V6_NOT_THE_LAB = "3fff:0:ff::8888"
V6_STUN = "3fff:0:2::1"
