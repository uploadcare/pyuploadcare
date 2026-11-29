===========
Project API
===========

Manages every project the OAuth token's user owns or is a team member of:
settings, usage and moderation thresholds. ``Uploadcare.project_api`` covers
only the client's own project.

::

    from pyuploadcare import AccountProjectAPIClient

    projects = AccountProjectAPIClient(token="<access-token>")

The token can also come from ``UPLOADCARE_OAUTH_TOKEN``. An ``Uploadcare``
client created with ``oauth_token`` provides the same client as
``uploadcare.account_project_api``.

Replace an expired token::

    projects.set_access_token("<new-access-token>")

Projects::

    for project in projects.list_projects(limit=50):
        print(project.pub_key, project.name)

    total = projects.count_projects()
    project = projects.get_project("a1dddc498fb8a82c6276")
    project = projects.create_project("Production")
    projects.delete_project(project)  # owner only

Update only the passed fields, and in ``features`` only the set ones::

    from pyuploadcare import ProjectFeature, ProjectFeatures, UploadsFeature

    projects.update_project(
        project,
        is_search_index_allowed=True,
        features=ProjectFeatures(
            uploads=UploadsFeature(filesize_limit=10_000_000, autostore=False),
            svg_validation=ProjectFeature(is_enabled=True),
        ),
    )

- ``filesize_limit`` is in bytes, ``image_resolution_limit`` in pixels (1 to
  75 million); both in whole millions. ``None`` resets a limit to the plan's
  value.
- ``features`` can also be a dict. Invalid values raise before the request.
- ``get_project().features`` is not accepted back: features outside the
  owner's plan are rejected.

Adaptive Bitrate Streaming profiles replace the existing ones; omit ``h265``
to remove it::

    from pyuploadcare import (
        AdaptiveBitrateStreamingFeature,
        AdaptiveBitrateStreamingProfile,
        AdaptiveBitrateStreamingProfiles,
    )

    projects.update_project(
        project,
        features=ProjectFeatures(
            adaptive_bitrate_streaming=AdaptiveBitrateStreamingFeature(
                is_enabled=True,
                profiles=AdaptiveBitrateStreamingProfiles(
                    h264=AdaptiveBitrateStreamingProfile(
                        resolutions=["360p", "720p", "1080p"]
                    ),
                ),
            ),
        ),
    )

Daily usage. Only complete UTC days of the last 90 are available. Dates must
be timezone-aware::

    from datetime import datetime, timezone

    oct_1 = datetime(2026, 10, 1, tzinfo=timezone.utc)
    oct_31 = datetime(2026, 10, 31, tzinfo=timezone.utc)

    usage = projects.get_usage(project, oct_1, oct_31)
    traffic = projects.get_usage_metric(project, "traffic", oct_1, oct_31)

Moderation thresholds need unsafe content detection on the owner's plan.
Setting them replaces all of them; thresholds from
``get_moderation_thresholds()`` can be passed back::

    from pyuploadcare import ModerationThreshold

    categories = projects.list_moderation_categories()

    projects.set_moderation_thresholds(project, [
        ModerationThreshold(category_id=4, threshold_percentage="30.5"),
        {"category_id": 5, "threshold_percentage": "45"},
    ])
    thresholds = projects.get_moderation_thresholds(project)

MIME types for ``mime_type_filtering``::

    mime_types = projects.list_mime_types()
