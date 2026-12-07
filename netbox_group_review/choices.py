from django.utils.translation import gettext_lazy as _
from utilities.choices import ChoiceSet


class AccountTypeChoices(ChoiceSet):
    """What kind of directory object a group member is."""
    USER = 'user'
    COMPUTER = 'computer'
    GROUP = 'group'
    OTHER = 'other'

    CHOICES = (
        (USER, _('User'), 'blue'),
        (COMPUTER, _('Computer'), 'gray'),
        (GROUP, _('Group'), 'purple'),
        (OTHER, _('Other'), 'gray'),
    )


class MemberSinceSourceChoices(ChoiceSet):
    """Where the 'member since' date of a membership comes from."""
    DIRECTORY = 'directory'
    FIRST_SEEN = 'first_seen'

    CHOICES = (
        # From the group's replication metadata (msDS-ReplValueMetaData).
        (DIRECTORY, _('Directory'), 'green'),
        # Not in the metadata: the first sync that saw the membership.
        (FIRST_SEEN, _('First seen by sync'), 'yellow'),
    )


class CampaignStatusChoices(ChoiceSet):
    OPEN = 'open'
    COMPLETED = 'completed'
    CANCELLED = 'cancelled'

    CHOICES = (
        (OPEN, _('Open'), 'blue'),
        (COMPLETED, _('Completed'), 'green'),
        (CANCELLED, _('Cancelled'), 'gray'),
    )


class DecisionChoices(ChoiceSet):
    PENDING = 'pending'
    APPROVE = 'approve'
    REMOVE = 'remove'

    CHOICES = (
        (PENDING, _('Pending'), 'gray'),
        (APPROVE, _('Approve'), 'green'),
        (REMOVE, _('Remove'), 'red'),
    )
