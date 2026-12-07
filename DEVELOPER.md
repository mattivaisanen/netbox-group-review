# Developer guide

How the plugin is put together, and why.

## Ground rules

- **NetBox 4.7+ only**, through documented plugin extension points:
  generic views, `register_model_view`, `system_job`, search indexes,
  `ObjectAction`. No monkey-patching and no changes to NetBox's own tables.
- **No dependency on other plugins.**
- **Read-only towards AD.** The LDAP connection is opened with
  `read_only=True`; nothing in the plugin writes to the directory.
- **Reviews are evidence.** A review copies each member's data when it
  starts (`ReviewItem`), so later syncs never change it. Decisions are
  stored with the reviewer's name as text, so they survive the NetBox
  user being deleted. Completed reviews cannot change; only superusers can
  delete one.
- **Safe to remove.** Foreign keys to NetBox tables use
  `db_constraint=False`, so leftover tables never block deleting a user or
  group. `prepare_group_review_uninstall` cleans up the rows in NetBox's
  tables that point at this plugin.
- **No database queries or LDAP calls at startup.** `ready()` only imports
  `jobs.py`, which registers the sync job.

## Module map

| Module | Responsibility |
|---|---|
| `ldap_client.py` | `Directory`: connection, paged searches, ranged reads of `member` and `msDS-ReplValueMetaData`. `parse_*`: raw LDAP values to Python. |
| `sync.py` | Copies groups, accounts and memberships into NetBox. Saves a row only when its data changed. |
| `campaigns.py` | The review rules: who may review (`can_review`), starting a review, recording a decision, completing. Views and the job go through here. |
| `models.py` | `ADGroup`, `ADAccount`, `GroupMembership` (mirrors of AD), `ReviewCampaign` and `ReviewItem` (the evidence). |
| `reports.py` | Report rows and the CSV and Excel output. |
| `jobs.py` | The background sync and automatic review start (`system_job`). |
| `object_actions.py` | The **Start Review** button for ticked groups. |
| `views.py`, `forms.py`, `filtersets.py`, `tables.py`, `urls.py`, `navigation.py`, `search.py`, `api/` | Standard NetBox UI, search and REST API. |
| `management/commands/prepare_group_review_uninstall.py` | Removes rows that would break NetBox pages once the plugin is gone. |

## Directory details

- **Ranged attributes.** AD returns at most 1500 values of a multi-valued
  attribute per answer (`member;range=0-1499`). `_read_ranged()` asks for
  the next range until the answer ends in `*`. ldap3's own `auto_range` is
  turned off so this is explicit and testable.
- **Members.** The group's `member` attribute is the source of truth.
  Their attributes come from one `(memberOf=<group DN>)` search; members
  it does not return (other domains, foreign security principals) are read
  one by one, and kept by DN alone if that fails.
- **Member since.** `msDS-ReplValueMetaData` holds one XML document per
  linked value. `ftimeCreated` is when the member was (last) added; values
  with a real `ftimeDeleted` are removed links waiting for garbage
  collection and are skipped.
- **Identity.** Groups and accounts are matched by `objectGUID`, which
  survives renames and moves.
- **Time values.** `whenCreated` is generalized time; `lastLogonTimestamp`,
  `pwdLastSet` and `accountExpires` are Windows FILETIME (100 ns since
  1601). 0 and `0x7FFFFFFFFFFFFFFF` mean "never".

## Membership history

A membership that disappears from AD gets `removed_at`; it is never
deleted. If the account is added back, a new row is made (a partial
unique constraint allows one current row per group and account). A review
item links to its membership, so a removal decided in a review shows when
the sync confirmed it.

## Tests

```bash
cd /opt/netbox/netbox && python manage.py test netbox_group_review
```

The tests replace `Directory` with a fake, so no AD is needed. Every
behavior change gets a test.
