import httpx2
import pytest

from pyuploadcare.api.client import Client
from pyuploadcare.exceptions import (
    APIError,
    AuthenticationError,
    InvalidRequestError,
    PermissionDeniedError,
    ThrottledRequestError,
    UploadcareException,
)


def make_client(status: int, headers: dict[str, str] | None = None) -> Client:
    def handler(request: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(status, headers=headers, json={"detail": "Nope."})

    return Client(
        base_url="https://api.uploadcare.test/",
        transport=httpx2.MockTransport(handler),
        retry_throttled=0,
    )


@pytest.mark.parametrize(
    "status,error",
    [
        (400, InvalidRequestError),
        (401, AuthenticationError),
        (403, PermissionDeniedError),
        (404, InvalidRequestError),
        (429, ThrottledRequestError),
        (500, APIError),
    ],
)
def test_http_errors_keep_the_response(status, error):
    client = make_client(status, {"X-Request-Id": "abc"})

    with pytest.raises(error) as info:
        client.get("files/", headers={"X-Uploadcare-Pub-Key": "pub"})

    response = info.value.response
    assert response.status_code == status
    assert response.headers["X-Request-Id"] == "abc"
    assert response.request.headers["X-Uploadcare-Pub-Key"] == "pub"


@pytest.mark.parametrize(
    "status,error,challenge,expected",
    [
        (
            401,
            AuthenticationError,
            'Bearer error="invalid_token"',
            {"error": "invalid_token"},
        ),
        (
            400,
            InvalidRequestError,
            'Bearer error="invalid_request"',
            {"error": "invalid_request"},
        ),
        (
            403,
            PermissionDeniedError,
            'Bearer error="insufficient_scope", scope="project:files:read"',
            {"error": "insufficient_scope", "scope": "project:files:read"},
        ),
        (
            403,
            PermissionDeniedError,
            'Bearer error="insufficient_scope", '
            'error_description="The access token does not grant access to '
            'the project."',
            {
                "error": "insufficient_scope",
                "error_description": "The access token does not grant access "
                "to the project.",
            },
        ),
        (
            403,
            PermissionDeniedError,
            'Bearer realm="uploadcare"',
            {"realm": "uploadcare"},
        ),
    ],
)
def test_oauth_errors_carry_the_bearer_challenge(status, error, challenge, expected):
    client = make_client(status, {"WWW-Authenticate": challenge})

    with pytest.raises(error) as info:
        client.get("files/")

    assert info.value.bearer_challenge == expected


def test_an_error_without_a_challenge():
    client = make_client(403)

    with pytest.raises(PermissionDeniedError) as info:
        client.get("files/")

    assert info.value.bearer_challenge is None


def test_an_error_without_a_response():
    error = UploadcareException("local")

    assert error.response is None
    assert error.bearer_challenge is None
