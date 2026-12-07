from django import forms
from django.utils.translation import gettext_lazy as _
from netbox.forms import NetBoxModelBulkEditForm, NetBoxModelFilterSetForm, NetBoxModelForm
from users.models import Group, User
from utilities.forms.fields import (
    CommentField,
    DynamicModelChoiceField,
    DynamicModelMultipleChoiceField,
    TagFilterField,
)
from utilities.forms.rendering import FieldSet
from utilities.forms.widgets import DatePicker

from .choices import AccountTypeChoices, CampaignStatusChoices, MemberSinceSourceChoices
from .models import ADAccount, ADGroup, GroupMembership, ReviewCampaign

YES_NO = forms.Select(choices=(('', '---------'), ('true', _('Yes')), ('false', _('No'))))


#
# Groups. Only the review settings are edited; the rest comes from AD.
#

class ADGroupForm(NetBoxModelForm):
    reviewer = DynamicModelChoiceField(queryset=User.objects.all(), required=False, label=_('Reviewer'))
    reviewer_group = DynamicModelChoiceField(queryset=Group.objects.all(), required=False, label=_('Reviewer group'))
    comments = CommentField()

    fieldsets = (
        FieldSet('review_enabled', 'review_interval_days', name=_('Review')),
        FieldSet('reviewer', 'reviewer_group', name=_('Reviewers')),
        FieldSet('tags', name=_('Tags')),
    )

    class Meta:
        model = ADGroup
        fields = ('review_enabled', 'review_interval_days', 'reviewer', 'reviewer_group', 'comments', 'tags')


class FindGroupsForm(forms.Form):
    """The search box of the "Add from AD" page."""
    q = forms.CharField(
        min_length=2, max_length=100, label=_('Group name'),
        help_text=_('Part of the group name or description. Searches the whole directory.'),
    )


class AddGroupsForm(forms.Form):
    """Review settings given to the groups added from AD."""
    review_interval_days = forms.IntegerField(
        min_value=1, initial=365, label=_('Review interval (days)'),
    )
    reviewer = DynamicModelChoiceField(queryset=User.objects.all(), required=False, label=_('Reviewer'))
    reviewer_group = DynamicModelChoiceField(queryset=Group.objects.all(), required=False, label=_('Reviewer group'))


class ADGroupBulkEditForm(NetBoxModelBulkEditForm):
    """Select (or deselect) many groups for review at once."""
    model = ADGroup
    review_enabled = forms.NullBooleanField(required=False, label=_('Under review'), widget=YES_NO)
    review_interval_days = forms.IntegerField(required=False, min_value=1, label=_('Review interval (days)'))
    reviewer = DynamicModelChoiceField(queryset=User.objects.all(), required=False, label=_('Reviewer'))
    reviewer_group = DynamicModelChoiceField(queryset=Group.objects.all(), required=False, label=_('Reviewer group'))

    fieldsets = (FieldSet('review_enabled', 'review_interval_days', 'reviewer', 'reviewer_group'),)
    nullable_fields = ('reviewer', 'reviewer_group')


class ADGroupFilterForm(NetBoxModelFilterSetForm):
    model = ADGroup
    fieldsets = (
        FieldSet('q', 'filter_id', 'tag'),
        FieldSet('review_enabled', 'in_directory', 'reviewer_id', 'reviewer_group_id', name=_('Review')),
    )
    review_enabled = forms.NullBooleanField(required=False, label=_('Under review'), widget=YES_NO)
    in_directory = forms.NullBooleanField(required=False, label=_('In AD'), widget=YES_NO)
    reviewer_id = DynamicModelMultipleChoiceField(queryset=User.objects.all(), required=False, label=_('Reviewer'))
    reviewer_group_id = DynamicModelMultipleChoiceField(
        queryset=Group.objects.all(), required=False, label=_('Reviewer group'),
    )
    tag = TagFilterField(model)


#
# Accounts and memberships (read-only, filters only)
#

class ADAccountFilterForm(NetBoxModelFilterSetForm):
    model = ADAccount
    fieldsets = (
        FieldSet('q', 'filter_id', 'tag'),
        FieldSet('group_id', 'account_type', 'enabled', 'never_logged_on', 'last_logon_before', name=_('Account')),
    )
    group_id = DynamicModelMultipleChoiceField(
        queryset=ADGroup.objects.all(), required=False, label=_('Current member of'),
    )
    account_type = forms.MultipleChoiceField(choices=AccountTypeChoices, required=False, label=_('Type'))
    enabled = forms.NullBooleanField(required=False, label=_('Enabled'), widget=YES_NO)
    never_logged_on = forms.NullBooleanField(required=False, label=_('Never logged on'), widget=YES_NO)
    last_logon_before = forms.DateField(required=False, label=_('Last logon before'), widget=DatePicker())
    tag = TagFilterField(model)


class GroupMembershipFilterForm(NetBoxModelFilterSetForm):
    model = GroupMembership
    fieldsets = (
        FieldSet('q', 'filter_id'),
        FieldSet('group_id', 'account_id', 'current', 'member_since_source', name=_('Membership')),
    )
    group_id = DynamicModelMultipleChoiceField(queryset=ADGroup.objects.all(), required=False, label=_('Group'))
    account_id = DynamicModelMultipleChoiceField(
        queryset=ADAccount.objects.all(), required=False, label=_('Account'),
    )
    current = forms.NullBooleanField(required=False, label=_('Current'), widget=YES_NO)
    member_since_source = forms.MultipleChoiceField(
        choices=MemberSinceSourceChoices, required=False, label=_('Member since source'),
    )


#
# Reviews
#

class StartReviewForm(forms.Form):
    """Start a review of one or more groups."""
    due_date = forms.DateField(
        required=False, label=_('Due date'), widget=DatePicker(),
        help_text=_('Empty: the configured number of days from today.'),
    )
    name = forms.CharField(
        required=False, max_length=200, label=_('Name'),
        help_text=_('Empty: the group name and the year.'),
    )


class ReviewCampaignForm(NetBoxModelForm):
    """Edit an open review: name, due date and reviewers."""
    reviewer = DynamicModelChoiceField(queryset=User.objects.all(), required=False, label=_('Reviewer'))
    reviewer_group = DynamicModelChoiceField(queryset=Group.objects.all(), required=False, label=_('Reviewer group'))
    comments = CommentField()

    fieldsets = (
        FieldSet('name', 'due_date', name=_('Review')),
        FieldSet('reviewer', 'reviewer_group', name=_('Reviewers')),
        FieldSet('tags', name=_('Tags')),
    )

    class Meta:
        model = ReviewCampaign
        fields = ('name', 'due_date', 'reviewer', 'reviewer_group', 'comments', 'tags')
        widgets = {'due_date': DatePicker()}


class ReviewCampaignFilterForm(NetBoxModelFilterSetForm):
    model = ReviewCampaign
    fieldsets = (
        FieldSet('q', 'filter_id', 'tag'),
        FieldSet('group_id', 'status', 'reviewer_id', name=_('Review')),
    )
    group_id = DynamicModelMultipleChoiceField(queryset=ADGroup.objects.all(), required=False, label=_('Group'))
    status = forms.MultipleChoiceField(choices=CampaignStatusChoices, required=False, label=_('Status'))
    reviewer_id = DynamicModelMultipleChoiceField(queryset=User.objects.all(), required=False, label=_('Reviewer'))
    tag = TagFilterField(model)


class CompleteReviewForm(forms.Form):
    comments = forms.CharField(
        required=False, label=_('Closing comments'), widget=forms.Textarea(attrs={'rows': 3}),
        help_text=_('Added to the review record, e.g. the ticket for the removals.'),
    )
