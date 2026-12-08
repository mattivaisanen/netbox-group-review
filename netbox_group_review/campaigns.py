"""
The review workflow: start a review of a group, record decisions, complete
it. Views, the API and the background job all go through these functions,
so the rules are the same everywhere.
"""
import logging
from datetime import timedelta

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.utils import timezone
from django.utils.translation import gettext as _
from netbox.plugins.utils import get_plugin_config

from .choices import CampaignStatusChoices, DecisionChoices
from .ldap_client import is_configured
from .models import ReviewCampaign, ReviewItem

logger = logging.getLogger('netbox_group_review.campaigns')

APP = 'netbox_group_review'


def can_review(user, campaign):
    """
    Whether a user may record decisions in a campaign: the assigned reviewer,
    a member of the reviewer group, or a superuser. Without a reviewer and a
    group, anyone with the change permission on review items.
    """
    if not user.is_authenticated or not user.has_perm('netbox_group_review.change_reviewitem'):
        return False
    if user.is_superuser:
        return True
    if campaign.reviewer_id is None and campaign.reviewer_group_id is None:
        return True
    if campaign.reviewer_id == user.pk:
        return True
    return campaign.reviewer_group_id is not None and user.groups.filter(pk=campaign.reviewer_group_id).exists()


def _account_name(name):
    """'DOMAIN\\user' and 'user@domain' both give 'user', lowercase."""
    return name.split('\\')[-1].split('@')[0].lower()


def is_self_review(user, item):
    return bool(item.sam_account_name) and _account_name(user.username) == item.sam_account_name.lower()


def start_due_reviews(groups=None):
    """
    Start a review of each group (default: all) whose next review is due and
    that has no open one, when auto_start_reviews is on. Members are not read
    again: callers run this right after a sync. Runs as a system write.
    Returns the started campaigns.
    """
    from .models import ADGroup
    from .sync import system_writes

    if not get_plugin_config(APP, 'auto_start_reviews'):
        return []
    if groups is None:
        groups = ADGroup.objects.all()
    today = timezone.localdate()
    started = []
    for group in groups:
        if not (group.review_enabled and group.in_directory and group.members_synced):
            continue
        due = group.next_review_due
        if due is not None and due <= today and group.open_review is None:
            with system_writes():
                campaign, _ = start_campaign(group, sync=False)
            started.append(campaign)
    return started


def start_campaign(group, user=None, due_date=None, name=None, sync=True):
    """
    Start a review of a group: read its members fresh from AD (if possible)
    and copy each one into a review item. Returns (campaign, warning);
    warning is set when the fresh read failed and the last synced data was
    used instead.
    """
    from .sync import sync_all

    if group.open_review is not None:
        raise ValidationError(_('{group} already has an open review.').format(group=group))

    warning = None
    if sync and is_configured():
        try:
            result = sync_all(groups=[group])
            if result.errors:
                warning = '; '.join(result.errors)
        except Exception as error:
            logger.exception('Reading %s from AD failed', group)
            warning = str(error)
    elif sync:
        warning = _('AD connection is not configured; the last synced data is used.')
    group.refresh_from_db()
    if group.members_synced is None:
        raise ValidationError(_('The members of {group} have never been read from AD.').format(group=group))

    today = timezone.localdate()
    with transaction.atomic():
        campaign = ReviewCampaign.objects.create(
            group=group,
            name=name or f'{group.name} {today.year}',
            reviewer=group.reviewer,
            reviewer_group=group.reviewer_group,
            due_date=due_date or today + timedelta(days=get_plugin_config(APP, 'review_days')),
            data_as_of=group.members_synced,
            started_by=user.username if user else 'system',
        )
        memberships = group.memberships.filter(removed_at__isnull=True).select_related('account')
        ReviewItem.objects.bulk_create([
            ReviewItem(
                campaign=campaign,
                membership=membership,
                account=membership.account,
                sam_account_name=membership.account.sam_account_name,
                display_name=membership.account.display_name,
                distinguished_name=membership.account.distinguished_name,
                account_type=membership.account.account_type,
                enabled=membership.account.enabled,
                when_created=membership.account.when_created,
                last_logon=membership.account.last_logon,
                member_since=membership.member_since,
                member_since_source=membership.member_since_source,
            )
            for membership in memberships
        ])
    return campaign, warning


def decide(item, user, decision, comment=''):
    """Record a decision on one review item."""
    campaign = item.campaign
    comment = (comment or '').strip()
    if not campaign.is_open:
        raise ValidationError(_('This review is closed.'))
    if not can_review(user, campaign):
        raise PermissionDenied(_('You are not a reviewer of this group.'))
    if decision not in (DecisionChoices.APPROVE, DecisionChoices.REMOVE):
        raise ValidationError(_('Choose Approve or Remove.'))
    if get_plugin_config(APP, 'block_self_review') and is_self_review(user, item):
        raise ValidationError(_('You cannot review your own account ({name}).').format(name=item.sam_account_name))
    if decision == DecisionChoices.REMOVE and not comment:
        raise ValidationError(_('Give a reason for removing {name}.').format(name=item))
    item.decision = decision
    item.comment = comment
    item.decided_by = user
    item.decided_by_name = user.username
    item.decided_at = timezone.now()
    item.save()


def complete_campaign(campaign, user, comments=''):
    """Close a review once every member has a decision. Decisions are then final."""
    if not campaign.is_open:
        raise ValidationError(_('This review is already closed.'))
    if not can_review(user, campaign):
        raise PermissionDenied(_('You are not a reviewer of this group.'))
    pending = campaign.items.filter(decision=DecisionChoices.PENDING).count()
    if pending:
        raise ValidationError(_('{count} members still need a decision.').format(count=pending))
    campaign.status = CampaignStatusChoices.COMPLETED
    campaign.completed_at = timezone.now()
    campaign.completed_by = user.username
    if comments:
        campaign.comments = '\n\n'.join(filter(None, (campaign.comments, comments.strip())))
    campaign.save()
