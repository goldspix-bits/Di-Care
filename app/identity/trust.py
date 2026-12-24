"""Which certificates the service accepts. It always checks them."""

import os
import ssl

import httpx


def trusted() -> ssl.SSLContext:
    """The public authorities, and the operator's own one if there is a file of it.

    A missing or broken file stops the connection instead of being skipped.
    """
    context = httpx.create_ssl_context(trust_env=False)
    if path := os.getenv("DI_CARE_CA_FILE"):
        context.load_verify_locations(cafile=path)
    return context
