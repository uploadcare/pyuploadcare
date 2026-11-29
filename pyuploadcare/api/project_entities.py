"""Project API models.

Response models (``Project``, ``...Info``) accept whatever the server returns.
Request models (``ProjectUpdate``, ``ProjectFeatures``, ...) check the API's
constraints and reject unknown fields. Upload limits are in megabytes and
megapixels.
"""

from datetime import date, datetime
from decimal import Decimal
from enum import Enum
from typing import Any

from pydantic import (
    ConfigDict,
    Field,
    FieldSerializationInfo,
    ValidationInfo,
    field_serializer,
    field_validator,
    model_validator,
)

from pyuploadcare.api.entities import Entity
from pyuploadcare.api.responses import PaginatedResponse, Response


MEGA = 10**6

# Converts upload limits to and from the API's bytes and pixels.
API_UNITS: dict[str, Any] = {"api_units": True}


def _in_api_units(info: ValidationInfo | FieldSerializationInfo) -> bool:
    return bool(info.context and info.context.get("api_units"))


class RequestEntity(Entity):
    model_config = ConfigDict(extra="forbid")


class UsageMetricName(str, Enum):
    TRAFFIC = "traffic"
    STORAGE = "storage"
    OPERATIONS = "operations"


class AutoModeration(str, Enum):
    DISABLED = "disabled"
    ENABLED = "enabled"
    REMOVE_FILES = "remove_files"


class AdaptiveBitrateStreamingResolution(str, Enum):
    R240P = "240p"
    R360P = "360p"
    R480P = "480p"
    R576P = "576p"
    R720P = "720p"
    R1080P = "1080p"
    R1440P = "1440p"
    R2160P = "2160p"


class ModerationFileType(str, Enum):
    IMAGE = "image"


# Responses


class ProjectFeatureInfo(Entity):
    is_enabled: bool | None = None


class UploadsFeatureInfo(Entity):
    # Megabytes. `None` is the plan's maximum.
    filesize_limit: int | None = None
    autostore: bool | None = None
    # Megapixels.
    image_resolution_limit: int | None = None
    is_signed_upload_enabled: bool | None = None

    @field_validator("filesize_limit", "image_resolution_limit")
    @classmethod
    def _from_api_units(cls, value: int | None, info: ValidationInfo) -> int | None:
        if value is not None and _in_api_units(info):
            return value // MEGA
        return value


class MimeTypeFilteringFeatureInfo(ProjectFeatureInfo):
    mime_types: list[str] | None = None


class UnsafeContentDetectionFeatureInfo(ProjectFeatureInfo):
    # One of `AutoModeration`.
    auto_moderation: str | None = None


class AdaptiveBitrateStreamingProfileInfo(Entity):
    # `AdaptiveBitrateStreamingResolution` values.
    resolutions: list[str] | None = None


class AdaptiveBitrateStreamingProfilesInfo(Entity):
    h264: AdaptiveBitrateStreamingProfileInfo | None = None
    h265: AdaptiveBitrateStreamingProfileInfo | None = None


class AdaptiveBitrateStreamingFeatureInfo(ProjectFeatureInfo):
    profiles: AdaptiveBitrateStreamingProfilesInfo | None = None


class TeamMembersFeatureInfo(Entity):
    # Includes the owner.
    team_size: int | None = None


class ProjectFeaturesInfo(Entity):
    uploads: UploadsFeatureInfo | None = None
    mime_type_filtering: MimeTypeFilteringFeatureInfo | None = None
    gif_to_video_conversion: ProjectFeatureInfo | None = None
    video_processing: ProjectFeatureInfo | None = None
    malware_protection: ProjectFeatureInfo | None = None
    svg_validation: ProjectFeatureInfo | None = None
    unsafe_content_detection: UnsafeContentDetectionFeatureInfo | None = None
    adaptive_bitrate_streaming: AdaptiveBitrateStreamingFeatureInfo | None = None
    document_conversion: ProjectFeatureInfo | None = None
    exif_metadata_removal: ProjectFeatureInfo | None = None
    ai_operations: ProjectFeatureInfo | None = None
    team_members: TeamMembersFeatureInfo | None = None


class Project(Entity):
    pub_key: str | None = None
    name: str | None = None
    is_blocked: bool | None = None
    is_search_index_allowed: bool | None = None
    is_shared_project: bool | None = None
    features: ProjectFeaturesInfo | None = None


class ProjectListResponse(PaginatedResponse):
    results: list[Project]  # type: ignore


# Requests


class ProjectFeature(RequestEntity):
    is_enabled: bool | None = None


class UploadsFeature(RequestEntity):
    # Megabytes. `None` resets to the plan's maximum.
    filesize_limit: int | None = Field(default=None, ge=0, strict=True)
    autostore: bool | None = None
    # Megapixels. `None` resets to 75.
    image_resolution_limit: int | None = Field(default=None, ge=1, le=75, strict=True)
    is_signed_upload_enabled: bool | None = None

    @field_serializer("filesize_limit", "image_resolution_limit")
    def _to_api_units(
        self, value: int | None, info: FieldSerializationInfo
    ) -> int | None:
        if value is not None and _in_api_units(info):
            return value * MEGA
        return value


class MimeTypeFilteringFeature(ProjectFeature):
    # Values from `AccountProjectAPIClient.list_mime_types()`.
    mime_types: list[str] | None = None


class UnsafeContentDetectionFeature(ProjectFeature):
    # One of `AutoModeration`.
    auto_moderation: str | None = None


class AdaptiveBitrateStreamingProfile(RequestEntity):
    # `AdaptiveBitrateStreamingResolution` values.
    resolutions: list[str] = Field(
        min_length=1, max_length=8, json_schema_extra={"uniqueItems": True}
    )

    @field_validator("resolutions")
    @classmethod
    def _unique_resolutions(cls, value: list[str]) -> list[str]:
        if len(set(value)) != len(value):
            raise ValueError("resolutions must be unique")
        return value


class AdaptiveBitrateStreamingProfiles(RequestEntity):
    """Replace all profiles when sent; omit ``h265`` to remove it."""

    h264: AdaptiveBitrateStreamingProfile
    h265: AdaptiveBitrateStreamingProfile | None = None

    @model_validator(mode="after")
    def _not_only_240p(self) -> "AdaptiveBitrateStreamingProfiles":
        resolutions = {
            resolution
            for profile in (self.h264, self.h265)
            if profile is not None
            for resolution in profile.resolutions
        }
        if resolutions == {AdaptiveBitrateStreamingResolution.R240P.value}:
            raise ValueError(
                "at least one resolution across all profiles must be 360p or higher"
            )
        return self


class AdaptiveBitrateStreamingFeature(ProjectFeature):
    profiles: AdaptiveBitrateStreamingProfiles | None = None


class ProjectFeatures(RequestEntity):
    uploads: UploadsFeature | None = None
    mime_type_filtering: MimeTypeFilteringFeature | None = None
    gif_to_video_conversion: ProjectFeature | None = None
    video_processing: ProjectFeature | None = None
    malware_protection: ProjectFeature | None = None
    svg_validation: ProjectFeature | None = None
    unsafe_content_detection: UnsafeContentDetectionFeature | None = None
    adaptive_bitrate_streaming: AdaptiveBitrateStreamingFeature | None = None
    document_conversion: ProjectFeature | None = None
    exif_metadata_removal: ProjectFeature | None = None
    ai_operations: ProjectFeature | None = None


class ProjectUpdate(RequestEntity):
    """Body of a project create or update request."""

    name: str | None = None
    is_blocked: bool | None = None
    is_search_index_allowed: bool | None = None
    features: ProjectFeatures | None = None

    def to_payload(self) -> dict[str, Any]:
        return self.model_dump(
            mode="json",
            by_alias=True,
            exclude_unset=True,
            context=API_UNITS,
        )


class UsageDataPoint(Entity):
    date: date
    value: int


class UsageMetric(Entity):
    metric: str
    unit: str
    data: list[UsageDataPoint]


class CombinedUsageDataPoint(Entity):
    date: date
    traffic: int = 0
    storage: int = 0
    operations: int = 0


class CombinedUsage(Entity):
    # E.g. `{"traffic": "bytes"}`.
    units: dict[str, str]
    data: list[CombinedUsageDataPoint]


class ModerationThresholdInfo(Entity):
    category_id: int
    # One of `ModerationFileType`.
    file_type: str = ModerationFileType.IMAGE.value
    threshold_percentage: Decimal
    created_at: datetime | None = None
    updated_at: datetime | None = None


class ModerationThreshold(RequestEntity):
    category_id: int
    # One of `ModerationFileType`.
    file_type: str = ModerationFileType.IMAGE.value
    threshold_percentage: Decimal = Field(ge=0, le=100, max_digits=5, decimal_places=2)

    @field_serializer("threshold_percentage")
    def _serialize_threshold(self, value: Decimal) -> str:
        # The API takes fixed-point only: `1E+2` -> `100`, `0E-5` -> `0.00`,
        # `-0` -> `0`.
        exponent = value.as_tuple().exponent
        if isinstance(exponent, int) and exponent < -2:
            value = value.quantize(Decimal("0.01"))
        return format(abs(value), "f")

    def to_payload(self) -> dict[str, Any]:
        return self.model_dump(mode="json")


class ModerationThresholdsResponse(Response):
    thresholds: list[ModerationThresholdInfo]


class ModerationCategory(Entity):
    id: int
    parent_id: int | None = None
    name: str
    description: str = ""
    # Depth in the category tree, from 1.
    level: int


class ModerationCategoriesResponse(Response):
    categories: list[ModerationCategory]


class MimeTypesResponse(Response):
    mime_types: list[str]
