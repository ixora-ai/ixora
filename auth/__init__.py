"""
Auth
====

Principals (people with a role), their sign-in keys, one-time codes and
passwords; the access JWTs agno's ``AuthMiddleware`` verifies; the caller
middleware that resolves each request's principal and applies ixora's route
scopes; and the ``/auth`` routes. ``IXORA_AUTH=token`` (default) requires a
credential; ``none`` runs every request as the built-in ``local`` admin.
"""
