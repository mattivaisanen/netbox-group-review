# Changelog

## 0.1.0 (unreleased)

New:

- Sync of AD groups over LDAP (read-only), and of the members of groups
  under review: account type, enabled, created, last logon, password last
  set, account expiry.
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
- REST API, global search, and `prepare_group_review_uninstall`.
