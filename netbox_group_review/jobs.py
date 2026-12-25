"""
The background sync. Runs in NetBox's worker (manage.py rqworker) every
`sync_interval` minutes: syncs groups and members from AD, then starts a
review for every group whose next review is due (if `auto_start_reviews`).
"""
from django.utils import timezone
from netbox.jobs import JobRunner, system_job
from netbox.plugins.utils import get_plugin_config

from .ldap_client import is_configured

APP = 'netbox_group_review'


class SyncJob(JobRunner):
    class Meta:
        name = 'AD group sync'

    def run(self, *args, **kwargs):
        from .campaigns import start_campaign
        from .models import ADGroup
        from .sync import sync_all, system_writes

        if not is_configured():
            self.logger.warning('AD connection is not configured; nothing to sync.')
            return
        result = sync_all()
        self.logger.info('Sync: %s', result)
        for error in result.errors:
            self.logger.error(error)

        if not get_plugin_config(APP, 'auto_start_reviews'):
            return
        today = timezone.localdate()
        for group in ADGroup.objects.filter(review_enabled=True, in_directory=True, members_synced__isnull=False):
            due = group.next_review_due
            if due is not None and due <= today and group.open_review is None:
                # The members were just synced, so no second read.
                with system_writes():
                    campaign, _ = start_campaign(group, sync=False)
                self.logger.info('Started review %s', campaign)


# Registered only when the sync interval is set (0 turns it off).
if get_plugin_config(APP, 'sync_interval'):
    system_job(interval=int(get_plugin_config(APP, 'sync_interval')))(SyncJob)
