"""
The plugin's tables.

- ADGroup, ADAccount and GroupMembership mirror the directory. They are
  written by the sync (sync.py) and never by hand, except a group's review
  settings.
- ReviewCampaign and ReviewItem are the review evidence. A campaign keeps
  its own copy of every member's data as it was when the review started,
  so later syncs never change what the reviewer saw.

Foreign keys to NetBox's own tables use db_constraint=False: if the plugin
is removed but its tables are left in the database, NetBox can still
delete users and groups without tripping over them.
"""
from datetime import timedelta

from django.conf import settings
from django.db import models
from django.db.models import Q
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext_lazy as _
from netbox.models import NetBoxModel

from .choices import AccountTypeChoices, CampaignStatusChoices, DecisionChoices, MemberSinceSourceChoices


class ADGroup(NetBoxModel):
    """An Active Directory group, as last read from the directory."""
    name = models.CharField(verbose_name=_('name'), max_length=256)
    distinguished_name = models.CharField(verbose_name=_('distinguished name'), max_length=1024)
    # objectGUID never changes, even when the group is renamed or moved.
    object_guid = models.UUIDField(verbose_name=_('object GUID'), unique=True)
    description = models.CharField(verbose_name=_('description'), max_length=1024, blank=True)
    when_created = models.DateTimeField(verbose_name=_('created in AD'), null=True, blank=True)
    # False once the group is no longer found by the sync.
    in_directory = models.BooleanField(verbose_name=_('in directory'), default=True)
    last_synced = models.DateTimeField(verbose_name=_('last synced'), null=True, blank=True)
    members_synced = models.DateTimeField(
        verbose_name=_('members synced'), null=True, blank=True,
        help_text=_('When the members of this group were last read. Only groups under review are read.'),
    )

    # Review settings, the only fields edited in NetBox.
    review_enabled = models.BooleanField(
        verbose_name=_('under review'), default=False,
        help_text=_('Members of this group are synced and reviewed periodically.'),
    )
    review_interval_days = models.PositiveIntegerField(
        verbose_name=_('review interval (days)'), default=365,
        help_text=_('Days between reviews.'),
    )
    reviewer = models.ForeignKey(
        to=settings.AUTH_USER_MODEL, verbose_name=_('reviewer'), on_delete=models.SET_NULL,
        null=True, blank=True, db_constraint=False, related_name='+',
        help_text=_('The person who reviews this group, usually its owner.'),
    )
    reviewer_group = models.ForeignKey(
        to='users.Group', verbose_name=_('reviewer group'), on_delete=models.SET_NULL,
        null=True, blank=True, db_constraint=False, related_name='+',
        help_text=_('Members of this NetBox group may also review.'),
    )
    comments = models.TextField(verbose_name=_('comments'), blank=True)

    class Meta:
        ordering = ('name',)
        verbose_name = _('AD group')
        verbose_name_plural = _('AD groups')
        # A custom permission action: "sync" on AD groups allows running
        # the sync from AD by hand.
        permissions = (('sync', 'Run the sync from AD'),)

    def __str__(self):
        return self.name

    def get_absolute_url(self):
        return reverse('plugins:netbox_group_review:adgroup', args=[self.pk])

    @property
    def last_completed_review(self):
        return self.campaigns.filter(status=CampaignStatusChoices.COMPLETED).order_by('-completed_at').first()

    @property
    def open_review(self):
        return self.campaigns.filter(status=CampaignStatusChoices.OPEN).first()

    @property
    def next_review_due(self):
        """The date the next review should start, or None if not under review."""
        if not self.review_enabled:
            return None
        last = self.last_completed_review
        if last is None:
            # Never reviewed: due now.
            return timezone.localdate()
        return timezone.localdate(last.completed_at) + timedelta(days=self.review_interval_days)

    @property
    def review_due_now(self):
        due = self.next_review_due
        return due is not None and due <= timezone.localdate()


class ADAccount(NetBoxModel):
    """A directory object that is a member of a reviewed group."""
    object_guid = models.UUIDField(verbose_name=_('object GUID'), unique=True, null=True, blank=True)
    # Members the sync could not read (e.g. from another domain) are kept
    # by their DN only.
    distinguished_name = models.CharField(verbose_name=_('distinguished name'), max_length=1024, db_index=True)
    account_type = models.CharField(
        verbose_name=_('type'), max_length=20, choices=AccountTypeChoices, default=AccountTypeChoices.USER,
    )
    sam_account_name = models.CharField(verbose_name=_('account name'), max_length=256, blank=True)
    display_name = models.CharField(verbose_name=_('display name'), max_length=256, blank=True)
    user_principal_name = models.CharField(verbose_name=_('UPN'), max_length=256, blank=True)
    email = models.CharField(verbose_name=_('email'), max_length=256, blank=True)
    description = models.CharField(verbose_name=_('description'), max_length=1024, blank=True)
    enabled = models.BooleanField(verbose_name=_('enabled'), null=True, blank=True)
    when_created = models.DateTimeField(verbose_name=_('created in AD'), null=True, blank=True)
    # lastLogonTimestamp: replicated to every DC, but may lag up to 14 days.
    last_logon = models.DateTimeField(verbose_name=_('last logon'), null=True, blank=True)
    password_last_set = models.DateTimeField(verbose_name=_('password last set'), null=True, blank=True)
    account_expires = models.DateTimeField(verbose_name=_('account expires'), null=True, blank=True)
    last_synced = models.DateTimeField(verbose_name=_('last synced'), null=True, blank=True)

    class Meta:
        ordering = ('sam_account_name', 'distinguished_name')
        verbose_name = _('AD account')
        verbose_name_plural = _('AD accounts')

    def __str__(self):
        return self.sam_account_name or self.distinguished_name

    def get_absolute_url(self):
        return reverse('plugins:netbox_group_review:adaccount', args=[self.pk])

    def get_account_type_color(self):
        return AccountTypeChoices.colors.get(self.account_type)


class GroupMembership(NetBoxModel):
    """
    One account in one group. When the account leaves the group the row is
    kept with removed_at set, so the history stays. If it joins again a new
    row is made.
    """
    group = models.ForeignKey(
        to=ADGroup, verbose_name=_('group'), on_delete=models.CASCADE, related_name='memberships',
    )
    account = models.ForeignKey(
        to=ADAccount, verbose_name=_('account'), on_delete=models.CASCADE, related_name='memberships',
    )
    member_since = models.DateTimeField(verbose_name=_('member since'))
    member_since_source = models.CharField(
        verbose_name=_('member since source'), max_length=20, choices=MemberSinceSourceChoices,
    )
    first_seen = models.DateTimeField(verbose_name=_('first seen'))
    last_seen = models.DateTimeField(verbose_name=_('last seen'))
    removed_at = models.DateTimeField(
        verbose_name=_('removed'), null=True, blank=True,
        help_text=_('When a sync first found the account no longer in the group.'),
    )

    class Meta:
        ordering = ('group', 'account')
        verbose_name = _('group membership')
        verbose_name_plural = _('group memberships')
        constraints = (
            # At most one current membership per account and group.
            models.UniqueConstraint(
                fields=('group', 'account'), condition=Q(removed_at__isnull=True),
                name='netbox_group_review_one_current_membership',
            ),
        )

    def __str__(self):
        return f'{self.account} in {self.group}'

    def get_absolute_url(self):
        # Memberships have no page of their own; the account's page lists them.
        return self.account.get_absolute_url()

    @property
    def is_current(self):
        return self.removed_at is None

    def get_member_since_source_color(self):
        return MemberSinceSourceChoices.colors.get(self.member_since_source)


class ReviewCampaign(NetBoxModel):
    """One review of one group: every member gets a decision."""
    group = models.ForeignKey(
        to=ADGroup, verbose_name=_('group'), on_delete=models.PROTECT, related_name='campaigns',
    )
    name = models.CharField(verbose_name=_('name'), max_length=200)
    status = models.CharField(
        verbose_name=_('status'), max_length=20, choices=CampaignStatusChoices, default=CampaignStatusChoices.OPEN,
    )
    reviewer = models.ForeignKey(
        to=settings.AUTH_USER_MODEL, verbose_name=_('reviewer'), on_delete=models.SET_NULL,
        null=True, blank=True, db_constraint=False, related_name='+',
    )
    reviewer_group = models.ForeignKey(
        to='users.Group', verbose_name=_('reviewer group'), on_delete=models.SET_NULL,
        null=True, blank=True, db_constraint=False, related_name='+',
    )
    due_date = models.DateField(verbose_name=_('due date'))
    # When the member data the reviewer sees was read from the directory.
    data_as_of = models.DateTimeField(verbose_name=_('data as of'), null=True, blank=True)
    started_by = models.CharField(verbose_name=_('started by'), max_length=150, blank=True)
    completed_at = models.DateTimeField(verbose_name=_('completed'), null=True, blank=True)
    # Names are copied, so the record survives the NetBox user being deleted.
    completed_by = models.CharField(verbose_name=_('completed by'), max_length=150, blank=True)
    comments = models.TextField(verbose_name=_('comments'), blank=True)

    class Meta:
        ordering = ('-created',)
        verbose_name = _('review')
        verbose_name_plural = _('reviews')
        constraints = (
            # A group has at most one open review.
            models.UniqueConstraint(
                fields=('group',), condition=Q(status='open'), name='netbox_group_review_one_open_campaign',
            ),
        )

    def __str__(self):
        return self.name

    def get_absolute_url(self):
        return reverse('plugins:netbox_group_review:reviewcampaign', args=[self.pk])

    def get_status_color(self):
        return CampaignStatusChoices.colors.get(self.status)

    @property
    def is_open(self):
        return self.status == CampaignStatusChoices.OPEN

    @property
    def is_overdue(self):
        return self.is_open and self.due_date < timezone.localdate()

    def counts(self):
        """Number of items per decision, plus the total."""
        result = {choice: 0 for choice in DecisionChoices.values()}
        for row in self.items.values('decision').annotate(n=models.Count('pk')):
            result[row['decision']] = row['n']
        result['total'] = sum(result.values())
        return result


class ReviewItem(models.Model):
    """
    One member of the group in one review: a copy of the member's data when
    the review started, and the reviewer's decision.
    """
    campaign = models.ForeignKey(
        to=ReviewCampaign, verbose_name=_('review'), on_delete=models.CASCADE, related_name='items',
    )
    # Links back to live data while it exists; the copied fields below are
    # what the report shows.
    membership = models.ForeignKey(
        to=GroupMembership, verbose_name=_('membership'), on_delete=models.SET_NULL, null=True, blank=True,
        related_name='review_items',
    )
    account = models.ForeignKey(
        to=ADAccount, verbose_name=_('account'), on_delete=models.SET_NULL, null=True, blank=True,
        related_name='review_items',
    )

    # Copy of the member's data when the review started.
    sam_account_name = models.CharField(verbose_name=_('account name'), max_length=256, blank=True)
    display_name = models.CharField(verbose_name=_('display name'), max_length=256, blank=True)
    distinguished_name = models.CharField(verbose_name=_('distinguished name'), max_length=1024)
    account_type = models.CharField(verbose_name=_('type'), max_length=20, choices=AccountTypeChoices)
    enabled = models.BooleanField(verbose_name=_('enabled'), null=True, blank=True)
    when_created = models.DateTimeField(verbose_name=_('created in AD'), null=True, blank=True)
    last_logon = models.DateTimeField(verbose_name=_('last logon'), null=True, blank=True)
    member_since = models.DateTimeField(verbose_name=_('member since'), null=True, blank=True)
    member_since_source = models.CharField(
        verbose_name=_('member since source'), max_length=20, choices=MemberSinceSourceChoices, blank=True,
    )

    # The decision.
    decision = models.CharField(
        verbose_name=_('decision'), max_length=20, choices=DecisionChoices, default=DecisionChoices.PENDING,
    )
    comment = models.TextField(verbose_name=_('comment'), blank=True)
    decided_by = models.ForeignKey(
        to=settings.AUTH_USER_MODEL, verbose_name=_('decided by'), on_delete=models.SET_NULL,
        null=True, blank=True, db_constraint=False, related_name='+',
    )
    decided_by_name = models.CharField(verbose_name=_('decided by'), max_length=150, blank=True)
    decided_at = models.DateTimeField(verbose_name=_('decided at'), null=True, blank=True)

    class Meta:
        ordering = ('campaign', 'sam_account_name', 'distinguished_name')
        verbose_name = _('review item')
        verbose_name_plural = _('review items')

    def __str__(self):
        return self.sam_account_name or self.distinguished_name

    def get_decision_color(self):
        return DecisionChoices.colors.get(self.decision)

    def get_account_type_color(self):
        return AccountTypeChoices.colors.get(self.account_type)

    @property
    def account_age_days(self):
        """Age of the account when the review started."""
        if self.when_created is None or self.campaign.data_as_of is None:
            return None
        return (self.campaign.data_as_of - self.when_created).days

    @property
    def days_since_logon(self):
        """Days between the last logon and the review data, None if never logged on."""
        if self.last_logon is None or self.campaign.data_as_of is None:
            return None
        return (self.campaign.data_as_of - self.last_logon).days

    @property
    def days_in_group(self):
        if self.member_since is None or self.campaign.data_as_of is None:
            return None
        return (self.campaign.data_as_of - self.member_since).days

    @property
    def removed_from_group(self):
        """When a sync confirmed that a member marked for removal is gone."""
        if self.membership is None:
            return None
        return self.membership.removed_at
