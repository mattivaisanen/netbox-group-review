import uuid
from io import StringIO

from django.contrib.contenttypes.models import ContentType
from django.core.management import call_command
from django.test import TestCase
from extras.models import Bookmark
from users.models import User

from ..models import ADGroup


class PrepareUninstallTest(TestCase):

    def test_removes_rows_pointing_at_plugin_objects(self):
        user = User.objects.create_user('erin')
        group = ADGroup.objects.create(name='Group', distinguished_name='CN=Group', object_guid=uuid.uuid4())
        Bookmark.objects.create(user=user, object_type=ContentType.objects.get_for_model(ADGroup), object_id=group.pk)

        call_command('prepare_group_review_uninstall', interactive=False, stdout=StringIO())
        self.assertFalse(Bookmark.objects.exists())
        # The plugin's own data stays until `migrate netbox_group_review zero`.
        self.assertTrue(ADGroup.objects.filter(pk=group.pk).exists())
