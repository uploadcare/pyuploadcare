import hashlib
import hmac
import io
import os
import subprocess
import sys

import httpx2
import pytest

from pyuploadcare import AccountProjectAPIClient, Uploadcare
from pyuploadcare.api.auth import (
    AccessToken,
    UploadcareAuth,
    UploadcareOAuth,
    UploadcareSimpleAuth,
)
from pyuploadcare.api.client import Client
from pyuploadcare.exceptions import AuthenticationError


URL = "https://api.uploadcare.com/projects/"
PAGE = {"next": None, "previous": None, "total": 0, "per_page": 20}


class TokenServer:
    """Accepts only `valid_token`, records the requests it got."""

    def __init__(self, valid_token: str) -> None:
        self.valid_token = valid_token
        self.requests: list[httpx2.Request] = []

    @property
    def tokens(self) -> list[str]:
        return [
            request.headers["Authorization"].removeprefix("Bearer ")
            for request in self.requests
        ]

    def __call__(self, request: httpx2.Request) -> httpx2.Response:
        self.requests.append(request)
        if request.headers["Authorization"] != f"Bearer {self.valid_token}":
            return httpx2.Response(401, json={"code": "authentication_error"})
        return httpx2.Response(200, json={**PAGE, "results": []})


def make_http_client(auth: UploadcareOAuth, server: TokenServer) -> Client:
    return Client(auth=auth, transport=httpx2.MockTransport(server))


def test_sets_bearer_header_only():
    server = TokenServer("token")

    make_http_client(UploadcareOAuth("token"), server).get(URL)

    headers = server.requests[0].headers
    assert headers["Authorization"] == "Bearer token"
    # API specific headers are left to the client of each API.
    assert headers.get("Accept", "*/*") == "*/*"


@pytest.mark.parametrize("token", [None, "", "   ", 42])
def test_rejects_empty_token(token):
    with pytest.raises(ValueError):
        UploadcareOAuth(token)


def test_accepts_bytes_token():
    assert UploadcareOAuth(b"token").access_token == "token"


def test_set_access_token_replaces_token_for_following_requests():
    server = TokenServer("new")
    auth = UploadcareOAuth("old")
    client = make_http_client(auth, server)

    with pytest.raises(AuthenticationError):
        client.get(URL)

    assert auth.set_access_token("new") == "new"
    client.get(URL)

    assert auth.access_token == "new"
    assert server.tokens == ["old", "new"]


@pytest.mark.parametrize("token", [None, "", "   "])
def test_set_empty_access_token_keeps_old_one(token):
    auth = UploadcareOAuth("old")

    with pytest.raises(ValueError):
        auth.set_access_token(token)

    assert auth.access_token == "old"


def test_401_is_not_retried():
    server = TokenServer("new")
    client = make_http_client(UploadcareOAuth("old"), server)

    with pytest.raises(AuthenticationError):
        client.get(URL)

    assert server.tokens == ["old"]


# AccountProjectAPIClient


def test_project_client_set_access_token(make_project_client):
    server = TokenServer("new")
    projects = make_project_client(server, token="old")

    assert projects.set_access_token("new") == "new"
    assert list(projects.list_projects()) == []

    assert projects.auth.access_token == "new"
    assert server.tokens == ["new"]


def test_project_client_sends_json_accept_header(make_project_client):
    server = TokenServer("token")
    projects = make_project_client(server, token="token")

    list(projects.list_projects())

    assert server.requests[0].headers["Accept"] == "application/json"
    assert server.requests[0].headers["Authorization"] == "Bearer token"


# Uploadcare


FILE_UUID = "cdc00a7a-366f-4e0b-a942-9a7141b4004b"


class RecordingTransport:
    def __init__(self) -> None:
        self.requests: list[httpx2.Request] = []

    def __call__(self, request: httpx2.Request) -> httpx2.Response:
        self.requests.append(request)
        if request.url.path == "/multipart/start/":
            return httpx2.Response(
                200,
                json={
                    "uuid": FILE_UUID,
                    "parts": ["https://storage.example/part1?X-Amz=sig"],
                },
            )
        if request.url.path == "/from_url/status/":
            return httpx2.Response(200, json={"status": "progress"})
        if request.url.path == "/base/":
            return httpx2.Response(200, json={"file.txt": FILE_UUID})
        if request.url.path.startswith("/files/"):
            return httpx2.Response(200, json={"tags": []})
        return httpx2.Response(200, json={})


def test_uploadcare_keeps_key_pair_auth_without_oauth_token(make_uploadcare):
    transport = RecordingTransport()
    uploadcare = make_uploadcare(transport, oauth_token=None)

    uploadcare.tags_api.get(FILE_UUID)

    assert uploadcare.oauth is None
    assert isinstance(uploadcare.rest_client.auth, UploadcareAuth)
    headers = transport.requests[0].headers
    assert headers["Authorization"].startswith("Uploadcare demopublickey:")
    assert headers["Accept"] == "application/vnd.uploadcare-v0.7+json"


def test_uploadcare_set_access_token_requires_oauth(make_uploadcare):
    uploadcare = make_uploadcare(RecordingTransport(), oauth_token=None)

    with pytest.raises(ValueError):
        uploadcare.set_access_token("token")


def test_uploadcare_rejects_auth_class_with_oauth_token(make_uploadcare):
    with pytest.raises(ValueError, match="mutually exclusive"):
        make_uploadcare(
            RecordingTransport(),
            oauth_token="token",
            auth_class=UploadcareSimpleAuth,
        )


@pytest.mark.parametrize("token", [None, "", "  "])
def test_uploadcare_takes_auth_class_without_oauth_token(token, make_uploadcare):
    transport = RecordingTransport()
    uploadcare = make_uploadcare(
        transport, oauth_token=token, auth_class=UploadcareSimpleAuth
    )

    uploadcare.tags_api.get(FILE_UUID)

    assert (
        transport.requests[0].headers["Authorization"].startswith("Uploadcare.Simple ")
    )


def test_uploadcare_rest_api_uses_oauth_token(make_uploadcare):
    transport = RecordingTransport()
    uploadcare = make_uploadcare(transport, oauth_token="token")

    uploadcare.tags_api.get(FILE_UUID)

    headers = transport.requests[0].headers
    assert headers["Authorization"] == "Bearer token"
    # The REST API version is still requested.
    assert headers["Accept"] == "application/vnd.uploadcare-v0.7+json"


@pytest.mark.parametrize("oauth_token", ["token", None])
@pytest.mark.parametrize("method", ["GET", "PUT", "DELETE"])
def test_uploadcare_rest_api_bodyless_requests_are_json(
    method, oauth_token, make_uploadcare
):
    transport = RecordingTransport()
    uploadcare = make_uploadcare(transport, oauth_token=oauth_token)

    uploadcare.rest_client.request(method, f"files/{FILE_UUID}/storage/")

    assert transport.requests[0].headers["Content-Type"] == "application/json"


@pytest.mark.parametrize("auth_class", [UploadcareAuth, UploadcareSimpleAuth])
def test_key_pair_auth_leaves_content_type_to_the_client(auth_class):
    server = RecordingTransport()
    auth = auth_class("demopublickey", "demosecretkey", "0.7")
    client = Client(auth=auth, transport=httpx2.MockTransport(server))

    client.get(URL)

    assert "Content-Type" not in server.requests[0].headers


def test_uploadcare_key_pair_signature_covers_default_content_type(
    monkeypatch, make_uploadcare
):
    date = "Tue, 08 Dec 2026, 12:00:00 GMT"
    monkeypatch.setattr(UploadcareAuth, "_formated_date_time", lambda self: date)
    transport = RecordingTransport()
    uploadcare = make_uploadcare(transport, oauth_token=None)

    uploadcare.rest_client.put(f"files/{FILE_UUID}/storage/")

    request = transport.requests[0]
    sign_string = "\n".join(
        [
            "PUT",
            hashlib.md5(b"").hexdigest(),
            "application/json",
            date,
            f"/files/{FILE_UUID}/storage/",
        ]
    )
    signature = hmac.new(b"demosecretkey", sign_string.encode(), hashlib.sha1)
    assert request.headers["Content-Type"] == "application/json"
    assert request.headers["Authorization"] == (
        f"Uploadcare demopublickey:{signature.hexdigest()}"
    )


def test_uploadcare_rest_api_keeps_content_type_of_body(make_uploadcare):
    transport = RecordingTransport()
    uploadcare = make_uploadcare(transport, oauth_token="token")

    uploadcare.rest_client.post("webhooks/", data={"event": "file.uploaded"})

    assert transport.requests[0].headers["Content-Type"] == (
        "application/x-www-form-urlencoded"
    )


@pytest.mark.parametrize("oauth_token", ["token", None])
def test_uploadcare_upload_api_bodyless_requests_have_no_content_type(
    oauth_token, make_uploadcare
):
    transport = RecordingTransport()
    uploadcare = make_uploadcare(transport, oauth_token=oauth_token)

    uploadcare.upload_api.get_upload_from_url_status("some-token")

    assert "Content-Type" not in transport.requests[0].headers


def test_uploadcare_upload_api_uses_oauth_token(make_uploadcare):
    transport = RecordingTransport()
    uploadcare = make_uploadcare(transport, oauth_token="token")

    uploadcare.upload_api.get_upload_from_url_status("some-token")

    assert transport.requests[0].headers["Authorization"] == "Bearer token"


def test_uploadcare_cdn_never_gets_oauth_token(make_uploadcare):
    transport = RecordingTransport()
    uploadcare = make_uploadcare(transport, oauth_token="token")

    uploadcare.url_api._client.get(
        uploadcare.url_api._build_url(FILE_UUID, suffix="detect_faces/")
    )

    assert uploadcare.cdn_client.auth is None
    assert "Authorization" not in transport.requests[0].headers


def test_uploadcare_set_access_token_applies_to_rest_and_upload(make_uploadcare):
    transport = RecordingTransport()
    uploadcare = make_uploadcare(transport, oauth_token="old")

    assert uploadcare.set_access_token("new") == "new"
    uploadcare.tags_api.get(FILE_UUID)
    uploadcare.upload_api.get_upload_from_url_status("some-token")

    assert [r.headers["Authorization"] for r in transport.requests] == [
        "Bearer new",
        "Bearer new",
    ]


def test_multipart_chunks_never_get_oauth_token(make_uploadcare):
    transport = RecordingTransport()
    uploadcare = make_uploadcare(transport, oauth_token="token")

    uploadcare.upload_api.multipart_upload_chunk(
        "https://storage.example/part1?X-Amz=sig", b"chunk"
    )

    request = transport.requests[0]
    assert request.url.host == "storage.example"
    assert "Authorization" not in request.headers


def test_clients_do_not_read_token_from_env():
    # A token exported for one project must not override the key pair of
    # another. Settings are read at import time, hence a fresh interpreter.
    code = (
        "from pyuploadcare import AccountProjectAPIClient, Uploadcare\n"
        "print(Uploadcare(public_key='pub').oauth)\n"
        "try:\n"
        "    AccountProjectAPIClient()\n"
        "except TypeError:\n"
        "    print('token is required')\n"
    )
    env = {**os.environ, "UPLOADCARE_OAUTH_TOKEN": "token"}

    output = subprocess.run(
        [sys.executable, "-c", code],
        env=env,
        capture_output=True,
        text=True,
        check=True,
    ).stdout

    assert output.splitlines() == ["None", "token is required"]


@pytest.mark.parametrize("token", ["", " ", "\n"])
def test_uploadcare_treats_blank_oauth_token_as_none(token, make_uploadcare):
    transport = RecordingTransport()
    uploadcare = make_uploadcare(transport, oauth_token=token)

    uploadcare.tags_api.get(FILE_UUID)

    assert uploadcare.oauth is None
    headers = transport.requests[0].headers
    assert headers["Authorization"].startswith("Uploadcare demopublickey:")


@pytest.mark.parametrize(
    "env,expected",
    [
        (
            {"UPLOADCARE_API_BASE": "https://staging.example/"},
            "https://staging.example/",
        ),
        (
            {
                "UPLOADCARE_API_BASE": "https://staging.example/",
                "UPLOADCARE_PROJECT_API_BASE": "https://projects.example/",
            },
            "https://projects.example/",
        ),
    ],
)
def test_project_api_base_follows_api_base_env(env, expected):
    # Settings are read at import time, hence a fresh interpreter.
    code = (
        "from pyuploadcare import AccountProjectAPIClient, Uploadcare; "
        "print(AccountProjectAPIClient(token='t').api_base); "
        "print(Uploadcare(public_key='pub', oauth_token='t')"
        ".account_project_api.api_base)"
    )
    clean = {
        k: v
        for k, v in os.environ.items()
        if k not in ("UPLOADCARE_API_BASE", "UPLOADCARE_PROJECT_API_BASE")
    }

    output = subprocess.run(
        [sys.executable, "-c", code],
        env={**clean, **env},
        capture_output=True,
        text=True,
        check=True,
    ).stdout

    assert output.split() == [expected, expected]


def test_uploadcare_account_project_api_follows_api_base(make_uploadcare):
    server = TokenServer("token")
    uploadcare = make_uploadcare(
        server, oauth_token="token", api_base="https://staging.example/"
    )

    list(uploadcare.account_project_api.list_projects())

    assert server.requests[0].url.host == "staging.example"


def test_uploadcare_account_project_api_base_overrides_api_base(make_uploadcare):
    server = TokenServer("token")
    uploadcare = make_uploadcare(
        server,
        oauth_token="token",
        api_base="https://staging.example/",
        account_project_api_base="https://projects.example/",
    )

    list(uploadcare.account_project_api.list_projects())

    assert server.requests[0].url.host == "projects.example"


def test_sets_public_key_header_when_given():
    server = TokenServer("token")

    make_http_client(UploadcareOAuth("token", public_key="pub"), server).get(URL)

    headers = server.requests[0].headers
    assert headers["Authorization"] == "Bearer token"
    assert headers["X-Uploadcare-Pub-Key"] == "pub"


def test_project_client_sends_no_public_key_header(make_project_client):
    server = TokenServer("token")
    projects = make_project_client(server, token="token")

    list(projects.list_projects())

    assert "X-Uploadcare-Pub-Key" not in server.requests[0].headers


def test_uploadcare_rest_and_upload_send_public_key_header(make_uploadcare):
    transport = RecordingTransport()
    uploadcare = make_uploadcare(transport, oauth_token="token")

    uploadcare.tags_api.get(FILE_UUID)
    uploadcare.upload_api.get_upload_from_url_status("some-token")

    assert [r.headers["X-Uploadcare-Pub-Key"] for r in transport.requests] == [
        "demopublickey",
        "demopublickey",
    ]


def test_uploadcare_cdn_and_chunks_send_no_public_key_header(make_uploadcare):
    transport = RecordingTransport()
    uploadcare = make_uploadcare(transport, oauth_token="token")

    uploadcare.url_api._client.get(
        uploadcare.url_api._build_url(FILE_UUID, suffix="detect_faces/")
    )
    uploadcare.upload_api.multipart_upload_chunk(
        "https://storage.example/part1?X-Amz=sig", b"chunk"
    )

    for request in transport.requests:
        assert "X-Uploadcare-Pub-Key" not in request.headers


def test_uploadcare_key_pair_mode_sends_no_public_key_header(make_uploadcare):
    transport = RecordingTransport()
    uploadcare = make_uploadcare(transport, oauth_token=None)

    uploadcare.tags_api.get(FILE_UUID)

    assert "X-Uploadcare-Pub-Key" not in transport.requests[0].headers


def upload_one(uploadcare: Uploadcare) -> None:
    file_object = io.BytesIO(b"content")
    file_object.name = "file.txt"
    uploadcare.upload_files([file_object])


@pytest.mark.parametrize("secret_key", ["demosecretkey", None])
def test_uploadcare_oauth_uploads_are_not_signed(secret_key, make_uploadcare):
    transport = RecordingTransport()
    uploadcare = make_uploadcare(
        transport, secret_key=secret_key, signed_uploads=True, oauth_token="token"
    )

    upload_one(uploadcare)

    request = transport.requests[0]
    body = request.content.decode()
    assert request.headers["Authorization"] == "Bearer token"
    assert 'name="signature"' not in body
    assert 'name="expire"' not in body
    assert 'name="UPLOADCARE_PUB_KEY"' in body


def test_uploadcare_key_pair_uploads_are_still_signed(make_uploadcare):
    transport = RecordingTransport()
    uploadcare = make_uploadcare(transport, signed_uploads=True, oauth_token=None)

    upload_one(uploadcare)

    body = transport.requests[0].content.decode()
    assert 'name="signature"' in body
    assert 'name="expire"' in body


def test_uploadcare_rest_api_needs_no_secret_key_with_oauth(make_uploadcare):
    transport = RecordingTransport()
    uploadcare = make_uploadcare(transport, secret_key=None, oauth_token="token")

    uploadcare.tags_api.get(FILE_UUID)

    assert transport.requests[0].headers["Authorization"] == "Bearer token"


# Uploadcare.account_project_api


def test_uploadcare_account_project_api_requires_oauth(make_uploadcare):
    uploadcare = make_uploadcare(RecordingTransport(), oauth_token=None)

    with pytest.raises(ValueError):
        uploadcare.account_project_api


def test_uploadcare_account_project_api_is_created_on_first_use(make_uploadcare):
    uploadcare = make_uploadcare(RecordingTransport(), oauth_token="token")

    assert uploadcare._account_project_api is None
    assert uploadcare.account_project_api is uploadcare.account_project_api


def test_uploadcare_account_project_api_gets_a_token_set_before_first_use(
    make_uploadcare,
):
    server = TokenServer("token2")
    uploadcare = make_uploadcare(server, oauth_token="token1")

    uploadcare.set_access_token("token2")
    uploadcare.account_project_api.count_projects()

    assert server.tokens == ["token2"]


def test_uploadcare_account_project_api_uses_oauth_token_without_public_key(
    make_uploadcare,
):
    server = TokenServer("token")
    uploadcare = make_uploadcare(
        server,
        oauth_token="token",
        account_project_api_base="https://projects.example/",
    )
    projects = uploadcare.account_project_api

    assert list(projects.list_projects()) == []

    request = server.requests[0]
    assert request.url.host == "projects.example"
    assert request.headers["Authorization"] == "Bearer token"
    assert request.headers["Accept"] == "application/json"
    assert "X-Uploadcare-Pub-Key" not in request.headers


def test_uploadcare_set_access_token_applies_to_account_project_api(make_uploadcare):
    server = TokenServer("new")
    transport = RecordingTransport()

    def route(request: httpx2.Request) -> httpx2.Response:
        if request.url.host == "projects.example":
            return server(request)
        return transport(request)

    uploadcare = make_uploadcare(
        route, oauth_token="old", account_project_api_base="https://projects.example/"
    )
    projects = uploadcare.account_project_api

    assert uploadcare.set_access_token("new") == "new"
    uploadcare.tags_api.get(FILE_UUID)
    list(projects.list_projects())

    assert transport.requests[0].headers["Authorization"] == "Bearer new"
    assert server.tokens == ["new"]


@pytest.mark.parametrize(
    "replace",
    [
        lambda uploadcare: uploadcare.set_access_token("new"),
        lambda uploadcare: uploadcare.oauth.set_access_token("new"),
        lambda uploadcare: uploadcare.account_project_api.set_access_token("new"),
    ],
    ids=["uploadcare", "oauth", "account_project_api"],
)
def test_uploadcare_token_is_one_for_all_clients(replace, make_uploadcare):
    server = TokenServer("new")
    transport = RecordingTransport()

    def route(request: httpx2.Request) -> httpx2.Response:
        if request.url.host == "projects.example":
            return server(request)
        return transport(request)

    uploadcare = make_uploadcare(
        route, oauth_token="old", account_project_api_base="https://projects.example/"
    )

    replace(uploadcare)
    uploadcare.tags_api.get(FILE_UUID)
    upload_one(uploadcare)
    list(uploadcare.account_project_api.list_projects())

    assert [r.headers["Authorization"] for r in transport.requests] == [
        "Bearer new",
        "Bearer new",
    ]
    assert server.tokens == ["new"]


def test_access_token_can_be_shared_between_clients(make_project_client):
    server = TokenServer("new")
    token = AccessToken("old")
    first = make_project_client(server, token=token)
    second = make_project_client(server, token=token)

    first.set_access_token("new")
    list(second.list_projects())

    assert second.auth.access_token == "new"
    assert server.tokens == ["new"]


# Shared transport


def test_uploadcare_clients_share_given_transport():
    recorder = RecordingTransport()
    shared = httpx2.MockTransport(recorder)

    first = Uploadcare(public_key="pub1", oauth_token="token1", transport=shared)
    second = Uploadcare(public_key="pub2", oauth_token="token2", transport=shared)

    for uploadcare in (first, second):
        for client in (
            uploadcare.rest_client,
            uploadcare.upload_client,
            uploadcare.cdn_client,
            uploadcare.account_project_api.http_client,
        ):
            assert client._transport is shared

    first.tags_api.get(FILE_UUID)
    second.tags_api.get(FILE_UUID)
    first.account_project_api.get_project("pub1")

    assert [r.headers["Authorization"] for r in recorder.requests] == [
        "Bearer token1",
        "Bearer token2",
        "Bearer token1",
    ]
    assert recorder.requests[-1].url.path == "/projects/pub1/"
    assert "X-Uploadcare-Pub-Key" not in recorder.requests[-1].headers


def test_project_client_uses_given_transport():
    server = TokenServer("token")
    shared = httpx2.MockTransport(server)

    projects = AccountProjectAPIClient(token="token", transport=shared)

    assert projects.http_client._transport is shared
    assert list(projects.list_projects()) == []
    assert server.tokens == ["token"]
