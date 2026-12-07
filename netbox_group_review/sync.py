"""
Copies groups, members and membership dates from Active Directory into
NetBox. Read-only towards the directory.

- Every group matching the configured filter is synced (name, DN,
  description), so it can be picked for review.
- Members are read only for groups under review.
- A membership that disappears from AD is kept with removed_at set. This
  is how a removal decided in a review is confirmed.

Rows are saved only when their data changed, so a sync does not flood
NetBox's change log.
"""
import logging
from dataclasses import dataclass, field

from django.db import transaction
from django.utils import timezone

from .choices import MemberSinceSourceChoices
from .ldap_client import Directory
from .models import ADAccount, ADGroup, GroupMembership

logger = logging.getLogger('netbox_group_review.sync')

ACCOUNT_FIELDS = (
    'object_guid', 'distinguished_name', 'account_type', 'sam_account_name', 'display_name', 'user_principal_name',
    'email', 'description', 'enabled', 'when_created', 'last_logon', 'password_last_set', 'account_expires',
)


@dataclass
class SyncResult:
    groups_added: int = 0
    groups_updated: int = 0
    groups_missing: int = 0
    members_added: int = 0
    members_removed: int = 0
    errors: list = field(default_factory=list)

    def __str__(self):
        text = (
            f'{self.groups_added} groups added, {self.groups_updated} updated, {self.groups_missing} no longer in AD; '
            f'{self.members_added} memberships added, {self.members_removed} removed'
        )
        if self.errors:
            text += f'; {len(self.errors)} errors'
        return text


def _apply(obj, values):
    """Set the values on obj. True if any of them changed."""
    changed = False
    for name, value in values.items():
        if getattr(obj, name) != value:
            setattr(obj, name, value)
            changed = True
    return changed


def sync_groups(directory, result):
    """Create or update every group found in AD; flag the ones no longer there."""
    now = timezone.now()
    seen = set()
    for entry in directory.groups():
        values = {
            'name': entry.name[:256],
            'distinguished_name': entry.distinguished_name[:1024],
            'description': entry.description[:1024],
            'when_created': entry.when_created,
            'in_directory': True,
        }
        group = ADGroup.objects.filter(object_guid=entry.object_guid).first()
        if group is None:
            group = ADGroup(object_guid=entry.object_guid, **values)
            group.full_clean()
            group.save()
            result.groups_added += 1
        elif _apply(group, values):
            group.save()
            result.groups_updated += 1
        seen.add(group.pk)
    ADGroup.objects.filter(pk__in=seen).update(last_synced=now)
    missing = ADGroup.objects.filter(in_directory=True).exclude(pk__in=seen)
    for group in missing:
        group.in_directory = False
        group.save()
        result.groups_missing += 1


def _save_account(entry):
    """Create or update the ADAccount for a directory entry."""
    values = {name: getattr(entry, name) for name in ACCOUNT_FIELDS}
    # Cut text to the column sizes.
    for name, value in values.items():
        if isinstance(value, str):
            values[name] = value[:ADAccount._meta.get_field(name).max_length]
    if entry.object_guid:
        account = ADAccount.objects.filter(object_guid=entry.object_guid).first()
    else:
        # Members that could not be read are matched by DN.
        account = ADAccount.objects.filter(
            object_guid__isnull=True, distinguished_name__iexact=entry.distinguished_name,
        ).first()
    if account is None:
        account = ADAccount(**values)
        account.save()
    elif _apply(account, values):
        account.save()
    return account


@transaction.atomic
def sync_group_members(group, directory, result):
    """Read the members of one group and update its memberships."""
    now = timezone.now()
    members = directory.group_members(group.distinguished_name)

    current = {m.account_id: m for m in group.memberships.filter(removed_at__isnull=True)}
    seen_accounts = set()
    for entry in members.accounts:
        account = _save_account(entry)
        seen_accounts.add(account.pk)
        added = members.added.get(entry.distinguished_name.lower())
        membership = current.get(account.pk)
        if membership is None:
            # Without replication metadata, the first sync that sees it is the best date there is.
            source = MemberSinceSourceChoices.DIRECTORY if added else MemberSinceSourceChoices.FIRST_SEEN
            GroupMembership.objects.create(
                group=group, account=account, member_since=added or now, member_since_source=source,
                first_seen=now, last_seen=now,
            )
            result.members_added += 1
        elif added and (membership.member_since_source != MemberSinceSourceChoices.DIRECTORY
                        or membership.member_since != added):
            # Metadata became readable, or the member was removed and added back in AD.
            membership.member_since = added
            membership.member_since_source = MemberSinceSourceChoices.DIRECTORY
            membership.save()

    ADAccount.objects.filter(pk__in=seen_accounts).update(last_synced=now)
    GroupMembership.objects.filter(group=group, removed_at__isnull=True, account_id__in=seen_accounts).update(
        last_seen=now,
    )
    for account_id, membership in current.items():
        if account_id not in seen_accounts:
            membership.removed_at = now
            membership.save()
            result.members_removed += 1

    group.members_synced = now
    group.save(update_fields=['members_synced'])
    return members


def sync_all(groups=None, include_group_list=True):
    """
    Sync the group list and the members of every group under review (or of
    the given groups only). Returns a SyncResult. Errors in one group are
    logged and the others still sync.
    """
    result = SyncResult()
    with Directory() as directory:
        if include_group_list:
            sync_groups(directory, result)
        if groups is None:
            groups = ADGroup.objects.filter(review_enabled=True, in_directory=True)
        for group in groups:
            try:
                sync_group_members(group, directory, result)
            except Exception as error:
                logger.exception('Syncing members of %s failed', group)
                result.errors.append(f'{group}: {error}')
    return result
