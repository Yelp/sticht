# Copyright 2019 Yelp Inc.
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.
import asyncio
from unittest import mock

from slackclient import SlackClient

from sticht import slack

REAL_ROLLBACK_PRESS = {
    'type': 'block_actions',
    'team': {'id': 'T0289TLJY', 'domain': 'yelp'},
    'user': {'id': 'UA6JBNA0Z', 'username': 'kwa', 'team_id': 'T0289TLJY'},
    'api_app_id': 'AAJ7PL9ST',
    'token': 'WYj864vvUYGtcV4pyfmO4rOQ',
    'container': {
        'type': 'message',
        'message_ts': '1551306063.241500',
        'channel_id': 'CA05GTDB9',
        'is_ephemeral': False,
        'thread_ts': '1551306063.241500',
    },
    'trigger_id': '562162233904.2281938644.c15af7fa5b7e10836c6db7ece2f53eab',
    'channel': {'id': 'CA05GTDB9', 'name': 'paasta'},
    'message': {
        'type': 'message',
        'subtype': 'bot_message',
        'text': "This content can't be displayed.",
        'ts': '1551306063.241500',
        'username': 'PaaSTA',
        'bot_id': 'BAJ8JMV9V',
        'thread_ts': '1551306063.241500',
        'reply_count': 1,
        'reply_users_count': 1,
        'latest_reply': '1551306064.241600',
        'reply_users': ['BAJ8JMV9V'],
        'replies': [{'user': 'BAJ8JMV9V', 'ts': '1551306064.241600'}],
        'subscribed': False,
        'blocks': [
            {
                'type': 'section',
                'block_id': 'K15S',
                'text': {
                    'type': 'mrkdwn',
                    'text': '*compute-infra-test-service* - Marked *baaf4d7b2ddf* for '
                            'deployment on *mesosstage.everything*.\n',
                    'verbatim': False,
                },
            },
            {
                'type': 'actions',
                'block_id': 'rollback_block1',
                'elements': [
                    {
                        'type': 'button',
                        'action_id': 'cLjFK',
                        'text': {
                            'type': 'plain_text',
                            'text': 'Roll Back (Not Implemented)',
                            'emoji': True,
                        },
                        'value': 'rollback',
                    },
                    {
                        'type': 'button',
                        'action_id': 'Grjq',
                        'text': {
                            'type': 'plain_text',
                            'text': 'Continue (Not Implemented)',
                            'emoji': True,
                        },
                        'value': 'continue',
                    },
                ],
            },
        ],
    },
    'response_url': 'https://hooks.slack.com/actions/T0289TLJY/562866820372/0lRlD5JFQlLPPvqrelCpJlF9',
    'actions': [
        {
            'action_id': 'cLjFK',
            'block_id': 'rollback_block1',
            'text': {
                'type': 'plain_text',
                'text': 'Roll Back (Not Implemented)',
                'emoji': True,
            },
            'value': 'rollback',
            'type': 'button',
            'action_ts': '1551306127.199355',
        },
    ],
}  # noqa E501

MIXED_EVENTS_STREAM = [
    {
        'type': 'block_actions',
        'event_id': '123',
        'user': {
            'id': 'XXXXXXXXX',
            'username': 'XXX',
            'name': 'XXX',
            'team_id': '1234',
        },
        'token': 'xxxx',
    },
    {
        'type': 'event_callback',
        'token': 'xxxx',
        'team_id': 'xxxx',
        'event_id': '789',
        'event': {
            'type': 'link_shared',
            'user': 'ASLKDJA',
            'channel': 'AKDJL',
            'message_ts': '1597270855.028300',
            'thread_ts': '1597096154.261800',
            'event_ts': '1597270856.073628',
        },
    },
]  # noqa E501


class DummySlackDeploymentProcess(slack.SlackDeploymentProcess):
    """A minimum-viable SlackDeploymentProcess subclass."""

    def status_code_by_state(self):
        return {}

    def states(self):
        return ['_begin']

    def valid_transitions(self):
        return []

    def start_transition(self):
        raise NotImplementedError()

    def start_state(self):
        return '_begin'

    def get_slack_client(self):
        mock_client = mock.Mock(spec=SlackClient)
        mock_client.api_call.return_value = {
            'ok': True,
            'message': {'ts': 10},
            'channel': 'test',
        }
        return mock_client

    def get_slack_channel(self):
        return '#test'

    def get_deployment_name(self):
        return 'deployment name'

    def get_progress(self, summary=False):
        return 'progress%'

    def get_button_text(self, button, is_active):
        return f'{button} {is_active}'


class ErrorSlackDeploymentProcess(DummySlackDeploymentProcess):
    default_slack_channel = '#dne'

    def get_slack_client(self):
        mock_client = mock.Mock(spec=SlackClient)
        mock_client.api_call.return_value = {'ok': False, 'error': 'uh oh'}
        return mock_client


def test_slack_errors_no_exceptions():
    sdp = ErrorSlackDeploymentProcess()
    # Make sure slack methods don't fail.
    sdp.update_slack()
    sdp.update_slack_thread('Hello world')


def test_get_detail_slack_blocks_for_deployment_happy_path():

    sdp = DummySlackDeploymentProcess()
    blocks = sdp.get_detail_slack_blocks_for_deployment()
    assert blocks[0]['text']['text'] == 'deployment name'
    assert blocks[1]['text']['text'] == 'Initializing...'
    assert (
        blocks[2]['text']['text'] ==
        'State machine: `_begin`\nProgress: progress%\nLast operator action: None'
    )


def test_event_to_buttonpress_rollback():
    actual = slack.event_to_buttonpress(REAL_ROLLBACK_PRESS)
    assert actual.username == 'kwa'
    assert actual.action == 'rollback'


def test_slack_api_call():
    sdp = DummySlackDeploymentProcess()
    slack_client = sdp.slack_client

    resp = sdp.slack_api_call('some_arguments', other_arg=True)

    assert resp['ok']
    assert (
        mock.call('some_arguments', other_arg=True)
        in slack_client.api_call.call_args_list
    )


def test_slack_api_call_no_client():
    sdp = DummySlackDeploymentProcess()
    sdp.slack_client = None

    resp = sdp.slack_api_call('some_arguments')

    assert not resp['ok']
    assert resp['error'] == 'Slack client does not exist'


def test_slack_api_call_error():
    sdp = DummySlackDeploymentProcess()
    slack_client = sdp.slack_client

    with mock.patch.object(
        slack_client, 'api_call', side_effect=ValueError('error msg'),
    ):
        resp = sdp.slack_api_call('some_arguments')

    assert not resp['ok']
    assert resp['error'] == 'ValueError: error msg'


def test_get_thread_link():
    sdp = DummySlackDeploymentProcess()
    sdp.slack_client.api_call.return_value = {'ok': True, 'permalink': 'https://x/p1'}
    assert sdp.get_thread_link() == 'https://x/p1'
    sdp.slack_client.api_call.assert_called_with(
        'chat.getPermalink', channel='test', message_ts=10,
    )


def test_get_thread_link_error():
    sdp = DummySlackDeploymentProcess()
    sdp.slack_client.api_call.return_value = {'ok': False, 'error': 'uh oh'}
    assert sdp.get_thread_link() is None


def test_send_dm():
    sdp = DummySlackDeploymentProcess()
    sdp.send_dm('bob', 'hi bob')
    sdp.slack_client.api_call.assert_called_with(
        'chat.postMessage', channel='@bob', text='hi bob',
    )


def test_send_dm_failure_does_not_raise(caplog):
    sdp = DummySlackDeploymentProcess()
    sdp.slack_client.api_call.return_value = {'ok': False, 'error': 'uh oh'}
    sdp.send_dm('alice', 'hi')
    assert 'Could not DM alice: uh oh' in caplog.text


def make_mention_process(members_responses):
    """A process whose fake Slack knows alice (U1) and bob (U2); carol has no Slack account."""
    sdp = DummySlackDeploymentProcess()
    sdp.slack_user_email_domain = 'example.com'
    user_ids = {'alice@example.com': 'U1', 'bob@example.com': 'U2'}
    members_responses = iter(members_responses)

    def api_call(method, **kwargs):
        if method == 'users.lookupByEmail':
            if kwargs['email'] in user_ids:
                return {'ok': True, 'user': {'id': user_ids[kwargs['email']]}}
            return {'ok': False, 'error': 'users_not_found'}
        if method == 'conversations.members':
            return next(members_responses)
        return {'ok': True}

    sdp.slack_client.api_call.side_effect = api_call
    return sdp


def get_posts(sdp):
    """(thread messages, DM'd channels) posted by sdp, ignoring the initial deployment messages."""
    posts = [c.kwargs for c in sdp.slack_client.api_call.call_args_list if c.args == ('chat.postMessage',)]
    thread_messages = [p['text'] for p in posts if 'thread_ts' in p and 'text' in p]
    dm_channels = [p['channel'] for p in posts if p['channel'].startswith('@')]
    return thread_messages, dm_channels


def test_mention_users_and_dm_non_members():
    sdp = make_mention_process([
        {'ok': True, 'members': ['U9'], 'response_metadata': {'next_cursor': 'page2'}},
        {'ok': True, 'members': ['U1'], 'response_metadata': {'next_cursor': ''}},
    ])

    sdp.mention_users_and_dm_non_members(['carol', 'bob', 'alice', 'alice'], 'rolling back', 'dm: rolling back')

    thread_messages, dm_channels = get_posts(sdp)
    # everyone is mentioned once (carol by name, since she has no Slack ID)
    assert thread_messages == ['<@U1>, <@U2>, carol: rolling back']
    # alice is in the channel (found on the second page of members), so only bob and carol are DM'd
    assert dm_channels == ['@bob', '@carol']


def test_mention_users_and_dm_non_members_dms_everyone_when_channel_members_are_unknown():
    sdp = make_mention_process([{'ok': False, 'error': 'missing_scope'}])

    sdp.mention_users_and_dm_non_members(['alice', 'bob'], 'rolling back', 'dm: rolling back')

    thread_messages, dm_channels = get_posts(sdp)
    assert thread_messages == ['<@U1>, <@U2>: rolling back']
    assert dm_channels == ['@alice', '@bob']


def test_truncate_blocks_text():
    blocks = [{'type': 'section', 'text': {'type': 'mrkdwn', 'text': 'A' * 5000}}]
    truncated = slack.truncate_blocks_text(blocks)
    assert truncated == [{'type': 'section', 'text': {'type': 'mrkdwn', 'text': 'A' * 3000}}]


def test_is_relevant_event():
    # First event is useful
    assert slack.is_relevant_event(MIXED_EVENTS_STREAM[0]) is True
    # 2nd event should be ignored
    assert slack.is_relevant_event(MIXED_EVENTS_STREAM[1]) is False


def test_restart_timer_restarts_every_running_timer():
    sdp = DummySlackDeploymentProcess()
    with mock.patch.object(sdp, 'notify_users', autospec=True) as mock_notify_users, \
            mock.patch.object(sdp, 'trigger', autospec=True) as mock_trigger:
        sdp.start_timer(0.01, 'rollback_slo_failure', 'automatically roll back', extra_text='Click to cancel!')
        sdp.start_timer(0.01, 'rollback_alertmanager_failure', 'automatically roll back')
        sdp.event_loop.run_until_complete(asyncio.sleep(0))
        # only look at what happens from the restart on: the first start_timer messages are fine either way
        mock_notify_users.reset_mock()
        sdp.restart_timer()

        async def wait_for_triggers():
            while len(mock_trigger.call_args_list) < 2:
                await asyncio.sleep(0.01)

        sdp.event_loop.run_until_complete(asyncio.wait_for(wait_for_triggers(), timeout=1))

    # each restarted timer should fire its original trigger, once
    assert sorted(c.args[0] for c in mock_trigger.call_args_list) == [
        'rollback_alertmanager_failure', 'rollback_slo_failure',
    ]

    # each restart is announced as a single message (rather than a cancel + new countdown), keeping its extra text
    reset_messages = [
        c.args[0] for c in mock_notify_users.call_args_list if not c.args[0].startswith("Time's up")
    ]
    assert len(reset_messages) == 2
    assert any('Click to cancel!' in m for m in reset_messages)


def test_timers_are_tracked_per_trigger():
    sdp = DummySlackDeploymentProcess()
    with mock.patch.object(sdp, 'notify_users', autospec=True), \
            mock.patch.object(sdp, 'trigger', autospec=True) as mock_trigger:
        sdp.start_timer(0.01, 'rollback_slo_failure', 'automatically roll back')
        # starting a timer with a different trigger must not orphan the first one...
        sdp.start_timer(0.02, 'auto_certify', 'certify')
        # ...so that it can still be cancelled - even before the event loop has gotten around to scheduling it
        sdp.cancel_timer(trigger='rollback_slo_failure')
        assert sdp.is_timer_running('auto_certify')

        sdp.event_loop.run_until_complete(asyncio.sleep(0.05))

    assert mock_trigger.call_args_list == [mock.call('auto_certify')]
    assert not sdp.is_timer_running()
