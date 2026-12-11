import re
import typing


if typing.TYPE_CHECKING:
    from httpx2 import Response


DEFAULT_RETRY_AFTER = 15  # in seconds

# RFC 7235: `auth-param = token "=" ( token / quoted-string )`. Several
# challenges may share one header, as may several headers joined by ", ".
_AUTH_PARAM = r'\w+=(?:"(?:[^"\\]|\\.)*"|[^\s,"]+)'
_BEARER_CHALLENGE = re.compile(
    rf"(?:^|,)\s*Bearer\b(?P<params>(?:\s*,?\s*{_AUTH_PARAM})*)",
    re.IGNORECASE,
)
_BEARER_PARAM = re.compile(r'(\w+)=(?:"((?:[^"\\]|\\.)*)"|([^\s,"]+))')
_QUOTED_PAIR = re.compile(r"\\(.)")


class UploadcareException(Exception):
    """The base of SDK errors.

    ``response`` is the API response of an error that one caused, else None.
    """

    def __init__(self, message: str, response: "Response | None" = None) -> None:
        super().__init__(message)
        self.response = response

    @property
    def bearer_challenge(self) -> dict[str, str] | None:
        """Params of the response's ``WWW-Authenticate: Bearer`` challenge.

        An OAuth error has ``error`` (RFC 6750), e.g.
        ``{"error": "insufficient_scope", "scope": "project:files:read"}``.
        Other challenges may have only ``realm``. None without a challenge.
        """
        if self.response is None:
            return None
        header = self.response.headers.get("www-authenticate", "")
        challenge = _BEARER_CHALLENGE.search(header)
        if challenge is None:
            return None
        return {
            name: _QUOTED_PAIR.sub(r"\1", quoted) if quoted else token
            for name, quoted, token in _BEARER_PARAM.findall(challenge["params"])
        }


class APIConnectionError(UploadcareException):
    """Network communication with Uploadcare errors."""


class TimeoutError(UploadcareException):
    """Timed out errors.

    It raises when user wants to wait the result of api requests, e.g.::

        $ ucare store --wait 6c5e9526-b0fe-4739-8975-72e8d5ee6342

    """


class AuthenticationError(UploadcareException):
    """The credentials were rejected (HTTP 401)."""


class PermissionDeniedError(UploadcareException):
    """The request is not allowed (HTTP 403), e.g. by the project's plan."""


class APIError(UploadcareException):
    """API errors, e.g. bad json."""


class InvalidRequestError(UploadcareException, ValueError):
    """Invalid service parameters errors, e.g status 404"""


class InvalidParamError(InvalidRequestError):
    """Invalid parameters errors, e.g. invalid UUID"""


class ThrottledRequestError(UploadcareException):
    """Raised when request was throttled."""

    def __init__(self, response: "Response") -> None:
        try:
            self.wait = int(response.headers.get("retry-after", DEFAULT_RETRY_AFTER))
        except ValueError:
            self.wait = DEFAULT_RETRY_AFTER
        self.wait += 1
        super().__init__(
            f"Request was throttled, retry in {self.wait} seconds",
            response=response,
        )


class UploadError(UploadcareException):
    """Upload errors.

    It raises when user wants to wait the result of::

        $ ucare upload_from_url --wait http://path.to/file.jpg

    """


class DuplicateFileError(UploadError):
    """
    Raised within UploadAPI.upload_from_url if check_duplicates is True
    and file was already been uploaded before)
    """

    file_id: str

    def __init__(self, message: str, file_id: str) -> None:
        super().__init__(message)
        self.file_id = file_id


class DefaultResponseClassNotDefined(Exception):
    def __init__(self) -> None:
        super().__init__("Need define default response class for API.")


class MetadataValidationError(InvalidParamError):
    """
    Raised when a 'key' or 'value' of metadata did not satisfy the constraints
    """


class TagValidationError(InvalidParamError):
    """
    Raised when a tag did not satisfy the constraints
    """


class WebhookIsNotUnique(InvalidRequestError):
    """
    Raised while creating or updating webhook
    when pair ('project', 'target_url') is not unique
    """
