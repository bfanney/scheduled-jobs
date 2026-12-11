"""Native GTK 4/libadwaita interface for cron and systemd user timers."""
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
from .next_run import job_zone, local_zone, next_run, next_two_runs
from .schedule_helper import CRON_ORDER, MONTH_NAMES, OPTIONS, WEEKDAY_NAMES, parse_simple, render_selected
from .systemd_user import HEADERS, PREFIX, PRESETS, TimerJob, UserTimerStore, calendar
from .timer_schedule_helper import TimerSelection, WEEKDAYS, parse_simple_calendar, render_calendar
from . import access, migration, names, runner

APP_ID = 'io.github.bfanney.ScheduledJobs'
RUNNER = os.environ.get('SCHEDULED_JOBS_RUNNER', str(Path.home() / '.local/bin/scheduled-jobs-runner'))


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
        self.dialog.set_title('Edit cron job' if job else 'New cron job')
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


class NewJobDialog:
    """Make the different missed-run behavior visible before creating a job."""

    def __init__(self, owner: 'CronWindow'):
        self.dialog = Adw.Dialog.new()
        self.dialog.set_title('Choose a scheduler')
        self.dialog.set_content_width(520)
        toolbar = Adw.ToolbarView.new()
        toolbar.add_top_bar(Adw.HeaderBar.new())
        body = Gtk.Box.new(Gtk.Orientation.VERTICAL, 16)
        for margin in ('top', 'bottom', 'start', 'end'):
            getattr(body, f'set_margin_{margin}')(18)
        group = Adw.PreferencesGroup.new()
        group.set_title('New job')
        group.set_description('You can use cron jobs and systemd user timers together.')
        body.append(group)
        for title, description, available, scheduler in (
            ('Cron job', 'Runs while the computer is on. Missed schedules are skipped.',
             owner.cron_available, 'cron'),
            ('Systemd user timer', 'Can run once after missed schedules when you sign in.',
             owner.timer_available, 'timer'),
        ):
            row = action_row(title, description if available else
                             description + ' Currently unavailable; see How to fix.')
            choose = Gtk.Button.new_with_label('Choose')
            choose.set_valign(Gtk.Align.CENTER)
            choose.set_sensitive(available)
            choose.connect('clicked', self._choose, owner, scheduler)
            row.add_suffix(choose)
            group.add(row)
        toolbar.set_content(body)
        self.dialog.set_child(toolbar)
        self.dialog.present(owner)

    def _choose(self, _button, owner: 'CronWindow', scheduler: str):
        self.dialog.close()
        if scheduler == 'cron':
            JobDialog(owner, None)
        else:
            TimerDialog(owner, None)


class TimerDialog:
    def __init__(self, owner: 'CronWindow', job: TimerJob | None):
        self.owner, self.job = owner, job
        self.spec = runner.load_spec(job.managed_id, job.revision) if job else {}
        self.dialog = Adw.Dialog.new()
        self.dialog.set_title('Edit systemd user timer' if job else 'New systemd user timer')
        self.dialog.set_content_width(570)
        self.dialog.set_content_height(600)
        toolbar = Adw.ToolbarView.new()
        head = Adw.HeaderBar.new()
        save = Gtk.Button.new_with_label('Save')
        save.add_css_class('suggested-action')
        save.connect('clicked', self.save)
        head.pack_end(save)
        toolbar.add_top_bar(head)
        outer = Gtk.ScrolledWindow.new()
        body = Gtk.Box.new(Gtk.Orientation.VERTICAL, 18)
        for margin in ('top', 'bottom', 'start', 'end'):
            getattr(body, f'set_margin_{margin}')(18)
        outer.set_child(body)
        toolbar.set_content(outer)
        self.dialog.set_child(toolbar)

        identity = Adw.PreferencesGroup.new()
        identity.set_title('Task')
        body.append(identity)
        self.name = entry('Name (optional)', names.get_name(job.identity) if job else '')
        identity.add(self.name)

        schedule_group = Adw.PreferencesGroup.new()
        schedule_group.set_title('Systemd user timer schedule')
        schedule_group.set_description('Choose a frequency and local time, or edit OnCalendar directly. Before-login runs require lingering.')
        body.append(schedule_group)
        preset_row = Adw.ActionRow.new()
        preset_row.set_title('Frequency')
        self.preset = Gtk.DropDown.new_from_strings([*PRESETS, 'Custom'])
        self.preset.set_valign(Gtk.Align.CENTER)
        preset_row.add_suffix(self.preset)
        schedule_group.add(preset_row)
        self.schedule = entry('OnCalendar', job.schedule if job else 'daily')
        schedule_group.add(self.schedule)
        self._syncing_schedule = True
        selection = parse_simple_calendar(self.schedule.get_text())
        self.preset.set_selected(list(PRESETS).index(selection.frequency) if selection else len(PRESETS))

        self.hour_row = Adw.ActionRow.new()
        self.hour_row.set_title('Hour (0–23)')
        self.hour = Gtk.SpinButton.new_with_range(0, 23, 1)
        self.hour.set_valign(Gtk.Align.CENTER)
        self.hour_row.add_suffix(self.hour)
        schedule_group.add(self.hour_row)
        self.minute_row = Adw.ActionRow.new()
        self.minute_row.set_title('Minute (0–59)')
        self.minute = Gtk.SpinButton.new_with_range(0, 59, 1)
        self.minute.set_valign(Gtk.Align.CENTER)
        self.minute_row.add_suffix(self.minute)
        schedule_group.add(self.minute_row)
        self.weekday_row = Adw.ActionRow.new()
        self.weekday_row.set_title('Day of week')
        self.weekday = Gtk.DropDown.new_from_strings(WEEKDAYS)
        self.weekday.set_valign(Gtk.Align.CENTER)
        self.weekday_row.add_suffix(self.weekday)
        schedule_group.add(self.weekday_row)
        self.month_day_row = Adw.ActionRow.new()
        self.month_day_row.set_title('Day of month')
        self.month_day = Gtk.SpinButton.new_with_range(1, 31, 1)
        self.month_day.set_valign(Gtk.Align.CENTER)
        self.month_day_row.add_suffix(self.month_day)
        schedule_group.add(self.month_day_row)
        if selection:
            self._set_selection(selection)
        else:
            self._set_selection(TimerSelection('Daily'))
        self._show_schedule_controls()
        self.preset.connect('notify::selected', self._preset_changed)
        self.schedule.connect('notify::text', self._schedule_changed)
        for control in (self.hour, self.minute, self.month_day):
            control.connect('value-changed', self._controls_changed)
        self.weekday.connect('notify::selected', self._controls_changed)
        self._syncing_schedule = False
        preview = Gtk.Button.new_with_label('Preview next runs')
        preview.set_halign(Gtk.Align.START)
        preview.connect('clicked', self._preview)
        body.append(preview)
        self.preview_label = Gtk.Label.new('')
        self.preview_label.set_xalign(0)
        self.preview_label.set_wrap(True)
        body.append(self.preview_label)
        self.persistent = Adw.SwitchRow.new()
        self.persistent.set_title('Run once after missed schedules')
        self.persistent.set_subtitle('Catches up after the user manager starts; does not resume an interrupted run.')
        self.persistent.set_active(job.persistent if job else True)
        schedule_group.add(self.persistent)

        command_group = Adw.PreferencesGroup.new()
        command_group.set_title('Command')
        body.append(command_group)
        self.existing = self.spec.get('kind') == 'existing'
        if self.existing:
            self.command = entry('Shell command', self.spec.get('command', ''))
            command_group.add(self.command)
        else:
            self.shell_command = entry('Shell command (paste a one-liner)', self.spec.get('command', ''))
            self.executable = entry('Executable', self.spec.get('executable', ''))
            self.arguments = entry('Arguments', self.spec.get('arguments', ''))
            self.cwd = entry('Working directory', self.spec.get('cwd', ''))
            self.venv = entry('Virtual environment', self.spec.get('venv', ''))
            for row in (self.shell_command, self.executable, self.arguments, self.cwd, self.venv):
                command_group.add(row)
            command_group.set_description('Use a shell one-liner or the executable fields.')
        self.enabled = Adw.SwitchRow.new()
        self.enabled.set_title('Enabled')
        self.enabled.set_active(job.enabled if job else True)
        command_group.add(self.enabled)
        self.dialog.present(owner)

    def _preset_changed(self, *_):
        if self._syncing_schedule:
            return
        self._show_schedule_controls()
        index = self.preset.get_selected()
        if index < len(PRESETS):
            self._controls_changed()

    def _schedule_changed(self, *_):
        if self._syncing_schedule:
            return
        selection = parse_simple_calendar(self.schedule.get_text())
        self._syncing_schedule = True
        self.preset.set_selected(list(PRESETS).index(selection.frequency) if selection else len(PRESETS))
        if selection:
            self._set_selection(selection)
        self._syncing_schedule = False
        self._show_schedule_controls()

    def _set_selection(self, selection: TimerSelection):
        self.hour.set_value(selection.hour)
        self.minute.set_value(selection.minute)
        self.weekday.set_selected(selection.weekday)
        self.month_day.set_value(selection.month_day)

    def _show_schedule_controls(self):
        index = self.preset.get_selected()
        simple = index < len(PRESETS)
        self.hour_row.set_visible(simple and index != 0)
        self.minute_row.set_visible(simple)
        self.weekday_row.set_visible(simple and index == 2)
        self.month_day_row.set_visible(simple and index == 3)

    def _controls_changed(self, *_):
        if self._syncing_schedule or self.preset.get_selected() >= len(PRESETS):
            return
        selection = TimerSelection(list(PRESETS)[self.preset.get_selected()],
                                   self.hour.get_value_as_int(), self.minute.get_value_as_int(),
                                   self.weekday.get_selected(), self.month_day.get_value_as_int())
        self._syncing_schedule = True
        self.schedule.set_text(render_calendar(selection))
        self._syncing_schedule = False

    def _preview(self, *_):
        try:
            dates = calendar(self.schedule.get_text())
            self.preview_label.set_text('\n'.join(dates) or 'No upcoming run found.')
        except CronError as exc:
            self.preview_label.set_text(str(exc))

    def save(self, *_):
        try:
            if self.existing:
                spec = {'kind': 'existing', 'command': self.command.get_text(), 'cwd': '', 'venv': ''}
            else:
                shell = self.shell_command.get_text().strip()
                executable = self.executable.get_text().strip()
                if shell and (executable or self.arguments.get_text().strip()):
                    raise CronError('Use either the shell command or executable and arguments, not both.')
                spec = ({'kind': 'shell', 'command': shell, 'cwd': self.cwd.get_text().strip(),
                         'venv': self.venv.get_text().strip()} if shell else
                        {'kind': 'new', 'executable': executable,
                         'arguments': self.arguments.get_text(), 'cwd': self.cwd.get_text().strip(),
                         'venv': self.venv.get_text().strip()})
            runner._command(spec)
            self.owner.save_timer(self.job, self.schedule.get_text().strip(),
                                  self.persistent.get_active(), self.enabled.get_active(),
                                  spec, self.name.get_text())
            self.dialog.close()
        except (CronError, OSError, ValueError) as exc:
            self.owner.error(str(exc))


class MoveDialog:
    def __init__(self, owner: 'CronWindow', job: Job | TimerJob):
        self.owner, self.job = owner, job
        to_timer = isinstance(job, Job)
        suggested = (migration.cron_to_calendar(job.schedule) if to_timer else
                     migration.calendar_to_cron(job.schedule))
        cron_zone = (job_zone(owner.source, job.line) if to_timer else
                     job_zone(owner.source, len(owner.source.splitlines())))
        if cron_zone is None or cron_zone != local_zone():
            suggested = None
        self.dialog = Adw.Dialog.new()
        self.dialog.set_title('Review scheduler move')
        self.dialog.set_content_width(560)
        toolbar = Adw.ToolbarView.new()
        head = Adw.HeaderBar.new()
        move = Gtk.Button.new_with_label('Move job')
        move.add_css_class('suggested-action')
        move.connect('clicked', self._move)
        head.pack_end(move)
        toolbar.add_top_bar(head)
        body = Gtk.Box.new(Gtk.Orientation.VERTICAL, 16)
        for margin in ('top', 'bottom', 'start', 'end'):
            getattr(body, f'set_margin_{margin}')(18)
        group = Adw.PreferencesGroup.new()
        group.set_title('Review the schedule')
        group.set_description('Confirm the destination schedule before moving this job.')
        body.append(group)
        group.add(action_row('Current scheduler', 'Cron' if to_timer else 'Systemd user timer'))
        group.add(action_row('Current schedule', job.schedule))
        group.add(action_row('Destination', 'Systemd user timer' if to_timer else 'Cron'))
        group.add(action_row('Cron time zone', str(cron_zone) if cron_zone else 'Unknown'))
        self.schedule = entry('Destination OnCalendar' if to_timer else 'Destination cron expression',
                              suggested or '')
        group.add(self.schedule)
        if not suggested:
            notice = Gtk.Label.new('This schedule or time zone has no verified automatic conversion. Enter and review the destination schedule.')
            notice.set_wrap(True)
            notice.set_xalign(0)
            body.append(notice)
        group.add(action_row('Enabled state', 'Enabled' if job.enabled else 'Disabled'))
        if to_timer:
            self.persistent = Adw.SwitchRow.new()
            self.persistent.set_title('Run once after missed schedules')
            self.persistent.set_subtitle('Runs after sign-in; does not resume an interrupted run.')
            self.persistent.set_active(True)
            group.add(self.persistent)
        else:
            warning = Gtk.Label.new('Cron skips runs missed while the computer was off. Moving this job removes systemd catch-up behavior.')
            warning.set_wrap(True)
            warning.set_xalign(0)
            body.append(warning)
        toolbar.set_content(body)
        self.dialog.set_child(toolbar)
        self.dialog.present(owner)

    def _move(self, *_):
        try:
            schedule = self.schedule.get_text().strip()
            if isinstance(self.job, Job):
                migration.move_cron_to_timer(self.owner.store, self.owner.timer_store,
                                             self.owner.source, self.job, schedule,
                                             self.persistent.get_active(), RUNNER)
            else:
                migration.move_timer_to_cron(self.owner.store, self.owner.timer_store,
                                             self.owner.source, self.job, schedule, RUNNER)
            self.dialog.close()
            self.owner.reload(self.job.identity)
            self.owner.toast('Job moved')
        except (CronError, OSError, ValueError) as exc:
            self.owner.reload(self.job.identity)
            self.owner.error(str(exc))


class CronWindow(Adw.ApplicationWindow):
    def __init__(self, app):
        super().__init__(application=app)
        self.set_title('Scheduled Jobs')
        self.set_default_size(980, 690)
        self.store = CrontabStore()
        self.timer_store = UserTimerStore()
        self.source = ''
        self.jobs: list[Job | TimerJob] = []
        self.selected: Job | TimerJob | None = None
        self.cron_available = False
        self.timer_available = False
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
        sidebar_head.set_title_widget(Gtk.Label.new('Scheduled Jobs'))
        sidebar_head.pack_start(button('view-refresh-symbolic', 'Reload jobs', lambda *_: self.reload()))
        sidebar_head.pack_end(button('list-add-symbolic', 'New job', lambda *_: NewJobDialog(self)))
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
        dialog = Adw.AlertDialog.new('Scheduled Jobs could not complete the action', message)
        dialog.add_response('ok', 'OK')
        dialog.present(self)

    def _show_access_guidance(self, *_):
        if not self.access_issues:
            return
        detail = '\n\n'.join(f'{issue.title}\n{issue.guidance}' for issue in self.access_issues)
        dialog = Adw.AlertDialog.new('Scheduled Jobs needs access', detail)
        dialog.add_response('ok', 'OK')
        dialog.present(self)

    def _retry_access(self, *_):
        self.reload()
        if self.access_issues:
            self._show_access_guidance()
        else:
            self.toast('Access checks passed')

    def _update_access(self, crontab_error: str | None = None, timer_errors: list[str] | None = None):
        self.cron_issues = access.inspect(RUNNER, crontab_error)
        self.timer_issues = access.inspect_user_systemd(RUNNER)
        self.cron_available = not self.cron_issues
        self.timer_available = not self.timer_issues
        self.access_issues = ([access.AccessIssue('Cron: ' + issue.title, issue.guidance)
                               for issue in self.cron_issues] +
                              [access.AccessIssue('Systemd user timers: ' + issue.title, issue.guidance)
                               for issue in self.timer_issues] +
                              [access.AccessIssue('Systemd user timer file', error)
                               for error in (timer_errors or [])])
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

    def _next_run_text(self, job: Job | TimerJob, now: datetime | None = None) -> str:
        if isinstance(job, TimerJob) and job.state_error:
            return 'Timer state unavailable'
        if isinstance(job, TimerJob) and job.enabled and not job.active:
            return 'Timer is stopped'
        if not job.enabled:
            return 'Disabled'
        if isinstance(job, TimerJob):
            try:
                dates = calendar(job.schedule)
                return dates[0] if dates else 'Unavailable for this schedule'
            except CronError:
                return 'Unavailable for this schedule'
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

    def _following_run_text(self, job: Job | TimerJob, now: datetime | None = None) -> str:
        if isinstance(job, TimerJob) and job.state_error:
            return 'Timer state unavailable'
        if isinstance(job, TimerJob) and job.enabled and not job.active:
            return 'Timer is stopped'
        if not job.enabled:
            return 'Disabled'
        if isinstance(job, TimerJob):
            try:
                dates = calendar(job.schedule)
                return dates[1] if len(dates) > 1 else 'Unavailable for this schedule'
            except CronError:
                return 'Unavailable for this schedule'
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

    def _list_subtitle(self, job: Job | TimerJob, now: datetime | None = None) -> str:
        kind = 'Systemd user timer' if isinstance(job, TimerJob) else 'Cron'
        state = ('Unknown' if isinstance(job, TimerJob) and job.state_error else
                 'Enabled but stopped' if isinstance(job, TimerJob) and job.enabled and not job.active else
                 'Enabled' if job.enabled else 'Disabled')
        return f'{kind}  ·  {job.schedule}  ·  {state}  ·  Next: {self._next_run_text(job, now)}'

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

    def _name(self, job: Job | TimerJob) -> str:
        try:
            name = names.get_name(job.identity)
            if name:
                return name
        except CronError:
            pass
        if isinstance(job, Job) and not job.managed_id:
            return job.command
        try:
            spec = runner.load_spec(job.managed_id, job.revision)
            return spec.get('command') or (spec.get('executable', '') + ' ' + spec.get('arguments', '')).strip() or job.identity
        except CronError:
            return job.identity

    def reload(self, preferred: int | str | None = None):
        cron_error = None
        try:
            self.source = self.store.read()
        except CronError as exc:
            cron_error = str(exc)
            self.source = ''
        try:
            timers, timer_errors = self.timer_store.read()
        except (CronError, OSError) as exc:
            timers, timer_errors = [], [str(exc)]
        self._update_access(cron_error, timer_errors)
        self.jobs = parse(self.source) + timers
        self._load_list()
        if self.jobs:
            target = next((i for i, j in enumerate(self.jobs)
                           if (j.identity == preferred if isinstance(preferred, str) else
                               isinstance(j, Job) and j.line == preferred)), 0)
            self.listbox.select_row(self.listbox.get_row_at_index(target))
        else:
            self.selected = None
            self._show_detail(cron_error)

    def _selected(self, _list, row):
        self.selected = getattr(row, 'job', None) if row else None
        self._show_detail()

    def _show_detail(self, error: str | None = None):
        self._clear(self.detail_box)
        self.next_run_row = None
        self.following_run_row = None
        for control in (self.edit_button, self.delete_button):
            control.set_sensitive(bool(self.selected and not
                                       (isinstance(self.selected, TimerJob) and self.selected.state_error)))
        self.run_button.set_sensitive(bool(self.selected and self.selected.identity not in self.running_jobs))
        if not self.selected:
            status = Adw.StatusPage.new()
            status.set_icon_name('appointment-soon-symbolic')
            status.set_title('No jobs' if not error else 'Crontab unavailable')
            status.set_description(error or 'Create a cron job or systemd user timer.')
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
        group.add(action_row('Scheduler', 'Systemd user timer' if isinstance(job, TimerJob) else 'Cron'))
        group.add(action_row('Schedule', job.schedule))
        self.next_run_row = action_row('Next run', self._next_run_text(job))
        group.add(self.next_run_row)
        self.following_run_row = action_row('Following run', self._following_run_text(job))
        group.add(self.following_run_row)
        group.add(action_row('State', 'Unknown' if isinstance(job, TimerJob) and job.state_error else
                             'Enabled but stopped' if isinstance(job, TimerJob) and job.enabled and not job.active else
                             ('Enabled' if job.enabled else 'Disabled')))
        if isinstance(job, TimerJob):
            group.add(action_row('Missed schedules', 'Run once after sign-in' if job.persistent else 'Skip'))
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
        elif isinstance(job, Job):
            group.add(action_row('Shell command', job.command))
        self.detail_box.append(group)
        if isinstance(job, Job) and not job.managed_id:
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
        elif job.managed_id:
            destination = 'Cron' if isinstance(job, TimerJob) else 'Systemd user timer'
            available = ((self.cron_available and not job.state_error) if isinstance(job, TimerJob)
                         else self.timer_available)
            migration_group = Adw.PreferencesGroup.new()
            migration_group.set_title('Move job')
            row = action_row('Move to ' + destination,
                             'Review the new schedule and missed-run behavior' if available else
                             destination + ' is unavailable. Open How to fix for details.')
            move = Gtk.Button.new_with_label('Review move')
            move.set_valign(Gtk.Align.CENTER)
            move.set_sensitive(available)
            move.connect('clicked', self.move)
            row.add_suffix(move)
            migration_group.add(row)
            self.detail_box.append(migration_group)
        self._show_runs(job.identity)

    def _show_runs(self, job_id: str):
        group = Adw.PreferencesGroup.new()
        group.set_title('Run history')
        runs = runner.list_runs(job_id)
        if not runs:
            group.set_description('No runs recorded yet.')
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
            job_id = line.rsplit('# scheduled-jobs:', 1)[1]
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

    def save_timer(self, job: TimerJob | None, schedule: str, persistent: bool,
                   enabled: bool, spec: dict, name: str = ''):
        job_id = job.managed_id if job else str(uuid.uuid4())
        revision = str(uuid.uuid4())
        previous_names = None
        runner.save_spec(job_id, spec, revision)
        try:
            previous_names = names.set_name(job_id if job else None, job_id, name)
            self.timer_store.save(job_id, revision, schedule, persistent, enabled, RUNNER, job)
        except Exception:
            names.restore(previous_names)
            try:
                timer_text, service_text = self.timer_store._snapshot(
                    job_id, job.prefix if job else PREFIX)
            except (CronError, OSError):
                timer_text = service_text = None
            marker = f'# Managed by {HEADERS[job.prefix if job else PREFIX]}: {job_id} {revision}'
            if not any(text and text.startswith(marker) for text in (timer_text, service_text)):
                runner.delete_spec(job_id, revision)
            raise
        self.reload(job_id)
        self.toast('Systemd user timer saved')

    def edit(self, *_):
        if self.selected:
            try:
                if isinstance(self.selected, TimerJob):
                    TimerDialog(self, self.selected)
                else:
                    JobDialog(self, self.selected)
            except CronError as exc:
                self.error(str(exc))

    def move(self, *_):
        job = self.selected
        if job and job.managed_id:
            try:
                MoveDialog(self, job)
            except (CronError, OSError) as exc:
                self.error(str(exc))

    def delete(self, *_):
        job = self.selected
        if not job:
            return
        detail = ('This removes the app-created systemd user timer.' if isinstance(job, TimerJob)
                  else 'This removes the cron entry.')
        dialog = Adw.AlertDialog.new('Delete this job?', detail + ' Existing run logs remain on disk.')
        dialog.add_response('cancel', 'Cancel')
        dialog.add_response('delete', 'Delete')
        dialog.set_response_appearance('delete', Adw.ResponseAppearance.DESTRUCTIVE)
        dialog.set_default_response('cancel')
        dialog.connect('response', lambda _d, response: self._delete_confirmed(job) if response == 'delete' else None)
        dialog.present(self)

    def _delete_confirmed(self, job: Job | TimerJob):
        previous_names = None
        try:
            if isinstance(job, TimerJob):
                self.timer_store.delete(job)
                try:
                    names.set_name(job.identity, None, '')
                except (CronError, OSError):
                    pass
                runner.delete_spec(job.managed_id, job.revision)
                self.reload()
                self.toast('Systemd user timer deleted')
                return
            updated = replace_line(self.source, job.line, None)
            previous_names = names.set_name(job.identity, None, '')
            self.store.save(self.source, updated, runner.state_dir())
            if job.managed_id:
                runner.delete_spec(job.managed_id, job.revision)
            self.reload()
            self.toast('Job deleted')
        except (CronError, OSError) as exc:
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
                                     f'Current command:\n{job.command}\n\nNew cron line:\n{replacement}\n\nThe original command will be stored privately and run by Scheduled Jobs.')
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
            elif isinstance(job, Job):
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
            # The selected desktop theme may be unavailable or incomplete on
            # machines where the package is installed. Both packages provide
            # Adwaita, including GTK's own window-control icons.
            Gtk.Settings.get_for_display(Gdk.Display.get_default()).set_property(
                'gtk-icon-theme-name', 'Adwaita')
            self.window = CronWindow(self)
        self.window.present()


def main() -> int:
    return CronApp().run(None)


if __name__ == '__main__':
    raise SystemExit(main())
