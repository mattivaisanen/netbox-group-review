# Configuration

Settings go in `PLUGINS_CONFIG['netbox_group_review']` in NetBox's
`configuration.py`. Restart NetBox and the worker (`netbox-rq`) after a
change.

## Connection

| Setting | Default | Meaning |
|---|---|---|
| `server_uri` | — | `ldaps://host` (port 636) or `ldap://host` (port 389), or a list of them. Required. |
| `bind_dn` | — | DN or `DOMAIN\user` of the account used to read AD. Empty: anonymous bind. |
| `bind_password` | — | Password of that account. |
| `start_tls` | `False` | Upgrade an `ldap://` connection to TLS. |
| `ca_cert_file` | — | CA certificate (PEM) to verify the server. Empty: the system's CA bundle (e.g. `/etc/ssl/certs/ca-certificates.crt`). |
| `tls_verify` | `True` | `False` turns off the server certificate check (trust and host name). For testing only; see below. |
| `timeout` | `10` | Connect and read timeout, in seconds. |

The plugin only reads from AD: its connection refuses every write call.
Give it an account without write rights all the same, so AD enforces it
too.

Use `ldaps://` or `start_tls`. The server certificate must be trusted
and its name must match the host in `server_uri`: use the domain
controller's full name, not its IP address.

A shared DNS name that points at several domain controllers usually
fails this check, because each controller's certificate carries its own
name. List the controllers instead; they are tried in order until one
answers:

```python
'server_uri': ['ldaps://dc01.example.org', 'ldaps://dc02.example.org'],
```

(Or add the shared name to the controllers' certificates as a subject
alternative name.)

`'tls_verify': False` skips the certificate check altogether. The
connection is still encrypted, but anyone who can pose as a domain
controller on the network receives the bind password. Use it only to get
started, and fix the certificate or `server_uri` instead. While it is off,
the group list shows a warning. A plain `ldap://` connection sends the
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
| `base_dn` | — | Where groups are searched for: one DN or a list, usually the domain root. Required. |
| `group_filter` | `(objectClass=group)` | Only objects matching this filter can be added, e.g. `(&(objectClass=group)(!(cn=Domain*)))`. |
| `user_base_dn` | `base_dn` | Where member accounts are searched for: one DN or a list. |
| `search_limit` | `50` | Most groups shown for one search on the **Add from AD** page. |

Groups are not listed in bulk. They are found by name on the **Add from
AD** page and added one by one, wherever they are in the directory, so
OUs do not need to be listed here. Only added groups are stored and
synced.

Several base DNs (all on the same server):

```python
'base_dn': ['OU=Corp,DC=example,DC=org', 'OU=Partners,DC=example,DC=org'],
```

Members found outside the user base DNs are still read one by one, so a
narrow `user_base_dn` only makes the sync slower, never incomplete.

## Schedule and review rules

| Setting | Default | Meaning |
|---|---|---|
| `sync_interval` | `1440` | Minutes between background syncs of the added groups. `0` turns the background sync off. |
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

## Approval workflows

Syncs, groups added from AD and reviews started by the background job are
written as the system, not as the user who started them. They are not
entered in the change log under that user, and with netbox-change-approval
installed they apply without approval.

Changing a group's review settings, starting a review by hand and
completing a review are normal user changes. To let a group's assigned
reviewer make them without approval, add a NetBox permission with the action `bypass_approval` on
*AD group* and *Review campaign*, assigned to the users or groups who
review, with this constraint:

```json
{"reviewer": "$user"}
```

Recording decisions on members is never held for approval.

## Permissions

NetBox permissions on the plugin's models decide who can do what:

| Task | Permission |
|---|---|
| See groups, accounts and reviews | `view` on the matching model |
| Add groups from AD | `add` on *AD group* |
| Change review settings of groups | `change` on *AD group* |
| Run a sync by hand (**Sync Now**) | the custom action `sync` on *AD group* |
| Start a review | `add` on *review* |
| Record decisions, complete a review | `change` on *review item*, and be the group's reviewer or in its reviewer group |
| Edit or cancel an open review | `change` on *review* |
| Delete a review | superuser only |
