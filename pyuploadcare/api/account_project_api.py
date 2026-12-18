"""Project API endpoints for every project of the OAuth token's user."""

import re
from collections.abc import Iterable, Iterator
from datetime import datetime, timezone
from re import Pattern
from typing import Any, cast

from pydantic import ValidationError

from pyuploadcare.api.base import API, PageMixin, ResponseOrEntity, _iterate_pages
from pyuploadcare.api.client import Client
from pyuploadcare.api.project_entities import (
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


class AccountProjectAPIBase(API):
    resource_type = "projects"
    resource_id_pattern = RE_PUB_KEY

    def __init__(self, client: Client) -> None:
        super().__init__(client=client, public_key="")

    def _call(
        self,
        method: str,
        url: str,
        response_class: type[ResponseOrEntity],
        json: Any = None,
    ) -> ResponseOrEntity:
        raw = self._client.request(method, url, json=json).json()
        return self._parse_response(raw, response_class)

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

    response_classes = {"list": ProjectListResponse}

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
        return self._call("GET", url, ProjectListResponse).total

    def retrieve(self, project: ProjectOrPubKey) -> Project:
        return self._call("GET", self._project_url(project), Project)

    def create(self, data: ProjectPayload) -> Project:
        payload = _project_payload(data)
        if not payload.get("name"):
            raise InvalidParamError("`name` is required to create a project")

        return self._call("POST", self._build_url(), Project, json=payload)

    def update(self, project: ProjectOrPubKey, data: ProjectPayload) -> Project:
        payload = _project_payload(data)
        if not _has_changes(payload):
            raise InvalidParamError("nothing to update")

        url = self._project_url(project)
        return self._call("POST", url, Project, json=payload)

    def delete(self, project: ProjectOrPubKey) -> None:
        self._client.delete(self._project_url(project))


class AccountProjectUsageAPI(AccountProjectAPIBase):
    """Daily usage of a project.

    Only complete UTC days of the last 90 are available. Dates must be
    timezone-aware.
    """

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
        return self._call("GET", url, CombinedUsage)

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
            ) from None

        url = self._project_url(
            project,
            suffix=f"usage/{metric_name}",
            query_parameters=self._date_range(date_from, date_to),
        )
        return self._call("GET", url, UsageMetric)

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


class AccountProjectModerationAPI(AccountProjectAPIBase):
    """Moderation thresholds. Need unsafe content detection on the plan."""

    _SUFFIX = "moderation/thresholds"

    def get(self, project: ProjectOrPubKey) -> list[ModerationThresholdInfo]:
        url = self._project_url(project, suffix=self._SUFFIX)
        return self._call("GET", url, ModerationThresholdsResponse).thresholds

    def set(
        self,
        project: ProjectOrPubKey,
        thresholds: Iterable[ThresholdPayload],
    ) -> list[ModerationThresholdInfo]:
        """Replace all thresholds; an empty collection clears them."""
        payload = self._thresholds_payload(thresholds)
        url = self._project_url(project, suffix=self._SUFFIX)
        response = self._call("PUT", url, ModerationThresholdsResponse, json=payload)
        return response.thresholds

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


class AccountProjectMetaAPI(AccountProjectAPIBase):
    resource_type = "meta"

    def mime_types(self) -> list[str]:
        """MIME types for ``mime_type_filtering``."""
        url = self._build_url(suffix="mime/types")
        return self._call("GET", url, MimeTypesResponse).mime_types

    def moderation_categories(self) -> list[ModerationCategory]:
        """Moderation categories as a flat list of the tree."""
        url = self._build_url(suffix="moderation/categories")
        return self._call("GET", url, ModerationCategoriesResponse).categories


def _pub_key(project: ProjectOrPubKey) -> str:
    if isinstance(project, Project):
        if not project.pub_key:
            raise InvalidParamError("project has no `pub_key`")
        return project.pub_key
    if not isinstance(project, str):
        raise InvalidParamError("project must be a `Project` or a public key string")
    return project


def _project_payload(data: ProjectPayload) -> dict[str, Any]:
    return validate_project_data(data).to_payload()


def _has_changes(payload: Any) -> bool:
    """False for a payload of nothing but empty objects, e.g. ``{"features": {}}``.

    ``None`` is a change: it resets a setting, such as an upload limit.
    """
    if isinstance(payload, dict):
        return any(_has_changes(value) for value in payload.values())
    return True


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
