"""Tests for ``AccountProjectAPIClient``.

Requests go through the real HTTP client stack with a mocked transport, so
the tests check URLs, methods, headers, bodies and error handling as sent.
"""

import json
from copy import deepcopy
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx2
import pytest
from pydantic import ValidationError

from pyuploadcare import (
    AccountProjectAPIClient,
    AdaptiveBitrateStreamingFeature,
    AdaptiveBitrateStreamingProfile,
    AdaptiveBitrateStreamingProfiles,
    AdaptiveBitrateStreamingResolution,
    AutoModeration,
    ModerationThreshold,
    ModerationThresholdInfo,
    Project,
    ProjectFeature,
    ProjectFeatures,
    ProjectFeaturesInfo,
    ProjectUpdate,
    UnsafeContentDetectionFeature,
    UploadsFeature,
    UploadsFeatureInfo,
    UsageMetricName,
)
from pyuploadcare.exceptions import (
    APIError,
    AuthenticationError,
    InvalidParamError,
    InvalidRequestError,
    PermissionDeniedError,
    ThrottledRequestError,
)


API_BASE = "https://api.uploadcare.com/"
TOKEN = "test-project-api-token"
PUB_KEY = "a1dddc498fb8a82c6276"

PROJECT_JSON: dict[str, Any] = {
    "pub_key": PUB_KEY,
    "name": "Production",
    "is_blocked": False,
    "is_search_index_allowed": False,
    "is_shared_project": False,
    "features": {
        "gif_to_video_conversion": {"is_enabled": True},
        "mime_type_filtering": {
            "mime_types": ["image/jpeg"],
            "is_enabled": False,
        },
        "team_members": {"team_size": 2},
        "uploads": {
            "filesize_limit": None,
            "autostore": True,
            "image_resolution_limit": 75000000,
            "is_signed_upload_enabled": False,
        },
        "video_processing": {"is_enabled": True},
        "malware_protection": {"is_enabled": True},
        "svg_validation": {"is_enabled": False},
        "unsafe_content_detection": {
            "is_enabled": True,
            "auto_moderation": "disabled",
        },
        "adaptive_bitrate_streaming": {
            "is_enabled": False,
            "profiles": {"h264": {"resolutions": ["360p", "720p", "1080p"]}},
        },
        "document_conversion": {"is_enabled": True},
        "exif_metadata_removal": {"is_enabled": False},
        "ai_operations": {"is_enabled": False},
        # A feature unknown to this SDK version must not break parsing.
        "brand_new_feature": {"is_enabled": True},
    },
}


class FakeServer:
    """Answers requests from a queue and records them."""

    def __init__(self) -> None:
        self.requests: list[httpx2.Request] = []
        self._responses: list[tuple[int, Any, dict[str, str]]] = []

    def respond(
        self,
        status: int = 200,
        payload: Any = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        self._responses.append((status, payload, headers or {}))

    def __call__(self, request: httpx2.Request) -> httpx2.Response:
        self.requests.append(request)
        status, payload, headers = self._responses.pop(0)
        if payload is None:
            return httpx2.Response(status, headers=headers)
        return httpx2.Response(status, json=payload, headers=headers)

    @property
    def last(self) -> httpx2.Request:
        return self.requests[-1]

    def last_json(self) -> Any:
        return json.loads(self.last.content)


def query(request: httpx2.Request) -> dict[str, list[str]]:
    return parse_qs(urlsplit(str(request.url)).query)


def url_without_query(request: httpx2.Request) -> str:
    split = urlsplit(str(request.url))
    return f"{split.scheme}://{split.netloc}{split.path}"


@pytest.fixture
def server() -> FakeServer:
    return FakeServer()


@pytest.fixture
def make_client(server: FakeServer, make_project_client):
    def factory(**kwargs) -> AccountProjectAPIClient:
        kwargs.setdefault("api_base", API_BASE)
        return make_project_client(server, token=TOKEN, **kwargs)

    return factory


@pytest.fixture
def client(make_client) -> AccountProjectAPIClient:
    return make_client()


def page(results, next_=None, total=None, per_page=20):
    return {
        "next": next_,
        "previous": None,
        "total": len(results) if total is None else total,
        "per_page": per_page,
        "results": results,
    }


# Client and auth


@pytest.mark.parametrize("token", [None, "", "  ", b""])
def test_token_must_be_non_empty(token):
    with pytest.raises(ValueError):
        AccountProjectAPIClient(token=token)


def test_requests_carry_bearer_token_and_json_headers(client, server):
    server.respond(payload=PROJECT_JSON)

    client.get_project(PUB_KEY)

    headers = server.last.headers
    assert headers["Authorization"] == f"Bearer {TOKEN}"
    assert headers["Accept"] == "application/json"
    # There is no project key to report in the user agent.
    assert headers["User-Agent"].startswith("PyUploadcare/")
    assert "/None" not in headers["User-Agent"]


def test_custom_api_base_with_path(server, make_client):
    client = make_client(api_base="http://localhost:8000/apps/api/project-api/v1/")
    server.respond(payload=PROJECT_JSON)

    client.get_project(PUB_KEY)

    assert str(server.last.url) == (
        f"http://localhost:8000/apps/api/project-api/v1/projects/{PUB_KEY}/"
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
def test_error_statuses(client, server, status, error):
    server.respond(status, {"message": "nope", "code": "some_error"})

    with pytest.raises(error):
        client.get_project(PUB_KEY)


def test_throttled_request_is_retried(server, make_client, monkeypatch):
    monkeypatch.setattr("pyuploadcare.api.client.time.sleep", lambda _: None)
    client = make_client(retry_throttled=1)
    server.respond(429, {"code": "throttled_error"}, {"Retry-After": "1"})
    server.respond(payload=PROJECT_JSON)

    project = client.get_project(PUB_KEY)

    assert project.pub_key == PUB_KEY
    assert len(server.requests) == 2


# Projects


def test_get_project(client, server):
    server.respond(payload=PROJECT_JSON)

    project = client.get_project(PUB_KEY)

    assert server.last.method == "GET"
    assert str(server.last.url) == f"{API_BASE}projects/{PUB_KEY}/"
    assert isinstance(project, Project)
    assert project.name == "Production"
    features = project.features
    assert features is not None
    assert features.uploads is not None
    assert features.uploads.filesize_limit is None
    assert features.uploads.autostore is True
    assert features.team_members is not None
    assert features.team_members.team_size == 2
    abs_feature = features.adaptive_bitrate_streaming
    assert abs_feature is not None
    assert abs_feature.profiles is not None
    assert abs_feature.profiles.h264 is not None
    assert abs_feature.profiles.h264.resolutions == ["360p", "720p", "1080p"]


def test_get_project_accepts_project_instance(client, server):
    server.respond(payload=PROJECT_JSON)

    client.get_project(Project(pub_key=PUB_KEY))

    assert str(server.last.url) == f"{API_BASE}projects/{PUB_KEY}/"


@pytest.mark.parametrize(
    "pub_key", ["", "../secrets", "key/other", "key?x=1", "https://evil"]
)
def test_invalid_pub_key_is_rejected(client, server, pub_key):
    with pytest.raises(InvalidParamError):
        client.get_project(pub_key)

    assert server.requests == []


def test_list_projects_follows_next(client, server):
    server.respond(
        payload=page(
            [{"pub_key": "a"}, {"pub_key": "b"}],
            next_=f"{API_BASE}projects/?from=b&limit=2",
            total=3,
        )
    )
    server.respond(payload=page([{"pub_key": "c"}], total=3))

    projects = list(client.list_projects(request_limit=2))

    assert [p.pub_key for p in projects] == ["a", "b", "c"]
    assert query(server.requests[0]) == {"limit": ["2"]}
    assert query(server.requests[1]) == {"from": ["b"], "limit": ["2"]}


def test_list_projects_limit_stops_early(client, server):
    server.respond(
        payload=page(
            [{"pub_key": "a"}, {"pub_key": "b"}],
            next_=f"{API_BASE}projects/?from=b",
        )
    )

    projects = list(client.list_projects(limit=1))

    assert [p.pub_key for p in projects] == ["a"]
    assert len(server.requests) == 1


def test_list_projects_refuses_foreign_next(client, server):
    server.respond(
        payload=page([{"pub_key": "a"}], next_="https://evil.example/projects/")
    )

    with pytest.raises(InvalidRequestError):
        list(client.list_projects())

    assert len(server.requests) == 1


@pytest.mark.parametrize("request_limit", [0, 101, True, "10"])
def test_list_projects_validates_request_limit(client, request_limit):
    with pytest.raises(InvalidParamError):
        client.list_projects(request_limit=request_limit)


def test_list_projects_page_returns_one_page(client, server):
    next_url = f"{API_BASE}projects/?from=b&limit=2"
    server.respond(
        payload=page(
            [{"pub_key": "a"}, {"pub_key": "b"}],
            next_=next_url,
            total=3,
            per_page=2,
        )
    )

    response = client.list_projects_page(request_limit=2)

    assert [p.pub_key for p in response.results] == ["a", "b"]
    assert response.next == next_url
    assert response.previous is None
    assert response.total == 3
    assert response.per_page == 2
    assert len(server.requests) == 1
    assert url_without_query(server.last) == f"{API_BASE}projects/"
    assert query(server.last) == {"limit": ["2"]}


@pytest.mark.parametrize("request_limit", [0, 101, True, "10"])
def test_list_projects_page_validates_request_limit(client, request_limit):
    with pytest.raises(InvalidParamError):
        client.list_projects_page(request_limit=request_limit)


@pytest.mark.parametrize(
    "next_url",
    [
        f"{API_BASE}projects/?from=b&limit=2",
        "HTTPS://API.uploadcare.com:443/projects/?from=b&limit=2",
        "/projects/?from=b&limit=2",
        "projects/?from=b&limit=2",
    ],
)
def test_fetch_projects_page(client, server, next_url):
    server.respond(payload=page([{"pub_key": "c"}], total=3))

    response = client.fetch_projects_page(next_url)

    assert [p.pub_key for p in response.results] == ["c"]
    assert url_without_query(server.last) == f"{API_BASE}projects/"
    assert query(server.last) == {"from": ["b"], "limit": ["2"]}


def test_fetch_projects_page_resolves_against_api_base_with_path(server, make_client):
    api_base = "http://localhost:8000/apps/api/project-api/v1/"
    client = make_client(api_base=api_base)
    server.respond(payload=page([{"pub_key": "c"}]))

    client.fetch_projects_page("projects/?from=b")

    assert str(server.last.url) == f"{api_base}projects/?from=b"


@pytest.mark.parametrize(
    "next_url",
    [
        "https://evil.example/projects/",
        "//evil.example/projects/",
        "http://api.uploadcare.com/projects/",
        "https://api.uploadcare.com:8443/projects/",
    ],
)
def test_fetch_projects_page_refuses_foreign_origin(client, server, next_url):
    with pytest.raises(InvalidRequestError, match="refusing to follow"):
        client.fetch_projects_page(next_url)

    assert server.requests == []


@pytest.mark.parametrize("next_url", ["", None, 42])
def test_fetch_projects_page_requires_url(client, server, next_url):
    with pytest.raises(InvalidParamError):
        client.fetch_projects_page(next_url)

    assert server.requests == []


def test_count_projects(client, server):
    server.respond(payload=page([{"pub_key": "a"}], total=42, per_page=1))

    assert client.count_projects() == 42
    assert query(server.last) == {"limit": ["1"]}


def test_create_project_sends_only_passed_fields(client, server):
    server.respond(payload=PROJECT_JSON)

    project = client.create_project(
        "Production",
        features=ProjectFeatures(uploads=UploadsFeature(autostore=False)),
    )

    assert server.last.method == "POST"
    assert str(server.last.url) == f"{API_BASE}projects/"
    assert server.last.headers["Content-Type"] == "application/json"
    assert server.last_json() == {
        "name": "Production",
        "features": {"uploads": {"autostore": False}},
    }
    assert project.pub_key == PUB_KEY


def test_create_project_requires_name(client, server):
    with pytest.raises(InvalidParamError):
        client.projects_api.create({"is_blocked": False})

    assert server.requests == []


def test_update_project_is_partial_post(client, server):
    server.respond(payload=PROJECT_JSON)

    client.update_project(
        PUB_KEY,
        is_search_index_allowed=True,
        features={
            "uploads": {"filesize_limit": None},
            "svg_validation": {"is_enabled": True},
        },
    )

    assert server.last.method == "POST"
    assert str(server.last.url) == f"{API_BASE}projects/{PUB_KEY}/"
    # An explicit `None` resets the limit to the plan's value and is sent.
    assert server.last_json() == {
        "is_search_index_allowed": True,
        "features": {
            "uploads": {"filesize_limit": None},
            "svg_validation": {"is_enabled": True},
        },
    }


@pytest.mark.parametrize("as_dict", [False, True])
def test_uploads_limits_are_in_bytes_and_pixels(client, server, as_dict):
    server.respond(
        payload={
            **PROJECT_JSON,
            "features": {
                "uploads": {
                    "filesize_limit": 20_000_000,
                    "image_resolution_limit": 50_000_000,
                }
            },
        }
    )

    features = ProjectFeatures(
        uploads=UploadsFeature(
            filesize_limit=10_000_000, image_resolution_limit=25_000_000
        )
    )
    project = client.update_project(
        PUB_KEY,
        features=(features.model_dump(exclude_unset=True) if as_dict else features),
    )

    assert server.last_json() == {
        "features": {
            "uploads": {
                "filesize_limit": 10_000_000,
                "image_resolution_limit": 25_000_000,
            }
        },
    }
    assert project.features is not None
    assert project.features.uploads is not None
    assert project.features.uploads.filesize_limit == 20_000_000
    assert project.features.uploads.image_resolution_limit == 50_000_000


@pytest.mark.parametrize("model", [UploadsFeature, UploadsFeatureInfo])
@pytest.mark.parametrize("mode", ["validation", "serialization"])
def test_uploads_schema_keeps_the_api_field_names(model, mode):
    properties = model.model_json_schema(mode=mode)["properties"]

    assert set(properties) == {
        "filesize_limit",
        "autostore",
        "image_resolution_limit",
        "is_signed_upload_enabled",
    }


@pytest.mark.parametrize("field", ["filesize_limit", "image_resolution_limit"])
@pytest.mark.parametrize(
    "value",
    ["1000000", 1e6, 0, 999_999, 1_500_000, 1_500_000.0, 100_000_000, -1_000_000],
)
def test_uploads_limits_in_response_are_kept_as_is(client, server, field, value):
    # A plan limit, returned when the project has none, need not be a whole
    # megabyte, and a higher-tier plan may exceed the request maximum.
    server.respond(
        payload={
            **PROJECT_JSON,
            "features": {"uploads": {field: value}},
        }
    )

    project = client.get_project(PUB_KEY)

    assert getattr(project.features.uploads, field) == int(value)


@pytest.mark.parametrize("field", ["filesize_limit", "image_resolution_limit"])
@pytest.mark.parametrize("value", ["ten", 1.5, [1]])
def test_uploads_limits_in_response_must_be_integers(client, server, field, value):
    server.respond(
        payload={
            **PROJECT_JSON,
            "features": {"uploads": {field: value}},
        }
    )

    with pytest.raises(ValidationError):
        client.get_project(PUB_KEY)


def test_upload_limits_survive_get_update_round_trip(client, server):
    server.respond(
        payload={
            **PROJECT_JSON,
            "features": {"uploads": {"filesize_limit": 20_000_000}},
        }
    )
    server.respond(payload=PROJECT_JSON)
    uploads = client.get_project(PUB_KEY).features.uploads

    client.update_project(
        PUB_KEY,
        features=ProjectFeatures(
            uploads=UploadsFeature(filesize_limit=uploads.filesize_limit)
        ),
    )

    assert server.last_json() == {
        "features": {"uploads": {"filesize_limit": 20_000_000}}
    }


def test_project_roundtrip_without_mutating_response():
    raw = deepcopy(PROJECT_JSON)
    original = deepcopy(raw)
    project = Project.model_validate(raw)

    assert raw == original
    assert Project.model_validate_json(project.model_dump_json()) == project
    assert project.features is not None
    assert project.features.uploads is not None
    assert project.features.uploads.image_resolution_limit == 75_000_000


@pytest.mark.parametrize(
    "uploads",
    [
        {},
        {"autostore": False},
        {"filesize_limit": None, "image_resolution_limit": None},
        {"filesize_limit": 1_000_000, "image_resolution_limit": 75_000_000},
    ],
)
def test_create_project_upload_limits(client, server, uploads):
    server.respond(payload=PROJECT_JSON)

    client.create_project("Test", features={"uploads": uploads})

    assert server.last_json() == {
        "name": "Test",
        "features": {"uploads": uploads},
    }


@pytest.mark.parametrize("field", ["filesize_limit", "image_resolution_limit"])
@pytest.mark.parametrize("value", [True, False, 1.5, 1.0, "10"])
def test_upload_limits_require_integers(client, server, field, value):
    with pytest.raises(InvalidParamError):
        client.update_project(PUB_KEY, features={"uploads": {field: value}})

    assert server.requests == []


def test_update_project_sends_project_update(client, server):
    server.respond(payload=PROJECT_JSON)

    client.projects_api.update(
        PUB_KEY,
        ProjectUpdate(
            name="Renamed",
            features=ProjectFeatures(
                video_processing=ProjectFeature(is_enabled=False),
            ),
        ),
    )

    assert server.last_json() == {
        "name": "Renamed",
        "features": {"video_processing": {"is_enabled": False}},
    }


@pytest.mark.parametrize(
    "data",
    [
        {"pub_key": PUB_KEY, "name": "Renamed"},
        {"is_shared_project": False},
        {"features": {"team_members": {"team_size": 3}}},
    ],
)
def test_update_project_rejects_read_only_fields(client, server, data):
    with pytest.raises(InvalidParamError):
        client.projects_api.update(PUB_KEY, data)

    assert server.requests == []


def test_update_project_rejects_project_from_response(client, server):
    server.respond(payload=PROJECT_JSON)
    project = client.get_project(PUB_KEY)

    with pytest.raises(InvalidParamError, match="ProjectUpdate"):
        client.projects_api.update(PUB_KEY, project)  # type: ignore[arg-type]
    with pytest.raises(InvalidParamError):
        client.update_project(
            PUB_KEY,
            features=project.features,  # type: ignore[arg-type]
        )

    assert len(server.requests) == 1


def test_update_project_adaptive_bitrate_streaming_profiles(client, server):
    server.respond(payload=PROJECT_JSON)
    resolution = AdaptiveBitrateStreamingResolution

    client.update_project(
        PUB_KEY,
        features=ProjectFeatures(
            adaptive_bitrate_streaming=AdaptiveBitrateStreamingFeature(
                is_enabled=True,
                profiles=AdaptiveBitrateStreamingProfiles(
                    h264=AdaptiveBitrateStreamingProfile(
                        resolutions=[resolution.R360P, resolution.R720P]
                    ),
                    h265=AdaptiveBitrateStreamingProfile(
                        resolutions=[resolution.R2160P]
                    ),
                ),
            )
        ),
    )

    assert server.last_json() == {
        "features": {
            "adaptive_bitrate_streaming": {
                "is_enabled": True,
                "profiles": {
                    "h264": {"resolutions": ["360p", "720p"]},
                    "h265": {"resolutions": ["2160p"]},
                },
            }
        }
    }


@pytest.mark.parametrize(
    "features",
    [
        {"uploads": {"autostor": False}},  # misspelled key
        {"no_such_feature": {"is_enabled": True}},
        {"uploads": {"image_resolution_limit": 0}},  # below 1 megapixel
        {"uploads": {"image_resolution_limit": 76_000_000}},  # above 75 megapixels
        {"uploads": {"image_resolution_limit": 1_500_000}},  # not whole megapixels
        {"uploads": {"filesize_limit": -1_000_000}},  # below the minimum
        {"uploads": {"filesize_limit": 1_500_000}},  # not whole megabytes
        # Megapixels instead of pixels.
        {"uploads": {"image_resolution_limit": 25}},
        # Duplicate resolutions.
        {
            "adaptive_bitrate_streaming": {
                "profiles": {"h264": {"resolutions": ["720p", "720p"]}}
            }
        },
        # No resolution of 360p or higher across the profiles.
        {
            "adaptive_bitrate_streaming": {
                "profiles": {"h264": {"resolutions": ["240p"]}}
            }
        },
        {
            "adaptive_bitrate_streaming": {
                "profiles": {
                    "h264": {"resolutions": ["240p"]},
                    "h265": {"resolutions": ["240p"]},
                }
            }
        },
        # Values outside the API's enums.
        {"unsafe_content_detection": {"auto_moderation": "bogus"}},
        {
            "adaptive_bitrate_streaming": {
                "profiles": {"h264": {"resolutions": ["720p", "999p"]}}
            }
        },
    ],
)
def test_update_project_rejects_invalid_features(client, server, features):
    with pytest.raises(InvalidParamError):
        client.update_project(PUB_KEY, features=features)

    assert server.requests == []


@pytest.mark.parametrize(
    ("model", "fields"),
    [
        # Misspelled `uploads`.
        (ProjectFeatures, {"upload": {"autostore": False}}),
        (UploadsFeature, {"autostor": False}),
        (ProjectFeature, {"is_enabld": True}),
        (ProjectUpdate, {"nam": "x"}),
        (
            AdaptiveBitrateStreamingProfiles,
            {"h264": {"resolutions": ["720p"]}, "h266": None},
        ),
        (
            ModerationThreshold,
            {"category_id": 4, "threshold_percentage": "1", "extra": 1},
        ),
    ],
)
def test_request_models_reject_unknown_fields(model, fields):
    with pytest.raises(ValidationError, match="extra_forbidden|Extra inputs"):
        model(**fields)


def test_responses_ignore_unknown_fields_at_any_depth(client, server):
    server.respond(
        payload={
            **PROJECT_JSON,
            "new_top_level": 1,
            "features": {
                **PROJECT_JSON["features"],
                "uploads": {"autostore": True, "new_upload_setting": 1},
                "adaptive_bitrate_streaming": {
                    "is_enabled": True,
                    "new_flag": True,
                    "profiles": {
                        "h264": {"resolutions": ["720p"], "new": 1},
                    },
                },
            },
        }
    )

    project = client.get_project(PUB_KEY)

    assert project.features is not None
    assert project.features.uploads is not None
    assert project.features.uploads.autostore is True


def test_moderation_thresholds_response_ignores_unknown_fields(client, server):
    server.respond(
        payload={
            "thresholds": [
                {
                    "category_id": 4,
                    "file_type": "image",
                    "threshold_percentage": "37.00",
                    "new_field": 1,
                }
            ],
            "new_top_level": 1,
        }
    )

    thresholds = client.get_moderation_thresholds(PUB_KEY)

    assert thresholds[0].category_id == 4


@pytest.mark.parametrize(
    "profiles",
    [
        {},  # no h264
        {"h265": {"resolutions": ["720p"]}},
        {"h264": {"resolutions": []}},
        {"h264": {}},
        {"h264": {"resolutions": [f"{n}p" for n in range(9)]}},  # over 8
    ],
)
def test_responses_are_not_held_to_request_constraints(client, server, profiles):
    server.respond(
        payload={
            **PROJECT_JSON,
            "features": {
                "uploads": {"image_resolution_limit": 100_000_000},
                "adaptive_bitrate_streaming": {
                    "is_enabled": True,
                    "profiles": profiles,
                },
            },
        }
    )

    project = client.get_project(PUB_KEY)

    features = project.features
    assert isinstance(features, ProjectFeaturesInfo)
    assert features.uploads is not None
    assert features.uploads.image_resolution_limit == 100_000_000
    assert features.adaptive_bitrate_streaming is not None
    assert features.adaptive_bitrate_streaming.profiles is not None


@pytest.mark.parametrize("percentage", ["30.125", "150", "-1"])
def test_moderation_thresholds_response_is_not_held_to_request_constraints(
    client, server, percentage
):
    server.respond(
        payload={"thresholds": [{"category_id": 4, "threshold_percentage": percentage}]}
    )

    thresholds = client.get_moderation_thresholds(PUB_KEY)

    assert thresholds[0].threshold_percentage == Decimal(percentage)


def _properties(schema: dict[str, Any], model: str) -> dict[str, Any]:
    return schema["$defs"][model]["properties"]


def test_response_schema_has_no_request_constraints():
    # Tools validate responses against this schema, so it must accept
    # whatever the server returns.
    schema = Project.model_json_schema(mode="serialization")
    uploads = _properties(schema, "UploadsFeatureInfo")
    profiles = schema["$defs"]["AdaptiveBitrateStreamingProfilesInfo"]
    profile = _properties(schema, "AdaptiveBitrateStreamingProfileInfo")

    assert "maximum" not in json.dumps(schema)
    assert "minimum" not in json.dumps(schema)
    assert "minItems" not in json.dumps(schema)
    assert "required" not in profiles
    assert uploads["image_resolution_limit"]["anyOf"][0] == {"type": "integer"}
    assert "required" not in schema["$defs"]["AdaptiveBitrateStreamingProfileInfo"]
    assert profile["resolutions"]["anyOf"][0]["type"] == "array"

    threshold = ModerationThresholdInfo.model_json_schema(mode="serialization")
    assert "maximum" not in json.dumps(threshold)
    assert "minimum" not in json.dumps(threshold)


def test_request_schema_has_the_constraints():
    schema = ProjectUpdate.model_json_schema()
    uploads = _properties(schema, "UploadsFeature")
    profile = _properties(schema, "AdaptiveBitrateStreamingProfile")
    limit = uploads["image_resolution_limit"]["anyOf"][0]
    filesize = uploads["filesize_limit"]["anyOf"][0]

    assert limit["maximum"] == 75_000_000
    assert limit["minimum"] == 1_000_000
    assert limit["multipleOf"] == 1_000_000
    assert filesize["minimum"] == 0
    assert filesize["multipleOf"] == 1_000_000
    assert schema["$defs"]["AdaptiveBitrateStreamingProfiles"]["required"] == ["h264"]
    assert profile["resolutions"]["minItems"] == 1
    assert profile["resolutions"]["maxItems"] == 8
    assert profile["resolutions"]["uniqueItems"] is True
    # Read-only fields are not part of a request.
    assert "pub_key" not in schema["properties"]
    assert "is_shared_project" not in schema["properties"]
    assert "team_members" not in schema["$defs"]["ProjectFeatures"]["properties"]

    threshold = ModerationThreshold.model_json_schema()
    assert "created_at" not in threshold["properties"]
    assert "threshold_percentage" in threshold["required"]


@pytest.mark.parametrize(
    "features",
    [
        None,
        {},
        ProjectFeatures(),
        {"uploads": {}},
        ProjectFeatures(uploads=UploadsFeature()),
    ],
)
def test_update_project_requires_changes(client, server, features):
    with pytest.raises(InvalidParamError, match="nothing to update"):
        client.update_project(PUB_KEY, features=features)

    assert server.requests == []


def test_update_project_sends_a_limit_reset(client, server):
    server.respond(payload=PROJECT_JSON)

    client.update_project(PUB_KEY, features={"uploads": {"filesize_limit": None}})

    assert server.last_json() == {"features": {"uploads": {"filesize_limit": None}}}


def test_update_project_sends_enum_values(client, server):
    server.respond(payload=PROJECT_JSON)

    client.update_project(
        PUB_KEY,
        features=ProjectFeatures(
            unsafe_content_detection=UnsafeContentDetectionFeature(
                auto_moderation=AutoModeration.REMOVE_FILES
            ),
            adaptive_bitrate_streaming=AdaptiveBitrateStreamingFeature(
                profiles=AdaptiveBitrateStreamingProfiles(
                    h264=AdaptiveBitrateStreamingProfile(
                        resolutions=[
                            AdaptiveBitrateStreamingResolution.R360P,
                            "720p",
                        ]
                    )
                )
            ),
        ),
    )

    assert server.last_json() == {
        "features": {
            "unsafe_content_detection": {"auto_moderation": "remove_files"},
            "adaptive_bitrate_streaming": {
                "profiles": {"h264": {"resolutions": ["360p", "720p"]}}
            },
        }
    }


def test_delete_project(client, server):
    server.respond(204)

    assert client.delete_project(PUB_KEY) is None

    assert server.last.method == "DELETE"
    assert str(server.last.url) == f"{API_BASE}projects/{PUB_KEY}/"


# Usage


def test_get_usage(client, server):
    server.respond(
        payload={
            "units": {
                "traffic": "bytes",
                "storage": "bytes",
                "operations": "operations",
            },
            "data": [
                {
                    "date": "2025-03-01",
                    "traffic": 123456,
                    "storage": 2048,
                    "operations": 10,
                }
            ],
        }
    )

    usage = client.get_usage(
        PUB_KEY,
        datetime(2025, 3, 1, tzinfo=timezone.utc),
        datetime(2025, 3, 2, tzinfo=timezone.utc),
    )

    assert url_without_query(server.last) == (f"{API_BASE}projects/{PUB_KEY}/usage/")
    assert query(server.last) == {"from": ["2025-03-01"], "to": ["2025-03-02"]}
    assert usage.units["traffic"] == "bytes"
    assert usage.data[0].date == date(2025, 3, 1)
    assert usage.data[0].traffic == 123456


@pytest.mark.parametrize(
    "metric", [UsageMetricName.TRAFFIC, "traffic"], ids=["enum", "str"]
)
def test_get_usage_metric(client, server, metric):
    server.respond(
        payload={
            "metric": "traffic",
            "unit": "bytes",
            "data": [{"date": "2025-03-01", "value": 123456}],
        }
    )

    usage = client.get_usage_metric(
        PUB_KEY,
        metric,
        datetime(2025, 3, 1, 12, 0, tzinfo=timezone.utc),
        datetime(2025, 3, 1, 18, 0, tzinfo=timezone.utc),
    )

    assert url_without_query(server.last) == (
        f"{API_BASE}projects/{PUB_KEY}/usage/traffic/"
    )
    assert query(server.last) == {"from": ["2025-03-01"], "to": ["2025-03-01"]}
    assert usage.unit == "bytes"
    assert usage.data[0].value == 123456


MAR_1 = datetime(2025, 3, 1, tzinfo=timezone.utc)
MAR_2 = datetime(2025, 3, 2, tzinfo=timezone.utc)


@pytest.mark.parametrize(
    "metric,date_from,date_to",
    [
        ("bandwidth", MAR_1, MAR_2),
        ("traffic", MAR_2, MAR_1),  # from after to
        ("traffic", date(2025, 3, 1), MAR_2),
        ("traffic", "2025-03-01", MAR_2),
        ("traffic", None, MAR_2),
        ("traffic", MAR_1, datetime(2025, 3, 2)),  # naive
    ],
)
def test_get_usage_metric_validates_arguments(
    client, server, metric, date_from, date_to
):
    with pytest.raises(InvalidParamError):
        client.get_usage_metric(PUB_KEY, metric, date_from, date_to)

    assert server.requests == []


def test_usage_aware_datetimes_use_utc_date(client, server):
    server.respond(payload={"units": {}, "data": []})
    moscow = timezone(timedelta(hours=3))

    client.get_usage(
        PUB_KEY,
        # 2025-03-01 22:00 UTC
        datetime(2025, 3, 2, 1, 0, tzinfo=moscow),
        datetime(2025, 3, 2, 12, 0, tzinfo=moscow),
    )

    assert query(server.last) == {"from": ["2025-03-01"], "to": ["2025-03-02"]}


# Moderation

THRESHOLDS_JSON = {
    "thresholds": [
        {
            "category_id": 4,
            "file_type": "image",
            "threshold_percentage": "37.00",
            "created_at": "2024-12-30T11:24:28.604307Z",
            "updated_at": "2024-12-30T12:14:02.028743Z",
        }
    ]
}


def test_get_moderation_thresholds(client, server):
    server.respond(payload=THRESHOLDS_JSON)

    thresholds = client.get_moderation_thresholds(PUB_KEY)

    assert server.last.method == "GET"
    assert str(server.last.url) == (
        f"{API_BASE}projects/{PUB_KEY}/moderation/thresholds/"
    )
    assert thresholds[0].category_id == 4
    assert thresholds[0].threshold_percentage == Decimal("37.00")
    assert isinstance(thresholds[0].created_at, datetime)


def test_set_moderation_thresholds(client, server):
    server.respond(payload=THRESHOLDS_JSON)

    thresholds = client.set_moderation_thresholds(
        PUB_KEY,
        [
            ModerationThreshold(category_id=4, threshold_percentage="30.5"),
            {
                "category_id": 5,
                "file_type": "image",
                "threshold_percentage": Decimal("100"),
            },
            {"category_id": 6, "threshold_percentage": 45},
        ],
    )

    assert server.last.method == "PUT"
    assert str(server.last.url) == (
        f"{API_BASE}projects/{PUB_KEY}/moderation/thresholds/"
    )
    assert server.last_json() == [
        {
            "category_id": 4,
            "file_type": "image",
            "threshold_percentage": "30.5",
        },
        {
            "category_id": 5,
            "file_type": "image",
            "threshold_percentage": "100",
        },
        {
            "category_id": 6,
            "file_type": "image",
            "threshold_percentage": "45",
        },
    ]
    assert len(thresholds) == 1


@pytest.mark.parametrize(
    ("percentage", "sent"),
    [
        (Decimal("1E+2"), "100"),
        (Decimal("5E+1"), "50"),
        (Decimal("0E-5"), "0.00"),
        (Decimal("-0"), "0"),
        (Decimal("1.230"), "1.23"),
        (Decimal("37.00"), "37.00"),
        (0.5, "0.5"),
    ],
)
def test_moderation_threshold_is_sent_in_fixed_point(percentage, sent):
    threshold = ModerationThreshold(category_id=4, threshold_percentage=percentage)

    assert threshold.to_payload()["threshold_percentage"] == sent


def test_set_moderation_thresholds_accepts_returned_thresholds(client, server):
    server.respond(payload=THRESHOLDS_JSON)
    server.respond(payload=THRESHOLDS_JSON)
    thresholds = client.get_moderation_thresholds(PUB_KEY)
    assert isinstance(thresholds[0], ModerationThresholdInfo)

    client.set_moderation_thresholds(
        PUB_KEY,
        [*thresholds, ModerationThreshold(category_id=5, threshold_percentage="1")],
    )

    # Read-only timestamps are not sent back.
    assert server.last_json() == [
        {"category_id": 4, "file_type": "image", "threshold_percentage": "37.00"},
        {"category_id": 5, "file_type": "image", "threshold_percentage": "1"},
    ]


def test_set_moderation_thresholds_validates_returned_thresholds(client, server):
    returned = ModerationThresholdInfo(category_id=4, threshold_percentage="150")

    with pytest.raises(InvalidParamError):
        client.set_moderation_thresholds(PUB_KEY, [returned])

    assert server.requests == []


def test_set_empty_moderation_thresholds_clears_them(client, server):
    server.respond(payload={"thresholds": []})

    assert client.set_moderation_thresholds(PUB_KEY, []) == []
    assert server.last_json() == []


@pytest.mark.parametrize(
    "thresholds",
    [
        [{"category_id": 4, "threshold_percentage": "100.01"}],
        [{"category_id": 4, "threshold_percentage": "-1"}],
        [{"category_id": 4, "threshold_percentage": "1.234"}],
        [{"category_id": 4, "threshold_percentage": "1", "extra": 1}],
        [{"threshold_percentage": "1"}],
        [
            {"category_id": 4, "threshold_percentage": "1"},
            {"category_id": 4, "threshold_percentage": "2"},
        ],
        {"category_id": 4, "threshold_percentage": "1"},  # not a list
        [{"category_id": 4, "file_type": "video", "threshold_percentage": "1"}],
    ],
)
def test_set_moderation_thresholds_validates(client, server, thresholds):
    with pytest.raises(InvalidParamError):
        client.set_moderation_thresholds(PUB_KEY, thresholds)

    assert server.requests == []


# Meta


def test_list_moderation_categories(client, server):
    server.respond(
        payload={
            "categories": [
                {
                    "id": 7,
                    "parent_id": None,
                    "name": "Alcohol",
                    "description": "",
                    "level": 1,
                },
                {
                    "id": 8,
                    "parent_id": 7,
                    "name": "Alcoholic Beverages",
                    "description": "Bottles.",
                    "level": 2,
                },
            ]
        }
    )

    categories = client.list_moderation_categories()

    assert server.last.method == "GET"
    assert str(server.last.url) == f"{API_BASE}meta/moderation/categories/"
    assert server.last.headers["Authorization"] == f"Bearer {TOKEN}"
    assert [(c.id, c.parent_id, c.level, c.name) for c in categories] == [
        (7, None, 1, "Alcohol"),
        (8, 7, 2, "Alcoholic Beverages"),
    ]


def test_list_mime_types(client, server):
    server.respond(payload={"mime_types": ["application/cbor", "image/png"]})

    assert client.list_mime_types() == ["application/cbor", "image/png"]
    assert server.last.method == "GET"
    assert str(server.last.url) == f"{API_BASE}meta/mime/types/"


def test_meta_with_custom_api_base(server, make_client):
    client = make_client(api_base="http://localhost:8000/apps/api/project-api/v1/")
    server.respond(payload={"mime_types": []})

    client.list_mime_types()

    assert str(server.last.url) == (
        "http://localhost:8000/apps/api/project-api/v1/meta/mime/types/"
    )
