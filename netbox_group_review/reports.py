"""
Downloadable reports: one review of a group (the audit evidence) and the
current members of a group. Each comes as CSV, or Excel when openpyxl is
installed; the review also has a printable page (print to PDF from the
browser).
"""
import csv
import io
from datetime import date, datetime

from django.http import HttpResponse
from django.utils import timezone
from django.utils.text import slugify

XLSX_TYPE = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'


def excel_available():
    """Excel downloads need openpyxl, an optional dependency."""
    try:
        import openpyxl  # noqa: F401
    except ImportError:
        return False
    return True


def _local(value):
    """Datetimes in NetBox's time zone without tz info (Excel has none)."""
    if isinstance(value, datetime):
        return timezone.localtime(value).replace(tzinfo=None, microsecond=0)
    return value


def as_text(value):
    """A report value as text, for the printable page."""
    if value is None:
        return ''
    if isinstance(value, datetime):
        return value.strftime('%Y-%m-%d %H:%M')
    if isinstance(value, date):
        return value.isoformat()
    return str(value)


def _yes_no(value):
    return '' if value is None else ('Yes' if value else 'No')


#
# Review (campaign) report
#

CAMPAIGN_HEADER = (
    'Account', 'Display name', 'Type', 'Enabled', 'Created in AD', 'Account age (days)', 'Last logon',
    'Days since logon', 'Member since', 'Member since source', 'Days in group', 'Decision', 'Comment',
    'Decided by', 'Decided at', 'Removed from group', 'Distinguished name',
)


def campaign_rows(campaign):
    items = campaign.items.select_related('membership', 'campaign').order_by('sam_account_name', 'distinguished_name')
    for item in items:
        yield (
            item.sam_account_name, item.display_name, item.get_account_type_display(), _yes_no(item.enabled),
            _local(item.when_created), item.account_age_days, _local(item.last_logon), item.days_since_logon,
            _local(item.member_since), item.get_member_since_source_display(), item.days_in_group,
            item.get_decision_display(), item.comment, item.decided_by_name, _local(item.decided_at),
            _local(item.removed_from_group), item.distinguished_name,
        )


def campaign_summary(campaign):
    """(label, value) pairs describing the review, for the report header."""
    counts = campaign.counts()
    return (
        ('Group', campaign.group.name),
        ('Group DN', campaign.group.distinguished_name),
        ('Review', campaign.name),
        ('Status', campaign.get_status_display()),
        ('Reviewer', str(campaign.reviewer or '')),
        ('Reviewer group', str(campaign.reviewer_group or '')),
        ('Started', _local(campaign.created)),
        ('Started by', campaign.started_by),
        ('Member data as of', _local(campaign.data_as_of)),
        ('Due date', campaign.due_date),
        ('Completed', _local(campaign.completed_at)),
        ('Completed by', campaign.completed_by),
        ('Members', counts['total']),
        ('Approved', counts['approve']),
        ('Marked for removal', counts['remove']),
        ('Pending', counts['pending']),
        ('Comments', campaign.comments),
        ('Report generated', _local(timezone.now())),
    )


#
# Current members report
#

MEMBERS_HEADER = (
    'Account', 'Display name', 'Type', 'Enabled', 'Created in AD', 'Last logon', 'Password last set',
    'Member since', 'Member since source', 'Email', 'Distinguished name',
)


def member_rows(group):
    memberships = group.memberships.filter(removed_at__isnull=True).select_related('account').order_by(
        'account__sam_account_name',
    )
    for membership in memberships:
        account = membership.account
        yield (
            account.sam_account_name, account.display_name, account.get_account_type_display(),
            _yes_no(account.enabled), _local(account.when_created), _local(account.last_logon),
            _local(account.password_last_set), _local(membership.member_since),
            membership.get_member_since_source_display(), account.email, account.distinguished_name,
        )


#
# File formats
#

def filename(*parts, extension):
    return '-'.join(slugify(str(part)) for part in parts if part) + f'.{extension}'


def csv_response(name, header, rows):
    response = HttpResponse(content_type='text/csv; charset=utf-8')
    response['Content-Disposition'] = f'attachment; filename="{name}"'
    # A byte order mark so Excel opens UTF-8 text correctly.
    response.write('﻿')
    writer = csv.writer(response)
    writer.writerow(header)
    for row in rows:
        writer.writerow(['' if value is None else value for value in row])
    return response


def xlsx_response(name, header, rows, summary=None):
    """An Excel workbook: an optional Summary sheet and a Members sheet."""
    from openpyxl import Workbook
    from openpyxl.styles import Font
    from openpyxl.utils import get_column_letter

    workbook = Workbook()
    sheet = workbook.active
    if summary:
        sheet.title = 'Summary'
        for label, value in summary:
            sheet.append((label, '' if value is None else value))
            sheet.cell(row=sheet.max_row, column=1).font = Font(bold=True)
        sheet.column_dimensions['A'].width = 22
        sheet.column_dimensions['B'].width = 60
        sheet = workbook.create_sheet('Members')
    else:
        sheet.title = 'Members'

    sheet.append(header)
    for cell in sheet[1]:
        cell.font = Font(bold=True)
    for row in rows:
        sheet.append(row)
    for index, title in enumerate(header, start=1):
        sheet.column_dimensions[get_column_letter(index)].width = max(12, len(title) + 2)
        for cell in sheet[get_column_letter(index)][1:]:
            if isinstance(cell.value, datetime):
                cell.number_format = 'yyyy-mm-dd hh:mm'
    sheet.freeze_panes = 'A2'
    sheet.auto_filter.ref = sheet.dimensions

    buffer = io.BytesIO()
    workbook.save(buffer)
    response = HttpResponse(buffer.getvalue(), content_type=XLSX_TYPE)
    response['Content-Disposition'] = f'attachment; filename="{name}"'
    return response
