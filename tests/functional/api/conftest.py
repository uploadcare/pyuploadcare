"""Factories for clients that talk to a fake server instead of the network.

The mock goes in through the ``transport`` argument, never by assigning
``_transport`` afterwards: httpx2 mounts env proxy transports (HTTPS_PROXY)
at construction, and those take precedence over ``_transport``, so such a
client would reach the real API. An explicit transport disables env proxies.
"""

from collections.abc import Callable
from typing import Protocol

import httpx2
import pytest

from pyuploadcare import AccountProjectAPIClient, Uploadcare


Handler = Callable[[httpx2.Request], httpx2.Response]


class UploadcareFactory(Protocol):
    def __call__(self, handler: Handler, **kwargs) -> Uploadcare: ...


class ProjectClientFactory(Protocol):
    def __call__(self, handler: Handler, **kwargs) -> AccountProjectAPIClient: ...


@pytest.fixture
def make_uploadcare() -> UploadcareFactory:
    """``Uploadcare`` whose REST, Upload, CDN and Project API clients all
    send requests to ``handler``. Keyword arguments override the defaults."""

    def factory(handler: Handler, **kwargs) -> Uploadcare:
        kwargs.setdefault("public_key", "demopublickey")
        kwargs.setdefault("secret_key", "demosecretkey")
        kwargs.setdefault("retry_throttled", 0)
        return Uploadcare(transport=httpx2.MockTransport(handler), **kwargs)

    return factory


@pytest.fixture
def make_project_client() -> ProjectClientFactory:
    """``AccountProjectAPIClient`` that sends requests to ``handler``.
    Keyword arguments override the defaults."""

    def factory(handler: Handler, **kwargs) -> AccountProjectAPIClient:
        kwargs.setdefault("token", "test-project-api-token")
        kwargs.setdefault("retry_throttled", 0)
        return AccountProjectAPIClient(
            transport=httpx2.MockTransport(handler), **kwargs
        )

    return factory
