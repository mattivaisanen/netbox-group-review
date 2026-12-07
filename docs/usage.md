# Running access reviews

## 1. Sync groups from AD

**AD Review → Groups → Sync from AD** reads every group matching the
group filter. The background job repeats this every `sync_interval`
minutes.

## 2. Choose the groups to review

In the group list, tick the groups and choose **Edit Selected**. Set:

- **Under review**: yes
- **Review interval**: days between reviews (365 for yearly)
- **Reviewer**: the person responsible for the group, usually its owner
- **Reviewer group**: optional, a NetBox group whose members may also review

Run **Sync from AD** again, or wait for the next sync, to read the members.

## 3. Start a review

A review starts automatically when a group is due (never reviewed, or
the interval has passed since the last completed review). To start one
by hand, tick groups in the list and choose **Start Review**, or use the
button on a group's page.

Starting a review reads the group's members from AD once more and stores
a copy of each member's data in the review. Later changes in AD do not
change what the review shows.

## 4. Review the members

The reviewer opens the review (**AD Review → Reviews**) and, for each
member, picks **Approve** or **Remove**. A removal needs a comment
(the reason). **Save Decisions** stores the decisions; the reviewer can
come back later and continue. Each decision records the reviewer's name
and the time.

Points worth checking for each member:

- Is the account disabled? A disabled account in a privileged group
  should usually be removed.
- When did it last log on? Long-unused access is a candidate for removal.
- Does the person still need this access in their current role?
- Is the member a group (nested group)? Its own members get access too.
  Review that group separately.

With `block_self_review` on, a reviewer cannot decide on their own
account; another reviewer must.

## 5. Complete the review

When every member has a decision, **Complete Review** closes it. Add a
closing comment such as the change ticket for the removals. Decisions
cannot be changed after this.

## 6. Remove access in AD

The plugin does not change AD. An administrator removes the members
marked **Remove**. The next sync notices that they left the group and the
review shows "Removed in AD" with the date.

## Reports

On a review's page:

- **Printable / PDF**: a page for printing or saving as PDF, with a
  summary, all members and decisions, and signature lines.
- **Excel**: a Summary sheet and a Members sheet.
- **CSV**: the members and decisions.

On a group's page, the **Current Members** panel has CSV and Excel
downloads of the group's members as they are now.

All members of all reviewed groups can also be filtered and exported from
**AD Review → Accounts** (e.g. disabled accounts, or no logon since a
given date).

## Limits

- Only direct members are listed. Members of nested groups are not
  expanded; review the nested group itself.
- Members whose primary group is the reviewed group (e.g. *Domain Users*)
  are not in AD's member list and are not shown.
- Members from other domains or forests are listed by their DN only.
