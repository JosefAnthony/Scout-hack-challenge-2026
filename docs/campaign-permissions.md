# Campaign management permissions

## Permission matrix

| Role | View published campaigns | View drafts and unpublished campaigns | Create drafts | Edit campaigns | Publish or unpublish | Archive (specified, not implemented) | Delete |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Public visitor | Yes | No | No | No | No | Not available | Not available |
| Signed-in non-maintainer | Yes | No | No | No | No | Not available | Not available |
| Campaign maintainer | Yes | Yes | Yes | Yes | Yes | Not available | Not available |

New campaigns are private drafts and can be saved as a draft or published
immediately from the creation form. Publishing and unpublishing are reversible
visibility changes; unpublishing preserves campaign details and task
assignments. The [campaign lifecycle](campaign-lifecycle.md) specifies a future
`archived` state whose archive and restore transitions are maintainer-only, but
no archive/restore route or dashboard control exists yet. Archive is therefore
not available to any role. Delete is outside the lifecycle and is not granted
to any role.

The campaign creator does not receive separate ownership permissions. Create,
edit, preview, publish, and unpublish permissions are global: every configured
campaign maintainer has the same access to every campaign.

## Role assignment

Campaign maintainers are assigned by setting the comma-separated
`CAMPAIGN_MAINTAINERS` environment variable to Wikimedia usernames, for example:

```powershell
$env:CAMPAIGN_MAINTAINERS="EditorOne,Editor Two"
```

Whitespace around names is ignored and comparisons are case-insensitive. An
empty or unset variable grants no campaign-management access. Changes to the
variable take effect as the application process reads its environment; restart
the application after changing deployment configuration.

Users must also sign in through Wikimedia OAuth. The OAuth callback stores the
verified username in the session; it does not grant campaign permissions on its
own.

## Authorization checks

- `services/campaigns.py:is_campaign_maintainer` checks the signed-in username
  against `CAMPAIGN_MAINTAINERS`.
- `app.py:_require_campaign_maintainer` redirects signed-out users to login and
  denies signed-in non-maintainers with HTTP 403. The guard protects the
  management dashboard, draft creation, editing, previews, and publication
  changes.
- Campaign-changing POST requests also require a session CSRF token validated by
  `app.py:_validate_campaign_csrf`.
- Public campaign pages and `/api/tasks/campaigns` expose published campaigns
  only. Drafts and unpublished campaigns remain available only to authorized
  maintainers through the management dashboard and preview routes.

## Review state

There is no separate review state or reviewer role. Drafts are private,
maintainers can preview appearance and matching tasks, and publishing requires
an explicit confirmation dialog. A single maintainer role performs creation,
review, and publication. Adding multi-person review later requires a distinct
reviewer role, new permissions, and a `pending_review` lifecycle state; see
[Campaign lifecycle](campaign-lifecycle.md).

## Approval

This permission matrix was approved during task scoping on 2026-12-14. The
lifecycle rules and the no-separate-review-state decision are recorded in
[Campaign lifecycle](campaign-lifecycle.md). The application does not store an
individual approver identity.
