import abc
import asyncio
from typing import Collection
from typing import Dict
from typing import FrozenSet
from typing import Iterator
from typing import List
from typing import Optional

from sticht.alertmanager import DEFAULT_ALERTMANAGER_TIMEOUT_S
from sticht.rollbacks.slo import SLOWatcher
from sticht.rollbacks.slo import watch_slos_for_service
from sticht.rollbacks.sources.alertmanager import _DEFAULT_CHECK_INTERVAL_S
from sticht.rollbacks.sources.alertmanager import AlertManagerWatcher
from sticht.rollbacks.sources.alertmanager import watch_alertmanager_alerts
from sticht.slack import Emoji
from sticht.slack import SlackDeploymentProcess
from sticht.state_machine import TransitionDefinition

# A gate we hold a deploy in while there are alerts firing from before it started
AWAITING_PREEXISTING_ALERTS_TO_CLEAR_STATE = 'awaiting_preexisting_alerts_to_clear'
# How long it will wait for the AlertManager poll before giving up and deploying without a gate
# TODO: Expand on this in the future to cover SLO rollbacks
ALERT_GATE_FIRST_POLL_TIMEOUT_S = DEFAULT_ALERTMANAGER_TIMEOUT_S
# How long a deploy waits at the gate before we cancel it (15 minutes)
ALERT_GATE_TIMEOUT_S = 900


class RollbackSlackDeploymentProcess(SlackDeploymentProcess, abc.ABC):
    # these are class-level defaults (rather than being assigned in __init__) since our superclass's
    # constructor calls methods that access them - which means that subclasses (e.g., PaaSTA) need to
    # start their watchers *before* calling our constructor, and assigning these in __init__ would
    # then clobber those watchers
    slo_watchers: Optional[List[SLOWatcher]] = None
    alertmanager_watcher: Optional[AlertManagerWatcher] = None
    # triggers of timers started via start_auto_rollback_countdown(), so we can tell rollback countdowns apart from
    # other timers (e.g., auto-certify).
    # it's a class-level default (like the watchers above), so it's immutable: we only update it by reassignment
    # (under timers_lock), which gives each instance (e.g., srv-configs-tools runs one per branch) its own copy.
    auto_rollback_countdown_triggers: FrozenSet[str] = frozenset()

    def get_extra_blocks_for_deployment(self):
        blocks = []
        slo_text = self.get_slo_text(summary=False)
        if slo_text:
            blocks.append(
                {'type': 'section', 'text': {'type': 'mrkdwn', 'text': slo_text}},
            )

        alertmanager_text = self.get_alertmanager_text(summary=False)
        if alertmanager_text:
            blocks.append(
                {'type': 'section', 'text': {'type': 'mrkdwn', 'text': alertmanager_text}},
            )
        return blocks

    def get_extra_summary_parts_for_deployment(self) -> List[str]:
        parts = super().get_extra_summary_parts_for_deployment()
        slo_text = self.get_slo_text(summary=True)
        if slo_text:
            parts.append(slo_text)

        alertmanager_text = self.get_alertmanager_text(summary=True)
        if alertmanager_text:
            parts.append(alertmanager_text)

        return parts

    def get_slo_text(self, summary: bool) -> str:
        if self.slo_watchers is not None and len(self.slo_watchers) > 0:
            failing = [w for w in self.slo_watchers if w.failing]

            if len(failing) > 0:
                slo_text_components = [
                    Emoji(':alert:'),
                    f'{len(failing)} of {len(self.slo_watchers)} SLOs are failing:\n',
                ]
                for slo_watcher in failing:
                    slo_text_components.append(f'{slo_watcher.label}\n')
            else:

                unknown = [
                    w
                    for w in self.slo_watchers
                    if w.bad_before_mark is None or w.bad_after_mark is None
                ]
                bad_before_mark = [w for w in self.slo_watchers if w.bad_before_mark]
                slo_text_components = []
                if len(unknown) > 0:
                    slo_text_components.extend(
                        [
                            Emoji(':thinking_face:'),
                            f'{len(unknown)} SLOs are missing data:\n',
                        ],
                    )
                    for slo_watcher in unknown:
                        slo_text_components.append(f'{slo_watcher.label}\n')

                if len(bad_before_mark) > 0:
                    slo_text_components.extend(
                        [
                            Emoji(':grimacing:'),
                            f'{len(bad_before_mark)} SLOs were failing before deploy, and will be ignored:\n',
                        ],
                    )
                    for slo_watcher in bad_before_mark:
                        slo_text_components.append(f'{slo_watcher.label}\n')

                remaining = len(self.slo_watchers) - len(unknown) - len(bad_before_mark)

                if remaining == len(self.slo_watchers):
                    slo_text_components = [
                        Emoji(':ok_hand:'),
                        f'All {len(self.slo_watchers)} SLOs are currently passing.',
                    ]
                else:
                    if remaining > 0:
                        slo_text_components.append(
                            f'The remaining {remaining} SLOs are currently passing.',
                        )

            if summary:
                # For summary, only display emojis.
                if self.is_terminal_state(self.state):
                    return ''
                else:
                    return ' '.join(
                        [c for c in slo_text_components if isinstance(c, Emoji)],
                    )
            else:
                # Display all text for non-summary mode, but hide Emojis if we're in a terminal state, to prevent
                # things like :alert: from blinking until the end of time.
                if self.is_terminal_state(self.state):
                    return ' '.join(
                        [c for c in slo_text_components if not isinstance(c, Emoji)],
                    )
                else:
                    return ' '.join(slo_text_components)
        else:
            return ''

    def start_slo_watcher_threads(self, service: str, soa_dir: str) -> None:
        if self.slo_watchers is not None:
            return
        _, self.slo_watchers = watch_slos_for_service(
            service=service,
            individual_slo_callback=self.individual_slo_callback,
            all_slos_callback=self.all_slos_callback,
            sfx_api_token=self.get_signalfx_api_token(),
            soa_dir=soa_dir,
        )

    @abc.abstractmethod
    def get_signalfx_api_token(self) -> str:
        raise NotImplementedError()

    @abc.abstractmethod
    def auto_rollbacks_enabled(self) -> bool:
        raise NotImplementedError()

    @abc.abstractmethod
    def get_auto_rollback_delay(self) -> float:
        raise NotImplementedError()

    def alertmanager_rollbacks_enabled(self) -> bool:
        """Whether AlertManager-based auto-rollbacks are enabled - this is independent of
        auto_rollbacks_enabled() (which only controls SLO-based auto-rollbacks).

        Defaults to disabled: subclasses must override this to opt in."""
        return False

    def preexisting_alert_gate_enabled(self) -> bool:
        """Whether to hold the deploy until alerts that predate it resolve (or a human clicks proceed).

        Defaults to disabled: subclasses must override this to opt in."""
        return False

    def preexisting_alert_gate_release_state(self) -> str:
        """The state to deploy from once the gate is released (e.g., PaaSTA's start_deploy).

        Subclasses that enable the gate must override this."""
        raise NotImplementedError()

    def preexisting_alert_gate_timeout_state(self) -> Optional[str]:
        """The state to cancel the deploy in if it waits at the gate for too long (e.g., PaaSTA's deploy_cancelled).

        Defaults to no timeout (the deploy waits until it is released): subclasses must override this to opt in."""
        return None

    def base_states(self) -> Collection['str']:
        states = super().base_states()
        return (
            [*states, AWAITING_PREEXISTING_ALERTS_TO_CLEAR_STATE]
            if self.preexisting_alert_gate_enabled()
            else states
        )

    def base_transitions(self) -> Iterator[TransitionDefinition]:
        yield from super().base_transitions()
        if not self.preexisting_alert_gate_enabled():
            return

        # initial transition
        yield {
            'source': self.start_state(),
            'dest': AWAITING_PREEXISTING_ALERTS_TO_CLEAR_STATE,
            'trigger': 'preexisting_alert_gate_entered',
            'before': self._on_preexisting_alert_gate_entered,
        }

        # resolve/bypass transitions
        for trigger in ('preexisting_alerts_cleared', 'proceed_button_clicked'):
            yield {
                'source': AWAITING_PREEXISTING_ALERTS_TO_CLEAR_STATE,
                'dest': self.preexisting_alert_gate_release_state(),
                'trigger': trigger,
                'after': self._on_preexisting_alert_gate_released,
            }

        # timeout transition
        timeout_state = self.preexisting_alert_gate_timeout_state()
        if timeout_state is not None:
            yield {
                'source': AWAITING_PREEXISTING_ALERTS_TO_CLEAR_STATE,
                'dest': timeout_state,
                'trigger': 'preexisting_alert_gate_timed_out',
            }

        # outside of the gate, there's nothing to do. This must stay after the gate's transitions above: the first
        # matching transition wins, so listing it earlier would stop the gate from ever releasing.
        yield {'source': '*', 'dest': None, 'trigger': 'preexisting_alerts_cleared'}
        yield {'source': '*', 'dest': None, 'trigger': 'preexisting_alert_gate_timed_out'}

    async def preflight_checks(self) -> bool:
        if await super().preflight_checks():
            return True

        watcher = self.alertmanager_watcher
        if not self.preexisting_alert_gate_enabled() or watcher is None:
            return False

        # If the first poll fails or is slow, we deploy without a gate (like before)
        preexisting_alerts_checked = await asyncio.get_event_loop().run_in_executor(
            None, watcher.preexisting_alerts_checked.wait, ALERT_GATE_FIRST_POLL_TIMEOUT_S,
        )
        if preexisting_alerts_checked and watcher.has_preexisting_alerts:
            self.trigger('preexisting_alert_gate_entered')
            return True
        return False

    def _on_preexisting_alert_gate_entered(self) -> None:
        self.update_slack_thread(
            'Alerts are currently firing and auto-rollbacks will not protect this deploy until they resolve - '
            'continue deploying anyway?',
            color='danger',
        )
        if self.preexisting_alert_gate_timeout_state() is not None:
            self.start_timer(
                timeout=ALERT_GATE_TIMEOUT_S,
                trigger='preexisting_alert_gate_timed_out',
                message_verb='cancel the deploy',
                extra_text='Nothing has been deployed yet.',
                reason='alerts are still firing',
            )

    def _on_preexisting_alert_gate_released(self) -> None:
        self.cancel_timer(trigger='preexisting_alert_gate_timed_out', quiet=True)

    def preexisting_alerts_cleared_callback(self) -> None:
        self.trigger('preexisting_alerts_cleared')

    def start_alertmanager_watcher_threads(
        self,
        alertmanager_url: str,
        filters: List[List[str]],
        extra_monitoring_labels: Optional[Dict[str, str]] = None,
        check_interval_s: int = _DEFAULT_CHECK_INTERVAL_S,
    ) -> None:
        _, self.alertmanager_watcher = watch_alertmanager_alerts(
            alertmanager_url=alertmanager_url,
            filters=filters,
            individual_alert_callback=self.individual_alertmanager_callback,
            all_alert_callback=self.all_alertmanager_callback,
            extra_monitoring_labels=extra_monitoring_labels,
            check_interval_s=check_interval_s,
            preexisting_alerts_cleared_callback=self.preexisting_alerts_cleared_callback,
        )

    def any_slo_failing(self) -> bool:
        return self.auto_rollbacks_enabled() and self.slo_watchers is not None and any(
            w.failing for w in self.slo_watchers
        )

    def any_alertmanager_failing(self) -> bool:
        return (
            self.alertmanager_rollbacks_enabled()
            and self.alertmanager_watcher is not None
            and len(self.alertmanager_watcher.active_alerts) > 0
        )

    def any_rollback_condition_failing(self) -> bool:
        return self.any_slo_failing() or self.any_alertmanager_failing()

    def individual_slo_callback(self, label: str, bad: Optional[bool]) -> None:
        if bad:
            self.update_slack_thread(f'SLO started failing: {label}', color='danger')
        else:
            self.update_slack_thread(f'SLO is now OK: {label}', color='good')

    def all_slos_callback(self, bad: bool) -> None:
        if bad:
            self.trigger('slos_started_failing')
        else:
            self.trigger('slos_stopped_failing')
        self.update_slack()

    def individual_alertmanager_callback(self, label: str, failing: bool, dry_run: bool = False) -> None:
        prefix = '[DRY-RUN] ' if dry_run else ''
        if failing:
            self.update_slack_thread(f'{prefix}AlertManager alert started firing: {label}', color='danger')
        else:
            self.update_slack_thread(f'{prefix}AlertManager alert resolved: {label}', color='good')
        self.update_slack()

    def all_alertmanager_callback(self, failing: bool) -> None:
        if failing:
            self.trigger('alertmanager_started_failing')
        else:
            self.trigger('alertmanager_stopped_failing')
        self.update_slack()

    def get_alertmanager_text(self, summary: bool) -> str:
        if self.alertmanager_watcher is not None:
            all_active = self.alertmanager_watcher.active_alerts
            # an alertname can be both pre-existing and newly firing (e.g., for different labels) - if so, we only
            # want to list it as firing
            preexisting = self.alertmanager_watcher.preexisting_alert_names - all_active
            components: List[str] = []
            if all_active:
                components.extend([
                    Emoji(':alert:'),
                    f'{len(all_active)} AlertManager alert(s) firing:\n',
                ])
                for alert_name in sorted(all_active):
                    components.append(f'{alert_name}\n')
            if preexisting:
                consequence = (
                    'and this deploy is waiting on them'
                    if self.state == AWAITING_PREEXISTING_ALERTS_TO_CLEAR_STATE
                    else 'and will be ignored'
                )
                components.extend([
                    Emoji(':grimacing:'),
                    f'{len(preexisting)} AlertManager alert(s) were firing before deploy, {consequence}:\n',
                ])
                for alert_name in sorted(preexisting):
                    components.append(f'{alert_name}\n')
            if not components:
                components = [
                    Emoji(':ok_hand:'),
                    'No AlertManager alerts firing.',
                ]
            if summary:
                if self.is_terminal_state(self.state):
                    return ''
                return ' '.join([c for c in components if isinstance(c, Emoji)])
            else:
                if self.is_terminal_state(self.state):
                    return ' '.join([c for c in components if not isinstance(c, Emoji)])
                return ' '.join(components)
        return ''

    def start_auto_rollback_countdown(
        self, trigger: str, extra_text: str, reason: str = '', cancelled_reason: str = '',
    ) -> None:
        """Start a countdown to roll back via `trigger`. If given, `reason` (e.g., "an SLO is failing") is included in
        the countdown messages - and `cancelled_reason` (e.g., "an SLO was failing") in the message for when it's
        cancelled - so that users can tell overlapping countdowns apart."""
        with self.timers_lock:
            self.auto_rollback_countdown_triggers = self.auto_rollback_countdown_triggers | {trigger}
        self.start_timer(
            timeout=self.get_auto_rollback_delay(),
            trigger=trigger,
            message_verb='automatically roll back',
            extra_text=extra_text,
            reason=reason,
            cancelled_reason=cancelled_reason,
        )

    def cancel_auto_rollback_countdown(self, trigger: Optional[str] = None, quiet: bool = False) -> bool:
        """Cancel the rollback countdown for `trigger`, or every rollback countdown if no trigger is given. Other
        timers (e.g., auto-certify) are left alone.

        Pass a trigger when a single condition recovers (other conditions may still be failing). Omit it to stop every
        pending automatic rollback, e.g. when auto rollbacks are disabled or a rollback is already starting.

        Pass quiet=True to skip the "Countdown to ... cancelled." messages (see cancel_timer()), e.g. when a rollback
        is already starting and a "cancelled" message right before it could be misread as the rollback being stopped.

        Returns whether any countdown was cancelled."""
        if trigger is not None:
            return self.cancel_timer(trigger=trigger, quiet=quiet)
        with self.timers_lock:
            triggers = self.auto_rollback_countdown_triggers
        cancelled = [self.cancel_timer(trigger=t, quiet=quiet) for t in triggers]
        return any(cancelled)

    def is_auto_rollback_countdown_running(self) -> bool:
        with self.timers_lock:
            return any(t in self.timers for t in self.auto_rollback_countdown_triggers)
