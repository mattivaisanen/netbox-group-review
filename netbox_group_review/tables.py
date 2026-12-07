import django_tables2 as tables
from django.utils.translation import gettext_lazy as _
from netbox.tables import NetBoxTable, columns

from .models import ADAccount, ADGroup, GroupMembership, ReviewCampaign

# Due dates in the past are shown in red.
NEXT_DUE = """
{% if record.review_enabled %}
<span class="{% if record.review_due_now %}text-danger{% endif %}">{{ record.next_review_due|date:"Y-m-d" }}</span>
{% else %}&mdash;{% endif %}
"""

# The count links to the current memberships of the group.
MEMBER_COUNT = """
<a href="{% url 'plugins:netbox_group_review:groupmembership_list' %}?group_id={{ record.pk }}&current=true">
{{ value }}</a>
"""


class ADGroupTable(NetBoxTable):
    name = tables.Column(linkify=True)
    review_enabled = columns.BooleanColumn(verbose_name=_('Under review'))
    in_directory = columns.BooleanColumn(verbose_name=_('In AD'))
    reviewer = tables.Column(linkify=True)
    reviewer_group = tables.Column(linkify=True)
    members = columns.TemplateColumn(template_code=MEMBER_COUNT, verbose_name=_('Members'))
    next_review_due = columns.TemplateColumn(template_code=NEXT_DUE, verbose_name=_('Next review'), orderable=False)
    last_synced = columns.DateTimeColumn()
    members_synced = columns.DateTimeColumn()
    tags = columns.TagColumn(url_name='plugins:netbox_group_review:adgroup_list')

    class Meta(NetBoxTable.Meta):
        model = ADGroup
        fields = (
            'pk', 'id', 'name', 'distinguished_name', 'description', 'review_enabled', 'review_interval_days',
            'reviewer', 'reviewer_group', 'members', 'next_review_due', 'in_directory', 'when_created',
            'last_synced', 'members_synced', 'tags', 'created', 'last_updated',
        )
        default_columns = (
            'pk', 'name', 'description', 'review_enabled', 'reviewer', 'members', 'next_review_due', 'in_directory',
        )


class ADAccountTable(NetBoxTable):
    sam_account_name = tables.Column(linkify=True)
    account_type = columns.ChoiceFieldColumn()
    enabled = columns.BooleanColumn()
    when_created = columns.DateTimeColumn()
    last_logon = columns.DateTimeColumn()
    password_last_set = columns.DateTimeColumn()
    account_expires = columns.DateTimeColumn()
    last_synced = columns.DateTimeColumn()
    tags = columns.TagColumn(url_name='plugins:netbox_group_review:adaccount_list')
    # Accounts come from AD; they are not edited here.
    actions = columns.ActionsColumn(actions=())

    class Meta(NetBoxTable.Meta):
        model = ADAccount
        fields = (
            'pk', 'id', 'sam_account_name', 'display_name', 'account_type', 'enabled', 'user_principal_name', 'email',
            'description', 'distinguished_name', 'object_guid', 'when_created', 'last_logon', 'password_last_set',
            'account_expires', 'last_synced', 'tags',
        )
        default_columns = (
            'pk', 'sam_account_name', 'display_name', 'account_type', 'enabled', 'when_created', 'last_logon',
        )


class GroupMembershipTable(NetBoxTable):
    group = tables.Column(linkify=True)
    account = tables.Column(linkify=True)
    display_name = tables.Column(accessor='account__display_name', verbose_name=_('Display name'))
    enabled = columns.BooleanColumn(accessor='account__enabled', verbose_name=_('Enabled'))
    last_logon = columns.DateTimeColumn(accessor='account__last_logon', verbose_name=_('Last logon'))
    member_since = columns.DateTimeColumn()
    member_since_source = columns.ChoiceFieldColumn(verbose_name=_('Source'))
    first_seen = columns.DateTimeColumn()
    last_seen = columns.DateTimeColumn()
    removed_at = columns.DateTimeColumn()
    # Memberships come from AD; they are not edited here.
    actions = columns.ActionsColumn(actions=())

    class Meta(NetBoxTable.Meta):
        model = GroupMembership
        fields = (
            'pk', 'id', 'group', 'account', 'display_name', 'enabled', 'last_logon', 'member_since',
            'member_since_source', 'first_seen', 'last_seen', 'removed_at',
        )
        default_columns = (
            'group', 'account', 'display_name', 'enabled', 'last_logon', 'member_since', 'member_since_source',
            'removed_at',
        )


class ReviewCampaignTable(NetBoxTable):
    name = tables.Column(linkify=True)
    group = tables.Column(linkify=True)
    status = columns.ChoiceFieldColumn()
    reviewer = tables.Column(linkify=True)
    reviewer_group = tables.Column(linkify=True)
    due_date = columns.DateColumn()
    data_as_of = columns.DateTimeColumn()
    completed_at = columns.DateTimeColumn()
    item_count = tables.Column(verbose_name=_('Members'))
    pending_count = tables.Column(verbose_name=_('Pending'))
    tags = columns.TagColumn(url_name='plugins:netbox_group_review:reviewcampaign_list')

    class Meta(NetBoxTable.Meta):
        model = ReviewCampaign
        fields = (
            'pk', 'id', 'name', 'group', 'status', 'reviewer', 'reviewer_group', 'due_date', 'data_as_of',
            'started_by', 'completed_at', 'completed_by', 'item_count', 'pending_count', 'tags', 'created',
        )
        default_columns = (
            'pk', 'name', 'group', 'status', 'reviewer', 'due_date', 'item_count', 'pending_count', 'completed_at',
            'completed_by',
        )
