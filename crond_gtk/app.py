"""Native GTK 4/libadwaita interface for the current user's crontab."""
from __future__ import annotations

from datetime import datetime, timezone
import codecs
import json
import os
from pathlib import Path
import shlex
import uuid

import gi
gi.require_version('Gtk', '4.0')
gi.require_version('Adw', '1')
from gi.repository import Adw, Gdk, Gio, GLib, Gtk

from .cron import CronError, CrontabStore, Job, append_line, parse, render, replace_line, split_job
from .next_run import job_zone, next_run, next_two_runs
from .schedule_helper import CRON_ORDER, MONTH_NAMES, OPTIONS, WEEKDAY_NAMES, parse_simple, render_selected
from . import access, names, runner

APP_ID = 'io.github.bfanney.CronJobs'
RUNNER = os.environ.get('CRON_JOBS_RUNNER', str(Path.home() / '.local/bin/cron-jobs-runner'))


def entry(title: str, value: str = '') -> Adw.EntryRow:
    row = Adw.EntryRow.new()
    row.set_title(title)
    row.set_text(value)
    return row


def button(icon: str, tooltip: str, callback) -> Gtk.Button:
    widget = Gtk.Button.new_from_icon_name(icon)
    widget.set_tooltip_text(tooltip)
    widget.set_accessible_role(Gtk.AccessibleRole.BUTTON)
    widget.connect('clicked', callback)
    return widget


def action_row(title: str, subtitle: str = '') -> Adw.ActionRow:
    row = Adw.ActionRow.new()
    row.set_use_markup(False)
    row.set_title(title)
    row.set_subtitle(subtitle)
    return row


class CronScheduleHelper:
    """Native selectable grids for schedules that have a simple cron form."""

    def __init__(self, changed):
        self.changed = changed
        self.selected = {key: set(OPTIONS[key]) for key in CRON_ORDER}
        self.syncing = False
        self.widget = Gtk.Box.new(Gtk.Orientation.VERTICAL, 18)
        self.warning = Gtk.Box.new(Gtk.Orientation.HORIZONTAL, 12)
        warning_text = Gtk.Label.new('This expression uses advanced cron syntax. Choose Start fresh to replace it with a helper schedule.')
        warning_text.set_wrap(True)
        warning_text.set_xalign(0)
        warning_text.set_hexpand(True)
        self.warning.append(warning_text)
        reset = Gtk.Button.new_with_label('Start fresh')
        reset.connect('clicked', self._reset)
        self.warning.append(reset)
        self.widget.append(self.warning)
        self.groups = Gtk.Box.new(Gtk.Orientation.VERTICAL, 18)
        self.widget.append(self.groups)
        self.buttons = {}
        self.all_buttons = {}
        definitions = (
            ('months', 'Months', tuple((i, name) for i, name in enumerate(MONTH_NAMES, 1)), 4),
            ('days', 'Days of month', tuple((i, str(i)) for i in OPTIONS['days']), 7),
            ('weekdays', 'Days of week', tuple((i, WEEKDAY_NAMES[i]) for i in (1, 2, 3, 4, 5, 6, 0)), 4),
            ('hours', 'Hours', tuple((i, str(i)) for i in OPTIONS['hours']), 6),
            ('minutes', 'Minutes', tuple((i, str(i)) for i in OPTIONS['minutes']), 10),
        )
        for key, title, values, columns in definitions:
            group = Adw.PreferencesGroup.new()
            group.set_title(title)
            if key == 'weekdays':
                group.set_description('When both a weekday and day of month are selected, cron matches either one.')
            select_all = Gtk.CheckButton.new_with_label('Select all')
            select_all.connect('toggled', self._select_all, key)
            group.set_header_suffix(select_all)
            self.all_buttons[key] = select_all
            grid = Gtk.Grid.new()
            grid.set_column_homogeneous(True)
            grid.set_column_spacing(6)
            grid.set_row_spacing(6)
            for index, (number, label) in enumerate(values):
                choice = Gtk.ToggleButton.new_with_label(label)
                choice.set_hexpand(True)
                choice.set_tooltip_text(f'{title}: {label}')
                choice.connect('toggled', self._select_value, key, number)
                grid.attach(choice, index % columns, index // columns, 1, 1)
                self.buttons[key, number] = choice
            group.add(grid)
            self.groups.append(group)
        self.notice = Gtk.Label.new('Select at least one value in each section.')
        self.notice.set_xalign(0)
        self.notice.add_css_class('dim-label')
        self.notice.set_visible(False)
        self.widget.append(self.notice)
        self._sync_buttons()

    def set_expression(self, expression: str) -> bool:
        selected = parse_simple(expression)
        supported = selected is not None
        self.warning.set_visible(not supported)
        self.groups.set_sensitive(supported)
        self.notice.set_visible(False)
        if supported:
            self.selected = selected
            self._sync_buttons()
        return supported

    def _sync_buttons(self):
        self.syncing = True
        for key in CRON_ORDER:
            for number in OPTIONS[key]:
                self.buttons[key, number].set_active(number in self.selected[key])
            self.all_buttons[key].set_active(self.selected[key] == set(OPTIONS[key]))
        self.syncing = False

    def _publish(self):
        try:
            expression = render_selected(self.selected)
            self.notice.set_visible(False)
        except CronError:
            expression = ''
            self.notice.set_visible(True)
        self.changed(expression)

    def _select_value(self, choice, key: str, number: int):
        if self.syncing:
            return
        if choice.get_active():
            self.selected[key].add(number)
        else:
            self.selected[key].discard(number)
        self._sync_buttons()
        self._publish()

    def _select_all(self, choice, key: str):
        if self.syncing:
            return
        self.selected[key] = set(OPTIONS[key]) if choice.get_active() else set()
        self._sync_buttons()
        self._publish()

    def _reset(self, *_):
        self.selected = {key: set(OPTIONS[key]) for key in CRON_ORDER}
        self.warning.set_visible(False)
        self.groups.set_sensitive(True)
        self._sync_buttons()
        self._publish()


class RunOutputDialog:
    """Follow a run's output file while its independent runner is active."""

    MAX_VISIBLE_CHARS = 250_000

    def __init__(self, owner: 'CronWindow', meta: dict | None = None):
        self.meta = meta
        self.closed = False
        self.failed = False
        self.offset = 0
        self.decoder = codecs.getincrementaldecoder('utf-8')('replace')
        self.dialog = Adw.Dialog.new()
        self.dialog.set_title('Run output')
        self.dialog.set_content_width(740)
        self.dialog.set_content_height(540)
        self.dialog.connect('closed', self._closed)
        toolbar = Adw.ToolbarView.new()
        toolbar.add_top_bar(Adw.HeaderBar.new())
        body = Gtk.Box.new(Gtk.Orientation.VERTICAL, 8)
        self.status = Gtk.Label.new('Starting…' if meta is None else 'Loading output…')
        self.status.set_xalign(0)
        self.status.set_margin_start(16)
        self.status.set_margin_end(16)
        self.status.set_margin_top(12)
        body.append(self.status)
        self.scroller = Gtk.ScrolledWindow.new()
        self.scroller.set_vexpand(True)
        self.view = Gtk.TextView.new()
        self.view.set_editable(False)
        self.view.set_cursor_visible(False)
        self.view.set_monospace(True)
        self.view.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
        self.view.set_margin_top(12)
        self.view.set_margin_bottom(16)
        self.view.set_margin_start(16)
        self.view.set_margin_end(16)
        self.scroller.set_child(self.view)
        body.append(self.scroller)
        toolbar.set_content(body)
        self.dialog.set_child(toolbar)
        self.dialog.present(owner)
        polling = self.refresh()
        self.timer_id = GLib.timeout_add(400, self._tick) if polling else 0

    def _tick(self):
        polling = self.refresh()
        if not polling:
            self.timer_id = 0
        return polling

    def _closed(self, *_):
        self.closed = True
        if self.timer_id:
            GLib.source_remove(self.timer_id)
            self.timer_id = 0

    def attach(self, meta: dict):
        if not self.closed:
            self.meta = meta
            self.refresh()

    def fail(self, message: str):
        if not self.closed:
            self.failed = True
            self.status.set_text('Could not start the run')
            self._append(message + '\n')

    def _append(self, value: str):
        if not value:
            return
        adjustment = self.scroller.get_vadjustment()
        follow = adjustment.get_value() + adjustment.get_page_size() >= adjustment.get_upper() - 30
        buffer = self.view.get_buffer()
        buffer.insert(buffer.get_end_iter(), value)
        excess = buffer.get_char_count() - self.MAX_VISIBLE_CHARS
        if excess > 0:
            buffer.delete(buffer.get_start_iter(), buffer.get_iter_at_offset(excess))
            self.status.set_tooltip_text('Showing recent output. The saved log is limited to 20 MiB.')
        if follow:
            GLib.idle_add(self._scroll_to_end)

    def _scroll_to_end(self):
        if not self.closed:
            adjustment = self.scroller.get_vadjustment()
            adjustment.set_value(max(0, adjustment.get_upper() - adjustment.get_page_size()))
        return False

    def refresh(self):
        if self.closed or self.failed:
            return False
        if self.meta is None:
            return True
        output_path = Path(self.meta['output'])
        meta_path = output_path.with_suffix('.json')
        try:
            self.meta = json.loads(meta_path.read_text())
        except (OSError, ValueError):
            pass
        try:
            with output_path.open('rb') as output:
                output.seek(self.offset)
                chunk = output.read(262_144)
                self.offset += len(chunk)
            self._append(self.decoder.decode(chunk))
        except FileNotFoundError:
            pass
        except OSError as exc:
            self.fail(f'Could not read output: {exc}')
            return False
        code = self.meta.get('exit_code')
        if self.meta.get('finished') is None:
            self.status.set_text('Running… output updates automatically')
            return True
        try:
            unread = output_path.stat().st_size > self.offset
        except OSError:
            unread = False
        if not unread:
            self._append(self.decoder.decode(b'', final=True))
        if code == 0:
            self.status.set_text('Finished successfully')
        else:
            self.status.set_text(f'Failed (exit {code})')
        return unread


class JobDialog:
    def __init__(self, owner: 'CronWindow', job: Job | None):
        self.owner, self.job = owner, job
        self.managed = bool(job and job.managed_id)
        self.spec = runner.load_spec(job.managed_id, job.revision) if self.managed else {}
        self.dialog = Adw.Dialog.new()
        self.dialog.set_title('Edit job' if job else 'New job')
        self.dialog.set_content_width(570)
        self.dialog.set_content_height(620)
        toolbar = Adw.ToolbarView.new()
        head = Adw.HeaderBar.new()
        save = Gtk.Button.new_with_label('Save')
        save.add_css_class('suggested-action')
        save.connect('clicked', self.save)
        head.pack_end(save)
        toolbar.add_top_bar(head)
        outer = Gtk.ScrolledWindow.new()
        outer.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        body = Gtk.Box.new(Gtk.Orientation.VERTICAL, 18)
        body.set_margin_top(18); body.set_margin_bottom(24)
        body.set_margin_start(18); body.set_margin_end(18)
        outer.set_child(body)
        toolbar.set_content(outer)
        self.dialog.set_child(toolbar)

        identity_group = Adw.PreferencesGroup.new()
        identity_group.set_title('Task')
        body.append(identity_group)
        self.name = entry('Name (optional)', names.get_name(job.identity) if job else '')
        identity_group.add(self.name)

        schedule_group = Adw.PreferencesGroup.new()
        schedule_group.set_title('Schedule')
        schedule_group.set_description('Use the helper, individual fields, or a raw cron expression.')
        body.append(schedule_group)
        self.raw = entry('Cron expression', job.schedule if job else '* * * * *')
        schedule_group.add(self.raw)
        self._updating = False

        self.schedule_stack = Gtk.Stack.new()
        self.schedule_stack.set_vhomogeneous(False)
        switcher = Gtk.StackSwitcher.new()
        switcher.set_stack(self.schedule_stack)
        switcher.set_halign(Gtk.Align.CENTER)
        body.append(switcher)

        fields_group = Adw.PreferencesGroup.new()
        fields_group.set_title('Cron fields')
        fields = (job.schedule.split() if job and len(job.schedule.split()) == 5 else ['*', '*', '*', '*', '*'])
        self.fields = []
        for title, value in zip(('Minute (0–59)', 'Hour (0–23)', 'Day of month (1–31)', 'Month (1–12)', 'Day of week (0–7)'), fields):
            row = entry(title, value)
            fields_group.add(row)
            self.fields.append(row)
        self.schedule_stack.add_titled(fields_group, 'fields', 'Fields')
        self.helper = CronScheduleHelper(self._helper_changed)
        self.schedule_stack.add_titled(self.helper.widget, 'helper', 'Helper')
        supported = self.helper.set_expression(self.raw.get_text())
        self.schedule_stack.set_visible_child_name('helper' if supported else 'fields')
        body.append(self.schedule_stack)
        for field in self.fields:
            field.connect('notify::text', self._fields_changed)
        self.raw.connect('notify::text', self._raw_changed)

        command_group = Adw.PreferencesGroup.new()
        command_group.set_title('Command')
        body.append(command_group)
        self.existing = bool(job and (not self.managed or self.spec.get('kind') == 'existing'))
        if self.existing:
            command_group.set_description('Existing crontab commands use the cron shell. Editing keeps this format.')
            self.command = entry('Shell command', self.spec.get('command', job.command))
            command_group.add(self.command)
        else:
            self.shell_command = entry('Shell command (paste a one-liner)', self.spec.get('command', ''))
            command_group.add(self.shell_command)
            self.executable = entry('Executable', self.spec.get('executable', ''))
            self.arguments = entry('Arguments', self.spec.get('arguments', ''))
            self.cwd = entry('Working directory', self.spec.get('cwd', ''))
            self.venv = entry('Virtual environment', self.spec.get('venv', ''))
            for row in (self.executable, self.arguments, self.cwd, self.venv):
                command_group.add(row)
            command_group.set_description('Paste a complete Bash command, or use the executable fields below. Leave the other method blank.')
        self.enabled = Adw.SwitchRow.new()
        self.enabled.set_title('Enabled')
        self.enabled.set_active(job.enabled if job else True)
        command_group.add(self.enabled)
        self.dialog.present(owner)

    def _fields_changed(self, *_):
        if self._updating:
            return
        self._updating = True
        self.raw.set_text(' '.join(row.get_text().strip() for row in self.fields))
        self._updating = False
        self.helper.set_expression(self.raw.get_text())

    def _raw_changed(self, *_):
        if self._updating:
            return
        parts = self.raw.get_text().split()
        if len(parts) == 5:
            self._updating = True
            for row, value in zip(self.fields, parts):
                row.set_text(value)
            self._updating = False
        self.helper.set_expression(self.raw.get_text())

    def _helper_changed(self, expression: str):
        self._updating = True
        self.raw.set_text(expression)
        parts = expression.split()
        if len(parts) == 5:
            for row, value in zip(self.fields, parts):
                row.set_text(value)
        self._updating = False

    def save(self, *_):
        try:
            schedule = self.raw.get_text().strip()
            enabled = self.enabled.get_active()
            if self.existing:
                if self.managed:
                    spec = {'kind': 'existing', 'command': self.command.get_text(), 'cwd': '', 'venv': ''}
                    runner._command(spec)
                    revision = str(uuid.uuid4())
                    replacement = render(schedule, f'{shlex.quote(RUNNER)} --id {self.job.managed_id} --revision {revision}', enabled, self.job.managed_id)
                else:
                    replacement = render(schedule, self.command.get_text(), enabled)
                    spec = None
            else:
                shell = self.shell_command.get_text().strip()
                executable = self.executable.get_text().strip()
                if shell and (executable or self.arguments.get_text().strip()):
                    raise CronError('Use either the shell command or executable and arguments, not both.')
                if shell:
                    spec = {'kind': 'shell', 'command': shell, 'cwd': self.cwd.get_text().strip(),
                            'venv': self.venv.get_text().strip()}
                else:
                    spec = {'kind': 'new', 'executable': executable,
                            'arguments': self.arguments.get_text(), 'cwd': self.cwd.get_text().strip(),
                            'venv': self.venv.get_text().strip()}
                runner._command(spec)
                job_id = self.job.managed_id if self.managed else str(uuid.uuid4())
                revision = str(uuid.uuid4())
                replacement = render(schedule, f'{shlex.quote(RUNNER)} --id {job_id} --revision {revision}', enabled, job_id)
            self.owner.save_job(self.job, replacement, spec, self.name.get_text())
            self.dialog.close()
        except (CronError, OSError, ValueError) as exc:
            self.owner.error(str(exc))


class CronWindow(Adw.ApplicationWindow):
    def __init__(self, app):
        super().__init__(application=app)
        self.set_title('Cron jobs')
        self.set_default_size(980, 690)
        self.store = CrontabStore()
        self.source = ''
        self.jobs: list[Job] = []
        self.selected: Job | None = None
        self.next_run_row = None
        self.following_run_row = None
        self.running_jobs: set[str] = set()
        self.overlay = Adw.ToastOverlay.new()
        self.set_content(self.overlay)
        breakpoint_bin = Adw.BreakpointBin.new()
        breakpoint_bin.set_size_request(360, 400)
        self.overlay.set_child(breakpoint_bin)
        self.split = Adw.NavigationSplitView.new()
        breakpoint_bin.set_child(self.split)
        condition = Adw.BreakpointCondition.parse('max-width: 750sp')
        bp = Adw.Breakpoint.new(condition)
        bp.add_setter(self.split, 'collapsed', True)
        breakpoint_bin.add_breakpoint(bp)

        sidebar = Adw.ToolbarView.new()
        sidebar_head = Adw.HeaderBar.new()
        sidebar_head.set_title_widget(Gtk.Label.new('Cron jobs'))
        sidebar_head.pack_start(button('view-refresh-symbolic', 'Reload crontab', lambda *_: self.reload()))
        sidebar_head.pack_end(button('list-add-symbolic', 'New job', lambda *_: JobDialog(self, None)))
        sidebar.add_top_bar(sidebar_head)
        self.listbox = Gtk.ListBox.new()
        self.listbox.set_selection_mode(Gtk.SelectionMode.SINGLE)
        self.listbox.add_css_class('boxed-list')
        self.listbox.connect('row-selected', self._selected)
        sidebar_scroll = Gtk.ScrolledWindow.new()
        sidebar_scroll.set_vexpand(True)
        sidebar_scroll.set_child(self.listbox)
        sidebar_body = Gtk.Box.new(Gtk.Orientation.VERTICAL, 0)
        self.access_banner = Adw.Banner.new('')
        self.access_banner.set_button_label('Try again')
        self.access_banner.connect('button-clicked', self._retry_access)
        sidebar_body.append(self.access_banner)
        self.access_guidance_button = Gtk.Button.new_with_label('How to fix')
        self.access_guidance_button.add_css_class('flat')
        self.access_guidance_button.set_halign(Gtk.Align.END)
        self.access_guidance_button.set_margin_end(12)
        self.access_guidance_button.set_margin_bottom(6)
        self.access_guidance_button.set_visible(False)
        self.access_guidance_button.connect('clicked', self._show_access_guidance)
        sidebar_body.append(self.access_guidance_button)
        sidebar_body.append(sidebar_scroll)
        sidebar.set_content(sidebar_body)
        self.split.set_sidebar(Adw.NavigationPage.new(sidebar, 'Jobs'))

        detail = Adw.ToolbarView.new()
        detail_head = Adw.HeaderBar.new()
        detail_head.set_title_widget(Gtk.Label.new('Job details'))
        self.edit_button = button('document-edit-symbolic', 'Edit job', self.edit)
        self.run_button = button('media-playback-start-symbolic', 'Run now', self.run_now)
        self.delete_button = button('user-trash-symbolic', 'Delete job', self.delete)
        detail_head.pack_end(self.delete_button)
        detail_head.pack_end(self.edit_button)
        detail_head.pack_end(self.run_button)
        detail.add_top_bar(detail_head)
        self.detail_box = Gtk.Box.new(Gtk.Orientation.VERTICAL, 16)
        self.detail_box.set_margin_top(24); self.detail_box.set_margin_bottom(24)
        self.detail_box.set_margin_start(24); self.detail_box.set_margin_end(24)
        scroller = Gtk.ScrolledWindow.new()
        scroller.set_child(self.detail_box)
        detail.set_content(scroller)
        self.split.set_content(Adw.NavigationPage.new(detail, 'Job details'))
        self.reload()
        GLib.timeout_add_seconds(30, self._refresh_next_runs)

    def toast(self, message: str):
        self.overlay.add_toast(Adw.Toast.new(message))

    def error(self, message: str):
        dialog = Adw.AlertDialog.new('Cron jobs could not complete the action', message)
        dialog.add_response('ok', 'OK')
        dialog.present(self)

    def _show_access_guidance(self, *_):
        if not self.access_issues:
            return
        detail = '\n\n'.join(f'{issue.title}\n{issue.guidance}' for issue in self.access_issues)
        dialog = Adw.AlertDialog.new('Cron jobs needs access', detail)
        dialog.add_response('ok', 'OK')
        dialog.present(self)

    def _retry_access(self, *_):
        self.reload()
        if self.access_issues:
            self._show_access_guidance()
        else:
            self.toast('Access checks passed')

    def _update_access(self, crontab_error: str | None = None):
        self.access_issues = access.inspect(RUNNER, crontab_error)
        if self.access_issues:
            self.access_banner.set_title(self.access_issues[0].title)
        self.access_banner.set_revealed(bool(self.access_issues))
        self.access_guidance_button.set_visible(bool(self.access_issues))

    def _clear(self, box):
        while child := box.get_first_child():
            box.remove(child)

    def _load_list(self):
        self.listbox.disconnect_by_func(self._selected)
        while row := self.listbox.get_first_child():
            self.listbox.remove(row)
        for job in self.jobs:
            row = action_row(self._name(job), self._list_subtitle(job))
            row.set_activatable(True)
            row.job = job
            self.listbox.append(row)
        self.listbox.connect('row-selected', self._selected)

    def _next_run_text(self, job: Job, now: datetime | None = None) -> str:
        if not job.enabled:
            return 'Disabled'
        if job.schedule.lower() == '@reboot':
            return 'At next system start'
        zone = job_zone(self.source, job.line)
        if zone is None:
            return 'Unknown CRON_TZ time zone'
        try:
            next_date = next_run(job.schedule, now or datetime.now(timezone.utc), zone)
        except (OverflowError, ValueError):
            next_date = None
        return next_date.strftime('%b %-d, %Y, %-I:%M %p %Z') if next_date else 'Unavailable for this schedule'

    def _following_run_text(self, job: Job, now: datetime | None = None) -> str:
        if not job.enabled:
            return 'Disabled'
        if job.schedule.lower() == '@reboot':
            return 'At a later system start'
        zone = job_zone(self.source, job.line)
        if zone is None:
            return 'Unknown CRON_TZ time zone'
        try:
            _, following = next_two_runs(job.schedule, now or datetime.now(timezone.utc), zone)
        except (OverflowError, ValueError):
            following = None
        return following.strftime('%b %-d, %Y, %-I:%M %p %Z') if following else 'Unavailable for this schedule'

    def _list_subtitle(self, job: Job, now: datetime | None = None) -> str:
        return f'{job.schedule}  ·  {"Enabled" if job.enabled else "Disabled"}  ·  Next: {self._next_run_text(job, now)}'

    def _refresh_next_runs(self) -> bool:
        now = datetime.now(timezone.utc)
        for index, job in enumerate(self.jobs):
            row = self.listbox.get_row_at_index(index)
            if row:
                row.set_subtitle(self._list_subtitle(job, now))
        if self.selected and self.next_run_row:
            self.next_run_row.set_subtitle(self._next_run_text(self.selected, now))
            self.following_run_row.set_subtitle(self._following_run_text(self.selected, now))
        return True

    def _name(self, job: Job) -> str:
        try:
            name = names.get_name(job.identity)
            if name:
                return name
        except CronError:
            pass
        if not job.managed_id:
            return job.command
        try:
            spec = runner.load_spec(job.managed_id, job.revision)
            return spec.get('command') or (spec.get('executable', '') + ' ' + spec.get('arguments', '')).strip() or job.command
        except CronError:
            return job.command

    def reload(self, preferred: int | None = None):
        try:
            self.source = self.store.read()
            self._update_access()
            self.jobs = parse(self.source)
            self._load_list()
            if self.jobs:
                target = next((i for i, j in enumerate(self.jobs) if j.line == preferred), 0)
                self.listbox.select_row(self.listbox.get_row_at_index(target))
            else:
                self.selected = None
                self._show_detail()
        except CronError as exc:
            self._update_access(str(exc))
            self.source = ''
            self.jobs = []
            self._load_list()
            self.selected = None
            self._show_detail(str(exc))

    def _selected(self, _list, row):
        self.selected = getattr(row, 'job', None) if row else None
        self._show_detail()

    def _show_detail(self, error: str | None = None):
        self._clear(self.detail_box)
        self.next_run_row = None
        self.following_run_row = None
        for control in (self.edit_button, self.delete_button):
            control.set_sensitive(bool(self.selected))
        self.run_button.set_sensitive(bool(self.selected and self.selected.identity not in self.running_jobs))
        if not self.selected:
            status = Adw.StatusPage.new()
            status.set_icon_name('appointment-soon-symbolic')
            status.set_title('No cron jobs' if not error else 'Crontab unavailable')
            status.set_description(error or 'Create a job or reload to see existing jobs.')
            self.detail_box.append(status)
            return
        job = self.selected
        title = Gtk.Label.new(self._name(job))
        title.set_xalign(0); title.set_wrap(True)
        title.add_css_class('title-1')
        title.set_selectable(True)
        self.detail_box.append(title)
        group = Adw.PreferencesGroup.new()
        group.set_title('Job')
        group.add(action_row('Schedule', job.schedule))
        self.next_run_row = action_row('Next run', self._next_run_text(job))
        group.add(self.next_run_row)
        self.following_run_row = action_row('Following run', self._following_run_text(job))
        group.add(self.following_run_row)
        group.add(action_row('State', 'Enabled' if job.enabled else 'Disabled'))
        if job.managed_id:
            try:
                spec = runner.load_spec(job.managed_id, job.revision)
                detail = spec.get('command') or (spec.get('executable', '') + ' ' + spec.get('arguments', '')).strip()
                group.add(action_row('Command', detail))
                if spec.get('cwd'):
                    group.add(action_row('Working directory', spec['cwd']))
                if spec.get('venv'):
                    group.add(action_row('Virtual environment', spec['venv']))
            except CronError as exc:
                group.add(action_row('Configuration error', str(exc)))
        else:
            group.add(action_row('Shell command', job.command))
        self.detail_box.append(group)
        if not job.managed_id:
            adoption = Adw.PreferencesGroup.new()
            adoption.set_title('Scheduled logging')
            adoption.set_description('Run now records output. Adopt this existing job to record future scheduled runs too.')
            row = action_row('Adopt job', 'Review the change before enabling scheduled logging')
            adopt_button = Gtk.Button.new_with_label('Review')
            adopt_button.set_valign(Gtk.Align.CENTER)
            adopt_button.connect('clicked', self.adopt)
            row.add_suffix(adopt_button)
            adoption.add(row)
            self.detail_box.append(adoption)
        self._show_runs(job.identity)

    def _show_runs(self, job_id: str):
        group = Adw.PreferencesGroup.new()
        group.set_title('Run history')
        runs = runner.list_runs(job_id)
        if not runs:
            group.set_description('No runs recorded yet. Earlier cron runs cannot be recovered.')
        for meta in runs[:20]:
            code = meta.get('exit_code')
            summary = 'Running' if code is None else ('Succeeded' if code == 0 else f'Failed (exit {code})')
            try:
                started = datetime.fromisoformat(meta.get('started', '')).astimezone().strftime('%b %-d, %Y, %-I:%M %p')
            except ValueError:
                started = meta.get('started', '')
            row = action_row(summary, f"{started}  ·  {meta.get('source', '')}")
            row.set_activatable(True)
            row.connect('activated', lambda _row, m=meta: self._show_log(m))
            group.add(row)
        self.detail_box.append(group)

    def _show_log(self, meta: dict):
        RunOutputDialog(self, meta)

    def save_job(self, job: Job | None, line: str, spec: dict | None, name: str = ''):
        original = self.source
        updated = replace_line(original, job.line, line) if job else append_line(original, line)
        new_job = split_job(line, job.line if job else len(updated.splitlines()) - 1)
        if new_job is None:
            raise CronError('Could not identify the saved cron job.')
        job_id = None
        previous_names = None
        if spec:
            job_id = line.rsplit('# crond-gtk:', 1)[1]
        try:
            if spec:
                runner.save_spec(job_id, spec, new_job.revision)
            previous_names = names.set_name(job.identity if job else None, new_job.identity, name)
            self.store.save(original, updated, runner.state_dir())
        except Exception:
            names.restore(previous_names)
            if spec:
                runner.delete_spec(job_id, new_job.revision)
            raise
        self.reload(job.line if job else len(updated.splitlines()) - 1)
        self.toast('Job saved')

    def edit(self, *_):
        if self.selected:
            try:
                JobDialog(self, self.selected)
            except CronError as exc:
                self.error(str(exc))

    def delete(self, *_):
        job = self.selected
        if not job:
            return
        dialog = Adw.AlertDialog.new('Delete this job?', 'This removes the cron entry. Existing run logs remain available on disk.')
        dialog.add_response('cancel', 'Cancel')
        dialog.add_response('delete', 'Delete')
        dialog.set_response_appearance('delete', Adw.ResponseAppearance.DESTRUCTIVE)
        dialog.set_default_response('cancel')
        dialog.connect('response', lambda _d, response: self._delete_confirmed(job) if response == 'delete' else None)
        dialog.present(self)

    def _delete_confirmed(self, job: Job):
        previous_names = None
        try:
            updated = replace_line(self.source, job.line, None)
            previous_names = names.set_name(job.identity, None, '')
            self.store.save(self.source, updated, runner.state_dir())
            if job.managed_id:
                runner.delete_spec(job.managed_id, job.revision)
            self.reload()
            self.toast('Job deleted')
        except CronError as exc:
            names.restore(previous_names)
            self.error(str(exc))

    def adopt(self, *_):
        job = self.selected
        if not job or job.managed_id:
            return
        if '%' in job.command:
            self.error('This command uses cron’s % stdin syntax. It cannot be adopted safely.')
            return
        job_id = str(uuid.uuid4())
        revision = str(uuid.uuid4())
        replacement = render(job.schedule, f'{shlex.quote(RUNNER)} --id {job_id} --revision {revision}', job.enabled, job_id)
        dialog = Adw.AlertDialog.new('Adopt this job for scheduled logs?',
                                     f'Current command:\n{job.command}\n\nNew cron line:\n{replacement}\n\nThe original command will be stored privately and run by Cron jobs.')
        dialog.add_response('cancel', 'Cancel')
        dialog.add_response('adopt', 'Adopt')
        dialog.set_default_response('cancel')
        dialog.connect('response', lambda _d, response: self._adopt_confirmed(job, replacement, job_id) if response == 'adopt' else None)
        dialog.present(self)

    def _adopt_confirmed(self, job: Job, replacement: str, job_id: str):
        previous_names = None
        try:
            revision = split_job(replacement, job.line).revision
            runner.save_spec(job_id, {'kind': 'existing', 'command': job.command, 'cwd': '', 'venv': ''}, revision)
            try:
                adopted = split_job(replacement, job.line)
                previous_names = names.set_name(job.identity, adopted.identity, names.get_name(job.identity))
                self.store.save(self.source, replace_line(self.source, job.line, replacement), runner.state_dir())
            except Exception:
                names.restore(previous_names)
                runner.delete_spec(job_id, revision)
                raise
            self.reload(job.line)
            self.toast('Scheduled logging enabled')
        except (CronError, OSError) as exc:
            self.error(str(exc))

    def run_now(self, *_):
        job = self.selected
        if not job:
            return
        try:
            if job.managed_id:
                spec = runner.load_spec(job.managed_id, job.revision)
            else:
                spec = {'kind': 'existing', 'command': job.command, 'cwd': '', 'venv': ''}
            runner._command(spec)
            meta, process = runner.request_run(job.identity, spec)
        except (CronError, OSError) as exc:
            self.error(str(exc))
            return
        self.running_jobs.add(job.identity)
        self.run_button.set_sensitive(False)
        viewer = RunOutputDialog(self, meta)
        self._show_detail()
        GLib.timeout_add(400, self._poll_manual, job.identity, process, meta, viewer)

    def _poll_manual(self, job_id: str, process, meta: dict, viewer: RunOutputDialog):
        if process.poll() is None:
            return True
        try:
            result = json.loads(Path(meta['output']).with_suffix('.json').read_text())
            self._run_finished(job_id, result, None, viewer)
        except (OSError, ValueError) as exc:
            self._run_finished(job_id, None, f'Runner stopped without a complete log: {exc}', viewer)
        return False

    def _run_finished(self, job_id: str, result, error, viewer: RunOutputDialog):
        self.running_jobs.discard(job_id)
        if error:
            viewer.fail(error)
            self.error(error)
        else:
            viewer.attach(result)
            self.toast('Run finished' if result['exit_code'] == 0 else f"Run failed (exit {result['exit_code']})")
        if self.selected and self.selected.identity == job_id:
            self._show_detail()
        return False


class CronApp(Adw.Application):
    def __init__(self):
        super().__init__(application_id=APP_ID, flags=Gio.ApplicationFlags.DEFAULT_FLAGS)
        self.window = None

    def do_activate(self):
        if self.window is None:
            self.window = CronWindow(self)
        self.window.present()


def main() -> int:
    return CronApp().run(None)


if __name__ == '__main__':
    raise SystemExit(main())
