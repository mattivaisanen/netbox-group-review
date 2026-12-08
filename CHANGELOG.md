# Changelog

## Unreleased

New:

- `server_uri` accepts a list of domain controllers, tried in order.
- `tls_verify` setting to turn off the certificate check (off shows a
  warning in the group list).

Fixed:

- With `auto_start_reviews` on, adding a group from AD starts its first
  review at once instead of at the next background sync.
- Syncs and reviews started by the background job were held for approval
  by netbox-change-approval. They now apply directly.
- The **Add from AD** and **Sync Now** buttons show even when the AD
  connection is not set up; the group list says which setting is missing.
  The old setting name `group_base_dn` is still read.
- TLS: without `ca_cert_file`, the system CA bundle is used, the same one
  OpenSSL trusts. Before, python-ldap could fail with "Can't contact LDAP
  server" although the certificate was valid.
- Connection errors explain the likely cause instead of "unknown error
  code".

## 0.1.0 (unreleased)

New:

- Groups added by searching AD by name, from any OU. Only added groups
  are stored and synced; renames and moves are followed by objectGUID.
- Members of groups under review read from AD (read-only): account type,
  enabled, created, last logon, password last set, account expiry.
- "Member since" from AD's replication metadata, or the first sync that
  saw the member when AD has no record.
- Groups selected for review with an interval, a reviewer and a reviewer
  group. Reviews start automatically when due, or by hand.
- Review page: approve or remove each member with a comment; reviewer and
  time recorded. Removals need a reason; no reviewing your own account.
  Completed reviews are final.
- Removals confirmed by the next sync and shown in the review.
- Reports per review (Excel, CSV, printable page) and per group (current
  members as Excel or CSV).
- Several base DNs for groups and for accounts.
- Syncs are system writes. Running one by hand needs the `sync` action.
- REST API, global search, and `prepare_group_review_uninstall`.
- One required dependency, python-ldap. Excel downloads need the optional
  `excel` extra (openpyxl).
