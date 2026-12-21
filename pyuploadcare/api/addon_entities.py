import warnings
from enum import Enum
from typing import Any, Dict, Optional, Tuple, TypeVar, Union
from uuid import UUID

from pydantic import Field, field_validator

from pyuploadcare.api.entities import Entity


class AddonLabels(str, Enum):
    AWS_LABEL_RECOGNITION = "aws_rekognition_detect_labels"
    AWS_MODERATION_LABELS = "aws_rekognition_detect_moderation_labels"
    CLAM_AV = "uc_clamav_virus_scan"
    REMOVE_BG = "remove_bg"


class AddonExecutionParams(Entity):
    pass


AddonParamsType = TypeVar("AddonParamsType", bound=AddonExecutionParams)


class AddonExecutionGeneralRequestData(Entity):
    target: Union[UUID, str]
    params: Optional[Union[Dict[str, Any], AddonExecutionParams]] = None

    @field_validator("target")
    @classmethod
    def coerce_target_to_str(cls, v):
        return str(v)


class AddonClamAVExecutionParams(AddonExecutionParams):
    purge_infected: bool


class AddonClamAVExecutionRequestData(AddonExecutionGeneralRequestData):
    params: Optional[AddonClamAVExecutionParams]


_LEGACY_REMOVE_BG_PARAM = (
    "Deprecated: not supported by the REST API and not sent."
)


class AddonRemoveBGExecutionParams(AddonExecutionParams):
    """Params of the remove_bg addon.

    The REST API supports ``crop``, ``bg_color`` and ``channels`` and rejects
    the other params. They are deprecated: ``AddonsAPI.execute`` warns about
    them and does not send them, and pyuploadcare 8.0 removes them.
    """

    crop: Optional[bool] = Field(
        None, description="Whether to crop off all empty regions"
    )
    bg_color: Optional[str] = Field(
        None,
        pattern=r"^[0-9A-Fa-f]{6}([0-9A-Fa-f]{2})?$",
        description=(
            "Hex color without a leading #, for example 81d4fa or "
            "81d4fa77. Fills the removed background."
        ),
    )
    channels: Optional[str] = Field(None, description="Enum: 'rgba' 'alpha'")

    # Deprecated: not supported by the REST API and not sent.
    crop_margin: Optional[str] = Field(
        None, description=_LEGACY_REMOVE_BG_PARAM
    )
    scale: Optional[str] = Field(None, description=_LEGACY_REMOVE_BG_PARAM)
    add_shadow: Optional[bool] = Field(
        None, description=_LEGACY_REMOVE_BG_PARAM
    )
    type_level: Optional[str] = Field(
        None, description=_LEGACY_REMOVE_BG_PARAM
    )
    type: Optional[str] = Field(None, description=_LEGACY_REMOVE_BG_PARAM)
    semitransparency: Optional[bool] = Field(
        None, description=_LEGACY_REMOVE_BG_PARAM
    )
    roi: Optional[str] = Field(None, description=_LEGACY_REMOVE_BG_PARAM)
    position: Optional[str] = Field(None, description=_LEGACY_REMOVE_BG_PARAM)


REMOVE_BG_LEGACY_PARAMS: Tuple[str, ...] = (
    "crop_margin",
    "scale",
    "add_shadow",
    "type_level",
    "type",
    "semitransparency",
    "roi",
    "position",
)


def drop_legacy_remove_bg_params(
    params: Optional[Dict[str, Any]], stacklevel: int = 1
) -> Optional[Dict[str, Any]]:
    """Return remove_bg ``params`` without the params the REST API rejects.

    Warns about the dropped params. ``stacklevel`` counts from the caller of
    this function, as in ``warnings.warn``.
    """
    if not params:
        return params

    legacy = [name for name in REMOVE_BG_LEGACY_PARAMS if name in params]
    if not legacy:
        return params

    names = ", ".join(f"`{name}`" for name in legacy)
    warnings.warn(
        f"remove_bg params {names} are not supported by the REST API "
        "and are not sent. They will be removed in pyuploadcare 8.0. "
        "Supported params: `crop`, `bg_color` and `channels`.",
        DeprecationWarning,
        stacklevel=stacklevel + 1,
    )
    return {
        name: value for name, value in params.items() if name not in legacy
    }


class AddonRemoveBGExecutionRequestData(AddonExecutionGeneralRequestData):
    params: Optional[AddonRemoveBGExecutionParams]
