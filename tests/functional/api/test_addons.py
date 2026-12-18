import warnings
from uuid import uuid4

import pytest
from pydantic import ValidationError

from pyuploadcare.api.addon_entities import (
    AddonClamAVExecutionParams,
    AddonLabels,
    AddonRemoveBGExecutionParams,
)
from pyuploadcare.api.api import AddonsAPI
from pyuploadcare.api.responses import AddonResponse, AddonStatus


@pytest.fixture()
def addons_api(uploadcare) -> AddonsAPI:
    return uploadcare.addons_api


def test_request_payload(addons_api):
    file_uuid = uuid4()

    params = AddonRemoveBGExecutionParams(
        crop=True,  # should be present
        scale=None,  # should be left out
    )

    request_data = addons_api._get_request_data(str(file_uuid), params)
    assert request_data == {
        "target": str(file_uuid),
        "params": {
            "crop": True,
        },
    }


@pytest.mark.vcr
def test_aws_rekognition_detect_labels_execute(uploadcare):
    result = uploadcare.addons_api.execute(
        "485f5c0e-3567-46b1-a5c9-96a8ffc45713",
        AddonLabels.AWS_LABEL_RECOGNITION,
    )
    assert str(result.request_id) == "6e8424be-749a-4eee-bc1e-05393a7b6938"


@pytest.mark.vcr
def test_aws_rekognition_detect_labels_status(uploadcare):
    result = uploadcare.addons_api.status(
        "6e8424be-749a-4eee-bc1e-05393a7b6938",
        AddonLabels.AWS_LABEL_RECOGNITION,
    )
    assert result.status


@pytest.mark.vcr
def test_aws_rekognition_detect_moderation_labels_execute(uploadcare):
    assert (
        AddonLabels.AWS_MODERATION_LABELS.value
        == "aws_rekognition_detect_moderation_labels"
    )
    result = uploadcare.addons_api.execute(
        "485f5c0e-3567-46b1-a5c9-96a8ffc45713",
        "aws_rekognition_detect_moderation_labels",  # String values should work here too
    )
    assert str(result.request_id) == "6666a652-a79d-4991-9c4b-3f7705ed7c6c"


@pytest.mark.vcr
def test_aws_rekognition_detect_moderation_labels_status(uploadcare):
    result = uploadcare.addons_api.status(
        "6666a652-a79d-4991-9c4b-3f7705ed7c6c",
        "aws_rekognition_detect_moderation_labels",  # String values should work here too
    )
    assert result.status


@pytest.mark.vcr
def test_clam_av_execute(uploadcare):
    params = AddonClamAVExecutionParams(purge_infected=False)
    result = uploadcare.addons_api.execute(
        "485f5c0e-3567-46b1-a5c9-96a8ffc45713", AddonLabels.CLAM_AV, params
    )
    assert str(result.request_id) == "865e5d23-f602-4338-8d3c-fb22f599aa27"


@pytest.mark.vcr
def test_clam_av_status(uploadcare):
    result = uploadcare.addons_api.status(
        "865e5d23-f602-4338-8d3c-fb22f599aa27",
        AddonLabels.CLAM_AV,
    )
    assert result.status


@pytest.mark.vcr
def test_remove_bg_execute(uploadcare):
    params = AddonRemoveBGExecutionParams(
        crop=True,
        add_shadow=True,
    )
    with pytest.warns(DeprecationWarning, match="`add_shadow`"):
        result = uploadcare.addons_api.execute(
            "485f5c0e-3567-46b1-a5c9-96a8ffc45713",
            AddonLabels.REMOVE_BG,
            params,
        )
    assert str(result.request_id) == "53930d55-8ecb-4b2b-ab9e-3c3b1ffe53cb"


@pytest.mark.vcr
def test_remove_bg_status(uploadcare):
    result = uploadcare.addons_api.status(
        "53930d55-8ecb-4b2b-ab9e-3c3b1ffe53cb",
        AddonLabels.REMOVE_BG,
    )
    assert result.status


def test_status_response_error_details():
    response = AddonResponse.model_validate(
        {
            "status": "error",
            "details": {
                "title": "Remove.bg is unavailable",
                "code": "remove_bg_unavailable",
            },
        }
    )
    assert response.status == AddonStatus.ERROR
    assert response.result is None
    assert response.details == {
        "title": "Remove.bg is unavailable",
        "code": "remove_bg_unavailable",
    }


class _FakeResponse:
    def json(self):
        return {"request_id": "53930d55-8ecb-4b2b-ab9e-3c3b1ffe53cb"}


@pytest.fixture()
def sent_payloads(addons_api, monkeypatch):
    payloads = []

    def post(url, json=None, **kwargs):
        payloads.append(json)
        return _FakeResponse()

    monkeypatch.setattr(addons_api._client, "post", post)
    return payloads


@pytest.mark.parametrize(
    "params",
    [
        AddonRemoveBGExecutionParams(crop=True, scale="80%", roi="0 0 10 10"),
        {"crop": True, "scale": "80%", "roi": "0 0 10 10"},
    ],
    ids=["model", "dict"],
)
def test_remove_bg_legacy_params_warn(addons_api, sent_payloads, params):
    with pytest.warns(DeprecationWarning) as record:
        addons_api.execute(uuid4(), AddonLabels.REMOVE_BG, params)

    assert len(record) == 1
    message = str(record[0].message)
    assert "`scale`, `roi`" in message
    assert "are not sent" in message
    assert "pyuploadcare 8.0" in message
    # The warning points at the caller of `execute`.
    assert record[0].filename == __file__
    # The API rejects them with HTTP 400, so they are not sent.
    assert sent_payloads[0]["params"] == {"crop": True}


@pytest.mark.parametrize("addon_name", [AddonLabels.REMOVE_BG, "remove_bg"])
def test_remove_bg_legacy_params_warn_for_string_label(
    addons_api, sent_payloads, addon_name
):
    with pytest.warns(DeprecationWarning, match="`add_shadow`"):
        addons_api.execute(uuid4(), addon_name, {"add_shadow": False})

    assert sent_payloads[0]["params"] == {}


def test_remove_bg_supported_params_do_not_warn(addons_api, sent_payloads):
    params = AddonRemoveBGExecutionParams(
        crop=True, bg_color="81d4fa77", channels="rgba"
    )
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        addons_api.execute(uuid4(), AddonLabels.REMOVE_BG, params)

    assert sent_payloads[0]["params"] == {
        "crop": True,
        "bg_color": "81d4fa77",
        "channels": "rgba",
    }


def test_other_addons_do_not_warn_about_remove_bg_params(
    addons_api, sent_payloads
):
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        addons_api.execute(
            uuid4(), AddonLabels.AWS_LABEL_RECOGNITION, {"scale": "80%"}
        )


@pytest.mark.parametrize("bg_color", ["#81d4fa", "81d4f", "red", "81d4fa7"])
def test_remove_bg_bg_color_is_validated(bg_color):
    with pytest.raises(ValidationError):
        AddonRemoveBGExecutionParams(bg_color=bg_color)
