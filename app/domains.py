"""What depends on the domain a visitor came through. The reverse proxy passes the original Host."""

# The language of a first visit; an address with a language and a saved choice come first.
SITE_LANGUAGE = {"xotira-abadiy.uz": "uz", "www.xotira-abadiy.uz": "uz",
                 "remembrance.uz": "ru", "www.remembrance.uz": "ru"}
# Hosts that show only the API documentation, at their root.
DOCS_HOSTS = frozenset({"docs.xotira-abadiy.uz", "docs.remembrance.uz"})


def host_name(header: str) -> str:
    """'Host' header without port and trailing dot, in lower case."""
    return header.partition(":")[0].rstrip(".").lower()


def api_title(host: str) -> str:
    name = "Xotira abadiy" if host.endswith("xotira-abadiy.uz") else "Remembrance"
    return f"{name} — Open API"
