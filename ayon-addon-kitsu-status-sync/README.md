# Kitsu Status Sync (AYON server add-on)

An AYON **server add-on** that keeps AYON in step with Kitsu, with Kitsu as the master.
It runs inside the AYON server and adds what the stock Kitsu add-on does not cover.

> Written with the help of Claude Code. It has only been used in a small student production,
> so expect rough edges and read the code before running it on your server.

## What it does

- **Review status** - when the Kitsu processor changes an AYON task status, the status of the version under review
  is written onto the AYON version. Only the review results listed in `version_review_statuses` (default `rev`,
  `revision`, `Approved`, `approved`, `rejected`) count, so WIP never overwrites a Retake.
- **Schedule dates** - Kitsu task start / due dates (or the task type's bar in the production schedule)
  are copied to AYON task start / end dates. One way, never clears a date.
- **Assignees** - Kitsu task assignees are mirrored to AYON users (matched by email, then by the email local part).
  Read from the project route `data/projects/<id>/tasks?relations=true`: Zou's plain task list returns
  `assignees: null`. A task without that field is skipped, never read as "nobody".
- **Permissions** - Kitsu role -> AYON admin / manager / access group; Kitsu departments -> AYON project teams.
  Bots, service users and inactive people are left alone. Accounts are never created or deleted.
- **Pairing watch** - restarts the stock Kitsu processor when a new project is paired, because it only reads the
  pairing list at start-up.
- **Task catch-up** - requests a Kitsu full sync when a new folder is missing tasks.
- **Figma / FigJam links** - a Kitsu comment containing a section link gets the section rendered as a PNG preview.
- **Board images -> Kitsu Concept (automatic, off by default)** - with `figma_auto_enabled` and the board link set,
  the section named like an asset is watched. When its images change and stay unchanged for `figma_auto_quiet_minutes`,
  its render is posted on the asset's Concept task as a comment with a preview and the task goes to
  `figma_auto_status` (tasks already Approved keep their status). Sections that already hold images when the
  feature is first switched on are only remembered. The state lives in the Kitsu task data (`figma_auto_sig`).

Everything is optional and can be switched off or tuned in the add-on settings (permission sync, assignees,
schedule dates, the asset Added / Start / Due columns, Figma, the pairing watch).

## Changes

- **0.7.2** - permissions are re-applied 3 s after every login (`auth.login` event). An SSO login such as
  Keycloak can demote an admin to user, which the periodic sync only fixed up to `permission_sync_minutes` later.
- **0.7.1** - comments posted within the same second keep their real order (Zou sends created_at without
  microseconds, newest first), so a Retake no longer lands on the next note's version. Reported by Ukyo.
- **0.7.0** - automatic board -> Kitsu Concept upload (see above).
- **0.6.5** - assignee sync no longer clears AYON assignees (Zou's task list returns `assignees: null`); only
  review results set a version status; `permission_sync_apply` defaults to off; the asset columns loop has a switch
  (`asset_columns_enabled`). Thanks to Ukyo Matsuo for the lab test notes behind all four.

## Install

1. Zip `package.py` and the `server/` folder, upload the zip as an addon on your AYON server
   (`ayon_server_version >= 1.16.0`), and add it to a bundle.
2. In the add-on settings set the **Kitsu server URL**.
3. Create two AYON **secrets** that hold a Kitsu bot account (email, password) and enter their *names* in
   the settings. The add-on never stores or logs credentials itself.
4. Optional, for Figma: create a secret with a Figma personal access token (scope `file_content:read`).
5. Start with `permission_sync_apply` **off**. The planned permission changes then only appear in the add-on
   status (`GET /api/addons/kitsu_status_sync/<version>/status`), so you can check them first.

## Tests

`python test_logic.py` runs the pure-logic tests (no server needed).

## License

MIT
