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


@pytest.mark.parametrize(
    "headers,expected",
    [
        pytest.param(
            [("WWW-Authenticate", "Bearer error=invalid_token")],
            {"error": "invalid_token"},
            id="token-value",
        ),
        pytest.param(
            [("WWW-Authenticate", 'bearer error="invalid_token"')],
            {"error": "invalid_token"},
            id="case-insensitive-scheme",
        ),
        pytest.param(
            [("WWW-Authenticate", 'Basic realm="api", Bearer error="invalid_token"')],
            {"error": "invalid_token"},
            id="bearer-after-another-challenge",
        ),
        pytest.param(
            [
                ("WWW-Authenticate", 'Basic realm="api"'),
                ("WWW-Authenticate", 'Bearer error="invalid_token"'),
            ],
            {"error": "invalid_token"},
            id="bearer-in-a-second-header",
        ),
        pytest.param(
            [("WWW-Authenticate", 'Bearer realm="api", DPoP error="use_dpop_nonce"')],
            {"realm": "api"},
            id="params-of-a-later-challenge-are-not-bearer-ones",
        ),
        pytest.param(
            [
                (
                    "WWW-Authenticate",
                    'Bearer error="invalid_token", error_description="a \\"bad\\" token"',
                )
            ],
            {"error": "invalid_token", "error_description": 'a "bad" token'},
            id="escaped-quotes",
        ),
        pytest.param(
            [("WWW-Authenticate", "Bearer")],
            {},
            id="no-params",
        ),
        pytest.param(
            [("WWW-Authenticate", 'Basic realm="api"')],
            None,
            id="no-bearer-challenge",
        ),
        pytest.param(
            [("WWW-Authenticate", 'Bearerish error="invalid_token"')],
            None,
            id="other-scheme-with-bearer-prefix",
        ),
    ],
)
def test_bearer_challenge_parsing(headers, expected):
    error = AuthenticationError("", response=httpx2.Response(401, headers=headers))

    assert error.bearer_challenge == expected


def test_permission_denied_is_not_an_authentication_error():
    # 401 and 403 are handled differently (refresh the token vs. give up),
    # so `except AuthenticationError` must not catch a 403.
    client = make_client(403)

    with pytest.raises(PermissionDeniedError) as info:
        client.get("files/")

    assert not isinstance(info.value, AuthenticationError)


def test_throttled_error_has_a_message_and_the_response():
    client = make_client(429, {"Retry-After": "3"})

    with pytest.raises(ThrottledRequestError) as info:
        client.get("files/")

    assert info.value.wait == 4
    assert str(info.value) == "Request was throttled, retry in 4 seconds"
    response = info.value.response
    assert response is not None
    assert response.status_code == 429
