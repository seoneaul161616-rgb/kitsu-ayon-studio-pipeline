from ayon_server.settings import BaseSettingsModel, SettingsField


class KitsuStatusSyncSettings(BaseSettingsModel):
    enabled: bool = SettingsField(True, title="Enabled")
    kitsu_server: str = SettingsField(
        "",
        title="Kitsu server URL",
        description="Same URL as the Kitsu addon, e.g. https://kitsu.example.com (no /api).",
    )
    login_email_secret: str = SettingsField(
        "",
        title="Kitsu login email (secret name)",
        description="Name of the AYON secret that holds the Kitsu bot email (same as the Kitsu addon).",
    )
    login_password_secret: str = SettingsField(
        "",
        title="Kitsu login password (secret name)",
        description="Name of the AYON secret that holds the Kitsu bot password (same as the Kitsu addon).",
    )
    reconcile_minutes: int = SettingsField(
        30,
        title="Full check every N minutes",
        description="Also re-check every Kitsu-paired task this often, for changes no event reported. 0 = off.",
        ge=0,
    )
    date_sync_minutes: int = SettingsField(
        5,
        title="Copy Kitsu schedule dates (and assignees) every N minutes",
        description="Kitsu task start / due dates -> AYON task Start date / End date, and the assignees when "
                    "enabled below. Two Kitsu requests per project per run (+1 for persons). 0 = off.",
        ge=0,
    )
    date_fallback_task_type: bool = SettingsField(
        True,
        title="Tasks without dates use their task type's schedule bar",
        description="A Kitsu task with no start / due date gets the dates of its task type in the Kitsu "
                    "production schedule.",
    )
    assignee_sync: bool = SettingsField(
        True,
        title="Mirror Kitsu task assignees to AYON",
        description="Kitsu is the master. A Kitsu person is matched to the AYON user with the same email, else the "
                    "AYON user named after the email part before '@' (Keycloak-style naming). Unmatched people are "
                    "skipped and listed in the addon status.",
    )
    restart_processor_on_new_pairing: bool = SettingsField(
        True,
        title="Restart the Kitsu processor when a new project is paired",
        description="The stock Kitsu processor reads the paired-project list only at start-up, so live Kitsu "
                    "changes of a project paired later never reach AYON. Checked every 2 minutes; the restart "
                    "also runs a full sync of every paired project.",
    )
    permission_sync_minutes: int = SettingsField(
        3,
        title="Copy Kitsu permissions to AYON every N minutes",
        description="Kitsu role -> AYON admin / manager / access group on each Kitsu production the person is in; "
                    "Kitsu departments -> AYON project teams. Kitsu is the master. 0 = off.",
        ge=0,
    )
    permission_sync_apply: bool = SettingsField(
        False,
        title="Apply permission changes",
        description="Off (default) = only list what would change in the addon status (GET .../status). Turn on "
                    "after checking that list: applying also demotes AYON admins whose Kitsu role is artist.",
    )
    version_review_statuses: list[str] = SettingsField(
        default_factory=lambda: ["rev", "revision", "Approved", "approved", "rejected"],
        title="Kitsu statuses that set a version status",
        description="Short names (case-sensitive) of the review results that are copied to AYON versions. Other "
                    "statuses (Todo, WIP ...) never touch a version, so a note posted with the task's current status "
                    "does not stamp it on a new version and WIP does not overwrite a Retake. Empty = every status.",
    )
    asset_columns_enabled: bool = SettingsField(
        True,
        title="Added / Start / Due columns on Kitsu assets",
        description="Every 2 minutes the Added date is written on new Kitsu assets and the asset Start / Due is "
                    "copied to its tasks. Off = the loop does nothing.",
    )
    figma_enabled: bool = SettingsField(
        True,
        title="Figma / FigJam links -> Kitsu preview",
        description="A Kitsu comment on the task types below that holds a FigJam / Figma section link "
                    "('Copy link to selection') gets the section rendered as a PNG preview on that comment, and the "
                    "task data gets 'figma_url'. Problems (whole-page link, no access) are answered with a reply.",
    )
    figma_token_secret: str = SettingsField(
        "figma_token",
        title="Figma token (secret name)",
        description="Name of the AYON secret that holds the Figma personal access token "
                    "(scope file_content:read). The token never leaves the server.",
    )
    figma_task_types: list[str] = SettingsField(
        default_factory=lambda: ["Concept"],
        title="Kitsu task types that take Figma links",
    )
    figma_poll_seconds: int = SettingsField(
        60,
        title="Check new Kitsu comments every N seconds",
        description="One Kitsu request per paired production per run. 0 = off.",
        ge=0,
    )
    figma_auto_enabled: bool = SettingsField(
        False,
        title="Board images -> Kitsu Concept automatically",
        description="When the section of an asset on the concept board (named like the asset) holds new or changed "
                    "images and nothing changes for the quiet time below, its render is posted on the asset's Kitsu "
                    "Concept task as a comment with a preview. Needs the board link below. Sections that already "
                    "hold images when this is first switched on are only remembered, not uploaded.",
    )
    figma_auto_quiet_minutes: int = SettingsField(
        10,
        title="Quiet time before the automatic upload (minutes)",
        description="The artist may still be arranging images; the upload waits until the section stopped changing.",
        ge=1,
    )
    figma_auto_status: str = SettingsField(
        "rev",
        title="Kitsu status set by the automatic upload (short name)",
        description="Short name of the Kitsu status the Concept task gets with the upload (look it up in Kitsu "
                    "task statuses; 'rev' is Review in our Kitsu). Tasks already Approved / approved keep their "
                    "status. Empty = never change the status.",
    )
    figma_scale: float = SettingsField(
        2.0,
        title="Render scale",
        description="Figma export scale (1-4). Very large sections fall back to 1.",
        ge=1.0,
        le=4.0,
    )
    figma_board_url: str = SettingsField(
        "",
        title="Concept board (FigJam link)",
        description="The Launcher 'FigJam' button opens the section of this board named like the asset.",
    )
    figma_template_section: str = SettingsField(
        "_TEMPLATE_CONCEPT",
        title="Template section name",
        description="Opened when an asset has no section yet: the artist duplicates it and renames it to the asset.",
    )
    figma_max_age_hours: int = SettingsField(
        24,
        title="Ignore comments older than N hours at server start",
        ge=1,
    )
