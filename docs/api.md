# REST API

Base URL: `/api/plugins/group-review/`. Uses NetBox's API tokens and
permissions.

| Endpoint | Methods | Content |
|---|---|---|
| `groups/` | GET, PATCH, PUT | AD groups. Only the review settings can be changed: `review_enabled`, `review_interval_days`, `reviewer`, `reviewer_group`, `comments`, `tags`. |
| `accounts/` | GET | Accounts that are members of reviewed groups. |
| `memberships/` | GET | Group memberships, current and past (`removed_at` set). |
| `reviews/` | GET | Reviews, each with its members and decisions (`items`). |

Reviews are started and decided in the web interface, where the reviewer
sees each member's data.

Useful filters:

```
GET groups/?review_enabled=true
GET accounts/?enabled=false&group_id=12
GET accounts/?last_logon_before=2026-01-01
GET memberships/?group_id=12&current=true
GET reviews/?status=open
```

Put a group under review:

```
PATCH groups/12/
{"review_enabled": true, "review_interval_days": 365, "reviewer": 4}
```
