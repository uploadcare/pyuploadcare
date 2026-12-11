import os
import socket
import ssl
import warnings
from collections.abc import Callable, Iterable, Iterator
from time import time
from typing import IO, Any, cast
from uuid import UUID

from httpx2 import BaseTransport

from pyuploadcare import File, FileGroup, FileList, GroupList, conf
from pyuploadcare.account_project_client import AccountProjectAPIClient
from pyuploadcare.api import (
    AddonsAPI,
    DocumentConvertAPI,
    FilesAPI,
    GroupsAPI,
    MetadataAPI,
    ProjectAPI,
    TagsAPI,
    UploadAPI,
    VideoConvertAPI,
    WebhooksAPI,
)
from pyuploadcare.api.api import URLAPI
from pyuploadcare.api.auth import UploadcareAuth, UploadcareOAuth
from pyuploadcare.api.client import Client
from pyuploadcare.api.entities import (
    FileSearchInfo,
    ProjectInfo,
    UploadFileInfo,
    Webhook,
    WebhookEvent,
)
from pyuploadcare.api.responses import (
    FileListResponse,
    FileSearchResponse,
    GroupListResponse,
)
from pyuploadcare.api.search_entities import FileSearchRequest
from pyuploadcare.exceptions import DuplicateFileError, InvalidParamError
from pyuploadcare.helpers import (
    get_file_size,
    guess_mime_type,
    iterate_over_batches,
)
from pyuploadcare.resources.file import FileFromUrl, UploadProgress
from pyuploadcare.secure_url import BaseSecureUrlBuilder


DEFAULT_SSL_CONTEXT = ssl.create_default_context()


class Uploadcare:
    """Uploadcare client.

    Initialize client::

        >>> uploadcare = Uploadcare(public_key='<public-key>', secret_key='<secret-key>')

    Args:
        - public_key: Public key to access Uploadcare API.
        - secret_key: Secret ket to access Uploadcare API.
        - api_base: Rest API base url.
        - upload_base: Upload API base url.
        - cdn_base: CDN base url.
        - api_version: API version.
        - signed_uploads: Enable signed uploads. Ignored when ``oauth_token``
          is set: the token authorizes uploads instead of a signature.
        - signed_uploads_ttl: Signed uploads signature timeout in seconds.
        - verify_api_ssl: Verify Rest API SSL certificate.
        - verify_upload_ssl: Verify Upload API SSL certificate.
        - retry_throttled: Amount of retries after throttling header received.
        - user_agent_extension: Extra suffix to user agent to identify client.
        - timeout: HTTP requests timeout. If not set, default socket timeout is used.
        - batch_chunk_size: Amount of files to process at once
          in batch store and delete requests.
        - multipart_min_file_size: Mininum file size to use multipart uploading.
        - multipart_chunk_size: Chunk size in bytes for multipart uploading.
        - auth_class: Authentication class to use for API. Can not be
          combined with ``oauth_token``.
        - secure_url_builder: URL builder for secure delivery.
        - oauth_token: OAuth access token. When set, REST and Upload API
          requests are authorized with it (``Authorization: Bearer``, plus
          the public key in ``X-Uploadcare-Pub-Key``) instead of the project
          key pair; ``set_access_token()`` replaces it for both. Uploads are
          not signed, so ``secret_key`` is not needed. CDN requests never
          carry the token. A blank token counts as none. It also authorizes
          ``account_project_api``.
        - account_project_api_base: Account-scoped Project API base url.
          Defaults to ``api_base``: the Project API is served by the same
          host.
        - transport: httpx2 transport for REST, Upload, CDN and
          account-scoped Project API requests. Pass one shared instance to
          make many short-lived clients (e.g. one per caller token) reuse a
          single connection pool::

              >>> _TRANSPORT = httpx2.HTTPTransport(
              ...     limits=httpx2.Limits(max_connections=200),
              ... )
              >>> Uploadcare(..., oauth_token=token, transport=_TRANSPORT)

          TLS is configured on the transport, so ``verify_api_ssl`` and
          ``verify_upload_ssl`` are ignored when it is set. The client never
          closes the transport: closing it is up to the caller.

    """

    def __init__(
        self,
        public_key: str | None = conf.pub_key,
        secret_key: str | None = conf.secret,
        api_base=conf.api_base,
        upload_base=conf.upload_base,
        cdn_base=conf.cdn_base,
        api_version=conf.api_version,
        signed_uploads=conf.signed_uploads,
        signed_uploads_ttl=conf.signed_uploads_ttl,
        verify_api_ssl=conf.verify_api_ssl,
        verify_upload_ssl=conf.verify_upload_ssl,
        retry_throttled=conf.retry_throttled,
        user_agent_extension=conf.user_agent_extension,
        timeout=conf.timeout,
        batch_chunk_size=conf.batch_chunk_size,
        multipart_min_file_size=conf.multipart_min_file_size,
        multipart_chunk_size=conf.multipart_chunk_size,
        auth_class: type[UploadcareAuth] = UploadcareAuth,
        secure_url_builder: BaseSecureUrlBuilder | None = None,
        oauth_token: str | None = None,
        account_project_api_base: str | None = conf.project_api_base,
        transport: BaseTransport | None = None,
    ):
        if not public_key:
            raise ValueError("public_key is required")

        self.public_key = public_key
        self.secret_key = secret_key
        self.api_version = api_version
        self.api_base = api_base
        self.upload_base = upload_base
        self.cdn_base = cdn_base
        self.signed_uploads = signed_uploads
        self.signed_uploads_ttl = signed_uploads_ttl
        self.verify_api_ssl = verify_api_ssl
        self.verify_upload_ssl = verify_upload_ssl
        self.retry_throttled = retry_throttled
        self.user_agent_extension = user_agent_extension
        self.batch_chunk_size = batch_chunk_size
        self.multipart_min_file_size = multipart_min_file_size
        self.multipart_chunk_size = multipart_chunk_size
        self.secure_url_builder = secure_url_builder

        if timeout is conf.DEFAULT:
            timeout = socket.getdefaulttimeout()

        self.timeout = timeout

        if oauth_token is not None and not oauth_token.strip():
            oauth_token = None

        if oauth_token and auth_class is not UploadcareAuth:
            raise ValueError("`auth_class` and `oauth_token` are mutually exclusive")

        # One instance for the REST and Upload clients, so that replacing the
        # token applies to both at once.
        self.oauth: UploadcareOAuth | None = (
            UploadcareOAuth(oauth_token, public_key=public_key) if oauth_token else None
        )

        rest_auth: UploadcareAuth | UploadcareOAuth = (
            self.oauth
            if self.oauth is not None
            else auth_class(public_key, secret_key, self.api_version)  # type: ignore
        )

        self.rest_client = Client(
            base_url=api_base,
            auth=rest_auth,
            headers={"Accept": f"application/vnd.uploadcare-v{self.api_version}+json"},
            default_content_type="application/json",
            verify=(DEFAULT_SSL_CONTEXT if verify_api_ssl is True else verify_api_ssl),
            timeout=timeout,
            user_agent_extension=user_agent_extension,
            retry_throttled=retry_throttled,
            public_key=public_key,
            transport=transport,
        )

        self.upload_client = Client(
            base_url=upload_base,
            auth=self.oauth,
            verify=(
                DEFAULT_SSL_CONTEXT if verify_upload_ssl is True else verify_upload_ssl
            ),
            timeout=timeout,
            user_agent_extension=user_agent_extension,
            retry_throttled=retry_throttled,
            public_key=public_key,
            transport=transport,
        )

        # CDN requests never carry the OAuth token: `cdn_base` may point to
        # a third-party CDN.
        self.cdn_client = Client(
            base_url=cdn_base,
            verify=(
                DEFAULT_SSL_CONTEXT if verify_upload_ssl is True else verify_upload_ssl
            ),
            timeout=timeout,
            user_agent_extension=user_agent_extension,
            retry_throttled=retry_throttled,
            public_key=public_key,
            transport=transport,
        )

        api_config = {
            "public_key": public_key,
            "secret_key": secret_key,
            "signed_uploads_ttl": signed_uploads_ttl,
        }
        self.upload_api = UploadAPI(client=self.upload_client, **api_config)  # type: ignore
        self.files_api = FilesAPI(client=self.rest_client, **api_config)  # type: ignore
        self.groups_api = GroupsAPI(client=self.rest_client, **api_config)  # type: ignore
        self.video_convert_api = VideoConvertAPI(
            client=self.rest_client,
            **api_config,  # type: ignore
        )
        self.document_convert_api = DocumentConvertAPI(
            client=self.rest_client,
            **api_config,  # type: ignore
        )
        self.webhooks_api = WebhooksAPI(client=self.rest_client, **api_config)  # type: ignore
        self.project_api = ProjectAPI(client=self.rest_client, **api_config)  # type: ignore
        self.metadata_api = MetadataAPI(client=self.rest_client, **api_config)  # type: ignore
        self.tags_api = TagsAPI(client=self.rest_client, **api_config)  # type: ignore
        self.addons_api = AddonsAPI(client=self.rest_client, **api_config)  # type: ignore
        self.url_api = URLAPI(client=self.cdn_client, **api_config)

        # Account-scoped: works with every project of the token's user, not
        # only with `public_key`. Has its own auth: Project API requests must
        # not carry `X-Uploadcare-Pub-Key`.
        self._account_project_api: AccountProjectAPIClient | None = (
            AccountProjectAPIClient(
                token=oauth_token,
                api_base=account_project_api_base or api_base,
                verify_api_ssl=verify_api_ssl,
                retry_throttled=retry_throttled,
                user_agent_extension=user_agent_extension,
                timeout=timeout,
                transport=transport,
            )
            if oauth_token
            else None
        )

    @property
    def account_project_api(self) -> AccountProjectAPIClient:
        """Account-scoped Project API client.

        Unlike ``project_api``, which is scoped to the client's project, it
        manages every project the token's user owns or is a team member of::

            >>> uploadcare = Uploadcare(public_key='<public-key>',
            ...                         oauth_token='<access-token>')
            >>> uploadcare.account_project_api.list_projects()

        Only available when the client was created with ``oauth_token``.
        """
        if self._account_project_api is None:
            raise ValueError(
                "the account-scoped Project API needs an OAuth access token: "
                "pass `oauth_token`"
            )
        return self._account_project_api

    def file(
        self,
        cdn_url_or_file_id: str | UUID,
        file_info: dict[str, Any] | None = None,
    ) -> File:
        """File resource for working with user-uploaded files.

        It can take file UUID or group CDN url::

            >>> file_ = uploadcare.file('a771f854-c2cb-408a-8c36-71af77811f3b')
            >>> file_.cdn_url
            https://ucarecdn.com/a771f854-c2cb-408a-8c36-71af77811f3b/
            >>> print(uploadcare.file(
            ...     'https://ucarecdn.com/a771f854-c2cb-408a-8c36-71af77811f3b/-/effect/flip/'))
            https://ucarecdn.com/a771f854-c2cb-408a-8c36-71af77811f3b/-/effect/flip/

        """
        file_ = File(cdn_url_or_file_id, client=self)
        if file_info:
            file_.default_effects = file_info.get("default_effects")
            file_._info_cache = file_info
        return file_

    def file_from_url(self, token) -> FileFromUrl:
        return FileFromUrl(token, client=self)

    def file_group(
        self, group_id: str, group_info: dict[str, Any] | None = None
    ) -> FileGroup:
        """
        File Group resource for working with user-uploaded group of files.

        It can take group id or group CDN url::

            >>> file_group = uploadcare.file_group('0513dda0-582f-447d-846f-096e5df9e2bb~2')

        You can iterate ``file_group`` or get ``File`` instance by key::

            >>> [file_ for file_ in file_group]
            [<uploadcare.File 6c5e9526-b0fe-4739-8975-72e8d5ee6342>, None]
            >>> file_group[0]
            <uploadcare.File 6c5e9526-b0fe-4739-8975-72e8d5ee6342>
            >>> len(file_group)
            2

        But slicing is not supported because ``FileGroup`` is immutable::

            >>> file_group[:]
            TypeError: slicing is not supported

        If file was deleted then you will get ``None``::

            >>> file_group[1]
            None

        """
        file_group_ = FileGroup(group_id, client=self)
        file_group_._info_cache = group_info
        return file_group_

    def upload(  # noqa: C901
        self,
        file_handle: IO | str,
        store=None,
        size: int | None = None,
        callback: Callable[[UploadProgress], Any] | None = None,
        metadata: dict | None = None,
        tags: Iterable[str] | None = None,
    ) -> "File":
        """Uploads a file and returns ``File`` instance.

        Method can accept file object or URL. Depending of file object size
        direct or multipart upload method will be chosen.

        Upload from url::

            >>> uploadcare = Uploadcare(public_key='<public-key>', secret_key='<secret-key>')
            >>> file: File = uploadcare.upload("https://shorturl.at/fAX28")

        Upload small file, direct upload is used::

            >>> fh = open('small_file.jpg', 'rb')
            >>> file: File = uploadcare.upload(fh)

        Upload big file, multipart upload is used::

            >>> with open('big_file.mp4', 'rb') as fh:
            ...     file: File = uploadcare.upload(fh)

        To track uploading progress you can pass optional callback function::

            >>> def print_progress(info: UploadProgress):
            ...     print(f'{info.done}/{info.total} B')
            ...
            >>> with open('big_file.mp4', 'rb') as fh:
            ...     file: File = uploadcare.upload(fh, callback=print_progress)
            0/11000000 B
            5242880/11000000 B
            10485760/11000000 B
            11000000/11000000 B

        Args:
            - file_handle: file object or url to upload to. If file object
                is passed, ``File.upload_files`` (direct upload) or
                ``File.multipart_upload`` (multipart upload) will be used.
                If file URL is passed, ``File.upload_from_url_sync`` will be
                used for uploading.
            - store (bool | None): Should the file be automatically stored
                upon upload. Defaults to None.
                - False - do not store file
                - True - store file (can result in error if autostore
                               is disabled for project)
                - None - use project settings
            - size (int | None): file size in bytes.
                If not set, it is calculated by ``os.fstat``.
                Used for multipart uploading.
            - callback (Callable[[UploadProgress], Any] | None): Optional callback
                accepting ``UploadProgress`` to track uploading progress.
            - tags (Iterable[str] | None): Optional
                `tags <https://uploadcare.com/docs/file-tags/>`_ to attach to
                the uploaded file.
                Upload responses do not report tags back. After a direct
                upload nothing is cached, so reading ``File.tags`` fetches the
                file info and returns the stored tags. After a multipart
                upload the info from the upload response is cached, and that
                response has no tags, so ``File.tags`` is ``None`` until
                ``File.update_info()`` is called.

        Returns:
            ``File`` instance

        """

        # assume url is passed if str
        if isinstance(file_handle, str):
            file_url: str = file_handle
            return self.upload_from_url_sync(
                file_url,
                store=store,
                callback=callback,
                metadata=metadata,
                tags=tags,
            )

        file_obj: IO = file_handle

        if size is None:
            size = os.fstat(file_obj.fileno()).st_size

        # use direct upload for files less then multipart_min_file_size
        if size < self.multipart_min_file_size:
            files = self.upload_files(
                [file_obj], store=store, common_metadata=metadata, tags=tags
            )
            if not files:
                raise ValueError("Failed to get uploaded file from response")
            file: File = files[0]

            if callback:
                callback(UploadProgress(total=size, done=size))

            return file

        file = self.multipart_upload(
            file_obj,
            store=store,
            size=size,
            callback=callback,
            metadata=metadata,
            tags=tags,
        )
        return file

    @property
    def _sign_uploads(self) -> bool:
        # An OAuth token authorizes uploads in place of a signature.
        return bool(self.signed_uploads) and self.oauth is None

    @staticmethod
    def _format_store(store: bool | None) -> str:
        values_map: dict[Any, str] = {
            None: "auto",
            True: "1",
            False: "0",
        }

        if store not in values_map:
            store = None

        return values_map[store]

    def upload_files(
        self,
        file_objects: list[IO],
        store: bool | None = None,
        common_metadata: dict | None = None,
        tags: Iterable[str] | None = None,
    ) -> list["File"]:
        """Upload multiple files using direct upload.

        It support files smaller than 100MB only. If you want to upload larger files,
        use Multipart Uploads.

        Args:
            - file_objects: list of file objects to upload to
            - store (bool | None): Should the file be automatically stored
                upon upload. Defaults to None.
                - False - do not store file
                - True - store file (can result in error if autostore
                               is disabled for project)
                - None - use project settings
            - common_metadata:
                Dict with keys and values are all strings with constraints
                If presented it is set for each file from ``files`` collection
            - tags (Iterable[str] | None): Optional
                `tags <https://uploadcare.com/docs/file-tags/>`_.
                If presented they are set for each file from ``files``
                collection.

        Returns:
            ``File`` instance

        """

        def _file_name(file_object, index):
            return os.path.basename(file_object.name or "") or f"file{index}"

        files = {
            _file_name(file_object, index): (
                _file_name(file_object, index),
                file_object,
                guess_mime_type(file_object),
            )
            for index, file_object in enumerate(file_objects)
        }

        response = self.upload_api.upload(
            files=files,
            store=self._format_store(store),
            secure_upload=self._sign_uploads,
            expire=int(time()) + self.signed_uploads_ttl,
            common_metadata=common_metadata,
            tags=tags,
        )
        ucare_files = [self.file(response[file_name]) for file_name in files]
        return ucare_files

    def multipart_upload(  # noqa: C901
        self,
        file_obj: IO,
        store: bool | None = None,
        size: int | None = None,
        mime_type: str | None = None,
        callback: Callable[[UploadProgress], Any] | None = None,
        metadata: dict | None = None,
        tags: Iterable[str] | None = None,
    ) -> "File":
        """Upload file straight to s3 by chunks.

        Multipart Uploads are useful when you are dealing with files larger than 100MB
        or explicitly want to use accelerated uploads.

        Args:
            - file_obj: file object to upload to
            - store (bool | None): Should the file be automatically stored
                upon upload. Defaults to None.
                - False - do not store file
                - True - store file (can result in error if autostore
                               is disabled for project)
                - None - use project settings
            - size (int | None): file size in bytes.
                If not set, it is calculated by ``os.fstat``
            - mime_type (str | None): file mime type.
                If not set, it is guessed from filename extension.
            - callback (Callable[[UploadProgress], Any] | None): Optional callback
                accepting ``UploadProgress`` to track uploading progress.
            - metadata (dict | None): Optional metadata
            - tags (Iterable[str] | None): Optional
                `tags <https://uploadcare.com/docs/file-tags/>`_.

        Returns:
            ``File`` instance

        """
        if size is None:
            size = get_file_size(file_obj)

        if not mime_type:
            mime_type = guess_mime_type(file_obj)

        complete_response = self.upload_api.start_multipart_upload(
            file_name=file_obj.name,
            file_size=size,
            content_type=mime_type,
            store=self._format_store(store),
            secure_upload=self._sign_uploads,
            expire=int(time()) + self.signed_uploads_ttl,
            metadata=metadata,
            tags=tags,
        )

        multipart_uuid = complete_response["uuid"]

        parts: list[str] = complete_response["parts"]

        chunk = file_obj.read(self.multipart_chunk_size)

        uploaded_size = 0

        while chunk:
            chunk_url = parts.pop(0)
            self.upload_api.multipart_upload_chunk(chunk_url, chunk)
            uploaded_size += len(chunk)

            if callback:
                callback(UploadProgress(total=size, done=uploaded_size))

            chunk = file_obj.read(self.multipart_chunk_size)

        file_info: dict = self.upload_api.multipart_complete(multipart_uuid)
        return self.file(file_info["uuid"], file_info)

    def upload_from_url(
        self,
        url,
        store=None,
        filename=None,
        metadata=None,
        check_duplicates: bool | None = None,
        save_duplicates: bool | None = None,
        tags: Iterable[str] | None = None,
    ) -> FileFromUrl:
        """Uploads file from given url and returns ``FileFromUrl`` instance.

        Args:
            - url (str): URL of file to upload to
            - store (bool | None): Should the file be automatically stored
                upon upload. Defaults to None.
                - False - do not store file
                - True - store file (can result in error if autostore
                               is disabled for project)
                - None - use project settings
            - filename (str | None): Name of the uploaded file. If this not
                specified the filename will be obtained from response headers
                or source URL. Defaults to None.
            - check_duplicates (bool | None): Enables duplicate uploads
                prevention. If a file with the same source URL has been
                previously uploaded this method will raise DuplicateFileError.
            - save_duplicates (bool | None): Indicates if the URL should be
                stored by Uploadcare future check_duplicates usages.
            - tags (Iterable[str] | None): Optional
                `tags <https://uploadcare.com/docs/file-tags/>`_ to attach to
                the uploaded file.

        Returns:
            ``FileFromUrl`` instance

        """
        if store is None:
            store = "auto"
        elif store:
            store = "1"
        else:
            store = "0"

        token = self.upload_api.upload_from_url(
            source_url=url,
            store=store,
            filename=filename,
            metadata=metadata,
            secure_upload=self._sign_uploads,
            expire=int(time()) + self.signed_uploads_ttl,
            check_duplicates=check_duplicates,
            save_duplicates=save_duplicates,
            tags=tags,
        )
        file_from_url = FileFromUrl(token, self)
        return file_from_url

    def upload_from_url_sync(
        self,
        url,
        timeout=30,
        interval=0.3,
        metadata=None,
        until_ready=False,
        store=None,
        filename=None,
        callback: Callable[[UploadProgress], Any] | None = None,
        check_duplicates: bool | None = None,
        save_duplicates: bool | None = None,
        tags: Iterable[str] | None = None,
    ) -> File:
        """Uploads file from given url and returns ``File`` instance.

        Args:
            - url (str): URL of file to upload to
            - store (bool | None): Should the file be automatically stored
                upon upload. Defaults to None.
                - False - do not store file
                - True - store file (can result in error if autostore
                               is disabled for project)
                - None - use project settings
            - filename (str | None): Name of the uploaded file. If this not
                specified the filename will be obtained from response headers
                or source URL. Defaults to None.
            - timeout (int | None): seconds to wait for successful upload.
                Defaults to 30.
            - interval (float | None): interval between upload status checks.
                Defaults to 0.3.
            - until_ready (bool | None): should we wait until file is
                available via CDN. Defaults to False.
            - callback (Callable[[UploadProgress], Any] | None): Optional callback
                accepting ``UploadProgress`` to track uploading progress.
            - check_duplicates (bool | None): Enables duplicate uploads
                prevention. If a file with the same source URL has been
                previously uploaded this method will return the previously
                uploaded file.
            - save_duplicates (bool | None): Indicates if the URL should be
                stored by Uploadcare future check_duplicates usages.
            - tags (Iterable[str] | None): Optional
                `tags <https://uploadcare.com/docs/file-tags/>`_ to attach to
                the uploaded file.

        Returns:
            ``File`` instance

        Raises:
            ``TimeoutError`` if file wasn't uploaded in time

        """
        try:
            ffu = self.upload_from_url(
                url,
                store,
                filename,
                metadata=metadata,
                check_duplicates=check_duplicates,
                save_duplicates=save_duplicates,
                tags=tags,
            )
            return ffu.wait(
                timeout=timeout,
                interval=interval,
                until_ready=until_ready,
                callback=callback,
            )
        except DuplicateFileError as e:
            return self.file(e.file_id)

    def _extract_uuids(self, files: Iterable[str | File | UUID]) -> list[str]:
        """Convert various resource representation into string-based."""
        file_generator = (
            file_ if isinstance(file_, File) else File(file_, self) for file_ in files
        )

        def __extracts_uuids(files: Iterable[str | File]) -> list[str]:
            uuids: list[str] = []

            for file_ in files:
                if isinstance(file_, File):
                    uuids.append(file_.uuid)
                elif isinstance(file_, str):
                    uuids.append(file_)
                else:
                    raise ValueError(f"Invalid type for sequence item: {type(file_)}")

            return uuids

        uuids: list[str] = __extracts_uuids(file_generator)
        return uuids

    def store_files(self, files: Iterable[str | UUID | File]) -> None:
        """Stores multiple files by requesting Uploadcare API.

        Usage example::

            >>> uploadcare = Uploadcare(public_key='<public-key>', secret_key='<secret-key>')
            >>> files = [
            ... '6c5e9526-b0fe-4739-8975-72e8d5ee6342',
            ... 'a771f854-c2cb-408a-8c36-71af77811f3b'
            ... ]
            >>> uploadcare.store_files(files)

        Args:
            - files:
                List of file UUIDs, CND urls or ``File`` instances.
        """
        uuids = self._extract_uuids(files)

        for chunk in iterate_over_batches(uuids, self.batch_chunk_size):
            self.files_api.batch_store(chunk)

    def delete_files(self, files: Iterable[str | UUID | File]) -> None:
        """Deletes multiple files by requesting Uploadcare API.

        Usage example::

            >>> uploadcare = Uploadcare(public_key='<public-key>', secret_key='<secret-key>')
            >>> files = [
            ... '6c5e9526-b0fe-4739-8975-72e8d5ee6342',
            ... 'a771f854-c2cb-408a-8c36-71af77811f3b'
            ... ]
            >>> uploadcare.delete_files(files)

        Args:
            - files:
                List of file UUIDs, CND urls or ``File`` instances.
        """
        uuids = self._extract_uuids(files)

        for chunk in iterate_over_batches(uuids, self.batch_chunk_size):
            self.files_api.batch_delete(chunk)

    def create_file_group(self, files: list[File]) -> FileGroup:
        """Creates file group and returns ``FileGroup`` instance.

        It expects iterable object that contains ``File`` instances, e.g.::

            >>> uploadcare = Uploadcare(public_key='<public-key>', secret_key='<secret-key>')
            >>> file_1 = uploadcare.file('6c5e9526-b0fe-4739-8975-72e8d5ee6342')
            >>> file_2 = uploadcare.file('a771f854-c2cb-408a-8c36-71af77811f3b')
            >>> uploadcare.create_file_group([file_1, file_2])
            <uploadcare.FileGroup 0513dda0-6666-447d-846f-096e5df9e2bb~2>

        """
        if not files:
            raise InvalidParamError("set of files is empty")

        for file_ in files:
            if not isinstance(file_, File):
                raise InvalidParamError("all items have to be ``File`` instance")

        file_urls = [str(file_) for file_ in files]
        group_info = self.upload_api.create_group(
            files=file_urls,
            secure_upload=self._sign_uploads,
            expire=int(time()) + self.signed_uploads_ttl,
        )

        group = self.file_group(group_info["id"], group_info)
        return group

    def list_files(
        self,
        starting_point=None,
        ordering=None,
        limit: int | None = None,
        request_limit: int | None = None,
        stored: bool | None = None,
        removed: bool | None = None,
    ) -> FileList:
        """List files.

        Returns ``FileList`` instance providing iteration over all uploaded files.

        Args:
            - ``starting_point`` -- a starting point for filtering files.
              It is reflects a ``from`` parameter from REST API. Must be a timezone-aware
              ``datetime``; a plain ``date`` is taken as midnight UTC.
            - ``ordering`` -- a string with name of the field what must be used
              for sorting files. The actual list of supported fields you can find in
              documentation:
              https://uploadcare.com/docs/api/rest/file/files-list/#request.query.ordering
            - ``limit`` -- a total number of objects to be iterated.
              If not specified, all available objects are iterated;
            - ``request_limit`` -- a number of objects retrieved per request (page).
              Usually, you don't need worry about this parameter.
            - ``stored`` -- ``True`` to include only stored files,
              ``False`` to exclude, ``None`` is default, will not exclude anything;
            - ``removed`` -- ``True`` to include only removed files,
              ``False`` to exclude, ``None`` will not exclude anything.
              The default is ``False``.

        Files can't be stored and removed at the same time, such query will
        always return an empty set.

        But files can be not stored and not removed (just uploaded files).

        Usage example::

            >>> for f in uploadcare.list_files(removed=None):
            ...     print(f.datetime_uploaded)

        Count objects::

            >>> print('Number of stored files is', uploadcare.list_files(stored=True).count())

        """

        return FileList(
            client=self,
            starting_point=starting_point,
            ordering=ordering,
            limit=limit,
            request_limit=request_limit,
            stored=stored,
            removed=removed,
        )

    def get_upload_info(self, file_id: UUID | str | File) -> UploadFileInfo:
        """Get the info of an uploaded file from the Upload API.

        Works right after the upload, before the file is available in the
        REST API. ``is_ready`` is ``False`` until the file is available on
        the CDN. A removed or unknown file raises ``InvalidRequestError``.

        Usage example::

            >>> info = uploadcare.get_upload_info(
            ...     'a771f854-c2cb-408a-8c36-71af77811f3b'
            ... )
            >>> if info.is_ready:
            ...     print(info.original_filename, info.size)

        """
        if isinstance(file_id, File):
            return self.upload_api.info(file_id.uuid)
        return self.upload_api.info(file_id)

    def list_files_page(
        self,
        starting_point=None,
        ordering=None,
        request_limit: int | None = None,
        stored: bool | None = None,
        removed: bool | None = None,
    ) -> FileListResponse:
        """Get the first page of files.

        Takes the filters of ``list_files()``. The page has ``results``
        (``FileInfo``), ``total``, ``per_page``, ``next`` and ``previous``.
        ``next`` is ``None`` on the last page.

        Usage example::

            >>> page = uploadcare.list_files_page(stored=True, request_limit=50)
            >>> print(page.total)
            >>> for file_info in page.results:
            ...     print(file_info.uuid)

        Get the next page later, e.g. in another request::

            >>> cursor = page.next
            >>> page = uploadcare.fetch_files_page(cursor)

        """
        query_parameters = FileList(
            client=self,
            starting_point=starting_point,
            ordering=ordering,
            stored=stored,
            removed=removed,
        ).query_parameters()
        page = self.files_api.list_page(request_limit=request_limit, **query_parameters)
        return cast(FileListResponse, page)

    def fetch_files_page(self, next_url: str) -> FileListResponse:
        """Get the page of files that ``next_url`` points to.

        ``next_url`` is the ``next`` or ``previous`` of a page from
        ``list_files_page()``. A URL outside the REST API origin raises
        ``InvalidRequestError``.
        """
        return cast(FileListResponse, self.files_api.fetch_page(next_url))

    def search_files(
        self,
        request: FileSearchRequest | dict[str, Any],
        limit: int | None = None,
        offset: int | None = None,
        include_appdata: bool = False,
    ) -> FileSearchResponse:
        """Search files, returning a single page of results.

        One request can combine full-text search, exact matching, range
        filters and tag filters. At least one condition is required.

        Usage example::

            >>> from pyuploadcare import FileSearchRequest, TagsFilter
            >>> response = uploadcare.search_files(
            ...     FileSearchRequest(
            ...         query='sunset',
            ...         tags=TagsFilter(all_=['cat']),
            ...         sort=['-score'],
            ...     ),
            ...     limit=50,
            ... )
            >>> response.total
            2
            >>> for file_info in response.results:
            ...     print(file_info.original_filename, file_info.tags)

        The response is returned as is, because ``total``, ``per_page``,
        ``next``, ``previous`` and the per-result ``highlight`` are all
        meaningful. Use ``iterate_search_files`` to walk pages instead.

        Args:
            - request: a ``FileSearchRequest`` or a dict in the same shape.
            - limit: results per page, 1 to 100. The server defaults to 20.
            - offset: how many results to skip. ``offset + limit`` must not
                exceed 1000.
            - include_appdata: embed application data in every result.

        Returns:
            ``FileSearchResponse``

        """
        return self.files_api.search(
            request,
            limit=limit,
            offset=offset,
            include_appdata=include_appdata,
        )

    def iterate_search_files(
        self,
        request: FileSearchRequest | dict[str, Any],
        limit: int | None = None,
        request_limit: int | None = None,
        offset: int | None = None,
        include_appdata: bool = False,
    ) -> Iterator[FileSearchInfo]:
        """Iterate over file search results, page by page.

        Usage example::

            >>> for file_info in uploadcare.iterate_search_files(
            ...     {'tags': {'all': ['cat']}, 'sort': ['-datetime_uploaded']},
            ...     limit=200,
            ... ):
            ...     print(file_info.uuid)

        Always pass an explicit ``sort`` for a filter-only request, i.e. one
        without ``query`` or ``phrase``. Such a request has no relevance to
        rank by, so its order is undefined, and paging through an undefined
        order can skip or repeat files. A ``UserWarning`` is emitted when that
        happens.

        Search is limited to the first 1000 results; narrow the query instead
        of paging deeper.

        Args:
            - request: a ``FileSearchRequest`` or a dict in the same shape.
            - limit: total number of results to yield. ``None`` yields
                everything reachable.
            - request_limit: number of results retrieved per request (page).
                Usually, you don't need worry about this parameter.
            - offset: how many results to skip before the first page.
            - include_appdata: embed application data in every result.

        """
        search_request = FileSearchRequest.model_validate(request)

        if search_request.has_undefined_order():
            warnings.warn(
                "Paging through a filter-only search without `sort` is "
                "unreliable: the result order is undefined, so files may be "
                "skipped or repeated. Pass an explicit `sort`.",
                UserWarning,
                stacklevel=2,
            )

        return self.files_api.search_iterate(
            search_request,
            limit=limit,
            request_limit=request_limit,
            offset=offset,
            include_appdata=include_appdata,
        )

    def list_file_groups(
        self,
        starting_point=None,
        ordering=None,
        limit: int | None = None,
        request_limit: int | None = None,
    ):
        """List file groups.

        Return ``GroupList`` instance providing iteration over all groups for project.

        Args:
            - ``starting_point`` -- a starting point for filtering groups.
              It is reflects a ``from`` parameter from the REST API. Must be a timezone-aware
              ``datetime``; a plain ``date`` is taken as midnight UTC.
            - ``ordering`` -- a string with name of the field what must be used
              for sorting files. The actual list of supported fields you can find in
              documentation.
            - ``limit`` -- a total number of objects to be iterated.
              If not specified, all available objects are iterated;
            - ``request_limit`` -- a number of objects retrieved per request (page).
              Usually, you don't need worry about this parameter.

        Usage example::

            >>> from datetime import datetime, timedelta, timezone
            >>> last_week = datetime.now(timezone.utc) - timedelta(weeks=1)
            >>> for f in uploadcare.list_file_groups(starting_point=last_week):
            ...     print(f.datetime_created)

        Count objects::

            >>> print('Number of groups is', uploadcare.list_file_groups().count())

        """
        return GroupList(
            client=self,
            starting_point=starting_point,
            ordering=ordering,
            limit=limit,
            request_limit=request_limit,
        )

    def list_file_groups_page(
        self,
        starting_point=None,
        ordering=None,
        request_limit: int | None = None,
    ) -> GroupListResponse:
        """Get the first page of file groups.

        Takes the filters of ``list_file_groups()``. The page has ``results``
        (``GroupInfo``), ``total``, ``per_page``, ``next`` and ``previous``.

        Usage example::

            >>> page = uploadcare.list_file_groups_page(request_limit=20)
            >>> groups = list(page.results)
            >>> while page.next:
            ...     page = uploadcare.fetch_file_groups_page(page.next)
            ...     groups.extend(page.results)

        """
        query_parameters = GroupList(
            client=self,
            starting_point=starting_point,
            ordering=ordering,
        ).query_parameters()
        page = self.groups_api.list_page(
            request_limit=request_limit, **query_parameters
        )
        return cast(GroupListResponse, page)

    def fetch_file_groups_page(self, next_url: str) -> GroupListResponse:
        """Get the page of file groups that ``next_url`` points to.

        ``next_url`` is the ``next`` or ``previous`` of a page from
        ``list_file_groups_page()``. A URL outside the REST API origin raises
        ``InvalidRequestError``.
        """
        return cast(GroupListResponse, self.groups_api.fetch_page(next_url))

    def create_webhook(
        self,
        target_url: str,
        event: WebhookEvent = "file.uploaded",
        is_active=True,
        signing_secret=None,
    ) -> Webhook:
        """Create and subscribe to a webhook."""

        data = {
            "target_url": target_url,
            "event": event,
            "is_active": is_active,
        }

        if signing_secret:
            data["signing_secret"] = signing_secret

        return self.webhooks_api.create(data)

    def list_webhooks(self, limit=None) -> Iterable[Webhook]:
        """List of project webhooks."""

        return self.webhooks_api.list(limit=limit)

    def update_webhook(  # noqa: C901
        self,
        webhook_id: Webhook | int,
        target_url=None,
        event: WebhookEvent | None = None,
        is_active=None,
        signing_secret=None,
    ) -> Webhook:
        """Update webhook attributes."""

        if isinstance(webhook_id, Webhook):
            webhook_id = webhook_id.id

        data = {}
        if target_url is not None:
            data["target_url"] = target_url
        if event is not None:
            data["event"] = event
        if is_active is not None:
            data["is_active"] = is_active
        if signing_secret is not None:
            data["signing_secret"] = signing_secret

        return self.webhooks_api.update(webhook_id, data)  # type: ignore

    def delete_webhook(self, webhook_id: Webhook | int) -> None:
        """Unsubscribe and delete a webhook."""

        if isinstance(webhook_id, Webhook):
            webhook_id = webhook_id.id

        return self.webhooks_api.delete(webhook_id)  # type: ignore

    def unsubscribe_webhook(self, target_url: str) -> None:
        """Delete the webhooks that send events to ``target_url``.

        Deletes the webhooks for all events that use the URL; to delete one
        webhook, use ``delete_webhook()`` with its id.

        Usage example::

            >>> uploadcare.unsubscribe_webhook('https://example.com/hooks/')

        """
        self.webhooks_api.unsubscribe(target_url)

    def get_project_info(self) -> ProjectInfo:
        """Get info about account project."""

        return self.project_api.retrieve()

    def set_access_token(self, token: str) -> str:
        """Replace the OAuth access token used for the following requests.

        Applies to the REST, Upload and account-scoped Project APIs. Only
        available when the client was created with ``oauth_token``.
        """
        if self.oauth is None:
            raise ValueError(
                "the client is not authorized with OAuth: "
                "pass `oauth_token` to use an access token"
            )
        token = self.oauth.set_access_token(token)
        if self._account_project_api is not None:
            self._account_project_api.set_access_token(token)
        return token

    def generate_upload_signature(self) -> tuple[int, str]:
        """Expiration and signature for signed uploads."""
        if not self.secret_key:
            raise ValueError("secret_key is required")
        expire = int(time()) + self.signed_uploads_ttl
        signature = self.upload_api.generate_secure_signature(self.secret_key, expire)
        return expire, signature

    def generate_secure_url(self, handle: str | UUID, wildcard: bool = False) -> str:
        """
        Generate authenticated URL.
        :param handle: Can be one of the following: UUID, UUID with transformations, full URL.
        """
        if isinstance(handle, UUID):
            handle = str(handle)

        if not self.secure_url_builder:
            raise ValueError("secure_url_builder must be set")

        return self.secure_url_builder.build(handle, wildcard=wildcard)

    def generate_secure_url_token(
        self, handle: str | UUID, wildcard: bool = False
    ) -> str:
        """
        Generate token for authenticated URL.
        :param handle: Can be one of the following: UUID, UUID with transformations, full URL.
        """
        if isinstance(handle, UUID):
            handle = str(handle)

        if not self.secure_url_builder:
            raise ValueError("secure_url_builder must be set")

        return self.secure_url_builder.get_token(handle, wildcard=wildcard)
