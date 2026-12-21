import warnings

import pytest

from pyuploadcare.transformations.video import (
    Quality,
    ResizeMode,
    VideoFormat,
    VideoTransformation,
    has_ogg_format,
)


def test_video_transformation():
    transformation = (
        VideoTransformation()
        .format(VideoFormat.mp4)
        .size(width=640, height=480, resize_mode=ResizeMode.add_padding)
        .quality(Quality.lighter)
        .cut(start_time="2:30.535", length="2:20.0")
        .thumbs(10)
    )

    assert transformation.path("a6efd840-076f-4227-9073-bbaef16cfe35") == (
        "a6efd840-076f-4227-9073-bbaef16cfe35/video/-/format/mp4/"
        "-/size/640x480/add_padding/-/quality/lighter/"
        "-/cut/2:30.535/2:20.0/-/thumbs~10/"
    )


def test_video_transformation_order_matters():
    transformation = (
        VideoTransformation()
        .size(width=640, height=480, resize_mode=ResizeMode.add_padding)
        .quality(Quality.lighter)
        .cut(start_time="2:30.535", length="2:20.0")
        .format(VideoFormat.mp4)
        .thumbs(10)
    )

    assert transformation.path("a6efd840-076f-4227-9073-bbaef16cfe35") == (
        "a6efd840-076f-4227-9073-bbaef16cfe35/video/"
        "-/size/640x480/add_padding/-/quality/lighter/"
        "-/cut/2:30.535/2:20.0/-/format/mp4/-/thumbs~10/"
    )


def test_video_transformation_custom_without_parameters():
    transformation = VideoTransformation().set("custom", []).thumbs(10)

    assert transformation.path("a6efd840-076f-4227-9073-bbaef16cfe35") == (
        "a6efd840-076f-4227-9073-bbaef16cfe35/video/" "-/custom/-/thumbs~10/"
    )


@pytest.mark.parametrize("file_format", [VideoFormat.ogg, "ogg"])
def test_video_transformation_ogg_format_warns(file_format):
    with pytest.warns(DeprecationWarning, match="`ogg`") as record:
        transformation = VideoTransformation().format(file_format)

    assert "will stop supporting" in str(record[0].message)
    assert record[0].filename == __file__
    assert transformation.effects == "format/ogg/"


@pytest.mark.parametrize("file_format", [VideoFormat.mp4, VideoFormat.webm])
def test_video_transformation_supported_format_does_not_warn(file_format):
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        VideoTransformation().format(file_format)


@pytest.mark.parametrize(
    "transformation,expected",
    [
        ("format/ogg/", True),
        ("format/ogg", True),
        ("size/640x480/-/format/ogg/-/quality/lighter/", True),
        ("format/mp4/", False),
        ("format/oggx/", False),
        ("size/640x480/", False),
    ],
)
def test_has_ogg_format(transformation, expected):
    assert has_ogg_format(transformation) is expected


class _ConvertCalled(Exception):
    pass


def _raise_convert_called(*args, **kwargs):
    raise _ConvertCalled


def test_convert_video_with_ogg_string_warns(uploadcare, monkeypatch):
    monkeypatch.setattr(
        uploadcare.video_convert_api, "convert", _raise_convert_called
    )
    file = uploadcare.file("a6efd840-076f-4227-9073-bbaef16cfe35")

    with pytest.warns(DeprecationWarning, match="`ogg`") as record:
        with pytest.raises(_ConvertCalled):
            file.convert_video("size/640x480/-/format/ogg/")

    assert len(record) == 1
    assert record[0].filename == __file__


def test_convert_video_with_ogg_transformation_warns_once(
    uploadcare, monkeypatch
):
    monkeypatch.setattr(
        uploadcare.video_convert_api, "convert", _raise_convert_called
    )
    file = uploadcare.file("a6efd840-076f-4227-9073-bbaef16cfe35")

    with pytest.warns(DeprecationWarning, match="`ogg`") as record:
        transformation = VideoTransformation().format(VideoFormat.ogg)
        with pytest.raises(_ConvertCalled):
            file.convert_video(transformation)

    assert len(record) == 1
