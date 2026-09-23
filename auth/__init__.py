"""
Auth
====

Principals (named users with a role) and their ``ixp_`` access tokens, the
request middleware that authenticates them, and the ``/auth`` routes.
``IXORA_AUTH=token`` (default) requires a bearer token; ``none`` runs every
request as the built-in ``local`` admin.
"""
