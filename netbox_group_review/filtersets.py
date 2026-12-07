import django_filters
from django.db.models import Q
from django.utils.translation import gettext_lazy as _
from netbox.filtersets import NetBoxModelFilterSet
from users.models import Group, User

from .choices import AccountTypeChoices, CampaignStatusChoices, DecisionChoices, MemberSinceSourceChoices
from .models import ADAccount, ADGroup, GroupMembership, ReviewCampaign, ReviewItem


class ADGroupFilterSet(NetBoxModelFilterSet):
    reviewer_id = django_filters.ModelMultipleChoiceFilter(queryset=User.objects.all())
    reviewer_group_id = django_filters.ModelMultipleChoiceFilter(queryset=Group.objects.all())

    class Meta:
        model = ADGroup
        fields = ('id', 'name', 'distinguished_name', 'object_guid', 'review_enabled', 'in_directory',
                  'review_interval_days')

    def search(self, queryset, name, value):
        if not value.strip():
            return queryset
        return queryset.filter(
            Q(name__icontains=value) | Q(distinguished_name__icontains=value) | Q(description__icontains=value)
        )


class ADAccountFilterSet(NetBoxModelFilterSet):
    account_type = django_filters.MultipleChoiceFilter(choices=AccountTypeChoices)
    group_id = django_filters.ModelMultipleChoiceFilter(
        field_name='memberships__group', queryset=ADGroup.objects.all(), label=_('Current member of'),
        method='filter_group',
    )
    last_logon_before = django_filters.DateFilter(field_name='last_logon', lookup_expr='date__lt')
    never_logged_on = django_filters.BooleanFilter(field_name='last_logon', lookup_expr='isnull')

    class Meta:
        model = ADAccount
        fields = ('id', 'sam_account_name', 'object_guid', 'enabled')

    def filter_group(self, queryset, name, value):
        if not value:
            return queryset
        return queryset.filter(memberships__group__in=value, memberships__removed_at__isnull=True).distinct()

    def search(self, queryset, name, value):
        if not value.strip():
            return queryset
        return queryset.filter(
            Q(sam_account_name__icontains=value) | Q(display_name__icontains=value)
            | Q(user_principal_name__icontains=value) | Q(email__icontains=value)
            | Q(distinguished_name__icontains=value)
        )


class GroupMembershipFilterSet(NetBoxModelFilterSet):
    group_id = django_filters.ModelMultipleChoiceFilter(queryset=ADGroup.objects.all())
    account_id = django_filters.ModelMultipleChoiceFilter(queryset=ADAccount.objects.all())
    member_since_source = django_filters.MultipleChoiceFilter(choices=MemberSinceSourceChoices)
    current = django_filters.BooleanFilter(field_name='removed_at', lookup_expr='isnull', label=_('Current'))

    class Meta:
        model = GroupMembership
        fields = ('id',)

    def search(self, queryset, name, value):
        if not value.strip():
            return queryset
        return queryset.filter(
            Q(group__name__icontains=value) | Q(account__sam_account_name__icontains=value)
            | Q(account__display_name__icontains=value)
        )


class ReviewCampaignFilterSet(NetBoxModelFilterSet):
    group_id = django_filters.ModelMultipleChoiceFilter(queryset=ADGroup.objects.all())
    status = django_filters.MultipleChoiceFilter(choices=CampaignStatusChoices)
    reviewer_id = django_filters.ModelMultipleChoiceFilter(queryset=User.objects.all())

    class Meta:
        model = ReviewCampaign
        fields = ('id', 'name', 'due_date')

    def search(self, queryset, name, value):
        if not value.strip():
            return queryset
        return queryset.filter(Q(name__icontains=value) | Q(group__name__icontains=value))


class ReviewItemFilterSet(django_filters.FilterSet):
    """Used by the review page and the API (review items are not a NetBox model)."""
    q = django_filters.CharFilter(method='search', label=_('Search'))
    campaign_id = django_filters.ModelMultipleChoiceFilter(queryset=ReviewCampaign.objects.all())
    decision = django_filters.MultipleChoiceFilter(choices=DecisionChoices)
    account_type = django_filters.MultipleChoiceFilter(choices=AccountTypeChoices)

    class Meta:
        model = ReviewItem
        fields = ('id', 'enabled')

    def search(self, queryset, name, value):
        if not value.strip():
            return queryset
        return queryset.filter(
            Q(sam_account_name__icontains=value) | Q(display_name__icontains=value) | Q(comment__icontains=value)
        )
