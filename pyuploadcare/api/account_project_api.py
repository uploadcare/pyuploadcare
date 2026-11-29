"""Project API endpoints for every project of the OAuth token's user."""

import re
from collections.abc import Iterable, Iterator
from datetime import datetime, timezone
from re import Pattern
from typing import Any, cast

from pydantic import TypeAdapter, ValidationError

from pyuploadcare.api.base import API, PageMixin, ResponseOrEntity, _iterate_pages
from pyuploadcare.api.client import Client
from pyuploadcare.api.project_entities import (
    API_UNITS,
    CombinedUsage,
    MimeTypesResponse,
    ModerationCategoriesResponse,
    ModerationCategory,
    ModerationThreshold,
    ModerationThresholdInfo,
    ModerationThresholdsResponse,
    Project,
    ProjectListResponse,
    ProjectUpdate,
    UsageMetric,
    UsageMetricName,
)
from pyuploadcare.api.utils import require_optional_int, require_range
from pyuploadcare.exceptions import InvalidParamError
from pyuploadcare.helpers import ensure_aware_datetime


PROJECT_API_MAX_PAGE_SIZE = 100

RE_PUB_KEY: Pattern[str] = re.compile(r"\w+\Z", re.ASCII)


ProjectOrPubKey = Project | str
ProjectPayload = ProjectUpdate | dict[str, Any]
ThresholdPayload = ModerationThreshold | ModerationThresholdInfo | dict[str, Any]


def _pub_key(project: ProjectOrPubKey) -> str:
    if isinstance(project, Project):
        if not project.pub_key:
            raise InvalidParamError("project has no `pub_key`")
        return project.pub_key
    if not isinstance(project, str):
        raise InvalidParamError("project must be a `Project` or a public key string")
    return project


def validate_project_data(data: ProjectPayload) -> ProjectUpdate:
    """Validate data as ``ProjectUpdate``; unknown keys raise."""
    if isinstance(data, ProjectUpdate):
        return data
    if isinstance(data, Project):
        raise InvalidParamError(
            "a `Project` returned by the API can not be sent back: pass a"
            " `ProjectUpdate` or a dict with just the fields to change"
        )
    if not isinstance(data, dict):
        raise InvalidParamError(
            "project data must be a `ProjectUpdate` or a dict,"
            f" got {type(data).__name__}"
        )
    try:
        return ProjectUpdate.model_validate(data)
    except ValidationError as exc:
        raise InvalidParamError(f"Invalid project data: {exc}") from exc


def _project_payload(data: ProjectPayload) -> dict[str, Any]:
    return validate_project_data(data).to_payload()


def _validate_threshold(item: ThresholdPayload) -> ModerationThreshold:
    if isinstance(item, ModerationThresholdInfo):
        item = item.model_dump(include=set(ModerationThreshold.model_fields))
    try:
        return ModerationThreshold.model_validate(item)
    except ValidationError as exc:
        raise InvalidParamError(
            f"Invalid moderation threshold {item!r}: {exc}"
        ) from exc


def _check_page_limits(limit: int | None, request_limit: int | None) -> None:
    require_optional_int("limit", limit)
    require_optional_int("request_limit", request_limit)
    require_range("limit", limit, minimum=0)
    require_range(
        "request_limit",
        request_limit,
        minimum=1,
        maximum=PROJECT_API_MAX_PAGE_SIZE,
    )


class AccountProjectAPIBase(API):
    resource_type = "projects"
    resource_id_pattern = RE_PUB_KEY

    def __init__(self, client: Client) -> None:
        super().__init__(client=client, public_key="")

    def _parse_response(
        self,
        raw_resource: dict[str, Any],
        response_class: type[ResponseOrEntity],
    ) -> ResponseOrEntity:
        return TypeAdapter(response_class).validate_python(
            raw_resource, extra="ignore", context=API_UNITS
        )

    def _project_url(
        self,
        project: ProjectOrPubKey,
        suffix: str | None = None,
        query_parameters: dict[str, Any] | None = None,
    ) -> str:
        return self._build_url(
            _pub_key(project),
            suffix=suffix,
            query_parameters=query_parameters,
        )

    def _iterate(
        self,
        first_url: str,
        action: str,
        limit: int | None = None,
    ) -> Iterator[Any]:
        response_class = self._get_response_class(action)
        return _iterate_pages(
            first_url,
            lambda url: self._client.get(url).json(),
            lambda raw: self._parse_response(raw, response_class),
            limit=limit,
        )

    @staticmethod
    def _page_query(request_limit: int | None) -> dict[str, Any]:
        if request_limit is None:
            return {}
        return {"limit": request_limit}


class AccountProjectsAPI(AccountProjectAPIBase, PageMixin):
    """Projects and their settings."""

    response_classes = {
        "list": ProjectListResponse,
        "retrieve": Project,
        "create": Project,
        "update": Project,
    }

    def list(
        self,
        limit: int | None = None,
        request_limit: int | None = None,
    ) -> Iterator[Project]:
        """Iterate over projects.

        Args:
            - limit: total number of projects; ``None`` for all.
            - request_limit: page size, 1 to 100.
        """
        _check_page_limits(limit, request_limit)
        url = self._build_url(query_parameters=self._page_query(request_limit))
        return self._iterate(url, "list", limit=limit)

    def list_page(  # type: ignore[override]
        self,
        request_limit: int | None = None,
    ) -> ProjectListResponse:
        """First page of projects; ``request_limit`` is 1 to 100."""
        _check_page_limits(None, request_limit)
        page = super().list_page(request_limit=request_limit)
        return cast(ProjectListResponse, page)

    def fetch_page(self, next_url: str) -> ProjectListResponse:
        """Page of projects at ``next_url``."""
        return cast(ProjectListResponse, super().fetch_page(next_url))

    def count(self) -> int:
        url = self._build_url(query_parameters={"limit": 1})
        response_class = self._get_response_class("list")
        json_response = self._client.get(url).json()
        response = self._parse_response(json_response, response_class)
        return cast(ProjectListResponse, response).total

    def retrieve(self, project: ProjectOrPubKey) -> Project:
        url = self._project_url(project)
        response_class = self._get_response_class("retrieve")
        json_response = self._client.get(url).json()
        response = self._parse_response(json_response, response_class)
        return cast(Project, response)

    def create(self, data: ProjectPayload) -> Project:
        payload = _project_payload(data)
        if not payload.get("name"):
            raise InvalidParamError("`name` is required to create a project")

        url = self._build_url()
        response_class = self._get_response_class("create")
        json_response = self._client.post(url, json=payload).json()
        response = self._parse_response(json_response, response_class)
        return cast(Project, response)

    def update(self, project: ProjectOrPubKey, data: ProjectPayload) -> Project:
        payload = _project_payload(data)
        url = self._project_url(project)
        response_class = self._get_response_class("update")
        json_response = self._client.post(url, json=payload).json()
        response = self._parse_response(json_response, response_class)
        return cast(Project, response)

    def delete(self, project: ProjectOrPubKey) -> None:
        self._client.delete(self._project_url(project))


class AccountProjectUsageAPI(AccountProjectAPIBase):
    """Daily usage of a project.

    Only complete UTC days of the last 90 are available. Dates must be
    timezone-aware.
    """

    response_classes = {
        "combined": CombinedUsage,
        "metric": UsageMetric,
    }

    @staticmethod
    def _date_range(date_from: datetime, date_to: datetime) -> dict[str, str]:
        try:
            from_, to = (
                ensure_aware_datetime(value).astimezone(timezone.utc).date()
                for value in (date_from, date_to)
            )
        except ValueError:
            raise InvalidParamError(
                "`date_from` and `date_to` must be timezone-aware datetimes, "
                f"got {date_from!r} and {date_to!r}"
            ) from None
        if from_ > to:
            raise InvalidParamError(
                f"`date_from` must not be after `date_to`: {from_} > {to}"
            )
        return {"from": from_.isoformat(), "to": to.isoformat()}

    def combined(
        self,
        project: ProjectOrPubKey,
        date_from: datetime,
        date_to: datetime,
    ) -> CombinedUsage:
        """All metrics by day."""
        url = self._project_url(
            project,
            suffix="usage",
            query_parameters=self._date_range(date_from, date_to),
        )
        response_class = self._get_response_class("combined")
        json_response = self._client.get(url).json()
        response = self._parse_response(json_response, response_class)
        return cast(CombinedUsage, response)

    def metric(
        self,
        project: ProjectOrPubKey,
        metric: UsageMetricName | str,
        date_from: datetime,
        date_to: datetime,
    ) -> UsageMetric:
        """One metric by day. ``operations`` needs a plan that includes it."""
        try:
            metric_name = UsageMetricName(metric).value
        except ValueError:
            known = ", ".join(m.value for m in UsageMetricName)
            raise InvalidParamError(
                f"Unknown usage metric {metric!r}, expected one of: {known}"
            )

        url = self._project_url(
            project,
            suffix=f"usage/{metric_name}",
            query_parameters=self._date_range(date_from, date_to),
        )
        response_class = self._get_response_class("metric")
        json_response = self._client.get(url).json()
        response = self._parse_response(json_response, response_class)
        return cast(UsageMetric, response)


class AccountProjectModerationAPI(AccountProjectAPIBase):
    """Moderation thresholds. Need unsafe content detection on the plan."""

    response_classes = {
        "get": ModerationThresholdsResponse,
        "set": ModerationThresholdsResponse,
    }

    _SUFFIX = "moderation/thresholds"

    @staticmethod
    def _thresholds_payload(
        thresholds: Iterable[ThresholdPayload],
    ) -> list[dict[str, Any]]:
        if isinstance(thresholds, (dict, str, bytes)):
            raise InvalidParamError("`thresholds` must be a collection of thresholds")

        payload: list[dict[str, Any]] = []
        seen = set()
        for item in thresholds:
            threshold = _validate_threshold(item)
            key = (threshold.category_id, threshold.file_type)
            if key in seen:
                raise InvalidParamError(
                    f"Duplicate (category_id, file_type) combination: {key}"
                )
            seen.add(key)
            payload.append(threshold.to_payload())
        return payload

    def get(self, project: ProjectOrPubKey) -> list[ModerationThresholdInfo]:
        url = self._project_url(project, suffix=self._SUFFIX)
        response_class = self._get_response_class("get")
        json_response = self._client.get(url).json()
        response = self._parse_response(json_response, response_class)
        return cast(ModerationThresholdsResponse, response).thresholds

    def set(
        self,
        project: ProjectOrPubKey,
        thresholds: Iterable[ThresholdPayload],
    ) -> list[ModerationThresholdInfo]:
        """Replace all thresholds; an empty collection clears them."""
        payload = self._thresholds_payload(thresholds)
        url = self._project_url(project, suffix=self._SUFFIX)
        response_class = self._get_response_class("set")
        json_response = self._client.put(url, json=payload).json()
        response = self._parse_response(json_response, response_class)
        return cast(ModerationThresholdsResponse, response).thresholds


class AccountProjectMetaAPI(AccountProjectAPIBase):
    resource_type = "meta"
    response_classes = {
        "mime_types": MimeTypesResponse,
        "moderation_categories": ModerationCategoriesResponse,
    }

    def mime_types(self) -> list[str]:
        """MIME types for ``mime_type_filtering``."""
        url = self._build_url(suffix="mime/types")
        response_class = self._get_response_class("mime_types")
        json_response = self._client.get(url).json()
        response = self._parse_response(json_response, response_class)
        return cast(MimeTypesResponse, response).mime_types

    def moderation_categories(self) -> list[ModerationCategory]:
        """Moderation categories as a flat list of the tree."""
        url = self._build_url(suffix="moderation/categories")
        response_class = self._get_response_class("moderation_categories")
        json_response = self._client.get(url).json()
        response = self._parse_response(json_response, response_class)
        return cast(ModerationCategoriesResponse, response).categories
