import socket
import ssl
from collections.abc import Iterable, Iterator
from datetime import datetime
from typing import Any

from httpx2 import BaseTransport

from pyuploadcare import conf
from pyuploadcare.api.account_project_api import (
    AccountProjectMetaAPI,
    AccountProjectModerationAPI,
    AccountProjectsAPI,
    AccountProjectUsageAPI,
    ProjectOrPubKey,
    ThresholdPayload,
    validate_project_data,
)
from pyuploadcare.api.auth import AccessToken, UploadcareOAuth
from pyuploadcare.api.client import Client
from pyuploadcare.api.project_entities import (
    CombinedUsage,
    ModerationCategory,
    ModerationThresholdInfo,
    Project,
    ProjectFeatures,
    ProjectListResponse,
    ProjectUpdate,
    UsageMetric,
    UsageMetricName,
)
from pyuploadcare.exceptions import InvalidParamError


DEFAULT_SSL_CONTEXT = ssl.create_default_context()


class AccountProjectAPIClient:
    """Project API client for every project of the OAuth token's user.

    Unlike ``Uploadcare.project_api``, it is not tied to one project::

        >>> projects = AccountProjectAPIClient(token='<access-token>')
        >>> project = projects.create_project('Production')

    Args:
        - token: OAuth access token, or an ``AccessToken`` shared with other
          clients.
        - api_base: Project API base URL. Defaults to
          ``UPLOADCARE_PROJECT_API_BASE``, then ``UPLOADCARE_API_BASE``.
        - verify_api_ssl: Verify the SSL certificate.
        - retry_throttled: Retries after a throttled response.
        - user_agent_extension: User agent suffix.
        - timeout: Request timeout. Defaults to the socket timeout.
        - transport: httpx2 transport, e.g. shared between clients. Overrides
          ``verify_api_ssl``. The client does not close it.
    """

    def __init__(
        self,
        token: str | AccessToken | None = conf.oauth_token,
        api_base=conf.project_api_base or conf.api_base,
        verify_api_ssl=conf.verify_api_ssl,
        retry_throttled=conf.retry_throttled,
        user_agent_extension=conf.user_agent_extension,
        timeout=conf.timeout,
        transport: BaseTransport | None = None,
    ):
        if not token:
            raise ValueError("token is required")

        self.api_base = api_base
        self.verify_api_ssl = verify_api_ssl
        self.retry_throttled = retry_throttled
        self.user_agent_extension = user_agent_extension

        if timeout is conf.DEFAULT:
            timeout = socket.getdefaulttimeout()

        self.timeout = timeout

        self.auth = UploadcareOAuth(token)

        self.http_client = Client(
            base_url=api_base,
            auth=self.auth,
            headers={"Accept": "application/json"},
            verify=(DEFAULT_SSL_CONTEXT if verify_api_ssl is True else verify_api_ssl),
            timeout=timeout,
            user_agent_extension=user_agent_extension,
            retry_throttled=retry_throttled,
            transport=transport,
        )

        self.projects_api = AccountProjectsAPI(client=self.http_client)
        self.usage_api = AccountProjectUsageAPI(client=self.http_client)
        self.moderation_api = AccountProjectModerationAPI(client=self.http_client)
        self.meta_api = AccountProjectMetaAPI(client=self.http_client)

    def set_access_token(self, token: str) -> str:
        """Replace the access token."""
        return self.auth.set_access_token(token)

    @staticmethod
    def _project_data(
        name: str | None = None,
        is_blocked: bool | None = None,
        is_search_index_allowed: bool | None = None,
        features: ProjectFeatures | dict[str, Any] | None = None,
    ) -> ProjectUpdate:
        fields: dict[str, Any] = {
            "name": name,
            "is_blocked": is_blocked,
            "is_search_index_allowed": is_search_index_allowed,
            "features": features,
        }
        return validate_project_data(
            {key: value for key, value in fields.items() if value is not None}
        )

    def list_projects(
        self,
        limit: int | None = None,
        request_limit: int | None = None,
    ) -> Iterator[Project]:
        """Iterate over projects.

        Args:
            - limit: total number of projects; ``None`` for all.
            - request_limit: page size, 1 to 100.
        """
        return self.projects_api.list(limit=limit, request_limit=request_limit)

    def list_projects_page(
        self,
        request_limit: int | None = None,
    ) -> ProjectListResponse:
        """First page of projects; ``request_limit`` is 1 to 100.

        Pass ``page.next`` to ``fetch_projects_page()`` for the next page.
        """
        return self.projects_api.list_page(request_limit=request_limit)

    def fetch_projects_page(self, next_url: str) -> ProjectListResponse:
        """Page of projects at a page's ``next`` or ``previous`` URL."""
        return self.projects_api.fetch_page(next_url)

    def count_projects(self) -> int:
        """Number of projects."""
        return self.projects_api.count()

    def get_project(self, project: ProjectOrPubKey) -> Project:
        """Get a project with its settings."""
        return self.projects_api.retrieve(project)

    def create_project(
        self,
        name: str,
        is_blocked: bool | None = None,
        is_search_index_allowed: bool | None = None,
        features: ProjectFeatures | dict[str, Any] | None = None,
    ) -> Project:
        """Create a project. Names are unique within an account."""
        data = self._project_data(
            name=name,
            is_blocked=is_blocked,
            is_search_index_allowed=is_search_index_allowed,
            features=features,
        )
        return self.projects_api.create(data)

    def update_project(
        self,
        project: ProjectOrPubKey,
        name: str | None = None,
        is_blocked: bool | None = None,
        is_search_index_allowed: bool | None = None,
        features: ProjectFeatures | dict[str, Any] | None = None,
    ) -> Project:
        """Update the passed fields; in ``features``, only the set ones.

        ``None`` for an upload limit resets it to the plan's value. Features
        outside the owner's plan are rejected.
        """
        data = self._project_data(
            name=name,
            is_blocked=is_blocked,
            is_search_index_allowed=is_search_index_allowed,
            features=features,
        )
        if not data.model_fields_set:
            raise InvalidParamError("nothing to update")
        return self.projects_api.update(project, data)

    def delete_project(self, project: ProjectOrPubKey) -> None:
        """Delete a project. Only its owner can."""
        self.projects_api.delete(project)

    def get_usage(
        self,
        project: ProjectOrPubKey,
        date_from: datetime,
        date_to: datetime,
    ) -> CombinedUsage:
        """Daily usage of all metrics.

        Only complete UTC days of the last 90 are available. Dates must be
        timezone-aware.
        """
        return self.usage_api.combined(project, date_from, date_to)

    def get_usage_metric(
        self,
        project: ProjectOrPubKey,
        metric: UsageMetricName | str,
        date_from: datetime,
        date_to: datetime,
    ) -> UsageMetric:
        """Daily usage of one metric."""
        return self.usage_api.metric(project, metric, date_from, date_to)

    def get_moderation_thresholds(
        self, project: ProjectOrPubKey
    ) -> list[ModerationThresholdInfo]:
        """Moderation thresholds of a project."""
        return self.moderation_api.get(project)

    def set_moderation_thresholds(
        self,
        project: ProjectOrPubKey,
        thresholds: Iterable[ThresholdPayload],
    ) -> list[ModerationThresholdInfo]:
        """Replace all moderation thresholds; omitted ones are deleted."""
        return self.moderation_api.set(project, thresholds)

    def list_moderation_categories(self) -> list[ModerationCategory]:
        """Moderation categories for ``ModerationThreshold.category_id``."""
        return self.meta_api.moderation_categories()

    def list_mime_types(self) -> list[str]:
        """MIME types for ``mime_type_filtering``."""
        return self.meta_api.mime_types()
