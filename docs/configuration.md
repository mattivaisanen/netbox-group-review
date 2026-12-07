# Configuration

Settings go in `PLUGINS_CONFIG['netbox_group_review']` in NetBox's
`configuration.py`. Restart NetBox and the worker (`netbox-rq`) after a
change.

## Connection

| Setting | Default | Meaning |
|---|---|---|
| `server_uri` | — | `ldaps://host` (port 636) or `ldap://host` (port 389). Required. |
| `bind_dn` | — | DN or `DOMAIN\user` of the account used to read AD. Empty: anonymous bind. |
| `bind_password` | — | Password of that account. |
| `start_tls` | `False` | Upgrade an `ldap://` connection to TLS. |
| `ca_cert_file` | — | CA certificate (PEM) to verify the server. Empty: the system's CA store. |
| `timeout` | `10` | Connect and read timeout, in seconds. |

Use `ldaps://` or `start_tls`. A plain `ldap://` connection sends the
bind password in clear text.

The password can be read from the environment instead of the file:

```python
import os
PLUGINS_CONFIG = {
    'netbox_group_review': {
        'bind_password': os.environ.get('GROUP_REVIEW_BIND_PASSWORD', ''),
        ...
    },
}
```

## What is read

| Setting | Default | Meaning |
|---|---|---|
| `group_base_dn` | — | Where groups are searched for. Required. |
| `group_filter` | `(objectClass=group)` | LDAP filter for the groups to list, e.g. `(&(objectClass=group)(cn=APP-*))`. |
| `user_base_dn` | `group_base_dn` | Where member accounts are searched for. Usually the domain root. |

Every group matching the filter is listed in NetBox. Members are read
only for groups marked **Under review**.

## Schedule and review rules

| Setting | Default | Meaning |
|---|---|---|
| `sync_interval` | `1440` | Minutes between background syncs. `0` turns the background sync off. |
| `auto_start_reviews` | `True` | Start a review automatically when a group's next review is due. |
| `review_days` | `30` | Days a reviewer has to finish a review (its due date). |
| `block_self_review` | `True` | A reviewer cannot decide on an account whose name matches their NetBox username. |
| `stale_logon_days` | `90` | On the review page, logons older than this are highlighted. |

The background sync runs in NetBox's worker (`manage.py rqworker`). The
worker must run for scheduled syncs and automatic reviews.

## Data read from AD

| NetBox field | AD attribute | Note |
|---|---|---|
| Created in AD | `whenCreated` | |
| Last logon | `lastLogonTimestamp` | Replicated to every DC, but can lag the real last logon by up to 14 days. |
| Enabled | `userAccountControl` | |
| Password last set | `pwdLastSet` | |
| Account expires | `accountExpires` | |
| Member since | `msDS-ReplValueMetaData` | When the member was added to the group. |

`msDS-ReplValueMetaData` records when each member was added, so the
"member since" date is correct from the first sync. Members added before
the forest supported linked-value replication (Windows 2003 forest level)
have no such record; for those, and if the attribute cannot be read, the
date of the first sync that saw the member is used. The review shows which
source each date comes from.

## Permissions

NetBox permissions on the plugin's models decide who can do what:

| Task | Permission |
|---|---|
| See groups, accounts and reviews | `view` on the matching model |
| Mark groups for review, set reviewers, run a sync | `change` on *AD group* |
| Start a review | `add` on *review* |
| Record decisions, complete a review | `change` on *review item*, and be the group's reviewer or in its reviewer group |
| Edit or cancel an open review | `change` on *review* |
| Delete a review | superuser only |
