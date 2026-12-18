import re
import warnings
from typing import Optional, Union

from typing_extensions import Self

from pyuploadcare.transformations.base import BaseTransformation, StrEnum


class VideoFormat(StrEnum):
    webm = "webm"
    # Deprecated: the video conversion API will stop supporting it.
    ogg = "ogg"
    mp4 = "mp4"


_OGG_FORMAT_RE = re.compile(r"(?:^|/)format/ogg(?:/|$)")


def warn_about_ogg_format(stacklevel: int = 1) -> None:
    """Warn that the video conversion API will stop supporting ogg.

    ``stacklevel`` counts from the caller of this function, as in
    ``warnings.warn``.
    """
    warnings.warn(
        "The `ogg` video format is deprecated: the video conversion API "
        "will stop supporting it. It will be removed in pyuploadcare 8.0. "
        "Use `webm` or `mp4` instead.",
        DeprecationWarning,
        stacklevel=stacklevel + 1,
    )


def has_ogg_format(transformation: str) -> bool:
    """Whether a video transformation string sets the `ogg` format."""
    return bool(_OGG_FORMAT_RE.search(transformation))


class ResizeMode(StrEnum):
    preserve_ratio = "preserve_ratio"
    change_ratio = "change_ratio"
    scale_crop = "scale_crop"
    add_padding = "add_padding"


class Quality(StrEnum):
    normal = "normal"
    better = "better"
    best = "best"
    lighter = "lighter"
    lightest = "lightest"


class VideoTransformation(BaseTransformation):
    def format(self, file_format: Union[VideoFormat, str]) -> Self:
        if file_format == VideoFormat.ogg:
            warn_about_ogg_format(stacklevel=2)
        self.set("format", [file_format])
        return self

    def size(
        self,
        width: Optional[int] = None,
        height: Optional[int] = None,
        resize_mode: Optional[Union[str, ResizeMode]] = None,
    ) -> Self:
        parameters = [f'{width or ""}x{height or ""}']
        if resize_mode:
            parameters.append(resize_mode)
        self.set("size", parameters)
        return self

    def quality(self, file_quality: Quality) -> Self:
        self.set("quality", [file_quality])
        return self

    def cut(self, start_time: str, length: str) -> Self:
        self.set("cut", [start_time, length])
        return self

    def thumbs(self, amount: int) -> Self:
        self.set("thumbs", [str(amount)])
        return self

    def _prefix(self, file_id: str) -> str:
        return f"{file_id}/video/"

    def path(self, file_id: str) -> str:
        path_ = super().path(file_id)
        path_ = path_.replace("thumbs/", "thumbs~")
        return path_
