"""Tests for module ``robottelo.utils.issue_handlers.jira``."""

from types import SimpleNamespace
from unittest import mock

import pytest

from pytest_plugins import metadata_markers
from robottelo.config import settings
from robottelo.constants import JIRA_COMMON_FIELDS, JIRA_WONTFIX_RESOLUTIONS
from robottelo.utils.issue_handlers import jira


@pytest.fixture(autouse=True)
def isolated_jira(monkeypatch, tmp_path):
    monkeypatch.setattr(
        jira,
        'settings',
        SimpleNamespace(
            jira=SimpleNamespace(
                cache_file=tmp_path / 'jira.json',
                cache_ttl_days=7,
                email=None,
                api_key=None,
                enable_comment=False,
                url='https://jira.example',
            ),
            server=SimpleNamespace(version=SimpleNamespace(release='6.20.9')),
        ),
    )
    monkeypatch.setattr(jira, 'jira_cache', jira.JiraStatusCache())
    monkeypatch.setattr(jira, 'FAILED_REFRESHES', set())
    monkeypatch.setattr(jira, 'SINGLE_MISS_DEFAULTS', {})
    monkeypatch.setattr(pytest, 'issue_data', {}, raising=False)
    monkeypatch.setattr(pytest, 'jira_comments', False, raising=False)


@pytest.fixture
def search_issues(monkeypatch):
    jira.settings.jira.email = 'unit-test@example.com'
    jira.settings.jira.api_key = 'unit-test'
    client = mock.Mock()
    client.search_issues.return_value = []
    monkeypatch.setattr(jira, '_jira_client', lambda: client)
    return client.search_issues


def _flat_issue(key='SAT-123', status='Open', resolution=''):
    """Build a complete flat issue dict as stored in pytest.issue_data / cache."""
    return {'key': key, 'status': status, 'resolution': resolution or '', 'fixVersions': []}


def _jira_issue(key, *names):
    return SimpleNamespace(
        key=key,
        fields=SimpleNamespace(
            status=SimpleNamespace(name='Closed'),
            resolution=SimpleNamespace(name='Done'),
            labels=['bug'],
            fixVersions=[SimpleNamespace(name=name) for name in names],
            description='Example description',
        ),
    )


def _issue_data(issue_dict):
    """Pytest.issue_data issue: flat issue dict plus used_in (consistent with jira handler)."""
    return {**issue_dict, 'used_in': []}


class TestJiraIssueHandler:
    """Core scenarios for Jira issue handler."""

    def test_issue_to_flat_dict_uses_dot_access(self):
        """_issue_to_flat_dict extracts fields from Issue object via .key, .fields.*."""
        mock_issue = _jira_issue('SAT-456', '6.20.10', None, '  ')
        out = jira._issue_to_flat_dict(mock_issue, JIRA_COMMON_FIELDS)
        assert out['key'] == 'SAT-456'
        assert out['status'] == 'Closed'
        assert out['resolution'] == 'Done'
        assert out['labels'] == ['bug']
        assert out['fixVersions'] == ['6.20.10']

    def test_is_open_jira_open_vs_closed(self, monkeypatch):
        """is_open_jira returns True for open status, False for closed."""
        monkeypatch.setattr(pytest, 'issue_data', {'SAT-1': _issue_data(_flat_issue(status='New'))})
        assert jira.is_open_jira('SAT-1') is True

        monkeypatch.setattr(
            pytest,
            'issue_data',
            {'SAT-1': _issue_data(_flat_issue(status='Closed', resolution='Done'))},
        )
        assert jira.is_open_jira('SAT-1') is False

    def test_are_all_jira_open_any_closed_returns_false(self, monkeypatch):
        """are_all_jira_open returns False when any issue is closed."""
        monkeypatch.setattr(
            pytest,
            'issue_data',
            {
                'SAT-1': _issue_data(_flat_issue(key='SAT-1', status='New')),
                'SAT-2': _issue_data(_flat_issue(key='SAT-2', status='Closed', resolution='Done')),
            },
        )
        assert jira.are_all_jira_open(['SAT-1', 'SAT-2']) is False

    def test_are_any_jira_open_all_closed_returns_false(self, monkeypatch):
        """are_any_jira_open returns False when all issues are closed."""
        monkeypatch.setattr(
            pytest,
            'issue_data',
            {'SAT-1': _issue_data(_flat_issue(key='SAT-1', status='Closed', resolution='Done'))},
        )
        assert jira.are_any_jira_open(['SAT-1']) is False

    def test_should_deselect_jira_closed_wontfix_returns_true(self, monkeypatch):
        """should_deselect_jira returns True for closed + WONTFIX resolution."""
        resolution = next(iter(JIRA_WONTFIX_RESOLUTIONS))
        monkeypatch.setattr(
            pytest,
            'issue_data',
            {
                'SAT-1': _issue_data(_flat_issue(status='Closed', resolution=resolution))
                | {'fixVersions': ['6.21.0']}
            },
        )
        assert jira.should_deselect_jira('SAT-1') is True
        assert jira.is_open_jira('SAT-1') is False
        pytest.issue_data['SAT-1']['is_deselected'] = False
        assert jira.should_deselect_jira('SAT-1') is False

    def test_follow_duplicates_returns_leaf_issue(self):
        """follow_duplicates follows nested dupe_data to the leaf."""
        leaf = {'key': 'SAT-3', 'status': 'Closed'}
        mid = {'key': 'SAT-2', 'dupe_data': leaf}
        top = {'key': 'SAT-1', 'dupe_data': mid}
        assert jira.follow_duplicates(top) is leaf

    def test_get_default_jira_returns_expected_structure(self):
        """get_default_jira returns dict with key, is_open True, error message."""
        out = jira.get_default_jira('SAT-999')
        assert out['key'] == 'SAT-999'
        assert out['is_open'] is True
        assert out['is_deselected'] is False
        assert 'missing jira email/api_key' in out['error']

    def test_jira_status_cache_update_and_get(self, tmp_path):
        """JiraStatusCache stores and returns issue data by id."""
        with (
            mock.patch(
                'robottelo.utils.issue_handlers.jira.settings.jira.cache_file',
                str(tmp_path / 'cache.json'),
            ),
            mock.patch(
                'robottelo.utils.issue_handlers.jira.settings.jira.cache_ttl_days',
                7,
            ),
        ):
            cache = jira.JiraStatusCache()
        data = {'key': 'SAT-1', 'status': 'Open'}
        cache.update('SAT-1', data)
        assert cache.get('SAT-1') == data | {'timestamp': mock.ANY}
        assert cache.get('SAT-2') is None

    def test_get_jira_returns_issue_objects_from_search(self):
        """get_jira returns list of Issue objects (mocked client)."""
        mock_issues = [mock.Mock(key='SAT-1'), mock.Mock(key='SAT-2')]
        with mock.patch.object(jira, '_jira_client') as m_client:
            m_jira = mock.Mock()
            m_jira.search_issues.return_value = mock_issues
            m_client.return_value = m_jira
            result = jira.get_jira(['SAT-1', 'SAT-2'], ['key', 'status'])
        assert result == mock_issues
        m_jira.search_issues.assert_called_once_with(
            jql_str='id = SAT-1 OR id = SAT-2',
            fields='key,status',
            expand='renderedFields',
            maxResults=100,
        )

    def test_get_data_jira_empty_ids_returns_empty_list(self):
        """get_data_jira with empty issue_ids returns []."""
        assert jira.get_data_jira([]) == []

    def test_get_data_jira_missing_credentials_returns_default(self):
        """get_data_jira without email/api_key returns default issue data."""
        with (
            mock.patch('robottelo.utils.issue_handlers.jira.settings.jira.email', None),
            mock.patch('robottelo.utils.issue_handlers.jira.settings.jira.api_key', None),
        ):
            result = jira.get_data_jira(['SAT-999'])
        assert len(result) == 1
        assert result[0]['key'] == 'SAT-999'
        assert result[0].get('error')
        assert result[0]['is_open'] is True


class TestTryFromCache:
    """Focused tests for try_from_cache lookup order and fallback."""

    def test_returns_pytest_issue_data_when_present(self, monkeypatch):
        """When issue_id is in pytest.issue_data with issue fields, return it; no cache or API."""
        flat = _flat_issue(key='SAT-1', status='Open')
        monkeypatch.setattr(pytest, 'issue_data', {'SAT-1': _issue_data(flat)})
        cache_get = mock.Mock()
        get_single = mock.Mock()
        with (
            mock.patch.object(jira.jira_cache, 'get', cache_get),
            mock.patch.object(jira, 'get_single_jira', get_single),
        ):
            result = jira.try_from_cache('SAT-1')
        assert result == {**flat, 'used_in': []}
        cache_get.assert_not_called()
        get_single.assert_not_called()

    def test_returns_jira_cache_when_no_issue_data(self, monkeypatch):
        """When pytest.issue_data has no entry, return jira_cache.get result if present."""
        monkeypatch.setattr(pytest, 'issue_data', {})
        cached = _flat_issue('SAT-2', 'Closed', 'Done')
        with mock.patch.object(jira.jira_cache, 'get', return_value=cached):
            result = jira.try_from_cache('SAT-2')
        assert result == cached

    def test_falls_back_to_get_single_jira_when_neither_has_entry(self, monkeypatch):
        """When neither pytest.issue_data nor jira_cache has the issue, call get_single_jira."""
        monkeypatch.setattr(pytest, 'issue_data', {})
        api_result = {'key': 'SAT-3', 'status': 'New'}
        with (
            mock.patch.object(jira.jira_cache, 'get', return_value=None),
            mock.patch.object(jira, 'get_single_jira', return_value=api_result) as get_single,
        ):
            result = jira.try_from_cache('SAT-3')
        assert result == api_result
        get_single.assert_called_once_with('SAT-3', refresh=None)


@pytest.mark.parametrize(
    ('release', 'fixes', 'blocked'),
    [
        ('6.20.8', ['6.21.0'], True),
        ('6.20.9', ['6.21.0', '6.20.10'], True),
        ('6.20.10', ['6.21.0', '6.20.10'], False),
        ('6.20.11', ['6.20.10', '6.21.0'], False),
        ('6.20.10', ['7.20.1', '6.19.8'], True),
        ('6.20.10', ['nightly', '6.20', '  red hat SATELLITE 6.20.10  '], False),
        ('6.20.10', ['Satellite 6.20.11', 'arbitrary 6.20.9'], True),
    ],
)
def test_patch_blocker(release, fixes, blocked):
    jira.settings.server.version.release = release
    pytest.issue_data['SAT-1'] = _flat_issue('SAT-1', 'Closed') | {'fixVersions': fixes}
    assert jira.is_open_jira('SAT-1') is blocked


@pytest.mark.parametrize(
    ('status', 'fix', 'blocked'),
    [
        ('New', '6.20.1', True),
        ('Verified', '6.20.1', True),
        ('Testing', '6.20.10', True),
        ('Testing', '6.20.9', False),
    ],
)
def test_blocker_status_baseline(status, fix, blocked):
    pytest.issue_data['SAT-1'] = _flat_issue('SAT-1', status) | {'fixVersions': [fix]}
    assert jira.is_open_jira('SAT-1') is blocked


@pytest.mark.parametrize(
    ('requested', 'terminal_key', 'blocked'),
    [
        ('SAT-1', 'SAT-2', True),
        ('SAT-1', None, True),
        ('SAT-1', 'OTHER-2', False),
        ('OTHER-1', 'SAT-2', False),
    ],
)
def test_blocker_uses_only_satellite_terminal_metadata(requested, terminal_key, blocked):
    leaf = _flat_issue(terminal_key, 'Closed') | {'fixVersions': ['6.21.0']}
    pytest.issue_data[requested] = _flat_issue(requested) | {
        'fixVersions': ['6.20.1'],
        'dupe_data': {'dupe_data': leaf},
    }
    assert jira.is_open_jira(requested) is blocked
    pytest.issue_data[requested]['is_open'] = True
    assert jira.is_open_jira(requested) is True


@pytest.mark.parametrize(
    ('release', 'fixes', 'reason'),
    [
        (None, ['6.21.0'], 'missing or invalid tested release'),
        ('nightly', ['6.21.0'], 'missing or invalid tested release'),
        ('6.20', ['6.21.0'], 'missing or invalid tested release'),
        ('6.20.9', None, 'missing or empty fix versions'),
        ('6.20.9', [], 'missing or empty fix versions'),
        ('6.20.9', ['6.20', 'SAT-6.21.0'], 'no usable fix versions'),
    ],
)
def test_blocker_falls_back_to_status(release, fixes, reason, monkeypatch):
    jira.settings.server.version.release = release
    issue = _flat_issue('SAT-1', 'Closed')
    if fixes is None:
        issue.pop('fixVersions')
    else:
        issue['fixVersions'] = fixes
    pytest.issue_data['SAT-1'] = issue
    debug = mock.Mock()
    monkeypatch.setattr(jira.logger, 'debug', debug)
    assert jira.is_open_jira('SAT-1') is False
    debug.assert_any_call(f'SAT-1 using Jira status: {reason}')


def test_bulk_and_single_reuse_raw_fixes(search_issues, monkeypatch):
    legacy = {'key': 'SAT-1', 'status': 'Closed', 'sfdc_count': 2}
    complete = _flat_issue('SAT-2', 'Closed')
    jira.jira_cache.update('SAT-1', legacy)
    jira.jira_cache.update('SAT-2', complete)
    jira.jira_cache.save()
    monkeypatch.setattr(jira, 'jira_cache', jira.JiraStatusCache())

    search_issues.return_value = [_jira_issue('SAT-3'), _jira_issue('SAT-1', '6.20.10')]
    bulk = jira.get_data_jira(['SAT-1', 'SAT-2', 'SAT-3'], jira_fields=['description'])
    assert [issue['key'] for issue in bulk] == ['SAT-1', 'SAT-2', 'SAT-3']
    assert bulk[0]['sfdc_count'] == 2
    assert bulk[0]['description'] == 'Example description'
    assert bulk[0]['fixVersions'] == ['6.20.10']
    assert bulk[2]['fixVersions'] == []
    assert search_issues.call_args.kwargs['jql_str'] == 'id = SAT-3 OR id = SAT-1'
    assert 'fixVersions' in search_issues.call_args.kwargs['fields'].split(',')

    pytest.issue_data['SAT-1'] = _issue_data(bulk[0])
    assert jira.is_open_jira('SAT-1') is True
    pytest.issue_data['SAT-1'] = legacy | {'used_in': ['example']}
    enriched = jira.try_from_cache('SAT-1', refresh=jira._can_use_fix_versions)
    assert enriched['used_in'] == ['example']
    assert enriched['fixVersions'] == ['6.20.10']
    assert jira.is_open_jira('SAT-1') is True

    pytest.issue_data.clear()
    jira.settings.jira.api_key = None
    monkeypatch.setattr(jira, 'jira_cache', jira.JiraStatusCache())
    assert jira.get_single_jira('SAT-1')['fixVersions'] == ['6.20.10']
    assert jira.is_open_jira('SAT-1') is True
    jira.settings.server.version.release = '6.20.10'
    assert jira.is_open_jira('SAT-1') is False
    assert jira.get_single_jira('SAT-3')['fixVersions'] == []
    search_issues.assert_called_once()


def test_single_refreshes_terminal_and_preserves_duplicate_chain(search_issues, monkeypatch):
    leaf = {'key': 'SAT-3', 'status': 'Closed', 'leaf_extra': 'keep'}
    parent = _flat_issue('SAT-1') | {'fixVersions': ['6.20.1']}
    legacy = parent | {'dupe_data': {'key': 'SAT-2', 'dupe_data': leaf}}
    pytest.issue_data['SAT-1'] = legacy | {'used_in': ['example']}
    search_issues.return_value = [_jira_issue('SAT-3', '6.21.0')]

    result = jira.try_from_cache('SAT-1', refresh=jira._can_use_fix_versions)
    assert result['used_in'] == ['example']
    assert result['fixVersions'] == ['6.20.1']
    assert result['dupe_data']['key'] == 'SAT-2'
    assert jira.follow_duplicates(result)['leaf_extra'] == 'keep'
    assert jira.is_open_jira('SAT-1') is True
    assert search_issues.call_args.kwargs['jql_str'] == 'id = SAT-3'

    pytest.issue_data.clear()
    monkeypatch.setattr(jira, 'jira_cache', jira.JiraStatusCache())
    assert jira.is_open_jira('SAT-1') is True
    assert jira.get_single_jira('SAT-3')['fixVersions'] == ['6.21.0']
    assert 'used_in' not in jira.get_single_jira('SAT-1')
    search_issues.assert_called_once()


@pytest.mark.parametrize('failure', ['offline', 'timeout', 'omitted'])
def test_failed_refresh_preserves_legacy_status(failure, search_issues, monkeypatch):
    legacy = {'key': 'SAT-1', 'status': 'Closed', 'resolution': 'Done'}
    jira.jira_cache.update('SAT-1', legacy)
    jira.jira_cache.save()
    original_json = jira.jira_cache.cache_file.read_text()
    if failure == 'offline':
        jira.settings.jira.api_key = None
    elif failure == 'timeout':
        search_issues.side_effect = jira.TimedOutError('search retries exhausted')
        monkeypatch.setattr(jira, 'wait_for', lambda func, **_: func())

    assert jira.get_data_jira(['SAT-1'])[0] == legacy | {'timestamp': mock.ANY}
    assert jira.is_open_jira('SAT-1') is False
    assert jira.jira_cache.cache_file.read_text() == original_json
    assert search_issues.call_count == {'offline': 0, 'timeout': 1, 'omitted': 1}[failure]


def test_keyless_legacy_duplicate_keeps_terminal_status(search_issues):
    pytest.issue_data['SAT-1'] = _flat_issue('SAT-1') | {
        'fixVersions': ['6.21.0'],
        'dupe_data': {'status': 'Closed'},
    }
    assert jira.is_open_jira('SAT-1') is False
    search_issues.assert_not_called()


def test_lowercase_blocker_matches_uppercase_response(search_issues):
    search_issues.return_value = [_jira_issue('SAT-1', '6.20.9')]
    assert jira.is_open_jira(' sat-1 ') is False
    assert jira.get_single_jira('SAT-1')['fixVersions'] == ['6.20.9']
    assert search_issues.call_args.kwargs['jql_str'] == 'id = SAT-1'
    search_issues.assert_called_once()


def test_status_only_checks_do_not_refresh_legacy_metadata(search_issues):
    jira.jira_cache.update('sat-1', {'key': 'sat-1', 'status': 'New'})
    jira.jira_cache.update('sat-2', {'key': 'sat-2', 'status': 'Closed', 'resolution': "Won't Do"})
    jira.jira_cache.update('sat-3', {'key': 'sat-3', 'status': 'Closed'})
    assert jira.is_open_jira('sat-1') is True
    assert jira.is_open_jira('sat-2') is False
    assert jira.should_deselect_jira('sat-2') is True
    assert jira.should_deselect_jira('sat-3') is False
    search_issues.assert_not_called()


@pytest.mark.parametrize('outcome', ['mixed', 'timeout'])
def test_xdist_workers_use_controller_blocker_snapshot(
    tmp_path, search_issues, monkeypatch, outcome
):
    file = tmp_path / 'test_blocked.py'
    file.write_text('"""\n:BlockedBy: sat-1, SAT-2, SAT-3\n"""\n')
    config = SimpleNamespace(
        args=[str(file)],
        getoption=lambda _: True,
        getini=lambda _: [],
    )
    jira.jira_cache.update('SAT-1', {'key': 'SAT-1', 'status': 'Closed'})
    jira.jira_cache.update('SAT-2', {'key': 'SAT-2', 'status': 'Closed'})
    if outcome == 'mixed':
        search_issues.return_value = [_jira_issue('SAT-1', '6.21.0')]
    else:
        search_issues.side_effect = jira.TimedOutError('search retries exhausted')
        monkeypatch.setattr(jira, 'wait_for', lambda func, **_: func())

    first = SimpleNamespace(config=config, workerinput={})
    second = SimpleNamespace(config=config, workerinput={})
    metadata_markers.pytest_configure_node(first)
    metadata_markers.pytest_configure_node(second)

    expected = {'SAT-1': outcome == 'mixed', 'SAT-2': False, 'SAT-3': True}
    monkeypatch.setattr(metadata_markers, 'deselected', [])
    item = SimpleNamespace(nodeid='test_blocked.py::test_case')
    for node in (first, second):
        snapshot = node.workerinput['jira_blockers']
        assert snapshot == expected
        for key, blocked in expected.items():
            marker = SimpleNamespace(args=([key.lower()],))
            assert metadata_markers.handle_blocked_by(item, marker, True, snapshot) is not blocked
    search_issues.assert_called_once()


def test_empty_fix_list_is_complete(search_issues):
    search_issues.return_value = [_jira_issue('SAT-1')]
    assert jira.is_open_jira('SAT-1') is False
    assert jira.get_single_jira('SAT-1')['fixVersions'] == []
    assert jira.is_open_jira('SAT-1') is False
    search_issues.assert_called_once()


class TestAddCommentOnJira:
    """Tests for add_comment_on_jira: disabled path, labels PUT, and comment POST."""

    def test_disabled_comments_warns_and_returns_none_no_http(self, monkeypatch):
        """When enable_comment != jira_comments (e.g. config off or option not set), warn and return None; no HTTP."""
        monkeypatch.setattr(pytest, 'jira_comments', True)  # so enable_comment False != True
        mock_client = mock.Mock()
        with (
            mock.patch('robottelo.utils.issue_handlers.jira.settings.jira.enable_comment', False),
            mock.patch.object(jira, '_jira_client', return_value=mock_client),
        ):
            result = jira.add_comment_on_jira('SAT-1', 'comment text')
        assert result is None
        mock_client._session.put.assert_not_called()
        mock_client._session.post.assert_not_called()

    def test_disabled_comments_when_jira_comments_falsy(self, monkeypatch):
        """When pytest.jira_comments is falsy, return None and make no HTTP calls."""
        monkeypatch.setattr(pytest, 'jira_comments', False)
        mock_client = mock.Mock()
        with (
            mock.patch('robottelo.utils.issue_handlers.jira.settings.jira.enable_comment', True),
            mock.patch.object(jira, '_jira_client', return_value=mock_client),
        ):
            result = jira.add_comment_on_jira('SAT-1', 'comment text')
        assert result is None
        mock_client._session.put.assert_not_called()
        mock_client._session.post.assert_not_called()

    def test_comments_enabled_with_labels_puts_labels_then_posts_comment(self, monkeypatch):
        """When labels are provided, PUT to issue with labels update, then POST comment."""
        labels = [{'add': 'tests_passed'}, {'remove': 'tests_failed'}]
        mock_session = mock.Mock()
        mock_session.put.return_value.raise_for_status = mock.Mock()
        mock_session.post.return_value.raise_for_status = mock.Mock()
        mock_session.post.return_value.json.return_value = {'id': '123'}
        mock_client = mock.Mock(_session=mock_session)
        monkeypatch.setattr(pytest, 'jira_comments', True)
        with (
            mock.patch('robottelo.utils.issue_handlers.jira.settings.jira.enable_comment', True),
            mock.patch(
                'robottelo.utils.issue_handlers.jira.settings.jira.url', 'https://jira.example'
            ),
            mock.patch.object(jira, '_jira_client', return_value=mock_client),
        ):
            result = jira.add_comment_on_jira('SAT-42', 'Done', labels=labels)
        assert result == {'id': '123'}
        mock_session.put.assert_called_once()
        put_url, put_kw = mock_session.put.call_args[0][0], mock_session.put.call_args[1]
        assert put_url == 'https://jira.example/rest/api/latest/issue/SAT-42'
        assert put_kw['json'] == {'update': {'labels': labels}}
        mock_session.post.assert_called_once()
        post_url = mock_session.post.call_args[0][0]
        assert post_url == 'https://jira.example/rest/api/latest/issue/SAT-42/comment'

    def test_comments_enabled_labels_none_only_posts_comment(self, monkeypatch):
        """When labels is None, only POST to comment endpoint; no PUT."""
        mock_session = mock.Mock()
        mock_session.post.return_value.raise_for_status = mock.Mock()
        mock_session.post.return_value.json.return_value = {'id': '456'}
        mock_client = mock.Mock(_session=mock_session)
        monkeypatch.setattr(pytest, 'jira_comments', True)
        with (
            mock.patch('robottelo.utils.issue_handlers.jira.settings.jira.enable_comment', True),
            mock.patch(
                'robottelo.utils.issue_handlers.jira.settings.jira.url', 'https://jira.example'
            ),
            mock.patch.object(jira, '_jira_client', return_value=mock_client),
        ):
            result = jira.add_comment_on_jira('SAT-99', 'Comment body', labels=None)
        assert result == {'id': '456'}
        mock_session.put.assert_not_called()
        mock_session.post.assert_called_once()
        call_kw = mock_session.post.call_args[1]
        assert call_kw['json']['body'] == 'Comment body'
        assert call_kw['json']['visibility'] == {
            'type': settings.jira.comment_type,
            'value': settings.jira.comment_visibility,
        }

    def test_post_payload_has_body_and_visibility(self, monkeypatch):
        """POST payload includes body and visibility with comment_type and comment_visibility."""
        mock_session = mock.Mock()
        mock_session.post.return_value.raise_for_status = mock.Mock()
        mock_session.post.return_value.json.return_value = {}
        mock_client = mock.Mock(_session=mock_session)
        monkeypatch.setattr(pytest, 'jira_comments', True)
        with (
            mock.patch('robottelo.utils.issue_handlers.jira.settings.jira.enable_comment', True),
            mock.patch(
                'robottelo.utils.issue_handlers.jira.settings.jira.url', 'https://jira.example'
            ),
            mock.patch.object(jira, '_jira_client', return_value=mock_client),
        ):
            jira.add_comment_on_jira(
                'SAT-1',
                'Verification comment',
                comment_type='role',
                comment_visibility='Internal',
            )
        mock_session.post.assert_called_once()
        url = mock_session.post.call_args[0][0]
        assert url == 'https://jira.example/rest/api/latest/issue/SAT-1/comment'
        payload = mock_session.post.call_args[1]['json']
        assert payload['body'] == 'Verification comment'
        assert payload['visibility'] == {'type': 'role', 'value': 'Internal'}
